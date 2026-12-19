"""ltx-video: local LTX 2.5 video generation via the LTX Desktop backend (ltx2_server.py)."""
import json
import math
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

DEFAULTS = {"url": "http://127.0.0.1:41954", "token_file": "~/.hermes/local-ai/ltx-token",
            "backend_script": "", "wait_s": 360,
            "cq_root": "~/Hermes/Projects/00.Agent/00.Hermes_LTX_Plugin/source/cq-motion-test",
            "wan_root": "~/Hermes/Projects/00.Agent/00.Hermes_LTX_Plugin/source/wan-runtime",
            "wan_models_dir": "~/Hermes/Projects/00.Agent/00.Hermes_LTX_Plugin/source/wan-comfy-test/weights/split_files",
            "models_dir": "~/Library/Application Support/LTXDesktop/models",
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
RATIOS = ("21:9", "16:9", "3:2", "4:3", "1:1", "4:5", "9:16")
_ctx = None
_downloads = {}  # loraId -> running direct HF download of a gated IC-LoRA

SCHEMA = {
    "name": "ltx_video",
    "description": (
        "Generate a video LOCALLY with LTX 2.5 on this Mac (no cloud). action=generate makes one clip "
        "(starts the backend if needed; ~90s for 5s@540p). If it returns status=running, call action=status "
        "until complete. On complete, put the returned `media` line alone on its own line so the video shows. "
        "action=stop shuts the backend down (frees GPU memory and the media lock) when the user is done. "
        "generate needs ALL of duration/resolution/aspectRatio/fps/audio, each stated by the USER (never your own "
        "guess), or useLast=true when the user explicitly said to reuse the previous "
        "settings; otherwise it returns status=needs_options and does not start the backend. In that case call "
        "action=form (desktop with the LTX Video Desktop plugin; put its `show` line alone on its own line; "
        "the user's Proceed click submits 'ltx-video generate {json}' as a normal chat turn) or, if the card "
        "is unavailable, ask the user in text. With imagePath and no aspectRatio, the tool itself picks the ratio closest to the photo "
        "(EXIF rotation applied) for generate and form; leave aspectRatio out unless the user named one. "
        "generate also needs outputDir = the absolute path of the project folder this "
        "session works in (your current working directory); the finished mp4 is moved there. "
        "Write the prompt in English, describing scene, subject, motion and camera. "
        "Video-to-video (input clip = videoPath, also needs outputDir; size/fps follow the clip): "
        "action=retake regenerates startTime..startTime+duration seconds of the clip; action=extend adds duration "
        "seconds at mode=end (default) or start; action=ic_lora transforms the whole clip with a catalog IC-LoRA "
        "(loraId; e.g. day-to-night, colorization, clean-plate, video-guide). action=motion_transfer uses Video Guide "
        "Pose (not the standalone LTX workflow) to transfer body motion from videoPath to the subject in "
        "referenceImagePath. It requires both files, prompt and outputDir; no generate form. "
        "For CQdesign Freeform use action=cq_motion with the same four inputs. It uses a separate local "
        "ComfyUI runtime, emits silent 30 fps video, and accepts short references (0.3–10 seconds). "
        "Call action=cq_status with its jobId until complete. The CQ server shuts down after the job. "
        "For Wan2.2-Animate on local ComfyUI (Mac GPU/MPS), use action=wan_motion with the same four inputs and poll wan_status "
        "with its jobId. It follows body motion and facial expressions, emits silent 15 fps video, "
        "and accepts 0.6–5 second clips; it does not start LTX Desktop or use the generation form. "
        "action=loras lists the IC-LoRAs (with "
        "loraId: its prompt guide); action=download fetches one (call again while status=downloading)."),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string",
                   "enum": ["generate", "form", "status", "stop", "retake", "extend", "ic_lora",
                            "motion_transfer", "cq_motion", "cq_status", "wan_motion", "wan_status", "loras", "download"]},
        "jobId": {"type": "string", "description": "jobId from cq_motion or wan_motion; required by that engine’s status action"},
        "prompt": {"type": "string"},
        "duration": {"type": "integer", "enum": [2, 3, 4, 5, 6, 8, 10, 12, 14, 16, 18, 20],
                     "description": "seconds, default 5; retake/extend: length of the new part (user-stated)"},
        "resolution": {"type": "string", "enum": ["540p", "720p", "1080p", "1440p", "2160p"],
                       "description": "default 540p (fastest)"},
        "aspectRatio": {"type": "string", "enum": list(RATIOS),
                        "description": "omit with imagePath unless the user named one: the closest ratio to the photo is used"},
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
        "videoPath": {"type": "string", "description": "absolute path of the input clip (retake/extend/ic_lora/motion_transfer; "
                                                       "an image for image-input IC-LoRAs)"},
        "startTime": {"type": "number", "description": "retake: start second of the part to regenerate"},
        "mode": {"type": "string",
                 "enum": ["replace_audio_and_video", "replace_video", "replace_audio", "start", "end"],
                 "description": "retake: replace_* (default replace_audio_and_video); extend: start or end (default)"},
        "loraId": {"type": "string", "description": "IC-LoRA catalog id (ic_lora, download, loras)"},
        "controlValues": {"type": "object", "description": "ic_lora: values for the IC-LoRA's controls (action=loras "
                                                            "loraId=... lists them); pass only what the user chose",
                          "properties": {"control_type": {"type": "string", "enum": ["pose", "depth", "canny"],
                                                          "description": "video-guide"},
                                         "duration": {"type": "integer", "description": "ingredients, seconds"}}},
        "referenceImagePath": {"type": "string", "description": "absolute path of the target image (required for motion_transfer; optional for supported IC-LoRAs)"},
    }, "required": ["action"]},
}


