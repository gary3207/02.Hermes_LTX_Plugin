"""ltx-video: local LTX 2.5 video generation via the LTX Desktop backend (ltx2_server.py)."""
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULTS = {"url": "http://127.0.0.1:41954", "token_file": "~/.hermes/local-ai/ltx-token",
            "backend_script": "", "wait_s": 360,
            "default_resolution": "540p", "default_duration": 5, "default_aspect_ratio": "16:9",
            "default_fps": 24, "default_audio": True}
# request field -> plugin setting that supplies its value when the user named none
GEN_DEFAULTS = {"resolution": "default_resolution", "duration": "default_duration",
                "aspectRatio": "default_aspect_ratio", "fps": "default_fps", "audio": "default_audio"}
# choices shown in the form; a configured default outside the list is appended
FORM_OPTIONS = {"resolution": ["540p", "720p", "1080p"], "duration": [2, 3, 4, 5, 6, 8, 10],
                "aspectRatio": ["16:9", "9:16", "1:1", "4:3", "3:2", "21:9", "4:5"], "fps": [24, 25, 48, 50]}
# Request fields passed to POST /api/generate as-is; the backend (pydantic, strict) validates them.
GEN_FIELDS = ("prompt", "duration", "resolution", "aspectRatio", "fps", "audio", "model",
              "cameraMotion", "imagePath", "lastImagePath", "seed")
_ctx = None

SCHEMA = {
    "name": "ltx_video",
    "description": (
        "Generate a video LOCALLY with LTX 2.5 on this Mac (no cloud). action=generate makes one clip "
        "(starts the backend if needed; ~90s for 5s@540p). If it returns status=running, call action=status "
        "until complete. On complete, put the returned `media` line alone on its own line so the video shows. "
        "action=stop shuts the backend down (frees GPU memory and the media lock) when the user is done. "
        "generate needs ALL of duration/resolution/aspectRatio/fps/audio, each stated by the USER (never your own "
        "guess, never inferred from a photo), or useLast=true when the user explicitly said to reuse the previous "
        "settings; otherwise it returns status=needs_options and does not start the backend. In that case call "
        "action=form (desktop; it writes an options form and returns a `show` ::preview line to put alone on its own "
        "line; the user's Proceed click arrives as a hidden turn 'ltx-video generate {json}') or, without widgets, "
        "ask the user in text. generate also needs outputDir = the absolute path of the project folder this "
        "session works in (your current working directory); the finished mp4 is moved there. "
        "Write the prompt in English, describing scene, subject, motion and camera."),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["generate", "form", "status", "stop"]},
        "prompt": {"type": "string"},
        "duration": {"type": "integer", "enum": [2, 3, 4, 5, 6, 8, 10, 12, 14, 16, 18, 20],
                     "description": "seconds, default 5"},
        "resolution": {"type": "string", "enum": ["540p", "720p", "1080p", "1440p", "2160p"],
                       "description": "default 540p (fastest)"},
        "aspectRatio": {"type": "string", "enum": ["21:9", "16:9", "3:2", "4:3", "1:1", "4:5", "9:16"]},
        "fps": {"type": "integer", "enum": [24, 25, 48, 50]},
        "audio": {"type": "boolean", "description": "generate an audio track, default true"},
        "cameraMotion": {"type": "string", "description": "e.g. none, dolly_in, dolly_out"},
        "imagePath": {"type": "string", "description": "absolute path of a start image (image-to-video)"},
        "lastImagePath": {"type": "string", "description": "absolute path of an end image"},
        "seed": {"type": "integer"},
        "useLast": {"type": "boolean", "description": "only when the user said to reuse the previous settings"},
        "outputDir": {"type": "string",
                      "description": "absolute path of the session's project folder (current working directory); "
                                     "required by generate, the finished video is moved there"},
    }, "required": ["action"]},
}


def _cfg(key):
    value = _ctx.get_config(key, None) if _ctx else None
    return DEFAULTS[key] if value in (None, "") else value


def _store():
    return Path(os.environ.get("HERMES_HOME") or "~/.hermes").expanduser() / "ltx-video"


def _last():
    try:
        return json.loads((_store() / "last.json").read_text())
    except (OSError, ValueError):  # first run or unreadable file: fall back to the settings defaults
        return {}


def _remember(body):
    """Keep the options of the latest generate so the form and later requests start from them."""
    _store().mkdir(parents=True, exist_ok=True)
    (_store() / "last.json").write_text(json.dumps({k: body[k] for k in GEN_DEFAULTS if k in body}))


def _out(**kw):
    return json.dumps(kw, ensure_ascii=False)


def _call(method, path, body=None, timeout=10):
    token = Path(os.path.expanduser(_cfg("token_file"))).read_text().strip()
    req = urllib.request.Request(
        str(_cfg("url")).rstrip("/") + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read() or b"null")


def _up():
    try:
        _call("GET", "/health", timeout=3)
        return True
    except (OSError, ValueError):  # missing token file, URLError/HTTPError and timeouts are all OSError
        return False


def _script(action):
    script = _cfg("backend_script")
    if not script:
        return None
    # Hermes exports PYTHONPATH to its children; it would load Hermes' site-packages into the backend's venv.
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    done = subprocess.run([os.path.expanduser(script), action], capture_output=True, text=True, timeout=300, env=env)
    return (done.stdout + done.stderr)[-1500:]


def _pending(outdir=None):
    """Target folder of the latest generate, so status calls (also repeated ones) move or find its file."""
    f = _store() / "pending.json"
    if outdir is None:
        try:
            return json.loads(f.read_text()).get("outputDir")
        except (OSError, ValueError):
            return None
    _store().mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"outputDir": outdir}))


