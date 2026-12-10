# 02.Hermes_LTX_Plugin

Hermes Agent plugin **`ltx-video`**: make videos from a chat prompt **locally** with LTX 2.5 (Lightricks), through the
backend of [LTX Desktop](https://github.com/Lightricks/LTX-Desktop) (`backend/ltx2_server.py`). Nothing leaves the machine.

Tested on a Mac Studio (M5 Ultra, 512 GB): 5 s @ 540p (1024×576, 24 fps, audio) takes about 90 s.

## What it adds

One tool, `ltx_video` (toolset `ltx_video`):

| action | does |
|---|---|
| `form` | Desktop only. Writes an options form (prompt, resolution, length, aspect ratio, fps, audio) pre-filled with the defaults and any option the user already named, and returns a `::preview` line. **Proceed** sends the chosen values back as a hidden turn (`ltx-video generate {json}`), and the model then calls `generate`. |
| `generate` | Starts the backend if it is down (via `backend_script start`), then `POST /api/generate`. Returns `video_path` and a `MEDIA:` line the Hermes desktop renders inline. Options not given use the defaults below. |
| `status` | Reads `/api/generation/progress`. Use it when `generate` returned `status: running` (Hermes caps one tool call at 420 s, so long clips finish in the background). |
| `stop` | Runs `backend_script stop` to free GPU memory. |

The bundled skill `ltx-video:ltx-video` tells the model: options named in the request → `generate` directly; none named → show the form first. On surfaces without widgets (messaging, CLI) it generates with the defaults. The form-first rule is a skill instruction, not enforced by the tool.

Other request fields (`resolution`, `duration`, `aspectRatio`, `fps`, `audio`, `cameraMotion`, `imagePath`, `lastImagePath`, `seed`,
`model`) are passed to the backend unchanged; the backend validates them.

## Requirements

- LTX Desktop backend source with its venv and the LTX 2.5 weights already downloaded (run LTX Desktop once).
- No LTX / fal / Gemini API key in LTX Desktop settings, so generation and text encoding stay local.
- A start/stop script (`<script> start|stop`) that runs `ltx2_server.py` from the backend venv with `LTX_PORT` and
  `LTX_AUTH_TOKEN`, keeps the token in `token_file`, and waits until `/health` answers. Hermes passes `PYTHONPATH`
  to child processes; the plugin removes it before calling the script so the backend venv loads its own packages.

## Install

```bash
rsync -a --exclude tests --exclude __pycache__ source/ltx-video/ ~/.hermes/plugins/ltx-video/
hermes plugins enable ltx-video
hermes config set plugins.entries.ltx-video.settings.backend_script /path/to/ltx-backend.sh
```

Settings (`plugins.entries.ltx-video.settings.*`):

| key | default |
|---|---|
| `url` | `http://127.0.0.1:41954` |
| `token_file` | `~/.hermes/local-ai/ltx-token` |
| `backend_script` | empty (start the backend yourself) |
| `wait_s` | `360` — seconds `generate` waits before returning `running` |
| `default_resolution` / `default_duration` / `default_aspect_ratio` / `default_fps` / `default_audio` | `540p` / `5` / `16:9` / `24` / `true` — used when the request names no value and nothing has been generated yet; they are also the form's first initial values |

The options of the latest `generate` (resolution, length, aspect ratio, fps, audio) are saved in `$HERMES_HOME/ltx-video/last.json`. The form and later requests start from them; options named in a request still win. Delete the file to go back to the defaults.

Restart Hermes (or start a new session) so the tool appears. Then ask: *"Make a 5-second video of a paper boat on a pond at sunrise."*

## Test

```bash
python3 -m unittest discover -s source/ltx-video/tests   # Python 3.9+, fake backend, no GPU
```

## License

MIT. LTX 2.5 weights have their own license (Lightricks); check it for your use.
