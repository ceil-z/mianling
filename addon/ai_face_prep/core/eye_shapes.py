"""Rigid eyeball shape keys (pure NumPy, no bpy).

A real eyeball never translates or deforms: gaze keys (eyeLookUp/Down/In/Out of its own
side) are pure rotations about the globe centre and every other expression leaves it at rest.
Baked keys that violate this (eyeballs leaving the socket during eyeLook / browDown /
eyeWide / jawOpen, as seen when the face-rig eye bone pivot or object matrices are off)
are rebuilt here. A baked gaze rotation that is sane is kept (only its translation is
removed); otherwise an anatomical default angle is used.
"""

from __future__ import annotations

import math
from typing import Dict, Tuple

import numpy as np

REVISION = "3.2.2"

# Default gaze angles (degrees) when a baked rotation is unusable.
DEFAULT_GAZE_DEG = {"eyeLookUp": 22.0, "eyeLookDown": 25.0, "eyeLookIn": 28.0, "eyeLookOut": 28.0}


def fit_sphere_center(points: np.ndarray) -> Tuple[np.ndarray, float]:
    P = np.asarray(points, dtype=np.float64)
    A = np.hstack([2.0 * P, np.ones((len(P), 1))])
    b = (P * P).sum(1)
    sol = np.linalg.lstsq(A, b, rcond=None)[0]
    c = sol[:3]
    r = math.sqrt(max(float(sol[3] + c @ c), 1e-12))
    return c, r


def rotation_matrix(axis: np.ndarray, angle: float) -> np.ndarray:
    a = np.asarray(axis, dtype=np.float64)
    n = np.linalg.norm(a)
    if n < 1e-12 or abs(angle) < 1e-12:
        return np.eye(3)
    x, y, z = a / n
    c, s = math.cos(angle), math.sin(angle)
    t = 1.0 - c
    return np.array([[t * x * x + c, t * x * y - s * z, t * x * z + s * y],
                     [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
                     [t * x * z - s * y, t * y * z + s * x, t * z * z + c]])


def kabsch(P: np.ndarray, Q: np.ndarray) -> Tuple[np.ndarray, float]:
    """Best rotation R (about the origin) with Q ~ R @ P, and the RMS residual."""
    H = P.T @ Q
    U, _, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T)) or 1.0
    D = np.diag([1.0, 1.0, d])
    R = Vt.T @ D @ U.T
    res = Q - P @ R.T
    return R, float(np.sqrt((res * res).sum(1).mean()))


def gaze_direction(key_name: str, side: str, forward_sign: float):
    """Expected world look direction for a gaze key on this eye, or None if not a gaze key
    of this eye (the other eye's keys and all non-gaze keys must not move this globe)."""
    word = "Left" if side == "L" else "Right"
    if not key_name.endswith(word):
        return None, None
    base = key_name[: -len(word)]
    if base not in DEFAULT_GAZE_DEG:
        return None, None
    lateral = 1.0 if side == "L" else -1.0  # character's left eye sits at +X
    dirs = {
        "eyeLookUp": (0.0, 0.0, 1.0),
        "eyeLookDown": (0.0, 0.0, -1.0),
        "eyeLookOut": (lateral, 0.0, 0.0),
        "eyeLookIn": (-lateral, 0.0, 0.0),
    }
    return base, np.array(dirs[base], dtype=np.float64)


def sanitize_eyeball_keys(basis_w: np.ndarray, keys_w: Dict[str, np.ndarray], side: str,
                          forward_sign: float) -> Tuple[Dict[str, np.ndarray], Dict[str, object]]:
    """Return rigid versions of all baked keys of one eyeball (world coordinates)."""
    B = np.asarray(basis_w, dtype=np.float64)
    c, r = fit_sphere_center(B)
    fwd = np.array([0.0, float(forward_sign), 0.0])
    out: Dict[str, np.ndarray] = {}
    report = {"center": c.tolist(), "radius": r, "rebuilt_gaze": 0, "kept_gaze": 0,
              "neutralized": 0, "max_removed_offset": 0.0}
    P0 = B - c
    for name, K in keys_w.items():
        K = np.asarray(K, dtype=np.float64)
        offset = float(np.abs(K - B).max()) if len(K) else 0.0
        base, look = gaze_direction(name, side, forward_sign)
        if look is None:
            if offset > 1e-7:
                report["neutralized"] += 1
                report["max_removed_offset"] = max(report["max_removed_offset"], offset)
            out[name] = B.copy()
            continue
        P1 = K - c
        R, rms = kabsch(P0 - P0.mean(0), P1 - P1.mean(0))
        drift = float(np.linalg.norm(P1.mean(0) - P0.mean(0) @ R.T))
        angle = math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(R) - 1.0) / 2.0))))
        turned = R @ fwd - fwd
        sane = (3.0 <= angle <= 50.0 and float(turned @ look) > 0.0 and rms < 0.05 * r)
        if sane:
            report["kept_gaze"] += 1
        else:
            axis = np.cross(fwd, look)
            R = rotation_matrix(axis, math.radians(DEFAULT_GAZE_DEG[base]))
            report["rebuilt_gaze"] += 1
        new = c + P0 @ R.T
        report["max_removed_offset"] = max(report["max_removed_offset"], float(np.abs(new - K).max()) if drift > 1e-6 or not sane else 0.0)
        out[name] = new
    return out, report
