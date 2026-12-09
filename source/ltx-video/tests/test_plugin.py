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
        plugin._ctx = Ctx(url=f"http://127.0.0.1:{self.server.server_port}", token_file=str(self.token), wait_s=2)

    def run_tool(self, **args):
        return json.loads(plugin._handler(args))

    def test_generate_complete_sends_defaults_and_token(self):
        r = self.run_tool(action="generate", prompt="a cat", duration=3, fps=None)
        self.assertEqual(r, {"status": "complete", "video_path": "/tmp/a.mp4", "media": "MEDIA:/tmp/a.mp4"})
        self.assertEqual(STATE["bodies"], [{"resolution": "540p", "audio": True, "prompt": "a cat", "duration": 3}])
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


if __name__ == "__main__":
    unittest.main()
