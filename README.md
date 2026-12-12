# 02.Hermes_LTX_Plugin

**English** · [한국어](README.ko.md)

Hermes Agent plugin **`ltx-video`**: make videos from a chat prompt **locally** with LTX 2.5 (Lightricks), through the
backend of [LTX Desktop](https://github.com/Lightricks/LTX-Desktop) (`backend/ltx2_server.py`). Nothing leaves the machine.

Tested on a Mac Studio (M5 Ultra, 512 GB): 5 s @ 540p (1024×576, 24 fps, audio) takes about 90 s.

## Contents

1. [How it works](#how-it-works)
2. [Requirements](#requirements)
3. [Step 1 – Prepare the LTX backend](#step-1--prepare-the-ltx-backend)
4. [Step 2 – Write the start/stop script](#step-2--write-the-startstop-script)
5. [Step 3 – Install the plugin](#step-3--install-the-plugin)
6. [Using it](#using-it)
7. [Tool reference](#tool-reference)
8. [Settings](#settings)
9. [Option memory](#option-memory)
10. [Optional: stop the backend when idle](#optional-stop-the-backend-when-idle)
11. [Troubleshooting](#troubleshooting)
12. [Tests](#tests)
13. [License](#license)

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
git clone https://github.com/gary3207/02.Hermes_LTX_Plugin.git
cd 02.Hermes_LTX_Plugin
rsync -a --exclude tests --exclude __pycache__ source/ltx-video/ ~/.hermes/plugins/ltx-video/
hermes plugins enable ltx-video
hermes config set plugins.entries.ltx-video.settings.backend_script /absolute/path/to/ltx-backend.sh
```

**Restart Hermes** (gateway and desktop app) so the tool and its skill load. Hermes keeps the plugin code it loaded at start;
after you update the plugin files, restart again.

## Using it

Ask in chat, for example: *"Make a 5-second video of a paper boat on a pond at sunrise."*

The bundled skill `ltx-video:ltx-video` decides what happens:

| Your request | What the agent does |
|---|---|
| States all five options (resolution, length, aspect ratio, fps, audio) | Calls `generate` directly with them. |
| Says to reuse the previous settings ("same as last time") | Calls `generate` with `useLast=true`. |
| Anything else: no option, or only some of the five (desktop app) | Calls `form`, shows the options form, and waits. |
| Anything else (messaging apps / CLI, no widgets) | Asks in text for the missing options, quoting the suggested values, and waits. |

Options the agent derives itself (for example "4:5 because the photo is portrait") do not count as stated by you.

**Enforced by the tool.** `generate` returns `status: needs_options` (with `missing` and `suggested`) and does not start
the backend unless all five options are present or `useLast=true` is set and a previous run exists. The tool cannot tell
a value you stated from one the model filled in; the skill forbids the latter.

**The form (desktop app).** It shows the prompt, resolution, length, aspect ratio, fps and audio, pre-filled with
[remembered or default values](#option-memory). Change what you need and press **Proceed**. The form sends your choice back
as a hidden message (`ltx-video generate {json}`), and the agent calls `generate` with exactly those values.

**Long clips.** Hermes cuts one tool call at about 420 s. `generate` waits `wait_s` seconds (default 360), then returns
`status: running`; the agent then polls `status` until the video is complete. When you are done, ask the agent to stop the
backend (`stop`), because a running backend holds GPU memory.

**Where the video goes.** Every `generate` passes `outputDir`, the absolute path of the project folder the session works in
(the agent's current working directory). The backend writes the mp4 to its own folder
(`~/Library/Application Support/LTXDesktop/outputs/` by default); the plugin then moves it into `outputDir` and returns the
new path. A name clash keeps both files (`name-1.mp4`). If the move fails, the result carries `move_error` and the video
stays in the backend folder. `generate` without a valid `outputDir` (absolute, existing folder) is refused before the backend starts.

## Tool reference

One tool, `ltx_video` (toolset `ltx_video`).

| action | does |
|---|---|
| `form` | Desktop only. Writes an options form and returns a `::preview` line. **Proceed** sends the chosen values back as a hidden turn. |
| `generate` | Needs all five options (or `useLast=true`), else returns `needs_options`. Starts the backend if it is down, then `POST /api/generate`. Returns `video_path` and a `MEDIA:` line. |
| `status` | Reads `/api/generation/progress`. Use it after `generate` returned `status: running`. |
| `stop` | Runs `backend_script stop` to free GPU memory and the lock. |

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
| `default_resolution` | `540p` | Pre-fills the form and `suggested` when nothing is named and nothing has been generated yet |
| `default_duration` | `5` | same |
| `default_aspect_ratio` | `16:9` | same |
| `default_fps` | `24` | same |
| `default_audio` | `true` | same |

## Option memory

The options of the latest `generate` (resolution, length, aspect ratio, fps, audio) are saved in
`$HERMES_HOME/ltx-video/last.json` (normally `~/.hermes/ltx-video/last.json`). The prompt is not saved.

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
| Form not shown / `form` unknown action | Hermes has an old plugin copy. Restart Hermes. The form only works in the desktop app. |
| Form dropdown text is unreadable | Update to the latest version (the dropdown options now use the theme colors). |
| `status: running` for a long time | Normal for long or high-resolution clips. Keep calling `status`. |
| Backend still running, `media-busy` lock present | Run `ltx_video stop`, or set up the idle stop above. |
| Unit tests fail with `KeyError: 'status'` on Python 3.9 | Fixed: the plugin handles `socket.timeout` on 3.9. Update. |

## Tests

```bash
python3 -m unittest discover -s source/ltx-video/tests   # Python 3.9+, fake backend, no GPU
```

## License

MIT. LTX 2.5 weights have their own license (Lightricks); check it for your use.