def _cfg(key):
    value = _ctx.get_config(key, None) if _ctx else None
    return DEFAULTS[key] if value in (None, "") else value


def _store():
    try:
        from hermes_constants import get_hermes_home
    except ImportError:  # standalone tests outside Hermes
        return Path(os.environ.get("HERMES_HOME") or "~/.hermes").expanduser() / "ltx-video"
    return get_hermes_home() / "ltx-video"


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
    body = {k: v for k, v in _values(args).items() if k != "prompt" or v}
    body.update({k: args[k] for k in GEN_FIELDS if args.get(k) is not None})
    return _job("/api/generate", body, args, lambda: _remember(body))


def _ensure_up():
    """None when the backend answers (starting it with backend_script if needed), else the error JSON."""
    if _up():
        return None
    log = _script("start")
    if log is None:
        return _out(error="LTX backend is not reachable (check url/token_file) and backend_script is not set",
                    url=_cfg("url"), token_file=_cfg("token_file"))
    return None if _up() else _out(error="LTX backend did not come up", log=log)


def _job(path, body, args, sent=lambda: None):
    """POST one video job; the finished mp4 goes to outputDir. sent() runs once the backend accepted the job."""
    outdir = _outdir(args)
    if outdir is None:
        return _out(error="outputDir must be the absolute path of an existing folder: pass the session's project "
                          "folder (current working directory)", outputDir=args.get("outputDir"))
    err = _ensure_up()
    if err:
        return err
    _pending(outdir)
    try:
        resp = _call("POST", path, body, timeout=float(_cfg("wait_s")))
    except (TimeoutError, socket.timeout):  # socket.timeout is not TimeoutError before 3.10; the backend keeps generating after the client gives up
        sent()
        return _out(status="running", hint="call ltx_video action=status until complete")
    except urllib.error.HTTPError as e:
        return _out(error=f"HTTP {e.code}", detail=e.read().decode(errors="replace")[:1500])
    sent()
    if resp.get("status") == "complete":
        return _done(resp.get("video_path"), outdir)
    return _out(**resp)


def _input(args, key="videoPath"):
    p = str(args.get(key) or "")
    return p if os.path.isabs(p) and os.path.isfile(p) else None


