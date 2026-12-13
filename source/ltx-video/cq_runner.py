"""Run one local CQdesign job and release ComfyUI and its GPU reservation on exit."""
import fcntl
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

FPS = 30
# shortcut: short clips keep the tested single-pass MPS path bounded; raise after measuring longer clips.
MAX_FRAMES = 300
JOB_TIMEOUT = 1200
PROJECTS = Path.home() / 'Hermes/Projects/00.Agent'
LMC = PROJECTS / '00.Local_Model_Control/source/lmc.py'
MEDIA_RUN = PROJECTS / '00.Hermes/source/local-ai/scripts/media-run.sh'
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def update(path, **data):
    fd, tmp = tempfile.mkstemp(prefix=path.stem + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def probe(path, fields):
    return json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', fields,
        '-of', 'json', str(path)], timeout=30))['streams'][0]


def frame_length(available):
    if not 9 <= available <= MAX_FRAMES:
        raise ValueError('CQ needs a reference with 9 to 300 frames at 30 fps (0.3–10 seconds)')
    return 1 + (available - 1) // 8 * 8


def prepare(args, work):
    src = Path(args['videoPath']).resolve(strict=True)
    image = Path(args['referenceImagePath']).resolve(strict=True)
    stream = probe(src, 'stream=width,height:stream_side_data=rotation')
    w, h = stream['width'], stream['height']
    if any(abs(side.get('rotation', 0)) % 180 == 90 for side in stream.get('side_data_list', [])):
        w, h = h, w
    width, height = (320, 576) if h > w else (576, 320) if w > h else (448, 448)
    scale = (f'scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,'
             f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1')
    inputs = work / 'input'
    inputs.mkdir(mode=0o700)
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-i']
    subprocess.run(cmd + [str(src), '-map', '0:v:0', '-an', '-vf', f'fps={FPS},{scale}', '-frames:v',
                          str(MAX_FRAMES + 1), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(inputs/'reference.mp4')],
                   check=True, timeout=120)
    available = int(probe(inputs/'reference.mp4', 'stream=nb_frames')['nb_frames'])
    length = frame_length(available)
    subprocess.run(cmd + [str(image), '-map', '0:v:0', '-frames:v', '1', '-vf', scale,
                          '-update', '1', str(inputs/'target.png')], check=True, timeout=30)
    graph = json.loads(Path(__file__).with_name('cq_workflow.json').read_text())
    graph['1']['inputs']['frame_load_cap'] = length
    for key in ('2', '8', '17'):
        graph[key]['inputs'].update(width=width, height=height)
    graph['17']['inputs']['length'] = length
    graph['14']['inputs']['text'] = args['prompt'].strip()
    return graph, length, available


def request(base, path, body=None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                headers={'Content-Type': 'application/json'})
    try:
        with HTTP.open(req, timeout=10) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'ComfyUI {path}: HTTP {exc.code}: {exc.read(2048).decode(errors="replace")}') from exc


