"""Wan2.2-Animate Move: CPU pose/face conditioning, then offline ComfyUI on MPS."""
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # needed under -I
from cq_runner import LMC, MEDIA_RUN, probe, render, update

FPS = 15
MAX_FRAMES = 75
DIT = 'wan2.2_animate_14B_bf16.safetensors'
LORA = 'lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors'
T5 = 'umt5_xxl_fp16.safetensors'
VAE = 'wan_2.1_vae.safetensors'
CLIP = 'clip_vision_h.safetensors'
WEIGHTS = {f'diffusion_models/{DIT}': 34549787368, f'loras/{LORA}': 738005744,
           f'text_encoders/{T5}': 11366399385, f'vae/{VAE}': 253815318, f'clip_vision/{CLIP}': 1264219396}


def latent_frames(count):
    return 1 + ((count + 2) // 4) * 4


def workflow(prompt, width, height, count):
    # Move branch from Comfy-Org/workflow_templates video_wan2_2_14B_animate.json; no replacement mask/background.
    def n(kind, **inputs):
        return {'class_type': kind, 'inputs': inputs}
    negative = ('色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，'
                'JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，'
                '形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走')
    return {
        '1': n('UNETLoader', unet_name=DIT, weight_dtype='default'),
        '2': n('LoraLoaderModelOnly', model=['1', 0], lora_name=LORA, strength_model=1.0),
        '3': n('ModelSamplingSD3', model=['2', 0], shift=8.0),
        '4': n('CLIPLoader', clip_name=T5, type='wan', device='cpu'),
        '5': n('CLIPTextEncode', clip=['4', 0], text=prompt),
        '6': n('CLIPTextEncode', clip=['4', 0], text=negative),
        '7': n('VAELoader', vae_name=VAE),
        '8': n('CLIPVisionLoader', clip_name=CLIP),
        '9': n('LoadImage', image='target.png'),
        '10': n('CLIPVisionEncode', clip_vision=['8', 0], image=['9', 0], crop='none'),
        '11': n('LoadVideo', file='pose.mp4'),
        '12': n('LoadVideo', file='face.mp4'),
        '13': n('GetVideoComponents', video=['11', 0]),
        '14': n('GetVideoComponents', video=['12', 0]),
        '15': n('WanAnimateToVideo', positive=['5', 0], negative=['6', 0], vae=['7', 0], width=width, height=height,
                length=latent_frames(count), batch_size=1, clip_vision_output=['10', 0], reference_image=['9', 0],
                pose_video=['13', 0], face_video=['14', 0], continue_motion_max_frames=5, video_frame_offset=0),
        '16': n('KSampler', model=['3', 0], positive=['15', 0], negative=['15', 1], latent_image=['15', 2],
                seed=42, steps=6, cfg=1.0, sampler_name='euler', scheduler='simple', denoise=1.0),
        '17': n('TrimVideoLatent', samples=['16', 0], trim_amount=['15', 3]),
        '18': n('VAEDecode', samples=['17', 0], vae=['7', 0]),
        '19': n('ImageFromBatch', image=['18', 0], batch_index=['15', 4], length=count),
        '20': n('CreateVideo', images=['19', 0], fps=float(FPS)),
        '21': n('SaveVideo', video=['20', 0], filename_prefix='wan-animate-move', format='auto', codec='auto'),
    }


def condition(root, work, count):
    sys.path.insert(0, str(root))
    import numpy as np
    from engine.preprocess.extract import preprocess

    inputs = work/'input'
    pre = preprocess(str(work/'drive.mp4'), str(inputs/'target.png'), resolution_area=360 * 640)
    for tag in ('pose', 'face'):
        frames = pre[tag+'_frames']
        if len(frames) != count or not frames.any():
            raise ValueError(f'Wan could not extract {count} usable {tag} conditioning frames')
        _, h, w, _ = frames.shape
        padding = latent_frames(count) - count
        if padding:
            frames = np.concatenate((frames, np.repeat(frames[-1:], padding, axis=0)))
        subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-f', 'rawvideo', '-pix_fmt', 'rgb24',
                        '-video_size', f'{w}x{h}', '-framerate', str(FPS), '-i', 'pipe:0', '-c:v', 'libx264rgb', '-crf', '0',
                        str(inputs/f'{tag}.mp4')], input=frames.tobytes(), check=True, timeout=60)
    (work/'size.json').write_text(json.dumps([pre['width'], pre['height']]))


