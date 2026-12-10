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

STATE = {"delay": 0, "bodies": [], "auth": []}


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
        self._send(200, {"status": "complete", "phase": "done", "progress": 100, "result": "/tmp/b.mp4"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        STATE["bodies"].append(body)
        if body.get("resolution") == "bad":
            return self._send(422, {"detail": "resolution invalid"})
        time.sleep(STATE["delay"])
        self._send(200, {"status": "complete", "video_path": "/tmp/a.mp4"})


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
        STATE.update(delay=0, bodies=[], auth=[])
        home = tempfile.TemporaryDirectory()  # last.json must not leak between tests or into ~/.hermes
        self.addCleanup(home.cleanup)
        patcher = unittest.mock.patch.dict("os.environ", {"HERMES_HOME": home.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        plugin._ctx = Ctx(url=f"http://127.0.0.1:{self.server.server_port}", token_file=str(self.token), wait_s=2)

    def run_tool(self, **args):
        return json.loads(plugin._handler(args))

    def test_generate_complete_sends_defaults_and_token(self):
        r = self.run_tool(action="generate", prompt="a cat", duration=3, fps=None)
        self.assertEqual(r, {"status": "complete", "video_path": "/tmp/a.mp4", "media": "MEDIA:/tmp/a.mp4"})
        self.assertEqual(STATE["bodies"], [{"resolution": "540p", "audio": True, "prompt": "a cat", "duration": 3,
                                            "aspectRatio": "16:9", "fps": 24}])
        self.assertTrue(all(a == "Bearer secret" for a in STATE["auth"]))

    def test_generate_timeout_returns_running_then_status_completes(self):
        STATE["delay"] = 3
        self.assertEqual(self.run_tool(action="generate", prompt="x")["status"], "running")
        self.assertEqual(self.run_tool(action="status")["video_path"], "/tmp/b.mp4")

    def test_backend_error_is_reported(self):
        r = self.run_tool(action="generate", prompt="x", resolution="bad")
        self.assertEqual(r["error"], "HTTP 422")
        self.assertIn("resolution invalid", r["detail"])

    def test_prompt_required(self):
        self.assertIn("required", self.run_tool(action="generate")["error"])

    def test_down_backend_without_script(self):
        plugin._ctx = Ctx(url="http://127.0.0.1:1", token_file=str(self.token))
        self.assertIn("backend_script is not set", self.run_tool(action="generate", prompt="x")["error"])
        self.assertEqual(self.run_tool(action="status"), {"status": "backend_down"})

    def test_missing_token_file(self):
        plugin._ctx = Ctx(url=plugin._ctx.settings["url"], token_file="/nonexistent/token")
        self.assertIn("backend_script is not set", self.run_tool(action="generate", prompt="x")["error"])

    def test_script_runs_without_hermes_pythonpath(self):
        script = Path(self.tmp.name, "backend.sh")
        script.write_text('#!/bin/sh\necho "$1 PP=${PYTHONPATH:-none}"\n')
        script.chmod(0o755)
        plugin._ctx.settings["backend_script"] = str(script)
        with unittest.mock.patch.dict("os.environ", {"PYTHONPATH": "/hermes/site-packages"}):
            self.assertEqual(self.run_tool(action="stop")["log"], "stop PP=none\n")

    def test_settings_defaults_apply_to_generate(self):
        plugin._ctx.settings.update(default_resolution="720p", default_audio=False)
        self.run_tool(action="generate", prompt="x", fps=48)
        body = STATE["bodies"][0]
        self.assertEqual((body["resolution"], body["audio"], body["fps"], body["duration"]), ("720p", False, 48, 5))

    def test_form_prefills_defaults_and_named_options(self):
        with tempfile.TemporaryDirectory() as home, unittest.mock.patch.dict("os.environ", {"HERMES_HOME": home}):
            r = self.run_tool(action="form", prompt="a </script> cat", duration=8)
            html = Path(r["path"]).read_text(encoding="utf-8")
        self.assertEqual(r["show"], f'::preview{{file="{r["path"]}"}}')
        self.assertEqual((r["values"]["duration"], r["values"]["resolution"]), (8, "540p"))
        self.assertIn("window.hermes.send(\"ltx-video generate \"", html)
        self.assertNotIn("__DATA__", html)
        self.assertNotIn("a </script> cat", html)  # would close the inline script

    def test_form_keeps_old_forms_up_to_20(self):
        with tempfile.TemporaryDirectory() as home, unittest.mock.patch.dict("os.environ", {"HERMES_HOME": home}):
            for _ in range(22):
                self.run_tool(action="form", prompt="x")
            self.assertEqual(len(list(Path(home, "ltx-video").glob("form-*.html"))), 20)

    def test_form_offers_a_configured_default_outside_the_list(self):
        plugin._ctx.settings["default_resolution"] = "2160p"
        with tempfile.TemporaryDirectory() as home, unittest.mock.patch.dict("os.environ", {"HERMES_HOME": home}):
            html = Path(self.run_tool(action="form", prompt="x")["path"]).read_text(encoding="utf-8")
        self.assertIn('"540p", "720p", "1080p", "2160p"', html)

    def test_last_used_options_prefill_form_and_next_generate(self):
        self.run_tool(action="generate", prompt="x", resolution="720p", duration=8, audio=False)
        self.assertEqual(self.run_tool(action="form", prompt="y")["values"],
                         {"resolution": "720p", "duration": 8, "aspectRatio": "16:9", "fps": 24, "audio": False, "prompt": "y"})
        self.run_tool(action="generate", prompt="z", fps=48)
        body = STATE["bodies"][-1]
        self.assertEqual((body["resolution"], body["duration"], body["audio"], body["fps"]), ("720p", 8, False, 48))

    def test_rejected_generate_is_not_remembered(self):
        self.run_tool(action="generate", prompt="x", resolution="bad")
        self.assertEqual(self.run_tool(action="form", prompt="y")["values"]["resolution"], "540p")


if __name__ == "__main__":
    unittest.main()
