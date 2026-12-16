"""3.2.2: rigid eyeball shape keys and API proxy fallback (pure Python + NumPy)."""
import json
import math
import os
import sys
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
import eye_shapes as es  # noqa: E402


def _sphere(c, r, n=400):
    rng = np.random.RandomState(1)
    v = rng.normal(size=(n, 3))
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    return c + r * v


class EyeShapeTests(unittest.TestCase):
    def setUp(self):
        self.c = np.array([0.044, -0.054, 1.73])
        self.r = 0.012
        self.B = _sphere(self.c, self.r)

    def test_far_pivot_gaze_becomes_rotation_in_place(self):
        # Gaze rotated about a pivot at the floor: a 28 deg turn moves the globe ~0.8 m.
        far = np.array([0.0, 0.0, 0.0])
        R = es.rotation_matrix(np.cross([0, -1, 0], [1, 0, 0]), math.radians(28))
        bad = far + (self.B - far) @ R.T
        out, rep = es.sanitize_eyeball_keys(self.B, {"eyeLookOutLeft": bad}, "L", -1.0)
        k = out["eyeLookOutLeft"]
        c2, r2 = es.fit_sphere_center(k)
        self.assertLess(np.linalg.norm(c2 - self.c), 1e-6)
        self.assertAlmostEqual(r2, self.r, places=6)
        # The pupil (front pole) turns outward (+X for the left eye).
        front = self.c + np.array([0, -self.r, 0])
        idx = int(np.argmin(np.linalg.norm(self.B - front, axis=1)))
        self.assertGreater(k[idx, 0], self.B[idx, 0])

    def test_sane_baked_gaze_angle_is_kept(self):
        R = es.rotation_matrix(np.cross([0, -1, 0], [0, 0, 1]), math.radians(18))
        good = self.c + (self.B - self.c) @ R.T
        out, rep = es.sanitize_eyeball_keys(self.B, {"eyeLookUpLeft": good}, "L", -1.0)
        self.assertEqual(rep["kept_gaze"], 1)
        self.assertLess(np.abs(out["eyeLookUpLeft"] - good).max(), 1e-9)

    def test_non_gaze_and_other_eye_keys_leave_globe_at_rest(self):
        moved = self.B + np.array([0.0, -0.01, 0.004])
        keys = {"browDownLeft": moved, "eyeWideLeft": moved, "jawOpen": moved, "eyeLookInRight": moved,
                "eyeBlinkLeft": self.B.copy()}
        out, rep = es.sanitize_eyeball_keys(self.B, keys, "L", -1.0)
        for k in keys:
            self.assertLess(np.abs(out[k] - self.B).max(), 1e-12)
        self.assertEqual(rep["neutralized"], 4)

    def test_right_eye_directions(self):
        out, _ = es.sanitize_eyeball_keys(self.B, {"eyeLookInRight": self.B + 5.0}, "R", -1.0)
        front = self.c + np.array([0, -self.r, 0])
        idx = int(np.argmin(np.linalg.norm(self.B - front, axis=1)))
        # Right eye (at -X) looking in turns toward +X.
        self.assertGreater(out["eyeLookInRight"][idx, 0], self.B[idx, 0])


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = json.dumps({"model": "deepseek-chat", "choices": [{"message": {"content": "{\"ok\":true}"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class ProxyFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        import importlib
        import types
        pkg = types.ModuleType("afp_core_pkg")
        pkg.__path__ = [os.path.join(HERE, "..", "core")]
        sys.modules.setdefault("afp_core_pkg", pkg)
        cls.ap = importlib.import_module("afp_core_pkg.ai_planner")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def _with_env(self, **env):
        old = {k: os.environ.get(k) for k in env}
        os.environ.update({k: v for k, v in env.items() if v is not None})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
        return old

    def _restore(self, old):
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_dead_system_proxy_falls_back_to_direct(self):
        # Port 9 on localhost refuses connections, like a closed Clash/V2Ray system proxy.
        old = self._with_env(http_proxy="http://127.0.0.1:9", https_proxy="http://127.0.0.1:9",
                             no_proxy="example.invalid", NO_PROXY="example.invalid")
        try:
            ok, msg = self.ap.test_api_connection("sk-test", base_url="http://127.0.0.1:%d" % self.port)
        finally:
            self._restore(old)
        self.assertTrue(ok, msg)
        self.assertIn("直连", msg)

    def test_refused_without_proxy_is_explained(self):
        old = self._with_env(http_proxy=None, https_proxy=None, HTTP_PROXY=None, HTTPS_PROXY=None)
        try:
            ok, msg = self.ap.test_api_connection("sk-test", base_url="http://127.0.0.1:9", timeout=3)
        finally:
            self._restore(old)
        self.assertFalse(ok)
        self.assertIn("拒绝连接", msg)


if __name__ == "__main__":
    unittest.main()
