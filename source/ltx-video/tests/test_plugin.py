"""Self-contained tests: a fake LTX backend on localhost. Run: python -m unittest discover -s source/ltx-video/tests"""
import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

spec = importlib.util.spec_from_file_location("ltx_video", Path(__file__).parents[1] / "__init__.py")
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)

STATE = {"delay": 0, "bodies": [], "paths": [], "auth": [], "src": "", "models": ""}  # src: folder the fake backend "writes" to
# generate only runs when the user stated all five options (or useLast)
ALL = dict(resolution="540p", duration=5, aspectRatio="16:9", fps=24, audio=True)
CATALOG = [  # id, gated, variants
    ("day-to-night", True, [{"id": "ltx-2.3__d", "base_model": "LTX-2.3", "filename": "d23.safetensors", "size_bytes": 4},
                            {"id": "ltx-2.5__d", "base_model": "LTX-2.5", "filename": "d25.safetensors", "size_bytes": 4,
                             "repo_id": "Lightricks/D25"}]),
    ("video-guide", False, [{"id": "ltx-2.3__vg", "base_model": "LTX-2.3", "filename": "vg.safetensors", "size_bytes": 4}]),
]


def catalog():
    """Like the backend: an entry counts as downloaded once one variant's file is in models/ic-loras/<id>/."""
    return {"ic_loras": [{"ic_lora": {"id": i, "name": i, "description": "d", "input": {"kind": "video"},
                                      "requires_hf_login": gated, "instructions": [], "controls": [],
                                      "download": {"repo_id": f"Lightricks/{i}", "variants": v}},
                          "downloaded": any(Path(STATE["models"], "ic-loras", i, x["filename"]).exists() for x in v)}
                         for i, gated, v in CATALOG]}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        STATE["auth"].append(self.headers.get("Authorization"))
        if self.path == "/health":
            return self._send(200, {"status": "ok"})
        if self.path == "/api/ic-loras":
            return self._send(200, catalog())
        if self.path == "/api/ic-loras/download/active":
            return self._send(200, {"session_id": None, "ic_lora_id": None})
        if self.path.startswith("/api/ic-loras/download/progress?sessionId=s1"):
            return self._send(200, {"status": "complete", "progress": 100.0})
        self._send(200, {"status": "complete", "phase": "done", "progress": 100, "result": f"{STATE['src']}/b.mp4"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        STATE["bodies"].append(body)
        STATE["paths"].append(self.path)
        if self.path == "/api/ic-loras/download":
            return self._send(200, {"status": "started", "sessionId": "s1"})
        if body.get("resolution") == "bad":
            return self._send(422, {"detail": "resolution invalid"})
        time.sleep(STATE["delay"])
        self._send(200, {"status": "complete", "video_path": f"{STATE['src']}/a.mp4"})


class Ctx:
    def __init__(self, **settings):
        self.settings = settings

    def get_config(self, key, default=None):
        return self.settings.get(key, default)


class PluginTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.token = Path(cls.tmp.name, "token")
        cls.token.write_text("secret\n")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.tmp.cleanup()

    def setUp(self):
        STATE.update(delay=0, bodies=[], paths=[], auth=[])
        home = tempfile.TemporaryDirectory()  # last.json must not leak between tests or into ~/.hermes
        self.addCleanup(home.cleanup)
        patcher = unittest.mock.patch.dict("os.environ", {"HERMES_HOME": home.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        plugin._ctx = Ctx(url=f"http://127.0.0.1:{self.server.server_port}", token_file=str(self.token), wait_s=2)
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.src, self.out = Path(work.name, "backend"), Path(work.name, "project")
        self.src.mkdir(); self.out.mkdir()
        for name in ("a.mp4", "b.mp4"):
            (self.src / name).write_bytes(b"mp4")
        STATE["src"] = str(self.src)
        self.clip = Path(work.name, "in.mp4")
        self.clip.write_bytes(b"clip")
        STATE["models"] = plugin._ctx.settings["models_dir"] = str(Path(work.name, "models"))

    def run_tool(self, **args):
        if args.get("action") in ("generate", "retake", "extend", "ic_lora", "motion_transfer"):
            args.setdefault("outputDir", str(self.out))
        return json.loads(plugin._handler(args))

    def test_generate_complete_sends_stated_options_and_token(self):
        r = self.run_tool(action="generate", prompt="a cat", **{**ALL, "duration": 3})
        moved = str(self.out / "a.mp4")
        self.assertEqual(r, {"status": "complete", "video_path": moved, "media": f"MEDIA:{moved}"})
        self.assertEqual((Path(moved).read_bytes(), (self.src / "a.mp4").exists()), (b"mp4", False))
        self.assertEqual(STATE["bodies"], [{**ALL, "prompt": "a cat", "duration": 3}])
        self.assertTrue(all(a == "Bearer secret" for a in STATE["auth"]))

    def test_generate_timeout_returns_running_then_status_completes(self):
        STATE["delay"] = 3
        self.assertEqual(self.run_tool(action="generate", prompt="x", **ALL)["status"], "running")
        self.assertEqual(self.run_tool(action="status")["video_path"], str(self.out / "b.mp4"))  # target kept in pending.json
        self.assertEqual(self.run_tool(action="status")["video_path"], str(self.out / "b.mp4"))  # repeat: already moved

    def test_name_clash_keeps_both_files(self):
        (self.out / "a.mp4").write_bytes(b"old")
        r = self.run_tool(action="generate", prompt="x", **ALL)
        self.assertEqual(r["video_path"], str(self.out / "a-1.mp4"))
        self.assertEqual((self.out / "a.mp4").read_bytes(), b"old")

    def test_output_dir_required_before_the_backend_starts(self):
        for bad in ("", "relative/dir", str(self.out / "missing")):
            self.assertIn("outputDir", self.run_tool(action="generate", prompt="x", outputDir=bad, **ALL)["error"])
        self.assertEqual((STATE["bodies"], STATE["auth"]), ([], []))

    def test_backend_error_is_reported(self):
        r = self.run_tool(action="generate", prompt="x", **{**ALL, "resolution": "bad"})
        self.assertEqual(r["error"], "HTTP 422")
        self.assertIn("resolution invalid", r["detail"])

    def test_prompt_required(self):
        self.assertIn("required", self.run_tool(action="generate")["error"])

    def test_down_backend_without_script(self):
        plugin._ctx = Ctx(url="http://127.0.0.1:1", token_file=str(self.token))
        self.assertIn("backend_script is not set", self.run_tool(action="generate", prompt="x", **ALL)["error"])
        self.assertEqual(self.run_tool(action="status"), {"status": "backend_down"})

    def test_missing_token_file(self):
        plugin._ctx = Ctx(url=plugin._ctx.settings["url"], token_file="/nonexistent/token")
        self.assertIn("backend_script is not set", self.run_tool(action="generate", prompt="x", **ALL)["error"])

    def test_script_runs_without_hermes_pythonpath(self):
        script = Path(self.tmp.name, "backend.sh")
        script.write_text('#!/bin/sh\necho "$1 PP=${PYTHONPATH:-none}"\n')
        script.chmod(0o755)
        plugin._ctx.settings["backend_script"] = str(script)
        with unittest.mock.patch.dict("os.environ", {"PYTHONPATH": "/hermes/site-packages"}):
            self.assertEqual(self.run_tool(action="stop")["log"], "stop PP=none\n")

    def test_missing_options_need_confirmation_and_skip_the_backend(self):
        plugin._ctx.settings.update(default_resolution="720p")
        r = self.run_tool(action="generate", prompt="x", resolution="1080p", duration=None)
        self.assertEqual(r["status"], "needs_options")
        self.assertEqual(r["missing"], ["duration", "aspectRatio", "fps", "audio"])
        self.assertEqual((r["suggested"]["resolution"], r["suggested"]["aspectRatio"]), ("1080p", "16:9"))
        self.assertEqual(self.run_tool(action="generate", prompt="x")["missing"][0], "resolution")
        self.assertEqual((STATE["bodies"], STATE["auth"]), ([], []))  # backend never contacted

    def test_form_keeps_long_prompt_in_data_not_directive(self):
        prompt = 'The puppy smiles. ' + '장면 🎬 </script> ' * 200
        r = self.run_tool(action="form", prompt=prompt, duration=8)
        self.assertRegex(r["show"], '^::ltx-video-form\\{id="[a-f0-9]{32}"\\}$')
        form_id = r["show"].split('"')[1]
        data = json.loads((plugin._store() / f"form-{form_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(data["values"], r["values"])
        self.assertEqual((data["values"]["prompt"], data["values"]["duration"], data["values"]["resolution"]),
                         (prompt, 8, "540p"))
        self.assertEqual(STATE["paths"], [])

    @unittest.skipUnless(importlib.util.find_spec("fastapi") and importlib.util.find_spec("httpx"),
                         "Dashboard SDK dependencies are provided by Hermes")
    def test_desktop_form_api_reads_only_existing_form_ids(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        spec = importlib.util.spec_from_file_location("ltx_form_api", Path(__file__).parents[1] / "dashboard/plugin_api.py")
        assert spec and spec.loader
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        app = FastAPI()
        app.include_router(api.router)
        r = self.run_tool(action="form", prompt="🐶" * 2500)
        form_id = r["show"].split('"')[1]
        with TestClient(app) as client:
            response = client.get(f"/forms/{form_id}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["values"], r["values"])
            self.assertEqual(client.get("/forms/last.json").status_code, 404)
            self.assertEqual(client.get(f"/forms/{'0' * 32}").status_code, 404)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow ships with Hermes' runtime, not with /usr/bin/python3")
    def test_photo_picks_the_closest_ratio_after_exif_rotation(self):
        from PIL import Image
        def photo(name, size, orientation=None):
            exif = Image.Exif()
            if orientation:
                exif[0x0112] = orientation
            path = Path(self.out, name)
            Image.new("RGB", size).save(path, exif=exif)
            return str(path)
        cases = {photo("a.jpg", (4000, 3000), 6): "4:5",  # landscape pixels, phone held upright
                 photo("b.jpg", (4000, 3000)): "4:3", photo("c.png", (1920, 1080)): "16:9",
                 photo("d.jpg", (1080, 1920)): "9:16", photo("e.jpg", (500, 520)): "1:1"}
        for path, ratio in cases.items():
            self.assertEqual(self.run_tool(action="form", prompt="x", imagePath=path)["values"]["aspectRatio"], ratio)
        named = self.run_tool(action="form", prompt="x", imagePath=photo("f.jpg", (100, 200)), aspectRatio="21:9")
        self.assertEqual(named["values"]["aspectRatio"], "21:9")  # the user's choice wins
        r = self.run_tool(action="generate", prompt="x", imagePath=photo("g.jpg", (300, 400)),
                          **{k: v for k, v in ALL.items() if k != "aspectRatio"})
        self.assertEqual((r["status"], STATE["bodies"][-1]["aspectRatio"]), ("complete", "4:5"))
        unreadable = self.run_tool(action="form", prompt="x", imagePath="/no/such.jpg")
        self.assertEqual(unreadable["values"]["aspectRatio"], "4:5")  # falls back to the last used ratio

    def test_form_keeps_old_forms_up_to_20(self):
        with tempfile.TemporaryDirectory() as home, unittest.mock.patch.dict("os.environ", {"HERMES_HOME": home}):
            for _ in range(22):
                self.run_tool(action="form", prompt="x")
            self.assertEqual(len(list(Path(home, "ltx-video").glob("form-*.json"))), 20)

    def test_form_offers_a_configured_default_outside_the_list(self):
        plugin._ctx.settings["default_resolution"] = "2160p"
        r = self.run_tool(action="form", prompt="x")
        form_id = r["show"].split('"')[1]
        data = json.loads((plugin._store() / f"form-{form_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(data["options"]["resolution"], ["540p", "720p", "1080p", "2160p"])

    def test_last_used_options_prefill_form_and_useLast_generate(self):
        self.run_tool(action="generate", prompt="x", **{**ALL, "resolution": "720p", "duration": 8, "audio": False})
        self.assertEqual(self.run_tool(action="form", prompt="y")["values"],
                         {"resolution": "720p", "duration": 8, "aspectRatio": "16:9", "fps": 24, "audio": False, "prompt": "y"})
        self.assertEqual(self.run_tool(action="generate", prompt="z", fps=48)["status"], "needs_options")  # no useLast
        self.run_tool(action="generate", prompt="z", fps=48, useLast=True)
        body = STATE["bodies"][-1]
        self.assertEqual((body["resolution"], body["duration"], body["audio"], body["fps"]), ("720p", 8, False, 48))

    def test_useLast_without_history_still_asks(self):
        self.assertEqual(self.run_tool(action="generate", prompt="x", useLast=True)["status"], "needs_options")

    def test_rejected_generate_is_not_remembered(self):
        self.run_tool(action="generate", prompt="x", **{**ALL, "resolution": "bad"})
        self.assertEqual(self.run_tool(action="form", prompt="y")["values"]["resolution"], "540p")

    def test_retake_and_extend_send_the_clip_and_move_the_result(self):
        r = self.run_tool(action="retake", videoPath=str(self.clip), startTime=1.5, duration=2, prompt="rain",
                          mode="replace_video")
        self.assertEqual(r["video_path"], str(self.out / "a.mp4"))
        self.run_tool(action="extend", videoPath=str(self.clip), duration=4)
        self.assertEqual(STATE["paths"], ["/api/retake", "/api/extend"])
        self.assertEqual(STATE["bodies"], [
            {"video_path": str(self.clip), "duration": 2.0, "prompt": "rain", "start_time": 1.5, "mode": "replace_video"},
            {"video_path": str(self.clip), "duration": 4.0, "prompt": ""}])

    def test_edit_needs_the_clip_and_its_timing_before_the_backend(self):
        self.assertIn("videoPath", self.run_tool(action="retake", videoPath="in.mp4", startTime=0, duration=2)["error"])
        r = self.run_tool(action="retake", videoPath=str(self.clip), duration=2)
        self.assertEqual((r["status"], r["missing"]), ("needs_options", ["startTime"]))
        self.assertEqual(self.run_tool(action="extend", videoPath=str(self.clip))["missing"], ["duration"])
        self.assertEqual((STATE["bodies"], STATE["auth"]), ([], []))

    def test_cq_frame_length_rounds_down_to_valid_latent_length(self):
        cq = importlib.util.spec_from_file_location('cq_runner', Path(__file__).parents[1] / 'cq_runner.py')
        assert cq is not None and cq.loader is not None
        runner = importlib.util.module_from_spec(cq)
        cq.loader.exec_module(runner)
        self.assertEqual([runner.frame_length(n) for n in (9, 57, 60, 300)], [9, 57, 57, 297])
        for invalid in (8, 301):
            with self.assertRaises(ValueError):
                runner.frame_length(invalid)

    def test_cq_motion_validates_inputs_without_starting_a_process(self):
        ref = self.clip.with_suffix('.png')
        ref.write_bytes(b'png')
        args = dict(videoPath=str(self.clip), referenceImagePath=str(ref), prompt='dancer', outputDir=str(self.out))
        self.assertIn('cq_motion', plugin.SCHEMA['parameters']['properties']['action']['enum'])
        with unittest.mock.patch.object(plugin.subprocess, 'Popen') as launch:
            for key in ('videoPath', 'referenceImagePath', 'prompt', 'outputDir'):
                result = self.run_tool(action='cq_motion', **{**args, key: ''})
                self.assertIn(key, result['error'])
            launch.assert_not_called()

    def test_cq_motion_starts_worker_and_cq_status_reads_its_result(self):
        ref = self.clip.with_suffix('.png')
        ref.write_bytes(b'png')
        with unittest.mock.patch.object(plugin.subprocess, 'Popen') as launch:
            launch.return_value.pid = 123456
            r = self.run_tool(action='cq_motion', videoPath=str(self.clip), referenceImagePath=str(ref),
                              prompt='dancer', outputDir=str(self.out))
        self.assertEqual(r['status'], 'running')
        self.assertRegex(r['jobId'], r'^[a-f0-9]{32}$')
        self.assertEqual(launch.call_count, 1)
        job = plugin._store() / ('cq-' + r['jobId'] + '.json')
        self.assertTrue(job.is_file())
        self.assertEqual(self.run_tool(action='cq_status', jobId=r['jobId'])['status'], 'running')
        output = self.out / 'done.mp4'
        output.write_bytes(b'video')
        job.write_text(json.dumps({'status': 'complete', 'video_path': str(output)}))
        status = self.run_tool(action='cq_status', jobId=r['jobId'])
        self.assertEqual(status['media'], 'MEDIA:' + str(output))
        output.unlink()
        self.assertEqual(self.run_tool(action='cq_status', jobId=r['jobId'])['status'], 'error')
        self.assertIn('error', self.run_tool(action='cq_status', jobId='../last'))

    def test_wan_motion_uses_its_own_worker_and_status(self):
        ref = self.clip.with_suffix('.png')
        ref.write_bytes(b'png')
        args = dict(videoPath=str(self.clip), referenceImagePath=str(ref), prompt='dancer', outputDir=str(self.out))
        with unittest.mock.patch.object(plugin.subprocess, 'Popen') as launch:
            self.assertIn('videoPath', self.run_tool(action='wan_motion', **{**args, 'videoPath': ''})['error'])
            launch.assert_not_called()
            r = self.run_tool(action='wan_motion', **args)
        self.assertEqual(r['status'], 'running')
        cmd = launch.call_args.args[0]
        self.assertEqual(Path(cmd[-2]).name, 'wan_runner.py')
        state = Path(cmd[-1])
        self.assertEqual(state.name, f"wan-{r['jobId']}.json")
        self.assertIn('error', self.run_tool(action='cq_status', jobId=r['jobId']))
        self.assertIn('error', self.run_tool(action='wan_status', jobId='../last'))
        self.assertEqual(self.run_tool(action='wan_status', jobId=r['jobId'])['status'], 'running')
        output = self.out / 'wan.mp4'
        output.write_bytes(b'video')
        state.write_text(json.dumps({'status': 'complete', 'video_path': str(output)}))
        self.assertEqual(self.run_tool(action='wan_status', jobId=r['jobId'])['media'], 'MEDIA:' + str(output))
        self.assertEqual(STATE['paths'], [])

    def test_motion_transfer_forces_pose_and_moves_result(self):
        ref = self.clip.with_suffix(".png")
        ref.write_bytes(b"png")
        self.assertIn("motion_transfer", plugin.SCHEMA["parameters"]["properties"]["action"]["enum"])
        r = self.run_tool(action="motion_transfer", videoPath=str(self.clip), referenceImagePath=str(ref),
                          prompt="a robot dancing", loraId="day-to-night", controlValues={"control_type": "depth"})
        self.assertEqual(r["video_path"], str(self.out / "a.mp4"))
        self.assertEqual(STATE["paths"], ["/api/ic-lora/generate"])
        self.assertEqual(STATE["bodies"], [{
            "ic_lora_id": "video-guide", "input_path": str(self.clip), "prompt": "a robot dancing",
            "conditioning_type": "canny", "control_values": {"control_type": "pose"},
            "images": [{"path": str(ref), "frame": 0, "strength": 1.0}]}])
        self.assertTrue((self.out / "a.mp4").is_file())

    def test_motion_transfer_requires_both_inputs_and_prompt_before_backend(self):
        ref = self.clip.with_suffix(".png")
        ref.write_bytes(b"png")
        valid = dict(videoPath=str(self.clip), referenceImagePath=str(ref), prompt="a robot dancing")
        for key, invalid in (("videoPath", "clip.mp4"), ("referenceImagePath", None), ("prompt", " ")):
            with self.subTest(key=key):
                r = self.run_tool(action="motion_transfer", **{**valid, key: invalid})
                self.assertIn(key, r["error"])
        self.assertEqual((STATE["paths"], STATE["auth"]), ([], []))

    def test_ic_lora_request(self):
        ref = Path(self.tmp.name, "ref.png")
        ref.write_bytes(b"png")
        self.run_tool(action="ic_lora", videoPath=str(self.clip), loraId="video-guide", prompt="a robot dancing",
                      controlValues={"control_type": "depth"}, referenceImagePath=str(ref))
        self.assertEqual(STATE["paths"], ["/api/ic-lora/generate"])
        self.assertEqual(STATE["bodies"][0], {
            "ic_lora_id": "video-guide", "input_path": str(self.clip), "prompt": "a robot dancing",
            "conditioning_type": "canny", "control_values": {"control_type": "depth"},
            "images": [{"path": str(ref), "frame": 0, "strength": 1.0}]})
        self.assertIn("loraId", self.run_tool(action="ic_lora", videoPath=str(self.clip))["error"])

    def test_loras_lists_the_catalog_and_one_entry_in_full(self):
        self.assertEqual([i["id"] for i in self.run_tool(action="loras")["ic_loras"]], ["day-to-night", "video-guide"])
        self.assertEqual(self.run_tool(action="loras", loraId="video-guide")["instructions"], [])
        self.assertIn("known", self.run_tool(action="loras", loraId="nope"))

    def test_ungated_download_goes_through_the_backend(self):
        self.assertEqual(self.run_tool(action="download", loraId="video-guide"),
                         {"loraId": "video-guide", "status": "complete", "progress": 100.0, "error": None})
        self.assertEqual(STATE["bodies"], [{"ic_lora_id": "video-guide", "variant_id": "ltx-2.3__vg"}])

    def test_gated_download_fetches_the_ltx_2_5_variant_itself(self):
        calls = []

        def fetch(repo, filename, dest, state):
            calls.append((repo, filename, dest))
            dest.parent.mkdir(parents=True)
            dest.write_bytes(b"lora")

        with unittest.mock.patch.object(plugin, "_hf_fetch", fetch):
            r = self.run_tool(action="download", loraId="day-to-night")
        self.assertEqual(r, {"loraId": "day-to-night", "status": "complete"})
        self.assertEqual(calls, [("Lightricks/D25", "d25.safetensors",
                                  Path(STATE["models"], "ic-loras", "day-to-night", "d25.safetensors"))])
        self.assertEqual(self.run_tool(action="download", loraId="day-to-night")["status"], "complete")  # already there

    def test_gated_download_without_license_names_the_repo(self):
        err = plugin.urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
        state = {"error": None}
        with unittest.mock.patch.object(plugin.urllib.request, "urlopen", side_effect=err), \
                unittest.mock.patch.dict("os.environ", {"HF_TOKEN": "t"}):
            plugin._hf_fetch("Lightricks/D25", "d25.safetensors", Path(STATE["models"], "x", "d25.safetensors"), state)
        self.assertIn("https://huggingface.co/Lightricks/D25", state["error"])


if __name__ == "__main__":
    unittest.main()
