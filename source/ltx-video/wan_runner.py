"""Run one offline Wan2.2-Animate job under the existing media and memory guards."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

FPS = 15
MAX_FRAMES = 75


def render(state, root, work, output):
    sys.path.insert(0, str(root))
    import imageio.v2 as imageio
    import mlx.core as mx
    from engine.animate.pipeline import AnimatePipeline, GenParams
    from engine.preprocess.extract import preprocess

    if mx.default_device() != mx.Device(mx.gpu, 0):
        raise RuntimeError('Wan-Animate requires Apple Metal via MLX')
    args = json.loads(state.read_text())['args']
    print('Wan: detecting body pose and cropping faces', flush=True)
    pre = preprocess(str(work/'drive.mp4'), str(work/'target.png'), resolution_area=360 * 640)
    n = len(pre['pose_frames'])
    params = GenParams(clip_len=1 + ((n + 2) // 4) * 4, prompt=args['prompt'].strip())
    print(f"Wan: generating {n} frames at {pre['width']}x{pre['height']} with MLX", flush=True)
    video = AnimatePipeline().generate(pre['pose_frames'], pre['face_frames'], pre['ref_image'],
                                       params=params, progress=lambda **p: print(p, flush=True))
    if len(video) != n:
        raise RuntimeError(f'Wan returned {len(video)} frames; expected {n}')
    imageio.mimwrite(str(output), video, fps=FPS, codec='libx264', quality=8, macro_block_size=16)
    print(f'Wan: peak MLX memory {mx.get_peak_memory() / 2**30:.2f} GiB', flush=True)


def run(state):
    # Isolated Python (-I) omits the script directory. Reuse CQ's atomic status and ffprobe helpers.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from cq_runner import LMC, MEDIA_RUN, probe, update

    data = json.loads(state.read_text())
    job = data['jobId']
    log = state.with_suffix('.log')
    try:
        args = data['args']
        root = Path(data['wan_root']).expanduser().resolve()
        python = root/'.venv/bin/python'
        weights = root/'models/mlx'
        for path in (python, LMC, MEDIA_RUN, root/'engine/animate/pipeline.py', weights/'config.json',
                     *(weights/f'{name}.safetensors' for name in ('animate_dit', 't5_encoder', 'vae', 'clip_visual'))):
            if not path.is_file():
                raise RuntimeError(f'Wan runtime or model is not installed: {path}')
        dest = Path(args['outputDir']).resolve(strict=True) / f'wan-motion-{job}.mp4'
        with tempfile.TemporaryDirectory(prefix='wan-', dir=state.parent) as tmp:
            work = Path(tmp).resolve()
            cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-protocol_whitelist', 'file', '-i']
            src = Path(args['videoPath']).resolve(strict=True)
            image = Path(args['referenceImagePath']).resolve(strict=True)
            # shortcut: one bounded segment at 15 fps until longer clips have measured memory and quality.
            scale = 'scale=720:720:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1'
            drive = work/'drive.mp4'
            subprocess.run(cmd + [str(src), '-map', '0:v:0', '-an', '-vf', f'fps={FPS},{scale}', '-frames:v',
                                  str(MAX_FRAMES + 1), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(drive)],
                           check=True, timeout=120)
            count = int(probe(drive, 'stream=nb_frames')['nb_frames'])
            if not 9 <= count <= MAX_FRAMES:
                raise ValueError('Wan needs a reference with 9–75 frames after conversion to 15 fps (0.6–5 seconds)')
            subprocess.run(cmd + [str(image), '-map', '0:v:0', '-frames:v', '1', '-vf', scale,
                                  '-update', '1', str(work/'target.png')], check=True, timeout=30)
            fd, pending = tempfile.mkstemp(prefix='.wan-motion-', suffix='.mp4', dir=dest.parent)
            os.close(fd)
            try:
                cmd = [str(MEDIA_RUN), '/usr/bin/python3', '-I', str(LMC), 'run', 'ltx', '--', str(python), '-I',
                       '-u', str(Path(__file__).resolve()), str(state), str(root), str(work), pending]
                proc = subprocess.Popen(cmd, cwd=root, stdin=subprocess.DEVNULL, start_new_session=True)
                try:
                    code = proc.wait(timeout=1800)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                    raise RuntimeError('Wan generation timed out (30 minutes)') from None
                if code:
                    reason = ('the media or memory guard refused the job' if code == 75
                              else f'the local renderer exited with code {code}')
                    raise RuntimeError(f'Wan generation failed: {reason}; see {log}')
                output = probe(pending, 'stream=nb_frames,width,height')
                if int(output['nb_frames']) != count:
                    raise RuntimeError('Wan output has an unexpected frame count')
                os.link(pending, dest)
            finally:
                Path(pending).unlink(missing_ok=True)
        update(state, status='complete', jobId=job, video_path=str(dest), frames=count, fps=FPS,
               width=output['width'], height=output['height'])
    except Exception as exc:
        traceback.print_exc()
        update(state, status='error', jobId=job, error=str(exc), log=str(log))
        return 1
    return 0


if __name__ == '__main__':
    if len(sys.argv) == 5:
        render(*(Path(p) for p in sys.argv[1:]))
    else:
        sys.exit(run(Path(sys.argv[1])))
