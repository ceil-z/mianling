"""3.2.3: spherical eyelid blink and jawOpen tear detection (pure NumPy)."""
import math
import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
import eyelid_blink as eb  # noqa: E402
import jaw_geometry as jg  # noqa: E402

C = np.array([0.044, -0.054, 1.73])
R = 0.012
FWD = -1.0


def _lid_points():
    """Synthetic eyelid shell 1.05 R around the globe, aperture +-35 deg wide, -18..+22 deg."""
    pts, kind = [], []
    for az in np.linspace(-1.2, 1.2, 25):          # lateral angle
        for el in np.linspace(-0.9, 1.1, 41):      # elevation
            x = math.sin(az)
            f = math.cos(az) * math.cos(el)
            z = math.cos(az) * math.sin(el)
            p = C + 1.05 * R * np.array([x, FWD * f, z])
            up = math.radians(22) * math.cos(az * 1.2)
            lo = -math.radians(18) * math.cos(az * 1.2)
            if lo < el < up and abs(az) < 1.0:
                continue                           # aperture (no lid skin)
            pts.append(p)
            # 1 / -1: first rows of lid skin next to the upper / lower margin (lash band)
            kind.append(1 if up <= el < up + 0.10 else (-1 if lo - 0.10 < el <= lo else 0))
    return np.array(pts), np.array(kind)


def _contour():
    pts = []
    for az in np.linspace(-1.0, 1.0, 15):
        up = math.radians(22) * math.cos(az * 1.2)
        pts.append(C + 1.05 * R * np.array([math.sin(az), FWD * math.cos(az) * math.cos(up), math.cos(az) * math.sin(up)]))
    for az in np.linspace(1.0, -1.0, 15)[1:-1]:
        lo = -math.radians(18) * math.cos(az * 1.2)
        pts.append(C + 1.05 * R * np.array([math.sin(az), FWD * math.cos(az) * math.cos(lo), math.cos(az) * math.sin(lo)]))
    return np.array(pts)


class BlinkTests(unittest.TestCase):
    def setUp(self):
        self.P, self.kind = _lid_points()
        self.closed, self.half, self.sup, self.info = eb.spherical_blink(self.P, C, R, FWD, _contour())

    def test_margins_meet_when_closed(self):
        # nearest margin vertices of both lids end up close together
        up = np.flatnonzero(self.kind == 1)
        lo = np.flatnonzero(self.kind == -1)
        U = self.closed[up]
        mid = np.abs(U[:, 0] - C[0]) < 0.6 * R
        L = self.closed[lo]
        d = np.sqrt(((U[mid][:, None, :] - L[None]) ** 2).sum(-1)).min(1)
        self.assertLess(float(np.median(d)), 0.25 * R)

    def test_lids_stay_outside_globe(self):
        for Q in (self.closed, self.half):
            moved = np.linalg.norm(Q - self.P, axis=1) > 1e-9
            self.assertTrue(moved.any())
            dist = np.linalg.norm(Q[moved] - C, axis=1)
            self.assertGreater(float(dist.min()), 1.0 * R)

    def test_far_points_untouched_and_support_bounded(self):
        far = C + np.array([[0.0, FWD * 0.03, 0.05], [0.06, FWD * 0.01, 0.0]])
        closed, half, sup, _ = eb.spherical_blink(far, C, R, FWD, _contour())
        self.assertLess(np.abs(closed - far).max(), 1e-12)
        self.assertTrue((self.sup >= 0).all() and (self.sup <= 1).all())

    def test_radial_cutoff_protects_brow_band(self):
        # 3.2.8: points beyond ~1.8 eye radii above the globe (brow / forehead band) must
        # get zero procedural support and zero closed displacement.
        brow = C + R * np.array([[0.1, FWD * 0.3, 1.88], [-0.3, FWD * 0.5, 1.82], [0.2, FWD * 0.2, 1.95]])
        closed, half, sup, _ = eb.spherical_blink(brow, C, R, FWD, _contour())
        self.assertLess(np.abs(closed - brow).max(), 1e-12)
        self.assertLess(float(sup.max()), 1e-9)

    def test_upper_lid_closes_in_front_of_lower(self):
        # 3.2.8: upper and lower margins overlap with a small depth separation so they do
        # not z-fight into a jagged seam when closed.
        up = np.flatnonzero((self.kind == 1) & (np.abs(self.P[:, 0] - C[0]) < 0.35 * R))
        lo = np.flatnonzero((self.kind == -1) & (np.abs(self.P[:, 0] - C[0]) < 0.35 * R))
        ru = np.linalg.norm(self.closed[up] - C, axis=1)
        rl = np.linalg.norm(self.closed[lo] - C, axis=1)
        self.assertGreater(float(np.median(ru)), float(np.median(rl)) + 0.02 * R)

    def test_lash_band_moves_rigidly(self):
        # Points just above the upper margin travel (almost) the same angle as the margin.
        up = self.kind == 1
        d_up = np.linalg.norm(self.closed[up] - self.P[up], axis=1)
        centre = np.abs(self.P[up][:, 0] - C[0]) < 0.3 * R
        self.assertGreater(float(d_up[centre].min()), 0.5 * float(d_up[centre].max()))


class JawDamageTests(unittest.TestCase):
    def test_flip_and_stretch_detected(self):
        p0 = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], float)
        faces = [[0, 1, 2], [1, 3, 2]]
        ok = jg.deformation_damage(p0, p0 * 1.1, faces, [0, 1, 2, 3])
        self.assertEqual(ok["flipped"], 0)
        bad = p0.copy()
        bad[3] = [-0.5, -0.5, 0]  # folds the second triangle over
        dmg = jg.deformation_damage(p0, bad, faces, [3])
        self.assertGreaterEqual(dmg["flipped"], 1)
        far = p0.copy()
        far[3] = [5, 5, 0]
        self.assertGreater(jg.deformation_damage(p0, far, faces, [3])["max_stretch"], 3.0)


if __name__ == "__main__":
    unittest.main()
