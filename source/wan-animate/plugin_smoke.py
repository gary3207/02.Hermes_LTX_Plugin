"""Exercise the installed Wan plugin from already-local photo and driving video."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

project = Path(__file__).resolve().parents[2]
root = project/'source/wan-runtime'
installed = Path(os.environ.get('HERMES_HOME') or '~/.hermes').expanduser()/'plugins/ltx-video/__init__.py'
spec = importlib.util.spec_from_file_location('ltx_video_smoke', installed)
assert spec is not None and spec.loader is not None
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)
state = Path(tempfile.mkdtemp(prefix='wan-smoke-', dir=root))
os.environ['HERMES_HOME'] = str(state)
print('state:', state, flush=True)
response = json.loads(plugin._handler(dict(action='wan_motion', videoPath=str(Path(sys.argv[1]).resolve(strict=True)),
    referenceImagePath=str(Path(sys.argv[2]).resolve(strict=True)), outputDir=str(project),
    prompt='A short-haired dancer in a flowing deep-blue belted dress moves her arms and turns her torso on a pink salt flat under a deep blue sky. Fixed camera, portrait framing.')))
print(response, flush=True)
job = response['jobId']
deadline = time.monotonic() + 36 * 60
while response['status'] == 'running' and time.monotonic() < deadline:
    time.sleep(5)
    response = json.loads(plugin._handler(dict(action='wan_status', jobId=job)))
log = state/'ltx-video'/f'wan-{job}.log'
print(log.read_text(errors='replace'), flush=True)
print(json.dumps(response, ensure_ascii=False), flush=True)
assert response['status'] == 'complete' and response['backend'] == 'comfyui-mps', response
result = Path(response['video_path'])
assert result.parent == project and response['media'] == f'MEDIA:{result}'
subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(result), '-f', 'null', '-'], check=True)
subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,codec_name,width,height,r_frame_rate,nb_frames,duration',
                '-of', 'json', str(result)], check=True)
assert not (Path.home()/'.hermes/local-ai/media-busy').exists(), 'media lock not released'