def _edit(action, args):
    """retake / extend: the size and fps come from the clip, so only the part's timing must be stated."""
    video = _input(args)
    if video is None:
        return _out(error="videoPath must be the absolute path of an existing video file", videoPath=args.get("videoPath"))
    missing = [k for k in (("startTime", "duration") if action == "retake" else ("duration",)) if args.get(k) is None]
    if missing:
        return _out(status="needs_options", missing=missing,
                    hint="not generated: ask the user for the missing values (seconds), never guess them")
    body = {"video_path": video, "duration": float(args["duration"]), "prompt": str(args.get("prompt") or "")}
    if action == "retake":
        body["start_time"] = float(args["startTime"])
    if args.get("mode"):
        body["mode"] = args["mode"]
    return _job(f"/api/{action}", body, args)


def _ic_lora(args):
    src = _input(args)
    if src is None:
        return _out(error="videoPath must be the absolute path of an existing input file", videoPath=args.get("videoPath"))
    if not args.get("loraId"):
        return _out(error="loraId is required: pick one from action=loras")
    body = {"ic_lora_id": args["loraId"], "input_path": src, "prompt": str(args.get("prompt") or ""),
            "conditioning_type": "canny",  # required by the request model, unused when ic_lora_id is set
            "control_values": args.get("controlValues") or {}}
    if args.get("referenceImagePath"):
        ref = _input(args, "referenceImagePath")
        if ref is None:
            return _out(error="referenceImagePath must be the absolute path of an existing image")
        body["images"] = [{"path": ref, "frame": 0, "strength": 1.0}]
    return _job("/api/ic-lora/generate", body, args)


def _catalog():
    return [dict(e["ic_lora"], downloaded=e["downloaded"]) for e in _call("GET", "/api/ic-loras")["ic_loras"]]


def _loras(args):
    err = _ensure_up()
    if err:
        return err
    items = _catalog()
    if args.get("loraId"):
        item = next((i for i in items if i["id"] == args["loraId"]), None)
        if item is None:
            return _out(error=f"unknown loraId {args['loraId']!r}", known=[i["id"] for i in items])
        keep = ("id", "name", "description", "input", "downloaded", "instructions", "controls", "allows_empty_prompt",
                "reference_image_required", "allows_reference_image", "trigger")
        return _out(**{k: item.get(k) for k in keep})
    return _out(ic_loras=[{"id": i["id"], "name": i["name"], "description": i["description"],
                           "input": i["input"]["kind"], "downloaded": i["downloaded"]} for i in items])


def _wait(check):
    """Poll check() until its status leaves 'downloading' or wait_s passes (the caller asks again later)."""
    end = time.time() + float(_cfg("wait_s"))
    while True:
        r = check()
        if r["status"] != "downloading" or time.time() >= end:
            return r
        time.sleep(2)


def _hf_token():
    token = os.environ.get("HF_TOKEN")
    if token:
        return token
    return (Path(os.environ.get("HF_HOME") or "~/.cache/huggingface").expanduser() / "token").read_text().strip()


def _hf_fetch(repo, filename, dest, state):
    """Gated repos: the backend downloads them only with its in-app HF login, so use the local HF CLI token."""
    part = dest.with_name(dest.name + ".part")
    try:
        req = urllib.request.Request(f"https://huggingface.co/{repo}/resolve/main/{filename}")
        req.add_unredirected_header("Authorization", f"Bearer {_hf_token()}")  # not sent on to the CDN redirect
        with urllib.request.urlopen(req, timeout=60) as resp:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(part, "wb") as f:
                shutil.copyfileobj(resp, f, 1 << 20)
        part.replace(dest)  # the backend counts the file as installed only once the whole file is in place
    except urllib.error.HTTPError as e:
        state["error"] = f"HTTP {e.code}" + (
            f": accept the license at https://huggingface.co/{repo} with the account of the local HF token "
            "(hf auth whoami), then download again" if e.code in (401, 403) else "")
    except OSError as e:
        part.unlink(missing_ok=True)  # a cut download would otherwise leave up to ~1.7 GB behind
        state["error"] = f"{type(e).__name__}: {e}"


