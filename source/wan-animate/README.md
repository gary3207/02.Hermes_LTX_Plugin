# Mac Studio: Wan2.2-Animate 설치

이 경로는 Alibaba의 Wan2.2-Animate 14B를 Apple MLX로 옮긴 Spielberg의 **Animate** 모드만 사용한다. 사용자 사진과 참조 영상을 외부로 전송하지 않는다. NVIDIA CUDA, ComfyUI, 웹 서버 또는 별도 Desktop 카드가 필요 없다. 기존 `ltx` 메모리 예약(`lmc.py run ltx`)과 `media-run.sh`를 사용한다.

## 설치 구성

- `source/wan-runtime/`: Spielberg `f692f93d73af996169244e9d8fa0178d6383f0d6`, 별도 Python 3.12 가상 환경 `.venv`, `models/original`, `models/gguf`, `models/mlx`. 전체 런타임은 플러그인 Git에 포함하지 않는다.
- Spielberg 클론에 누락된 mlx-video 모듈은 `Blaizzy/mlx-video` `87db56a51758fefb748a359b90a5283bb8ba4837`에서 설치한다. `mlx_video/models/wan_2/` 전체와 `models/ltx_2/config.py`, `models/ltx_2/video_vae/tiling.py`를 `engine/vendor/mlx_video/models/` 아래 동일한 위치에 둔다. 각 저장소의 MIT 라이선스/NOTICE는 원본 클론에 남긴다.
- Python 의존성: `mlx==0.32.5`, `transformers==4.57.6`, `torch==2.15.0`(가중치 변환 및 CPU 전처리용), `numpy safetensors ftfy tqdm Pillow imageio imageio-ffmpeg opencv-python onnxruntime matplotlib scipy sentencepiece`. Homebrew `ffmpeg`와 `ffprobe`는 PATH에 있어야 한다.
- 원본 가중치: `Wan-AI/Wan2.2-Animate-14B` `cb93a225fbaf1ca100f54e79da8f994995b689b3`, `models/original/`에 `Wan2.1_VAE.pth`, `models_t5_umt5-xxl-enc-bf16.pth`, `models_clip_open-clip-xlm-roberta-large-vit-huge-14.pth`, `google/umt5-xxl/*`, `process_checkpoint/det/*`, `process_checkpoint/pose2d/**`만 받는다. DiT는 `QuantStack/Wan2.2-Animate-14B-GGUF` `33c51bb84d4e70ffc0d088aeb6068d40d9446fa3`의 `Wan2.2-Animate-14B-Q4_K_M.gguf`를 `models/gguf/`에 받는다. 교체용 relighting LoRA와 SAM2는 이 모드에 필요 없다.
- `engine/animate/pipeline.py`의 토크나이저는 Hub 대신 다운로드한 `models/original/google/umt5-xxl`에서 `local_files_only=True`로 읽고, 각 denoise 스텝 종료 시 `mx.eval(latents)`로 계산을 완료한다. 자세한 변경은 `spielberg.patch`에 첨부한다.
- Mac에서 런타임 폴더로 이동하여 `.venv/bin/python -m engine.weights.convert`로 DiT·T5·VAE·CLIP을 `models/mlx/`에 준비한다. PyTorch 포맷 파일은 CPU `weights_only=True` 변환 경로를 사용한다. 변환도 해당 Mac의 미디어/메모리 가드로 실행한다.
- 해당 런타임을 다른 폴더에 두면 `hermes config set plugins.entries.ltx-video.settings.wan_root /absolute/path/to/wan-runtime`으로 지정한다. 기본 설치 경로에서는 추가 설정이 필요 없다.

`wan_motion`에는 존재하는 대상 사진(`referenceImagePath`), 참조 영상(`videoPath`), 영어 `prompt`, 기존 출력 폴더(`outputDir`)가 필요하다. 참조 영상은 15 fps 기준 9–75프레임만 허용하며, 더 긴 영상은 자동으로 자르지 않는다. `wan_status`에 `jobId`를 전달한다. 사용 직전 서버를 띄우거나 모델을 상주시킬 필요는 없다.
