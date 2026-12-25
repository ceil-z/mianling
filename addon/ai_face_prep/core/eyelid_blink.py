"""Spherical eyelid blink for realistic painted eyes (pure NumPy, no bpy).

A linear (shape-key) blink moves eyelid vertices along straight lines: the lids cut
through the eyeball, the margins rarely meet, and the painted lash line smears over the
stretched lid. Real eyelids rotate over the globe. Here every lid vertex is rotated about
the horizontal axis through the eyeball centre:

* the upper margin (and a narrow rigid band holding the painted lash line) travels to a
  closing line at ~25 % of the aperture height, the lower margin rises to meet it;
* the motion fades smoothly to zero toward the brow / cheek and beyond the canthi;
* the distance to the eyeball centre is preserved, so lids never enter the globe.

Returns the closed positions, the half-blink positions (for the quadratic mid-blink arc
corrective) and a continuous support mask for blending with the baked key.
"""

from __future__ import annotations

import math
from typing import Dict, Sequence, Tuple

import numpy as np

REVISION = "3.2.11"


def _smoothstep(e0, e1, x):
    t = np.clip((x - e0) / np.where(np.abs(e1 - e0) < 1e-12, 1e-12, (e1 - e0)), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _split_contour(c: np.ndarray, center: np.ndarray, forward_sign: float):
    """Split an aperture contour [(x, y, z), ...] into upper/lower margin samples
    expressed as (s, phi) in the eye frame (s lateral, phi elevation from forward)."""
    d = c - center
    s = d[:, 0]
    phi = np.arctan2(d[:, 2], d[:, 1] * forward_sign)
    ia, ib = int(np.argmin(s)), int(np.argmax(s))
    sa, sb = s[ia], s[ib]
    za, zb = c[ia, 2], c[ib, 2]
    t = (s - sa) / max(sb - sa, 1e-9)
    chord = za + t * (zb - za)
    up = c[:, 2] >= chord
    lo = ~up
    up[[ia, ib]] = True
    lo[[ia, ib]] = True

    def curve(mask):
        o = np.argsort(s[mask])
        return s[mask][o], phi[mask][o], c[:, 2][mask][o]

    return curve(up), curve(lo), (sa, sb)


def spherical_blink(P: np.ndarray, center: Sequence[float], radius: float, forward_sign: float,
                    contour: Sequence[Sequence[float]], close_frac: float = 0.25,
                    lash_band: float = 0.20, clearance_radius: float = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray, Dict[str, float]]:
    """P: (N, 3) world vertices. contour: aperture margin points (world x, y, z).

    Returns (closed, half, support, info). `support` in [0, 1] marks where the procedural
    motion is authoritative (1) versus where a baked key may contribute (0).
    """
    P = np.asarray(P, dtype=np.float64)
    c = np.asarray(center, dtype=np.float64)
    r = float(radius)
    C = np.asarray(contour, dtype=np.float64)
    (su, pu, zu), (sl, pl, zl), (sa, sb) = _split_contour(C, c, forward_sign)
    d = P - c
    s = d[:, 0]
    au = d[:, 2]
    af = d[:, 1] * forward_sign
    phi = np.arctan2(au, af)
    rho = np.hypot(au, af)
    phi_up = np.interp(s, su, pu)
    phi_lo = np.interp(s, sl, pl)
    H = np.maximum(phi_up - phi_lo, 0.0)
    # Aperture angle from the central 60 % of the fissure: at the canthi the margin lies
    # beside the globe, where the elevation angle is ill-conditioned.
    mid_s = np.linspace(sa + 0.2 * (sb - sa), sb - 0.2 * (sb - sa), 25)
    Hc = float(np.max(np.interp(mid_s, su, pu) - np.interp(mid_s, sl, pl)))
    Hc = max(Hc, 1e-3)
    phi_c = phi_lo + close_frac * H
    # The margins overlap slightly when closed so no sliver of the globe shows between them.
    overlap = 0.05 * H
    hw = 0.5 * (sb - sa)
    sm = 0.5 * (sa + sb)
    g = 1.0 - _smoothstep(hw * 1.0, hw * 1.45, np.abs(s - sm))
    # 3.2.8: the procedural lid owns only a narrow band around the globe (the painted
    # eyelid skin). The earlier 1.9r-2.5r cutoff reached the brow / forehead, so blinking
    # dragged painted eyebrows downward on realistic heads with low brows.
    radial = (1.0 - _smoothstep(1.40 * r, 1.80 * r, rho)) * (af > -0.30 * r)
    tol = 0.04 * Hc
    # Upper lid: rigid lash band, then smooth falloff up to ~1.4 apertures above the margin.
    du = phi - phi_up
    up_w = np.where(du >= -tol, 1.0 - _smoothstep(lash_band * Hc, 1.40 * Hc, du), 0.0)
    # Lower lid: short rigid band, falloff over ~0.8 aperture below the margin.
    dl = phi_lo - phi
    lo_w = np.where(dl >= -tol, 1.0 - _smoothstep(0.10 * Hc, 0.80 * Hc, dl), 0.0)
    # Points between the margins (sleeve ring sitting on the globe) follow the nearer margin.
    inside = (du < -tol) & (dl < -tol)
    near_up = inside & ((phi - phi_c) >= 0)
    up_w = np.where(near_up, 1.0, up_w)
    lo_w = np.where(inside & ~near_up, 1.0, lo_w)
    wu = up_w * g * radial
    wl = lo_w * g * radial
    dphi = wu * (phi_c - overlap - phi_up) + wl * (phi_c + overlap - phi_lo)

    # Beside the globe (canthi) the elevation angle has no leverage: close those lid points
    # vertically toward the closing line instead. Blend by distance from the eye axis.
    z_up = np.interp(s, su, zu)
    z_lo = np.interp(s, sl, zl)
    z_c = z_lo + close_frac * (z_up - z_lo)
    zov = 0.05 * (z_up - z_lo)
    dz_lin = wu * (z_c - zov - z_up) + wl * (z_c + zov - z_lo)
    beta = _smoothstep(0.45 * r, 0.85 * r, rho)

    clear = float(clearance_radius) if clearance_radius else 1.06 * r

    def at(frac):
        ph = phi + frac * dphi
        rot = P.copy()
        rot[:, 2] = c[2] + rho * np.sin(ph)
        rot[:, 1] = c[1] + forward_sign * rho * np.cos(ph)
        lin = P.copy()
        lin[:, 2] = P[:, 2] + frac * dz_lin
        out = beta[:, None] * rot + (1.0 - beta[:, None]) * lin
        moved = (np.abs(dphi) > 1e-12) | (np.abs(dz_lin) > 1e-12)
        # Coarse lid triangles are flat chords between their vertices: keep the moving lid
        # a little proud of the cornea so no chord dips into the globe (white showing through).
        rel = out - c
        dist = np.linalg.norm(rel, axis=1)
        wmax = np.maximum(wu, wl)
        mfrac = frac * wmax * beta
        # 3.2.8: the upper lid overlaps slightly IN FRONT of the lower lid when closed
        # (extra ~0.05r proud of the cornea). Without this separation both margins land on
        # the same spherical shell and z-fight into a jagged dark slit at full blink.
        sep = 0.05 * r * frac * wu * beta
        need = np.maximum(clear * mfrac + (1.0 - mfrac) * dist + sep, dist)
        scale = np.where(dist > 1e-9, need / np.maximum(dist, 1e-9), 1.0)
        out = c + rel * scale[:, None]
        return np.where(moved[:, None], out, P)

    closed = at(1.0)
    half = at(0.5)
    # Support: where the procedural lid model owns the motion (continuous falloff).
    span_up = 1.0 - _smoothstep(1.40 * Hc, 1.80 * Hc, du)
    span_lo = 1.0 - _smoothstep(0.80 * Hc, 1.10 * Hc, dl)
    vert_band = np.clip(np.maximum(span_up * (du >= -tol), span_lo * (dl >= -tol)) + inside, 0, 1)
    support = np.clip(vert_band * g * radial, 0.0, 1.0)
    info = {"aperture_angle_deg": math.degrees(Hc), "moved": int((np.abs(dphi) > 1e-9).sum()),
            "max_travel": float(np.max(np.linalg.norm(closed - P, axis=1))) if len(P) else 0.0}
    return closed, half, support, info


def margin_gap(closed: np.ndarray, upper_ids, lower_ids) -> float:
    """Largest distance from an upper-margin vertex to the nearest lower-margin vertex."""
    U = np.asarray(closed)[list(upper_ids)]
    L = np.asarray(closed)[list(lower_ids)]
    if len(U) == 0 or len(L) == 0:
        return 0.0
    dmin = np.sqrt(((U[:, None, :] - L[None, :, :]) ** 2).sum(-1)).min(1)
    return float(dmin.max())