def _download(args):
    lid = args.get("loraId")
    err = _ensure_up()
    if err:
        return err
    item = next((i for i in _catalog() if i["id"] == lid), None)
    if item is None:
        return _out(error=f"unknown loraId {lid!r}: pick one from action=loras")
    if item["downloaded"]:
        return _out(status="complete", loraId=lid)
    variants = item["download"]["variants"]
    variant = next((v for v in variants if v.get("base_model") == "LTX-2.5"), variants[0])
    if not item["requires_hf_login"]:  # the backend also fetches the helper checkpoints some entries need
        active = _call("GET", "/api/ic-loras/download/active")
        sid = active.get("session_id") if active.get("ic_lora_id") == lid else None
        sid = sid or _call("POST", "/api/ic-loras/download", {"ic_lora_id": lid, "variant_id": variant["id"]})["sessionId"]
        p = _wait(lambda: _call("GET", f"/api/ic-loras/download/progress?sessionId={sid}"))
        return _out(loraId=lid, **{k: p.get(k) for k in ("status", "progress", "error")})
    state = _downloads.get(lid)
    if state is None:
        dest = Path(_cfg("models_dir")).expanduser() / "ic-loras" / lid / variant["filename"]
        repo = variant.get("repo_id") or item["download"]["repo_id"]
        # shortcut: a daemon thread in this process; a restart loses it and the next download starts over
        state = _downloads[lid] = {"error": None, "part": dest.with_name(dest.name + ".part"),
                                   "size": variant["size_bytes"]}
        state["thread"] = threading.Thread(target=_hf_fetch, args=(repo, variant["filename"], dest, state), daemon=True)
        state["thread"].start()

    def check():
        if state["thread"].is_alive():
            size = state["part"].stat().st_size if state["part"].exists() else 0
            return {"status": "downloading", "progress": round(100 * size / state["size"], 1)}
        _downloads.pop(lid, None)
        if state["error"]:
            return {"status": "error", "error": state["error"]}
        if not next(i for i in _catalog() if i["id"] == lid)["downloaded"]:
            return {"status": "error", "error": f"saved under {_cfg('models_dir')} but the backend does not see it: "
                                                "set models_dir to the backend's models folder"}
        return {"status": "complete"}
    return _out(loraId=lid, **_wait(check))


