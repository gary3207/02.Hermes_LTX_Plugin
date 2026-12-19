# 00.Hermes_LTX_Plugin

**English** · [한국어](README.ko.md)

Hermes Agent plugin **`ltx-video`**: make videos from a chat prompt, a photo or an existing clip **locally** with LTX 2.5
(Lightricks), through the backend of [LTX Desktop](https://github.com/Lightricks/LTX-Desktop) (`backend/ltx2_server.py`).
Generation runs on this machine. Only IC-LoRA weights are downloaded from Hugging Face, once each.

Tested on a Mac Studio (M5 Ultra, 512 GB): 5 s @ 540p (1024×576, 24 fps, audio) takes about 90 s. On a 5 s 1080p clip,
`extend` +2 s took about 12 minutes. `ic_lora` took 50–80 s: video-guide (768×384), day-to-night and colorization
(576×256). `retake` ran (about 9 minutes for 2 s) but returned nearly the source; see [Troubleshooting](#troubleshooting).

## Contents

1. [How it works](#how-it-works)
2. [Requirements](#requirements)
3. [Step 1 – Prepare the LTX backend](#step-1--prepare-the-ltx-backend)
4. [Step 2 – Write the start/stop script](#step-2--write-the-startstop-script)
5. [Step 3 – Install the plugin](#step-3--install-the-plugin)
6. [Using it](#using-it)
7. [Video-to-video](#video-to-video)
8. [Tool reference](#tool-reference)
9. [Settings](#settings)
10. [Option memory](#option-memory)
11. [Optional: stop the backend when idle](#optional-stop-the-backend-when-idle)
12. [Troubleshooting](#troubleshooting)
13. [Tests](#tests)
14. [License](#license)

## How it works

```
chat prompt ─► Hermes ─► ltx_video tool ─► HTTP (127.0.0.1:41954, Bearer token) ─► ltx2_server.py ─► .mp4
                              │
                              └─ backend down? ─► backend_script start (your script) ─► wait for /health
```

- The plugin does not run the model itself. It talks to the LTX Desktop backend over localhost with a bearer token.
- If the backend is down, it runs your `backend_script start`, then sends `POST /api/generate`.
- The result is a `.mp4` path plus a `MEDIA:` line, which the Hermes desktop app plays inline.
- Unless you state all five options (resolution, length, aspect ratio, fps, audio) or ask to reuse the previous settings, a small form (desktop app) or a text question (other apps) asks you first.

## Requirements

- Apple Silicon macOS is what it was tested on (the LTX 2.5 MPS backend). Other platforms need their own start script.
- LTX Desktop backend source with its own venv and the **LTX 2.5 weights already downloaded** (run LTX Desktop once).
- **No LTX / fal / Gemini API key** in LTX Desktop settings, otherwise generation or text encoding may go to the cloud.
- Hermes Agent with plugin support. The plugin itself needs Python 3.9+ (standard library only).

## Step 1 – Prepare the LTX backend

1. Clone LTX Desktop and install its backend venv (`backend/.venv`), following its own README.
2. Start LTX Desktop once so the model weights are downloaded.
3. Check that the backend runs by itself:

   ```bash
   cd <LTX-Desktop>/backend
   LTX_PORT=41954 LTX_AUTH_TOKEN=test .venv/bin/python ltx2_server.py
   curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:41954/health   # 401 = up, needs the token
   ```

## Step 2 – Write the start/stop script

The plugin calls `<script> start` and `<script> stop`. The script must:

- run `ltx2_server.py` from the **backend venv** with `LTX_PORT` and `LTX_AUTH_TOKEN` set,
- keep the same token in the plugin's `token_file` (default `~/.hermes/local-ai/ltx-token`),
- wait until `/health` answers, and exit,
- on `stop`, end the server process.

Minimal example (`ltx-backend.sh`, make it executable with `chmod +x`):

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

**Important:** Hermes exports `PYTHONPATH` (its own site-packages) to child processes. The plugin removes `PYTHONPATH` and
`PYTHONHOME` before calling your script, so the backend venv loads its own packages. Do not re-add them in the script.
Always start the backend with `.venv/bin/python`, never with a bare `python`.

## Step 3 – Install the plugin

```bash
git clone https://github.com/gary3207/00.Hermes_LTX_Plugin.git
cd 00.Hermes_LTX_Plugin
rsync -a --exclude tests --exclude __pycache__ source/ltx-video/ ~/.hermes/plugins/ltx-video/
hermes plugins enable ltx-video
hermes config set plugins.entries.ltx-video.settings.backend_script /absolute/path/to/ltx-backend.sh
```

**Restart the gateway** so it loads the tool and the plugin API. On the computer running Hermes Desktop, enable the **Desktop** half of **LTX Video** under **Capabilities → Plugins**. If Desktop connects to a different computer, install `source/ltx-video/desktop/plugin.js` as `desktop-plugins/ltx-video/plugin.js` in the client’s local Hermes home (Windows: `%LOCALAPPDATA%\hermes`). Reload Desktop plugins or restart the app.

## Using it

Ask in chat, for example: *"Make a 5-second video of a paper boat on a pond at sunrise."*

The bundled skill `ltx-video:ltx-video` decides what happens:

| Your request | What the agent does |
|---|---|
| States all five options (resolution, length, aspect ratio, fps, audio) | Calls `generate` directly with them. |
| Says to reuse the previous settings ("same as last time") | Calls `generate` with `useLast=true`. |
| Anything else: no option, or only some of the five (desktop app) | Calls `form`, shows the options form, and waits. |
| Anything else (messaging apps / CLI, no widgets) | Asks in text for the missing options, quoting the suggested values, and waits. |

Options the agent derives itself do not count as stated by you. One exception is made by the tool: with a start photo
(`imagePath`) and no aspect ratio named, the tool picks the listed ratio closest to the photo (EXIF rotation applied, as
the backend does), for both `form` and `generate`. A ratio you name always wins.

**Enforced by the tool.** `generate` returns `status: needs_options` (with `missing` and `suggested`) and does not start
the backend unless all five options are present or `useLast=true` is set and a previous run exists. The tool cannot tell
a value you stated from one the model filled in; the skill forbids the latter.

**The form (desktop app).** It shows the prompt, resolution, length, aspect ratio, fps and audio, pre-filled with
[remembered or default values](#option-memory). Change what you need and press **Proceed**. The native SDK card sends
`ltx-video generate {json}` as a normal turn in its own conversation. It preserves the full prompt rather than using the
old HTML widget’s 500-character bridge; the agent calls `generate` with the submitted values.

**Long clips.** Hermes cuts one tool call at about 420 s. `generate` waits `wait_s` seconds (default 360), then returns
`status: running`; the agent then polls `status` until the video is complete. When you are done, ask the agent to stop the
backend (`stop`), because a running backend holds GPU memory.

**Where the video goes.** Every `generate` passes `outputDir`, the absolute path of the project folder the session works in
(the agent's current working directory). The backend writes the mp4 to its own folder
(`~/Library/Application Support/LTXDesktop/outputs/` by default); the plugin then moves it into `outputDir` and returns the
new path. A name clash keeps both files (`name-1.mp4`). If the move fails, the result carries `move_error` and the video
stays in the backend folder. `generate` without a valid `outputDir` (absolute, existing folder) is refused before the backend starts.

## Video-to-video

Attach or name a clip and say what to change. `videoPath` is the clip's absolute path (Hermes saves an attached video
to its cache and passes the path; Telegram allows up to 20 MB). Size, fps and aspect ratio follow the clip, so the five
options do not apply. The result goes to `outputDir` as above.

| You say | action | Needs from you |
|---|---|---|
| "Redo seconds 3–5: a dog runs in" | `retake` (`POST /api/retake`) | start and length in seconds. `mode`: `replace_audio_and_video` (default), `replace_video`, `replace_audio` |
| "Add 4 seconds at the end" | `extend` (`POST /api/extend`) | length (2–20 s). `mode`: `end` (default) or `start` |
| "Make it night", "colorize", "remove the people", "same motion, a robot instead" | `ic_lora` (`POST /api/ic-lora/generate`) | which effect. The agent picks the IC-LoRA from the catalog |

Missing seconds return `status: needs_options` and nothing runs. The agent asks you.

**IC-LoRAs.** LTX Desktop's catalog lists about 20 IC-LoRAs (day-to-night, colorization, clean-plate, deblur, restore,
video-guide with pose/depth/canny, ...). `loras` lists them; `loras` with `loraId` returns one entry's prompt guide,
controls and whether it needs a reference image. Weights are not bundled: `download` fetches one (300 MB – 1.7 GB).

- Ungated entries (video-guide, motion-track, upscale, ...) download through the backend, including the helper
  checkpoints some need.
- Most entries are **gated** on Hugging Face. Accept the license once per repo while logged in with the account of the
  local HF token (`hf auth whoami`). The backend downloads gated files only with LTX Desktop's in-app HF login, so
  the plugin fetches them itself with the local token (`HF_TOKEN`, or `$HF_HOME/token` /
  `~/.cache/huggingface/token`) into `models_dir/ic-loras/<id>/`. Without the license, `download` returns
  `HTTP 403` with the repo link.
- A download runs in the background. Call `download` again while it returns `status: downloading`.
- Output size is the catalog default, the same as LTX Desktop without its advanced controls: a small bucket about
  768 px wide snapped to a 128 grid (a 1920×1088 clip gives 576×256 or 768×384), so the frame can be cropped wider
  than the source.

**Pose-based motion transfer.** Attach a motion clip and a target photo and ask: “Make the person in this photo follow
the body motion in this clip.” `motion_transfer` requires `videoPath`, `referenceImagePath`, an English scene/motion
`prompt`, and `outputDir`. It reuses Video Guide in Pose mode, not the standalone LTX Motion Transfer workflow. No
generation form is needed. Use `download` with `loraId=video-guide` if the weights are missing. This guides body motion,
not exact frames, camera motion, or subject identity.

**CQdesign Freeform motion transfer.** Attach a short reference and a target photo and say “Use CQdesign Freeform.”
`cq_motion` uses the same four inputs as Pose transfer. Check progress with `cq_status` and the returned `jobId`.
This path uses a separate, preinstalled ComfyUI runtime at `cq_root` (`ComfyUI/` and `.venv/`), with the CQdesign
LoRA, LTX 2.5 dev stack, Video Depth Anything, VideoHelperSuite, KJNodes, and ComfyUI-LTXVideo. It requires macOS
with MPS, FFmpeg/FFprobe, and the local media lock and `lmc` memory guard. It does not download models at runtime.
References must be 0.3–10 s. Output is silent 30 fps, up to 576 px on the long edge; up to seven trailing frames may
be removed to fit the model. The CQ server exits automatically; `stop` is still for LTX Desktop only.

**Wan2.2-Animate motion transfer.** Attach a photo and a 0.6–5 s driving clip and ask for Wan-Animate. `wan_motion`
uses the same four inputs as Pose and runs Wan2.2-Animate Move in an isolated ComfyUI process on Mac GPU (MPS).
`wan_status` takes its `jobId`. Output is silent at 15 fps and follows the photo aspect ratio. Wan reuses the
ComfyUI installation at `cq_root`, with separate weights (`wan_models_dir`) and offline ONNX preprocessing from
`wan_root`. It does not download files at runtime. See [the Mac setup](source/wan-animate/README.md).

## Tool reference

One tool, `ltx_video` (toolset `ltx_video`).

| action | does |
|---|---|
| `form` | Desktop only. Returns the SDK card directive `::ltx-video-form{id="…"}`. **Proceed** sends the chosen values as a normal turn. |
| `generate` | Needs all five options (or `useLast=true`), else returns `needs_options`. Starts the backend if it is down, then `POST /api/generate`. Returns `video_path` and a `MEDIA:` line. |
| `status` | Reads `/api/generation/progress`. Use it after `generate`, `retake`, `extend`, `ic_lora` or `motion_transfer` returned `status: running`. |
| `stop` | Runs `backend_script stop` to free GPU memory and the lock. |
| `retake` | Regenerates `startTime` … `startTime + duration` of `videoPath`. |
| `extend` | Adds `duration` seconds to `videoPath` at `mode` = `end` / `start`. |
| `ic_lora` | Transforms `videoPath` with catalog IC-LoRA `loraId`. Optional `controlValues`, `referenceImagePath`. |
| `motion_transfer` | Transfers detected body motion in `videoPath` to the subject in `referenceImagePath` using Video Guide Pose. |
| `cq_motion` | Starts CQdesign Freeform locally; returns a `jobId`. |
| `cq_status` | Reads a CQ job by `jobId`; returns the video when complete. |
| `wan_motion` | Starts local Wan2.2-Animate and returns a `jobId`. |
| `wan_status` | Reads a Wan job by `jobId` and returns its video when complete. |
| `loras` | Lists the IC-LoRA catalog (`id`, `name`, `description`, `input`, `downloaded`); with `loraId`, one entry in full. |
| `download` | Downloads IC-LoRA `loraId` (see [Video-to-video](#video-to-video)). |

Request fields: `prompt` (English: scene, subject, motion, camera), `duration` (2–20 s), `resolution`
(`540p` … `2160p`), `aspectRatio` (`21:9`, `16:9`, `3:2`, `4:3`, `1:1`, `4:5`, `9:16`), `fps` (24, 25, 48, 50), `audio`,
`cameraMotion`, `imagePath` / `lastImagePath` (image-to-video), `seed`, `model`, and `outputDir` (required, see above; not sent to the backend). They are passed to the backend unchanged;
the backend validates them. A rejected request returns `error: "HTTP 422"` with the backend's detail.

The form offers resolution 540p/720p/1080p, length 2–10 s, and the aspect ratios and fps above. Larger values can still be
requested in chat.

## Settings

`plugins.entries.ltx-video.settings.*` in `~/.hermes/config.yaml` (or `hermes config set ...`):

| key | default | meaning |
|---|---|---|
| `url` | `http://127.0.0.1:41954` | Backend base URL |
| `token_file` | `~/.hermes/local-ai/ltx-token` | File holding the backend's `LTX_AUTH_TOKEN` |
| `backend_script` | empty | Script run as `start` / `stop`. Empty = you start the backend yourself |
| `wait_s` | `360` | Seconds `generate` waits before returning `running` |
| `models_dir` | `~/Library/Application Support/LTXDesktop/models` | The backend's models folder. Gated IC-LoRAs are saved under it |
| `default_resolution` | `540p` | Pre-fills the form and `suggested` when nothing is named and nothing has been generated yet |
| `default_duration` | `5` | same |
| `default_aspect_ratio` | `16:9` | same |
| `default_fps` | `24` | same |
| `default_audio` | `true` | same |

## Option memory

The options of the latest `generate` (resolution, length, aspect ratio, fps, audio) are saved in
`$HERMES_HOME/ltx-video/last.json` (normally `~/.hermes/ltx-video/last.json`). This options file does not store prompts.
Up to 20 recent form snapshots in the same folder retain their prompts so the Desktop cards can load them.

Order of precedence for each option: **named in the request** → **last used** → **`default_*` setting**.

- The form opens with the last used values. `generate` uses them only with `useLast=true`; named options still win.
- A request the backend rejects (HTTP 422) is not saved. A request that times out into `running` is saved.
- To go back to the settings defaults, delete `last.json`.

## Optional: stop the backend when idle

A running backend keeps GPU memory and the media lock. This script stops it when it has been unused for 20 minutes
(newest output video and backend log are the activity signal). Run it from `launchd` every 2 minutes.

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

LaunchAgent (`~/Library/LaunchAgents/com.example.ltx-idle-stop.plist`), loaded from a terminal **outside** Hermes with
`launchctl bootstrap gui/$(id -u) <plist>`:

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

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `LTX backend did not come up`, backend log shows `ImportError: cannot import name '_imaging' from 'PIL'` (Hermes venv path) | Hermes' `PYTHONPATH` reached the backend. Current plugin code removes it. If you still see it, Hermes is running an **older loaded copy** of the plugin: restart Hermes. Also make sure the script starts `.venv/bin/python`. |
| `LTX backend is not reachable ... backend_script is not set` | Set `backend_script`, or start the backend yourself and check `url` and `token_file`. |
| `missing file: ...ltx-token` | The token file does not exist yet. Your start script should create it. |
| `HTTP 401` | The token in `token_file` differs from the one the running backend was started with. `stop`, delete the token file, `start` again. |
| `HTTP 422` | The backend rejected a field value. Read `detail` in the result. |
| Form not shown / `form` unknown action | Restart the gateway, make sure the LTX Video Desktop half is enabled on the client, and ask for a new form. An old HTML form does not change into a new SDK card. |
| Form dropdown text is unreadable | Update to the latest version (the dropdown options now use the theme colors). |
| `status: running` for a long time | Normal for long or high-resolution clips. Keep calling `status`. |
| Backend still running, `media-busy` lock present | Run `ltx_video stop`, or set up the idle stop above. |
| Unit tests fail with `KeyError: 'status'` on Python 3.9 | Fixed: the plugin handles `socket.timeout` on 3.9. Update. |
| `download` returns `HTTP 403: accept the license at https://huggingface.co/...` | Open the link, log in with the account of the local HF token (`hf auth whoami`), press **Agree**, then `download` again. |
| `download`: `saved under ... but the backend does not see it` | `models_dir` is not the backend's models folder (`LTX_APP_DATA_DIR/models`). Fix the setting. |
| `HTTP 409 IC_LORA_NOT_DOWNLOADED` | Run `download` for that `loraId` first. |
| `retake` result looks like the source | Seen twice on Apple Silicon with LTX 2.5 (LTX Desktop `2ab055b`): the backend ran the full retake but the window came back nearly unchanged (pixel difference at re-encode level). The plugin sends the request as LTX Desktop does. LTX's Mac notes say local retake/extend is for LTX 2.3. Use `extend` or `ic_lora`, or retest after an LTX Desktop update. |

## Tests

```bash
python3 -m unittest discover -s source/ltx-video/tests   # Python 3.9+, fake backend, no GPU
```

## License

MIT. LTX 2.5 weights have their own license (Lightricks); check it for your use.