def render(comfy, python, work, graph, log, *, models=None, output_node='28'):
    label = 'Wan' if models is not None else 'CQ'
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    # Use a private data directory and fixed workflow; never send prompts to an existing service.
    output = work / 'output'
    for folder in (output, work / 'temp', work / 'user'):
        folder.mkdir(mode=0o700)
    cmd = [str(MEDIA_RUN), '/usr/bin/python3', '-I', str(LMC), 'run', 'ltx', '--', str(python),
           'main.py', '--listen', '127.0.0.1', '--port', str(port), '--disable-auto-launch', '--offline',
           '--input-directory', str(work/'input'), '--output-directory', str(output),
           '--temp-directory', str(work/'temp'), '--user-directory', str(work/'user')]
    if models is not None:
        cmd += ['--base-directory', str(work), '--models-directory', str(models), '--disable-all-custom-nodes',
                '--disable-metadata', '--bf16-unet', '--use-pytorch-cross-attention']
    proc = subprocess.Popen(cmd, cwd=comfy, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        for _ in range(90):
            if proc.poll() is not None:
                raise RuntimeError(f'{label} ComfyUI could not start (exit {proc.returncode}); check {log}')
            try:
                stats = request(base, '/system_stats')
            except urllib.error.URLError:
                time.sleep(1)
                continue
            # media-run owns a child server; compare its process group, not the wrapper PID.
            listeners = subprocess.run(['/usr/sbin/lsof', '-nP', '-t', '-iTCP:' + str(port), '-sTCP:LISTEN'],
                                       capture_output=True, text=True, timeout=5).stdout.split()
            if len(listeners) != 1 or os.getpgid(int(listeners[0])) != proc.pid:
                raise RuntimeError(f'{label} ComfyUI port is not owned by this job')
            if not any(d.get('type') == 'mps' for d in stats.get('devices', [])):
                raise RuntimeError(f'{label} ComfyUI did not start with Apple MPS')
            break
        else:
            raise TimeoutError(f'{label} ComfyUI startup timed out')
        prompt_id = request(base, '/prompt', {'prompt': graph})['prompt_id']
        deadline = time.monotonic() + JOB_TIMEOUT
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f'{label} ComfyUI exited during generation ({proc.returncode})')
            history = request(base, '/history/' + prompt_id).get(prompt_id)
            if history:
                status = history['status']
                if status.get('status_str') != 'success':
                    detail = next((v.get('exception_message') for t, v in status.get('messages', [])
                                   if t == 'execution_error'), None)
                    raise RuntimeError(f'{label} generation failed: {detail or status.get("status_str")}')
                result = history['outputs'][output_node]['images'][0]
                source = (output / result.get('subfolder', '') / result['filename']).resolve(strict=True)
                if not source.is_relative_to(output) or source.suffix.lower() != '.mp4' or not source.is_file():
                    raise RuntimeError(f'{label} returned an invalid output path')
                return source
            time.sleep(3)
        raise TimeoutError(f'{label} generation timed out')
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=15)
        except ProcessLookupError:
            pass
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


def main(state):
    data = json.loads(state.read_text())
    job, args = data['jobId'], data['args']
    log = state.with_suffix('.log')
    try:
        root = Path(data['cq_root']).expanduser()
        comfy, python = root/'ComfyUI', root/'.venv/bin/python'
        for path in (comfy/'main.py', python, LMC, MEDIA_RUN):
            if not path.is_file():
                raise FileNotFoundError(f'CQ runtime is not installed: {path}')
        if not (comfy/'models/videodepthanything/video_depth_anything_vits.pth').is_file():
            raise FileNotFoundError('CQ depth weights are missing from the configured ComfyUI model directory')
        dest = Path(args['outputDir']).resolve(strict=True) / f'cq-motion-{job}.mp4'
        lock_dir = Path.home()/'.hermes/local-ai'
        lock_dir.mkdir(parents=True, exist_ok=True)
        with (lock_dir/'cq-motion.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError('Another CQ motion job is running') from exc
            with tempfile.TemporaryDirectory(prefix='cq-', dir=state.parent) as tmp:
                work = Path(tmp).resolve()
                graph, frames, available = prepare(args, work)
                source = render(comfy, python, work, graph, log)
                if source.stat().st_size == 0:
                    raise ValueError('CQ returned an empty output')
                fd, pending = tempfile.mkstemp(prefix='.cq-motion-', dir=dest.parent)
                try:
                    with os.fdopen(fd, 'wb') as out, source.open('rb') as inp:
                        shutil.copyfileobj(inp, out)
                    os.link(pending, dest)
                finally:
                    Path(pending).unlink(missing_ok=True)
        update(state, status='complete', jobId=job, video_path=str(dest), frames=frames, fps=FPS,
               trimmed_frames=available-frames)
    except Exception as exc:
        traceback.print_exc()
        update(state, status='error', jobId=job, error=str(exc), log=str(log))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1])))