def _photo_ratio(path):
    """Ratio in RATIOS closest to the image as the backend sees it (it applies EXIF rotation); None if unreadable."""
    try:
        from PIL import Image  # shipped with Hermes' runtime; without it the photo ratio is simply not used
        with Image.open(path) as im:
            w, h = im.size
            if im.getexif().get(0x0112) in (5, 6, 7, 8):  # EXIF orientation with a 90° turn swaps the sides
                w, h = h, w
    except Exception:
        return None
    return min(RATIOS, key=lambda r: abs(math.log(w / h) - math.log(int(r.split(":")[0]) / int(r.split(":")[1]))))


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
    options["audio"] = [True, False]
    form_id = uuid.uuid4().hex
    folder = _store()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    out = folder / f"form-{form_id}.json"
    with os.fdopen(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
        json.dump({"values": values, "options": options}, handle, ensure_ascii=False)
    # shortcut: keep the newest 20 per profile; add per-session retention if people need older cards.
    existing = []
    for saved in folder.glob("form-*.json"):
        try:
            existing.append((saved.stat().st_mtime_ns, saved))
        except FileNotFoundError:  # another form creation pruned it
            continue
    for _, old in sorted(existing)[:-20]:
        old.unlink(missing_ok=True)
    return _out(show=f'::ltx-video-form{{id="{form_id}"}}', values=values)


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


def _motion_job(engine, args):
    job_id = uuid.uuid4().hex
    home = _store()
    home.mkdir(parents=True, exist_ok=True)
    state = home / f"{engine}-{job_id}.json"
    fields = ("videoPath", "referenceImagePath", "prompt", "outputDir")
    root_key = f"{engine}_root"
    data = {"status": "running", "jobId": job_id, "args": {k: args[k] for k in fields}, root_key: _cfg(root_key)}
    if engine == "wan":
        data.update(cq_root=_cfg("cq_root"), wan_models_dir=_cfg("wan_models_dir"))
    fd = os.open(state, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + env.get("PATH", "")
    env["HF_HUB_OFFLINE"] = "1"
    try:
        fd = os.open(state.with_suffix(".log"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as log:
            proc = subprocess.Popen(["/usr/bin/python3", "-I", str(Path(__file__).with_name(f"{engine}_runner.py")),
                                     str(state)], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                    start_new_session=True, env=env)
        threading.Thread(target=proc.wait, daemon=True).start()
    except OSError as e:
        state.unlink(missing_ok=True)
        return _out(error=f"{engine.upper()} worker failed to start: {e}")
    return _out(status="running", jobId=job_id, hint=f"call {engine}_status with this jobId until complete")


def _motion_status(engine, args):
    job = str(args.get("jobId") or "")
    if len(job) != 32 or any(c not in "0123456789abcdef" for c in job):
        return _out(error=f"jobId must be the ID returned by {engine}_motion")
    state = _store() / f"{engine}-{job}.json"
    try:
        data = json.loads(state.read_text())
        if data.get("status") == "running" and time.time() - state.stat().st_mtime > (25 if engine == "cq" else 35) * 60:
            return _out(status="error", jobId=job, error=f"{engine.upper()} worker did not report a result", log=str(state.with_suffix(".log")))
    except (OSError, ValueError):
        return _out(error=f"{engine.upper()} job not found or unreadable", jobId=job)
    result = {k: v for k, v in data.items() if k not in ("args", "cq_root", "wan_root", "wan_models_dir")}
    if result.get("status") == "complete":
        if not Path(result["video_path"]).is_file():
            return _out(status="error", jobId=job, error=f"{engine.upper()} output file no longer exists")
        result["media"] = f"MEDIA:{result['video_path']}"
    return _out(**result)


def _handler(args, **_):
    action = args.get("action")
    if action in ("generate", "form") and args.get("imagePath") and not args.get("aspectRatio"):
        args = {**args, "aspectRatio": _photo_ratio(args["imagePath"])}  # stays missing (None) if unreadable
    try:
        if action == "generate":
            return _generate(args)
        if action == "form":
            return _form(args)
        if action == "status":
            return _status(args)
        if action == "stop":
            return _stop()
        if action in ("retake", "extend"):
            return _edit(action, args)
        if action in ("cq_status", "wan_status"):
            return _motion_status(action.split("_")[0], args)
        if action in ("cq_motion", "wan_motion"):
            for key in ("videoPath", "referenceImagePath"):
                if not _input(args, key):
                    return _out(error=f"{key} must be the absolute path of an existing file")
            if not isinstance(args.get("prompt"), str) or not args["prompt"].strip():
                return _out(error="prompt must describe the target scene and motion")
            if not _outdir(args):
                return _out(error="outputDir must be the absolute path of an existing folder")
            return _motion_job(action.split("_")[0], args)
        if action == "motion_transfer":
            if not _input(args, "referenceImagePath"):
                return _out(error="referenceImagePath must be the absolute path of an existing target image")
            if not str(args.get("prompt") or "").strip():
                return _out(error="prompt must describe the target scene and body motion")
            return _ic_lora({**args, "loraId": "video-guide", "controlValues": {"control_type": "pose"}})
        if action == "ic_lora":
            return _ic_lora(args)
        if action == "loras":
            return _loras(args)
        if action == "download":
            return _download(args)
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
                       description="Use when the user asks for a local video from a prompt, photo or video (LTX).")