def _move(path, outdir):
    """Move the backend's mp4 into the project folder; keep both files on a name clash."""
    src = Path(path)
    dest = Path(outdir) / src.name
    if not src.exists() and dest.exists():  # a repeated status call after the file was already moved
        return str(dest)
    n = 1
    while dest.exists():
        dest = Path(outdir) / f"{src.stem}-{n}{src.suffix}"
        n += 1
    return shutil.move(str(src), str(dest))  # copy+delete across volumes, so a failure leaves the source intact


def _done(result, outdir=None):
    path = result if isinstance(result, str) else (result or [None])[0]
    extra = {}
    if path and outdir:
        try:
            path = str(_move(path, outdir))
        except OSError as e:
            extra["move_error"] = f"{type(e).__name__}: {e}"  # the video stays where the backend wrote it
    return _out(status="complete", video_path=path, media=f"MEDIA:{path}", **extra)


def _outdir(args):
    d = str(args.get("outputDir") or "")
    if not (os.path.isabs(d) and os.path.isdir(d)):
        return None
    return d


def _generate(args):
    if not str(args.get("prompt") or "").strip() and not args.get("imagePath"):
        return _out(error="prompt (or imagePath) is required")
    # shortcut: the tool cannot tell a user-stated value from one the model filled in; the skill forbids that
    missing = [k for k in GEN_DEFAULTS if args.get(k) is None]
    if missing and not (args.get("useLast") and _last()):
        return _out(status="needs_options", missing=missing, suggested=_values(args),
                    hint="not generated: ask the user for the missing options (form on desktop, text otherwise), "
                         "or call again with useLast=true only if the user asked to reuse the previous settings")
    outdir = _outdir(args)
    if outdir is None:
        return _out(error="outputDir must be the absolute path of an existing folder: pass the session's project "
                          "folder (current working directory)", outputDir=args.get("outputDir"))
    if not _up():
        log = _script("start")
        if log is None:
            return _out(error="LTX backend is not reachable (check url/token_file) and backend_script is not set",
                        url=_cfg("url"), token_file=_cfg("token_file"))
        if not _up():
            return _out(error="LTX backend did not come up", log=log)
    _pending(outdir)
    body = {k: v for k, v in _values(args).items() if k != "prompt" or v}
    body.update({k: args[k] for k in GEN_FIELDS if args.get(k) is not None})
    try:
        resp = _call("POST", "/api/generate", body, timeout=float(_cfg("wait_s")))
    except (TimeoutError, socket.timeout):  # socket.timeout is not TimeoutError before 3.10; the backend keeps generating after the client gives up
        _remember(body)
        return _out(status="running", hint="call ltx_video action=status until complete")
    except urllib.error.HTTPError as e:
        return _out(error=f"HTTP {e.code}", detail=e.read().decode(errors="replace")[:1500])
    _remember(body)
    if resp.get("status") == "complete":
        return _done(resp.get("video_path"), outdir)
    return _out(**resp)


def _values(args):
    """Option values for generate/form: what the user named, else the last used, else the plugin defaults."""
    vals = {k: _cfg(s) for k, s in GEN_DEFAULTS.items()}
    vals.update({k: v for k, v in _last().items() if k in GEN_DEFAULTS})
    vals.update({k: args[k] for k in GEN_DEFAULTS if args.get(k) is not None})
    vals["prompt"] = str(args.get("prompt") or "")
    return vals


def _form(args):
    values = _values(args)
    options = {k: o if values[k] in o else o + [values[k]] for k, o in FORM_OPTIONS.items()}
    # "</" would end the inline <script>; \/ is the same character in JSON.
    data = json.dumps({"values": values, "options": options}, ensure_ascii=False).replace("</", "<\\/")
    html = (Path(__file__).parent / "form.html").read_text(encoding="utf-8").replace("__DATA__", data)
    folder = _store()
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"form-{time.time_ns()}.html"  # new name per call: an older widget keeps its own values
    out.write_text(html, encoding="utf-8")
    for old in sorted(folder.glob("form-*.html"))[:-20]:  # shortcut: keeps the newest 20, no per-session cleanup
        old.unlink(missing_ok=True)
    return _out(path=str(out), show=f'::preview{{file="{out.as_posix()}"}}', values=values)


def _status(args):
    if not _up():
        return _out(status="backend_down")
    p = _call("GET", "/api/generation/progress")
    if p.get("status") == "complete" and p.get("result"):
        return _done(p["result"], _outdir(args) or _pending())
    return _out(**{k: p.get(k) for k in ("status", "phase", "progress", "currentStep", "totalSteps", "error")})


def _stop():
    log = _script("stop")
    if log is None:
        return _out(error="backend_script is not set; stop the backend yourself")
    return _out(status="backend_down" if not _up() else "still_running", log=log)


def _handler(args, **_):
    action = args.get("action")
    try:
        if action == "generate":
            return _generate(args)
        if action == "form":
            return _form(args)
        if action == "status":
            return _status(args)
        if action == "stop":
            return _stop()
        return _out(error=f"unknown action {action!r}")
    except FileNotFoundError as e:
        return _out(error=f"missing file: {e.filename}")
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return _out(error=f"{type(e).__name__}: {e}")


def register(ctx):
    global _ctx
    _ctx = ctx
    ctx.register_tool(name="ltx_video", toolset="ltx_video", schema=SCHEMA, handler=_handler,
                      emoji="🎬", description="Local LTX 2.5 video generation")
    ctx.register_skill("ltx-video", Path(__file__).parent / "skills" / "ltx-video" / "SKILL.md",
                       description="Use when the user asks for a local video from a prompt (LTX).")
