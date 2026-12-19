# 00.Hermes_LTX_Plugin

[English](README.md) · **한국어**

Hermes Agent 플러그인 **`ltx-video`**: 채팅 프롬프트, 사진, 기존 영상으로 LTX 2.5(Lightricks) 영상을 **로컬에서** 만듭니다.
[LTX Desktop](https://github.com/Lightricks/LTX-Desktop)의 백엔드(`backend/ltx2_server.py`)를 사용합니다. 생성은 이 컴퓨터에서만 하며,
IC-LoRA 가중치만 Hugging Face에서 한 번씩 내려받습니다.

Mac Studio(M5 Ultra, 512GB)에서 테스트했습니다. 5초, 540p(1024×576, 24fps, 오디오 포함) 영상에 약 90초가 걸립니다.
5초짜리 1080p 영상 기준으로 `extend` 2초 추가는 약 12분 걸렸습니다. `ic_lora`는 50~80초 걸렸습니다: video-guide(768×384),
day-to-night·colorization(576×256).
`retake`는 실행은 되지만(2초 구간에 약 9분) 결과가 원본과 거의 같았습니다. [문제 해결](#문제-해결)을 참고하세요.

## 목차

1. [동작 방식](#동작-방식)
2. [요구 사항](#요구-사항)
3. [1단계 – LTX 백엔드 준비](#1단계--ltx-백엔드-준비)
4. [2단계 – 시작/종료 스크립트 작성](#2단계--시작종료-스크립트-작성)
5. [3단계 – 플러그인 설치](#3단계--플러그인-설치)
6. [사용법](#사용법)
7. [비디오 → 비디오](#비디오--비디오)
8. [도구 레퍼런스](#도구-레퍼런스)
9. [설정](#설정)
10. [옵션 기억](#옵션-기억)
11. [선택: 유휴 시 백엔드 자동 종료](#선택-유휴-시-백엔드-자동-종료)
12. [문제 해결](#문제-해결)
13. [테스트](#테스트)
14. [라이선스](#라이선스)

## 동작 방식

```
채팅 프롬프트 ─► Hermes ─► ltx_video 도구 ─► HTTP (127.0.0.1:41954, Bearer 토큰) ─► ltx2_server.py ─► .mp4
                                │
                                └─ 백엔드가 꺼져 있으면 ─► backend_script start (사용자 스크립트) ─► /health 대기
```

- 플러그인이 모델을 직접 실행하지는 않습니다. localhost에서 bearer 토큰으로 LTX Desktop 백엔드와 통신합니다.
- 백엔드가 꺼져 있으면 `backend_script start`를 실행한 뒤 `POST /api/generate`를 보냅니다.
- 결과는 `.mp4` 경로와 `MEDIA:` 줄이며, Hermes 데스크톱 앱이 영상을 채팅 안에서 재생합니다.
- 해상도·길이·화면 비율·fps·오디오 5가지를 모두 말하거나 "이전 설정 그대로"라고 하지 않으면, 먼저 폼(데스크톱 앱) 또는 텍스트 질문(그 외)으로 확인합니다.

## 요구 사항

- 테스트한 환경은 Apple Silicon Mac(LTX 2.5 MPS 백엔드)입니다. 다른 플랫폼은 직접 시작 스크립트를 만들어야 합니다.
- 자체 venv가 있는 LTX Desktop 백엔드 소스와 **이미 내려받은 LTX 2.5 가중치**(LTX Desktop을 한 번 실행하면 받아집니다).
- LTX Desktop 설정에 **LTX / fal / Gemini API 키를 넣지 마세요**. 넣으면 생성이나 텍스트 인코딩이 클라우드로 갈 수 있습니다.
- 플러그인을 지원하는 Hermes Agent. 플러그인 자체는 Python 3.9 이상(표준 라이브러리만)이면 됩니다.

## 1단계 – LTX 백엔드 준비

1. LTX Desktop을 클론하고, 해당 README에 따라 백엔드 venv(`backend/.venv`)를 설치합니다.
2. LTX Desktop을 한 번 실행해 모델 가중치를 내려받습니다.
3. 백엔드가 단독으로 실행되는지 확인합니다.

   ```bash
   cd <LTX-Desktop>/backend
   LTX_PORT=41954 LTX_AUTH_TOKEN=test .venv/bin/python ltx2_server.py
   curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:41954/health   # 401 = 기동됨(토큰 필요)
   ```

## 2단계 – 시작/종료 스크립트 작성

플러그인은 `<스크립트> start`와 `<스크립트> stop`을 호출합니다. 스크립트는 다음을 만족해야 합니다.

- **백엔드 venv**의 Python으로 `ltx2_server.py`를 실행하고, `LTX_PORT`와 `LTX_AUTH_TOKEN`을 설정할 것
- 같은 토큰을 플러그인의 `token_file`(기본 `~/.hermes/local-ai/ltx-token`)에 보관할 것
- `/health`가 응답할 때까지 기다린 뒤 종료할 것
- `stop`에서는 서버 프로세스를 종료할 것

최소 예시(`ltx-backend.sh`, `chmod +x`로 실행 권한 부여):

```bash
#!/bin/bash
set -u
LTX_DIR="$HOME/path/to/LTX-Desktop/backend"
TOKEN_FILE="$HOME/.hermes/local-ai/ltx-token"
PORT=41954
LOG="$HOME/.hermes/logs/ltx-backend.log"
health() { curl -s -o /dev/null -w "%{http_code}" --max-time 3 "http://127.0.0.1:$PORT/health"; }

case "${1:-}" in
  start)
    pgrep -f "[p]ython.*ltx2_server.py" >/dev/null && { echo "already running"; exit 0; }
    umask 077; mkdir -p "$(dirname "$TOKEN_FILE")" "$(dirname "$LOG")"
    [ -s "$TOKEN_FILE" ] || python3 -c "import secrets;print(secrets.token_urlsafe(32))" > "$TOKEN_FILE"
    cd "$LTX_DIR" || exit 1
    LTX_PORT=$PORT LTX_AUTH_TOKEN="$(cat "$TOKEN_FILE")" nohup .venv/bin/python ltx2_server.py > "$LOG" 2>&1 &
    for i in $(seq 1 60); do { [ "$(health)" = 401 ] || [ "$(health)" = 200 ]; } && break; sleep 3; done
    echo "health: $(health)" ;;
  stop)
    pkill -TERM -f "[p]ython.*ltx2_server.py"; echo "stopped" ;;
  *) echo "usage: $0 start|stop" >&2; exit 64 ;;
esac
```

**중요:** Hermes는 자식 프로세스에 자신의 site-packages 경로인 `PYTHONPATH`를 내보냅니다. 플러그인은 스크립트를 호출하기 전에
`PYTHONPATH`와 `PYTHONHOME`을 제거하므로 백엔드 venv가 자기 패키지를 불러옵니다. 스크립트에서 다시 설정하지 마세요.
백엔드는 항상 `.venv/bin/python`으로 실행하고, 이름만 쓴 `python`은 쓰지 마세요.

## 3단계 – 플러그인 설치

```bash
git clone https://github.com/gary3207/00.Hermes_LTX_Plugin.git
cd 00.Hermes_LTX_Plugin
rsync -a --exclude tests --exclude __pycache__ source/ltx-video/ ~/.hermes/plugins/ltx-video/
hermes plugins enable ltx-video
hermes config set plugins.entries.ltx-video.settings.backend_script /absolute/path/to/ltx-backend.sh
```

백엔드에서 도구와 플러그인 API를 로드하도록 **게이트웨이를 재시작**하세요. Hermes Desktop에서 **Capabilities → Plugins → LTX Video → Desktop**을 켜세요. 다른 컴퓨터의 게이트웨이에 연결하는 경우 `source/ltx-video/desktop/plugin.js`를 클라이언트 Hermes 홈의 `desktop-plugins/ltx-video/plugin.js`로 설치하세요(Windows: `%LOCALAPPDATA%\hermes`). 설치 후 Desktop 플러그인을 다시 불러오거나 앱을 재시작하세요.

## 사용법

채팅에서 요청합니다. 예: *"해 뜰 무렵 연못 위의 종이배 5초 영상 만들어줘."*

번들 스킬 `ltx-video:ltx-video`가 동작을 정합니다.

| 요청 내용 | 에이전트의 동작 |
|---|---|
| 5가지 옵션(해상도, 길이, 화면 비율, fps, 오디오)을 모두 말함 | 그 값으로 `generate`를 바로 호출합니다. |
| "이전 설정 그대로"라고 말함 | `useLast=true`로 `generate`를 호출합니다. |
| 그 외: 옵션이 없거나 일부만 말함(데스크톱 앱) | `form`을 호출해 옵션 폼을 보여주고 기다립니다. |
| 그 외(메신저 / CLI, 위젯 없음) | 빠진 옵션을 텍스트로 묻고(제안값 함께 표시) 답을 기다립니다. |

에이전트가 스스로 정한 값은 사용자가 말한 옵션으로 치지 않습니다. 예외는 도구가 정하는 화면 비율 하나입니다. 시작 사진
(`imagePath`)이 있고 비율을 말하지 않았으면, 도구가 사진에 가장 가까운 비율을 고릅니다(백엔드처럼 EXIF 회전 반영).
`form`과 `generate` 모두 해당하며, 사용자가 말한 비율이 항상 우선합니다.

**도구가 강제합니다.** 5가지 옵션이 모두 있거나, `useLast=true`이고 이전 실행 기록이 있을 때만 `generate`가 실행됩니다.
아니면 백엔드를 시작하지 않고 `status: needs_options`(`missing`, `suggested` 포함)를 반환합니다. 도구는 사용자가 말한 값과
모델이 채운 값을 구분하지 못하므로, 후자는 스킬이 금지합니다.

**폼(데스크톱 앱).** 프롬프트, 해상도, 길이, 화면 비율, fps, 오디오가 [기억된 값 또는 기본값](#옵션-기억)으로 채워져 있습니다.
필요한 것만 바꾸고 **Proceed**를 누르세요. Desktop SDK 카드가 해당 채팅에 `ltx-video generate {json}`을 일반 메시지로 보냅니다.
기존 HTML 위젯의 500자 전송 제한을 사용하지 않아 프롬프트를 자르지 않습니다. 에이전트는 제출한 값으로 `generate`를 호출합니다.

**긴 영상.** Hermes는 도구 호출 하나를 약 420초에서 끊습니다. `generate`는 `wait_s`초(기본 360)까지 기다린 뒤
`status: running`을 반환하고, 이후 에이전트가 `status`를 반복 조회해 완료를 확인합니다. 작업이 끝나면 에이전트에게 백엔드를
종료(`stop`)하라고 하세요. 실행 중인 백엔드는 GPU 메모리를 계속 차지합니다.

**영상 저장 위치.** `generate`를 호출할 때마다 `outputDir`에 세션의 프로젝트 폴더(에이전트의 현재 작업 디렉터리) 절대 경로를 넘깁니다.
백엔드는 mp4를 자기 폴더(기본 `~/Library/Application Support/LTXDesktop/outputs/`)에 쓰고, 플러그인이 이를 `outputDir`로 옮긴 뒤
새 경로를 반환합니다. 같은 이름이 있으면 두 파일을 모두 남깁니다(`이름-1.mp4`). 옮기기에 실패하면 결과에 `move_error`가 붙고
영상은 백엔드 폴더에 그대로 남습니다. 올바른 `outputDir`(존재하는 폴더의 절대 경로)가 없으면 백엔드를 시작하기 전에 거부합니다.

## 비디오 → 비디오

영상을 첨부하거나 경로를 알려주고 바꿀 내용을 말하면 됩니다. `videoPath`는 영상의 절대 경로입니다. 첨부한 영상은 Hermes가
캐시에 저장하고 그 경로를 넘깁니다(텔레그램은 20MB까지). 크기·fps·화면 비율은 원본을 따르므로 5가지 옵션은 묻지 않습니다.
결과는 위와 같이 `outputDir`로 옮겨집니다.

| 요청 예 | action | 사용자가 정해야 할 것 |
|---|---|---|
| "3~5초 구간을 다시: 강아지가 뛰어든다" | `retake` (`POST /api/retake`) | 시작 초와 길이(초). `mode`: `replace_audio_and_video`(기본), `replace_video`, `replace_audio` |
| "뒤로 4초 늘려줘" | `extend` (`POST /api/extend`) | 길이(2~20초). `mode`: `end`(기본) 또는 `start` |
| "밤으로 바꿔줘", "컬러로", "사람 지워줘", "같은 동작으로 로봇이 하게" | `ic_lora` (`POST /api/ic-lora/generate`) | 원하는 효과. 에이전트가 카탈로그에서 IC-LoRA를 고릅니다 |

초 값이 빠지면 `status: needs_options`를 반환하고 아무것도 실행하지 않습니다. 에이전트가 사용자에게 묻습니다.

**IC-LoRA.** LTX Desktop 카탈로그에는 IC-LoRA가 약 20종 있습니다(day-to-night, colorization, clean-plate, deblur, restore,
pose/depth/canny를 쓰는 video-guide 등). `loras`는 목록을, `loras`에 `loraId`를 주면 그 항목의 프롬프트 안내·컨트롤·참조 이미지
필요 여부를 반환합니다. 가중치는 포함되어 있지 않습니다. `download`로 하나씩 받습니다(300MB~1.7GB).

- 약관 동의가 필요 없는 항목(video-guide, motion-track, upscale 등)은 백엔드가 받습니다. 일부 항목에 필요한 보조 체크포인트도 함께 받습니다.
- 대부분은 Hugging Face에서 **약관 동의가 필요한(gated)** 저장소입니다. 로컬 HF 토큰의 계정(`hf auth whoami`)으로 로그인해 저장소마다
  한 번 동의하세요. 백엔드는 이런 파일을 LTX Desktop 앱의 HF 로그인으로만 받으므로, 플러그인이 로컬 토큰(`HF_TOKEN`, 또는
  `$HF_HOME/token` / `~/.cache/huggingface/token`)으로 직접 `models_dir/ic-loras/<id>/`에 받습니다. 동의 전에는 `download`가
  저장소 링크와 함께 `HTTP 403`을 반환합니다.
- 다운로드는 백그라운드에서 진행됩니다. `status: downloading`이 나오는 동안 `download`를 다시 호출하세요.
- 출력 크기는 카탈로그 기본값으로, 고급 설정을 켜지 않은 LTX Desktop과 같습니다. 가로 약 768px 기준을 128 단위로 맞추므로
  1920×1088 영상은 576×256이나 768×384로 나오며, 원본보다 좌우로 넓게 잘린 화면이 될 수 있습니다.

**인물 동작 복사.** 레퍼런스 영상과 대상 사진을 첨부하고 “이 영상의 동작을 이 사진 인물에게 적용해줘”라고 요청하세요.
`motion_transfer`에는 `videoPath`, `referenceImagePath`, 결과 장면과 동작을 설명하는 영어 `prompt`, `outputDir`가 필요합니다.
별도 생성 옵션 폼은 열지 않습니다. 독립 LTX Motion Transfer 워크플로가 아니라 Video Guide의 Pose 모드를 재사용합니다.
가중치가 없다면 `download loraId=video-guide`로 받습니다. 몸동작을 참고할 뿐, 프레임·카메라 이동·인물 외형이 정확히 복제되지는 않습니다.

**CQdesign Freeform 동작 복사.** 짧은 레퍼런스 영상과 대상 사진을 첨부하고 “CQdesign Freeform으로 적용해줘”라고 요청하세요.
`cq_motion`은 Pose와 같은 네 입력을 받습니다. 반환된 `jobId`를 `cq_status`로 조회합니다. 이 기능은 `cq_root` 아래에 미리
설치한 별도 ComfyUI 환경(`ComfyUI/`, `.venv/`)과 CQdesign LoRA, LTX 2.5 dev 모델, Video Depth Anything,
VideoHelperSuite, KJNodes, ComfyUI-LTXVideo를 사용합니다. Mac MPS, FFmpeg/FFprobe, 로컬 미디어 잠금 및 `lmc`
메모리 가드가 필요합니다. 실행 중 모델을 내려받지 않습니다. 영상은 0.3~10초로 준비하세요. 결과는 무음 30fps이고 긴 변은
최대 576px이며, 모델 제약에 맞춰 마지막 최대 7프레임을 줄일 수 있습니다. CQ 서버는 자동으로 종료되며 `stop`은 기존
LTX Desktop 전용입니다.

**Wan2.2-Animate 동작 복사.** 사진과 0.6~5초 레퍼런스 영상을 첨부하고 “Wan-Animate로 적용해줘”라고 요청하세요.
`wan_motion`은 Pose와 같은 네 입력을 받아 분리된 ComfyUI 프로세스에서 Wan2.2-Animate Move를 Mac GPU(MPS)로 실행합니다.
반환된 `jobId`로 `wan_status`를 조회하세요. 결과는 사진의 화면 비율에 가까운 무음 15fps 영상입니다.
ComfyUI 설치(`cq_root`)는 재사용하되 Wan 가중치(`wan_models_dir`)와 ONNX 전처리(`wan_root`)는 분리됩니다. 실행 중 외부로 업로드하거나 가중치를 다운로드하지 않습니다.
[Mac 설치 절차](source/wan-animate/README.md)를 참고하세요.

## 도구 레퍼런스

도구는 `ltx_video` 하나입니다(toolset `ltx_video`).

| action | 동작 |
|---|---|
| `form` | 데스크톱 전용. SDK 카드 지시문 `::ltx-video-form{id="…"}`을 반환합니다. **Proceed**를 누르면 선택값을 일반 메시지로 보냅니다. |
| `generate` | 5가지 옵션이 모두 있어야 하며(또는 `useLast=true`) 아니면 `needs_options`를 반환합니다. 백엔드가 꺼져 있으면 시작하고 `POST /api/generate`를 보냅니다. `video_path`와 `MEDIA:` 줄을 반환합니다. |
| `status` | `/api/generation/progress`를 읽습니다. `generate`, `retake`, `extend`, `ic_lora`, `motion_transfer`가 `status: running`을 반환한 뒤에 씁니다. |
| `stop` | `backend_script stop`을 실행해 GPU 메모리와 잠금을 풉니다. |
| `retake` | `videoPath`의 `startTime` … `startTime + duration` 구간을 다시 만듭니다. |
| `extend` | `videoPath`의 `mode` = `end` / `start` 쪽에 `duration`초를 덧붙입니다. |
| `ic_lora` | 카탈로그 IC-LoRA `loraId`로 `videoPath`를 변환합니다. 선택: `controlValues`, `referenceImagePath`. |
| `motion_transfer` | Video Guide Pose로 `videoPath`의 인물 동작을 `referenceImagePath`의 대상에 적용합니다. |
| `cq_motion` | 로컬 CQdesign Freeform 작업을 시작하고 `jobId`를 반환합니다. |
| `cq_status` | `jobId`로 CQ 상태를 조회하고, 완료되면 영상 경로를 반환합니다. |
| `wan_motion` | 로컬 Wan2.2-Animate 작업을 시작하고 `jobId`를 반환합니다. |
| `wan_status` | `jobId`로 Wan 상태를 조회하고 완료되면 영상 경로를 반환합니다. |
| `loras` | IC-LoRA 카탈로그(`id`, `name`, `description`, `input`, `downloaded`)를 나열합니다. `loraId`를 주면 그 항목 전체를 반환합니다. |
| `download` | IC-LoRA `loraId`를 받습니다([비디오 → 비디오](#비디오--비디오) 참조). |

요청 필드: `prompt`(영어로, 장면·피사체·움직임·카메라), `duration`(2~20초), `resolution`(`540p` … `2160p`),
`aspectRatio`(`21:9`, `16:9`, `3:2`, `4:3`, `1:1`, `4:5`, `9:16`), `fps`(24, 25, 48, 50), `audio`, `cameraMotion`,
`imagePath` / `lastImagePath`(이미지→영상), `seed`, `model`, `outputDir`(필수, 위 참조, 백엔드로는 보내지 않음). 값은 백엔드에 그대로 전달되고 검증도 백엔드가 합니다.
백엔드가 거부하면 `error: "HTTP 422"`와 백엔드의 상세 메시지가 반환됩니다.

폼에서는 해상도 540p/720p/1080p, 길이 2~10초와 위의 화면 비율·fps를 고를 수 있습니다. 더 큰 값은 채팅에서 직접 요청할 수 있습니다.

## 설정

`~/.hermes/config.yaml`의 `plugins.entries.ltx-video.settings.*`(또는 `hermes config set ...`):

| 키 | 기본값 | 의미 |
|---|---|---|
| `url` | `http://127.0.0.1:41954` | 백엔드 주소 |
| `token_file` | `~/.hermes/local-ai/ltx-token` | 백엔드의 `LTX_AUTH_TOKEN`을 담은 파일 |
| `backend_script` | 비어 있음 | `start` / `stop`으로 실행할 스크립트. 비어 있으면 백엔드를 직접 시작해야 합니다 |
| `wait_s` | `360` | `generate`가 `running`을 반환하기 전까지 기다리는 초 |
| `models_dir` | `~/Library/Application Support/LTXDesktop/models` | 백엔드의 모델 폴더. gated IC-LoRA를 이 아래에 저장합니다 |
| `default_resolution` | `540p` | 지정한 값이 없고 아직 생성한 적이 없을 때 폼과 `suggested`의 미리 채움 값 |
| `default_duration` | `5` | 위와 같음 |
| `default_aspect_ratio` | `16:9` | 위와 같음 |
| `default_fps` | `24` | 위와 같음 |
| `default_audio` | `true` | 위와 같음 |

## 옵션 기억

가장 최근 `generate`의 옵션(해상도, 길이, 화면 비율, fps, 오디오)이 `$HERMES_HOME/ltx-video/last.json`
(보통 `~/.hermes/ltx-video/last.json`)에 저장됩니다. 이 옵션 파일에는 프롬프트가 저장되지 않습니다.
같은 폴더의 최근 폼 스냅샷(최대 20개)에는 Desktop 카드가 다시 읽을 수 있도록 프롬프트가 남습니다.

옵션별 우선순위: **요청에 명시한 값** → **마지막 사용값** → **`default_*` 설정**.

- 폼은 마지막 사용값으로 열립니다. `generate`는 `useLast=true`일 때만 이 값을 쓰며, 명시한 옵션이 우선합니다.
- 백엔드가 거부한 요청(HTTP 422)은 저장하지 않습니다. 시간 초과로 `running`이 된 요청은 저장합니다.
- 설정의 기본값으로 되돌리려면 `last.json`을 삭제하세요.

## 선택: 유휴 시 백엔드 자동 종료

실행 중인 백엔드는 GPU 메모리와 media 잠금을 계속 잡고 있습니다. 아래 스크립트는 20분 동안 쓰이지 않으면 백엔드를 종료합니다
(최신 출력 영상과 백엔드 로그의 수정 시각을 활동 신호로 씁니다). `launchd`에서 2분마다 실행하세요.

```bash
#!/bin/bash
# ltx-idle-stop.sh
set -u
OUT_DIR="$HOME/Library/Application Support/LTXDesktop/outputs"
LOG="$HOME/.hermes/logs/ltx-backend.log"
IDLE_S="${IDLE_S:-1200}"
pgrep -f "[p]ython.*ltx2_server.py" >/dev/null || exit 0
last=0
for f in "$LOG" "$OUT_DIR"/*.mp4; do
  [ -e "$f" ] || continue
  m=$(stat -f %m "$f"); [ "$m" -gt "$last" ] && last=$m
done
[ $(( $(date +%s) - last )) -ge "$IDLE_S" ] && /absolute/path/to/ltx-backend.sh stop
```

LaunchAgent(`~/Library/LaunchAgents/com.example.ltx-idle-stop.plist`)는 Hermes **밖의** 터미널에서
`launchctl bootstrap gui/$(id -u) <plist>`로 등록합니다.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.example.ltx-idle-stop</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>/absolute/path/to/ltx-idle-stop.sh</string></array>
  <key>StartInterval</key><integer>120</integer>
  <key>RunAtLoad</key><true/>
</dict></plist>
```

## 문제 해결

| 증상 | 원인과 해결 |
|---|---|
| `LTX backend did not come up`, 백엔드 로그에 `ImportError: cannot import name '_imaging' from 'PIL'`(Hermes venv 경로) | Hermes의 `PYTHONPATH`가 백엔드로 들어갔습니다. 현재 플러그인 코드는 이를 제거합니다. 그래도 나타나면 Hermes가 **이전에 로드한 플러그인 사본**을 쓰고 있는 것이니 Hermes를 재시작하세요. 스크립트가 `.venv/bin/python`으로 실행하는지도 확인하세요. |
| `LTX backend is not reachable ... backend_script is not set` | `backend_script`를 설정하거나, 백엔드를 직접 시작하고 `url`과 `token_file`을 확인하세요. |
| `missing file: ...ltx-token` | 토큰 파일이 아직 없습니다. 시작 스크립트가 만들어야 합니다. |
| `HTTP 401` | `token_file`의 토큰이 실행 중인 백엔드를 시작할 때 쓴 토큰과 다릅니다. `stop` 후 토큰 파일을 지우고 다시 `start`하세요. |
| `HTTP 422` | 백엔드가 필드 값을 거부했습니다. 결과의 `detail`을 확인하세요. |
| 폼이 안 보임 / `form`이 알 수 없는 action | 게이트웨이를 재시작하고 클라이언트에서 LTX Video Desktop 플러그인을 켠 다음 새 폼을 요청하세요. 기존 HTML 폼은 SDK 카드로 바뀌지 않습니다. |
| 폼 드롭다운 글자가 안 보임 | 최신 버전으로 업데이트하세요(드롭다운 항목이 테마 색을 쓰도록 수정됨). |
| `status: running`이 오래 감 | 긴 영상이나 고해상도에서는 정상입니다. `status`를 계속 조회하세요. |
| 백엔드가 계속 실행 중이고 `media-busy` 잠금이 있음 | `ltx_video stop`을 실행하거나 위의 유휴 자동 종료를 설정하세요. |
| Python 3.9에서 단위 테스트가 `KeyError: 'status'`로 실패 | 수정됨: 플러그인이 3.9에서도 `socket.timeout`을 처리합니다. 업데이트하세요. |
| `download`가 `HTTP 403: accept the license at https://huggingface.co/...` 반환 | 링크를 열고 로컬 HF 토큰의 계정(`hf auth whoami`)으로 로그인해 **Agree**를 누른 뒤 `download`를 다시 호출하세요. |
| `download`: `saved under ... but the backend does not see it` | `models_dir`가 백엔드의 모델 폴더(`LTX_APP_DATA_DIR/models`)와 다릅니다. 설정을 고치세요. |
| `HTTP 409 IC_LORA_NOT_DOWNLOADED` | 그 `loraId`로 `download`를 먼저 실행하세요. |
| `retake` 결과가 원본과 거의 같음 | Apple Silicon + LTX 2.5(LTX Desktop `2ab055b`)에서 두 번 확인했습니다. 백엔드는 retake를 끝까지 실행했지만 해당 구간이 거의 그대로 돌아왔습니다(픽셀 차이가 재인코딩 수준). 플러그인은 LTX Desktop과 같은 방식으로 요청합니다. LTX의 Mac 안내에는 로컬 retake/extend가 LTX 2.3용이라고 되어 있습니다. `extend`나 `ic_lora`를 쓰거나, LTX Desktop 업데이트 후 다시 확인하세요. |

## 테스트

```bash
python3 -m unittest discover -s source/ltx-video/tests   # Python 3.9+, 가짜 백엔드, GPU 불필요
```

## 라이선스

MIT. LTX 2.5 가중치에는 별도 라이선스(Lightricks)가 있으니 사용 전에 확인하세요.
