"""3.2.0 texture-guided realistic face detection (pure NumPy, no Blender required).

Builds a synthetic flat "sealed" face with painted sclera/iris/lash lines and painted
lips, rasterizes it through the same front projection used inside Blender and checks
the measured eye apertures, irises, lip line and eyeball fit.
"""
import math
import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
import face_projection as fp  # noqa: E402
import model_adaptation as ma  # noqa: E402

SKIN = np.array([0.86, 0.68, 0.60])
X0, X1, Z0, Z1 = -0.10, 0.10, 1.60, 1.80
EYES = {"L": (0.040, 1.730), "R": (-0.040, 1.730)}
EYE_HW, EYE_HH, IRIS_R = 0.017, 0.0065, 0.0068
MOUTH_Z, MOUTH_HW = 1.655, 0.025


def _paint(res=768):
    tex = np.ones((res, res, 3)) * SKIN
    # world coordinate of each texel (Blender row order: row 0 = v 0 = bottom = Z0)
    u = (np.arange(res) + 0.5) / res
    X = X0 + u[None, :] * (X1 - X0)
    Z = Z0 + u[:, None] * (Z1 - Z0)
    X = np.broadcast_to(X, (res, res))
    Z = np.broadcast_to(Z, (res, res))
    for side, (ex, ez) in EYES.items():
        t = (X - ex) / EYE_HW
        inside = np.abs(t) < 1
        top = ez + EYE_HH * np.sqrt(np.clip(1 - t * t, 0, 1)) ** 0.8
        bot = ez - 0.75 * EYE_HH * np.sqrt(np.clip(1 - t * t, 0, 1))
        opening = inside & (Z <= top) & (Z >= bot)
        tex[opening] = [0.86, 0.84, 0.85]                       # sclera
        iris = opening & ((X - ex) ** 2 + (Z - ez) ** 2 < IRIS_R ** 2)
        tex[iris] = [0.30, 0.18, 0.10]                           # brown iris
        tex[iris & ((X - ex) ** 2 + (Z - ez) ** 2 < (0.45 * IRIS_R) ** 2)] = [0.03, 0.02, 0.02]
        lash = inside & (Z > top) & (Z < top + 0.0015)
        tex[lash] = [0.08, 0.05, 0.04]                           # painted lash line
    lips = (np.abs(X) < MOUTH_HW * np.sqrt(np.clip(1 - ((Z - MOUTH_Z) / 0.011) ** 2, 0, 1)) + 1e-9) & (np.abs(Z - MOUTH_Z) < 0.011)
    tex[lips] = [0.82, 0.45, 0.45]
    tex[lips & (np.abs(Z - MOUTH_Z) < 0.0006)] = [0.45, 0.20, 0.22]
    return tex


def _plane(n=80):
    xs = np.linspace(X0, X1, n)
    zs = np.linspace(Z0, Z1, n)
    V = np.array([[x, -0.08 + 0.0 * x, z] for z in zs for x in xs])
    tris, uvs = [], []
    for j in range(n - 1):
        for i in range(n - 1):
            a, b, c, d = j * n + i, j * n + i + 1, (j + 1) * n + i + 1, (j + 1) * n + i
            for t in ((a, b, c), (a, c, d)):
                tris.append(t)
                uvs.append([((V[k, 0] - X0) / (X1 - X0), (V[k, 2] - Z0) / (Z1 - Z0)) for k in t])
    return V, np.array(tris), np.array(uvs)


class FaceProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        V, T, U = _plane()
        ras = fp.rasterize_front(V, T, U, _paint(), -1.0, (X0, X1, Z0, Z1), 0.0004)
        cls.img = fp.FrontImage(ras)
        cls.skin = fp.estimate_skin_rgb(cls.img, (-0.05, 0.05, 1.66, 1.72))

    def test_coincident_ratio_detects_uv_seam_splits(self):
        pts = np.random.RandomState(0).rand(200, 3)
        self.assertEqual(fp.coincident_vertex_ratio(pts, 1e-6), 0.0)
        dup = np.vstack([pts, pts[:50]])
        self.assertAlmostEqual(fp.coincident_vertex_ratio(dup, 1e-6), 100 / 250.0)

    def test_polygon_helpers(self):
        sq = [(0, 0), (1, 0), (1, 1), (0, 1)]
        ins = fp.point_in_polygon(np.array([0.5, 1.5, 0.2]), np.array([0.5, 0.5, 0.9]), sq)
        self.assertEqual(ins.tolist(), [True, False, True])
        x, z, d = fp.closest_point_on_polyline((0.5, -0.3), sq)
        self.assertAlmostEqual(x, 0.5)
        self.assertAlmostEqual(z, 0.0)
        self.assertAlmostEqual(d, 0.3)

    def test_rasterizer_depth_and_skin(self):
        self.assertTrue(self.img.valid.mean() > 0.95)
        self.assertAlmostEqual(self.img.depth_at(0.0, 1.70), 0.08, places=5)
        self.assertLess(np.abs(self.skin - SKIN).max(), 0.03)

    def test_painted_eyes(self):
        eyes = fp.detect_painted_eyes(self.img, self.skin, 0.0, (-0.09, 0.09, 1.70, 1.77))
        self.assertIn("L", eyes)
        self.assertIn("R", eyes)
        self.assertGreater(eyes["confidence"], 0.35)
        for side, (ex, ez) in EYES.items():
            e = eyes[side]
            self.assertLess(abs(0.5 * (e["x_min"] + e["x_max"]) - ex), 0.0025)
            self.assertLess(abs(e["width"] - 2 * EYE_HW), 0.004)
            self.assertIsNotNone(e["iris"])
            self.assertLess(abs(e["iris"]["center_x"] - ex), 0.0015)
            self.assertLess(abs(e["iris"]["diameter"] - 2 * IRIS_R), 0.0025)
            # Painted sclera/iris must end up inside the aperture contour (never left on a lid).
            poly = e["contour"]
            for px_, pz_ in ((ex - 0.85 * EYE_HW, ez), (ex + 0.85 * EYE_HW, ez), (ex, ez + 0.6 * EYE_HH)):
                self.assertTrue(fp.point_in_polygon(np.array([px_]), np.array([pz_]), poly)[0])
            # The lash line stays outside (above) the aperture.
            self.assertFalse(fp.point_in_polygon(np.array([ex]), np.array([ez + EYE_HH + 0.0012]), poly)[0])
            medial = e["medial_canthus"][0]
            self.assertLess(abs(medial), abs(e["lateral_canthus"][0]))

    def test_painted_mouth(self):
        m = fp.detect_painted_mouth(self.img, self.skin, 0.0, (-0.05, 0.05, 1.63, 1.68))
        self.assertTrue(m)
        self.assertGreater(m["confidence"], 0.4)
        self.assertLess(abs(m["center_z"] - MOUTH_Z), 0.0012)
        self.assertLess(abs(m["corner_L"][0] - MOUTH_HW), 0.006)
        self.assertLess(abs(m["corner_R"][0] + MOUTH_HW), 0.006)

    def test_no_eyes_on_plain_skin(self):
        V, T, U = _plane(20)
        tex = np.ones((64, 64, 3)) * SKIN
        img = fp.FrontImage(fp.rasterize_front(V, T, U, tex, -1.0, (X0, X1, Z0, Z1), 0.001))
        self.assertEqual(fp.detect_painted_eyes(img, SKIN, 0.0, (-0.09, 0.09, 1.70, 1.77)), {})
        self.assertEqual(fp.detect_painted_mouth(img, SKIN, 0.0, (-0.05, 0.05, 1.63, 1.68)), {})

    def test_eyeball_fit_rests_on_lid_margins(self):
        c = np.array([0.04, -0.05, 1.73])
        r = 0.012
        ang = np.linspace(0, 2 * math.pi, 24, endpoint=False)
        rim = []
        for a in ang:
            dx, dz = 0.85 * r * math.cos(a), 0.45 * r * math.sin(a)
            dy = -math.sqrt(r * r - dx * dx - dz * dz)  # front (-Y) surface of the globe
            rim.append([c[0] + dx, c[1] + dy, c[2] + dz])
        ctr, info = fp.fit_eyeball_behind_aperture(np.array(rim), c[0], c[2], r, -1.0, clearance=0.0)
        self.assertLess(np.abs(ctr - c).max(), 2e-4)
        # A painted surface behind the rim tucks the cornea back instead of poking through.
        ctr2, info2 = fp.fit_eyeball_behind_aperture(np.array(rim), c[0], c[2], r, -1.0,
                                                     clearance=0.0, interior_front=(-c[1]) + 0.8 * r)
        self.assertGreater(ctr2[1], ctr[1])
        self.assertIn("tucked", info2)

    def test_style_override(self):
        a = {"is_stylized_proportions": True}
        self.assertEqual(ma.apply_style_override(a, "AUTO", "写实真人少年"), "realistic")
        self.assertFalse(a["is_stylized_proportions"])
        b = {"is_stylized_proportions": False}
        self.assertEqual(ma.apply_style_override(b, "STYLIZED", ""), "stylized")
        c = {"is_stylized_proportions": False, "style_class": "realistic"}
        self.assertEqual(ma.apply_style_override(c, "AUTO", ""), "realistic")


if __name__ == "__main__":
    unittest.main()
