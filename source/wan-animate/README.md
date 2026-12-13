# Mac Studio: Wan2.2-Animate Move

`ltx-video` 0.11.0부터 `wan_motion`은 ComfyUI의 Wan2.2-Animate Move를 Mac GPU(MPS)에서 실행한다. MLX 생성은 사용하지 않는다. 입력 사진·영상은 외부로 전송하지 않고, 서버는 각 작업에 대해 loopback에서만 실행한 뒤 종료한다.

## 로컬 설치 구성

- `cq_root`: 실행이 검증된 ComfyUI `6e6edc6617abd25c22ee730eee65404aa7dd7236`와 `.venv`를 재사용한다. Wan 작업은 별도 모델 폴더와 입출력을 사용하며 커스텀 노드 및 온라인 기능을 끈다. 기존 CQ 작업과 같은 `media-run.sh`·`lmc run ltx`를 사용하며 두 작업은 동시 실행하지 않는다.
- `wan_root`: Spielberg `f692f93d73af996169244e9d8fa0178d6383f0d6`의 `engine/preprocess`와 Python 3.12 `.venv`를 CPU 전처리에만 사용한다. 원본 `Wan-AI/Wan2.2-Animate-14B@cb93a225fbaf1ca100f54e79da8f994995b689b3`의 `process_checkpoint/det/*`, `process_checkpoint/pose2d/**`를 `models/original`에 둔다. 필요한 Python 패키지는 `opencv-python numpy onnxruntime Pillow imageio imageio-ffmpeg matplotlib scipy torch`이며 MLX 가중치 변환은 필요 없다.
- `wan_models_dir`: 독립 Wan 모델 폴더. `wan_runner.py`의 `WEIGHTS`에 있는 다섯 파일과 크기를 확인한다. 다운로드 리비전은 `Comfy-Org/Wan_2.2_ComfyUI_Repackaged@5df3a4a3ed0628002308022198249dbbbd045d09`(DiT/VAE), `Comfy-Org/Wan_2.1_ComfyUI_repackaged@d6258323e18f14c60d37899da97ca555f3118259`(CLIP Vision/텍스트 인코더), `Kijai/WanVideo_comfy@8260d429d19fd7a72304cad059160b95d843913f`(Lightx2v LoRA)다. LoRA는 `loras/`에 두거나 링크한다. 런타임이 다운로드하거나 외부 서비스를 호출하지 않는다.
- Mac에 `ffmpeg`, `ffprobe`가 필요하다. 기본 프로젝트 배치 이외에는 `hermes config set plugins.entries.ltx-video.settings.<키> <절대경로>`로 설정한다.

`wan_motion`에 사진(`referenceImagePath`), 참조 영상(`videoPath`), 영어 `prompt`, 기존 출력 폴더(`outputDir`)를 주고, `wan_status`에 반환된 `jobId`를 전달한다. 참조는 15 fps로 변환한 9–75프레임(약 0.6–5초)만 지원하며, 긴 영상은 자동으로 자르지 않는다. 출력은 무음 15 fps이며 사진의 화면비를 따른다. 설치본 테스트는 `plugin_smoke.py <참조 영상> <사진>`으로 실행한다. 이전 MLX 구성과 패치는 Git 이력에 있고, 디스크에 이미 받은 모델은 이번 변경에서 삭제하지 않는다.