def prepare(args, work, root):
    inputs = work/'input'
    inputs.mkdir(mode=0o700)
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-n', '-protocol_whitelist', 'file', '-i']
    drive = work/'drive.mp4'
    # shortcut: one bounded segment until longer jobs have measured memory and quality.
    scale = 'scale=720:720:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1'
    subprocess.run(cmd + [str(Path(args['videoPath']).resolve(strict=True)), '-map', '0:v:0', '-an',
                           '-vf', f'fps={FPS},{scale}', '-frames:v', str(MAX_FRAMES + 1), '-c:v', 'libx264',
                           '-pix_fmt', 'yuv420p', str(drive)], check=True, timeout=120)
    count = int(probe(drive, 'stream=nb_frames')['nb_frames'])
    if not 9 <= count <= MAX_FRAMES:
        raise ValueError('Wan needs a reference with 9–75 frames after conversion to 15 fps (0.6–5 seconds)')
    image = Path(args['referenceImagePath']).resolve(strict=True)
    subprocess.run(cmd + [str(image), '-map', '0:v:0', '-frames:v', '1', '-update', '1', str(inputs/'target.png')],
                   check=True, timeout=30)
    subprocess.run([str(root/'.venv/bin/python'), '-I', '-u', __file__, str(root), str(work), str(count)],
                   check=True, timeout=300, env={**os.environ, 'OMP_NUM_THREADS': '12'})
    w, h = json.loads((work/'size.json').read_text())
    return workflow(args['prompt'].strip(), w, h, count), count


def run(state):
    data = json.loads(state.read_text())
    job, args = data['jobId'], data['args']
    log = state.with_suffix('.log')
    try:
        root = Path(data['wan_root']).expanduser().resolve()
        # Jobs from an already-running v0.10 gateway only carry wan_root.
        cq = Path(data.get('cq_root') or root.parent/'cq-motion-test').expanduser().resolve()
        models = Path(data.get('wan_models_dir') or root.parent/'wan-comfy-test/weights/split_files').expanduser().resolve()
        python, comfy = cq/'.venv/bin/python', cq/'ComfyUI'
        for path in (comfy/'main.py', python, LMC, MEDIA_RUN, root/'.venv/bin/python', root/'engine/preprocess/extract.py'):
            if not path.is_file():
                raise FileNotFoundError(f'Wan runtime is not installed: {path}')
        for name, size in WEIGHTS.items():
            path = models/name
            if not path.is_file() or path.stat().st_size != size:
                raise FileNotFoundError(f'Wan ComfyUI weight missing or incomplete: {path}')
        dest = Path(args['outputDir']).resolve(strict=True) / f'wan-motion-{job}.mp4'
        lock_path = Path.home()/'.hermes/local-ai/cq-motion.lock'
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open('a') as lock, tempfile.TemporaryDirectory(prefix='wan-', dir=state.parent) as tmp:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError('Another CQ or Wan motion job is running') from exc
            work = Path(tmp).resolve()
            graph, count = prepare(args, work, root)
            source = render(comfy, python, work, graph, log, models=models, output_node='21')
            output = probe(source, 'stream=nb_frames,width,height,r_frame_rate')
            if int(output['nb_frames']) != count or output['r_frame_rate'] != f'{FPS}/1':
                raise ValueError(f'Wan output does not match the requested timing: {output}')
            fd, pending = tempfile.mkstemp(prefix='.wan-motion-', dir=dest.parent)
            try:
                with os.fdopen(fd, 'wb') as out, source.open('rb') as src:
                    shutil.copyfileobj(src, out)
                os.link(pending, dest)
            finally:
                Path(pending).unlink(missing_ok=True)
        update(state, status='complete', jobId=job, video_path=str(dest), frames=count, fps=FPS,
               width=output['width'], height=output['height'], backend='comfyui-mps')
    except Exception as exc:
        traceback.print_exc()
        update(state, status='error', jobId=job, error=str(exc), log=str(log))
        return 1
    return 0


if __name__ == '__main__':
    if len(sys.argv) == 4:
        condition(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
    else:
        sys.exit(run(Path(sys.argv[1])))
