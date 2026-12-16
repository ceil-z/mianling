"""Front-view texture projection and painted facial feature detection (pure NumPy).

Realistic AI character generators (Meshy, Tripo, Rodin, Hunyuan ...) usually export a
watertight head whose eyes, eyelids and lip line exist only in the albedo texture.
Geometric heuristics cannot see these features, so this module rasterizes the skin
shell orthographically from the front together with its texture and depth, then
measures the painted sclera/iris/eyelid contour and the painted lip line.

No bpy dependency: inputs are plain arrays, so the module runs inside Blender's
bundled Python (NumPy only) and in standalone tests.

Conventions
-----------
* World space is Blender's: Z up, the face looks along ``forward_sign`` * Y.
* Image row 0 is the top (largest Z); column 0 is the smallest X.
* ``depth`` is the forward coordinate ``y * forward_sign`` (larger = closer to viewer).
* Texture arrays use Blender's layout: row 0 is the bottom of the image (v = 0).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

REVISION = "3.2.0"


# --------------------------------------------------------------------------------------
# Geometry helpers
# --------------------------------------------------------------------------------------

def coincident_vertex_ratio(coords: np.ndarray, tol: float) -> float:
    """Fraction of vertices that share their position with another vertex (UV-seam splits)."""
    pts = np.asarray(coords, dtype=np.float64)
    if len(pts) < 2 or tol <= 0:
        return 0.0
    q = np.round(pts / tol).astype(np.int64)
    _, inv, counts = np.unique(q, axis=0, return_inverse=True, return_counts=True)
    dup = counts[np.asarray(inv).reshape(-1)] > 1
    return float(dup.mean())


def label_components(mask: np.ndarray) -> Tuple[np.ndarray, int]:
    """4-connected component labelling without SciPy (Blender does not bundle it)."""
    m = np.asarray(mask, dtype=bool)
    h, w = m.shape
    labels = np.zeros((h, w), dtype=np.int32)
    ys, xs = np.nonzero(m)
    cur = 0
    for y0, x0 in zip(ys.tolist(), xs.tolist()):
        if labels[y0, x0]:
            continue
        cur += 1
        stack = [(y0, x0)]
        labels[y0, x0] = cur
        while stack:
            y, x = stack.pop()
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < h and 0 <= nx < w and m[ny, nx] and not labels[ny, nx]:
                    labels[ny, nx] = cur
                    stack.append((ny, nx))
    return labels, cur


def dilate(mask: np.ndarray, r: int = 1) -> np.ndarray:
    out = np.asarray(mask, dtype=bool).copy()
    for _ in range(max(0, int(r))):
        src = out.copy()
        out[1:, :] |= src[:-1, :]
        out[:-1, :] |= src[1:, :]
        out[:, 1:] |= src[:, :-1]
        out[:, :-1] |= src[:, 1:]
    return out


def erode(mask: np.ndarray, r: int = 1) -> np.ndarray:
    return ~dilate(~np.asarray(mask, dtype=bool), r)


def fill_holes(mask: np.ndarray) -> np.ndarray:
    """Fill enclosed holes (background connected to the border stays empty)."""
    m = np.asarray(mask, dtype=bool)
    bg = ~m
    labels, n = label_components(bg)
    if n == 0:
        return m.copy()
    border = set(np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])).tolist())
    border.discard(0)
    holes = bg & ~np.isin(labels, list(border))
    return m | holes


def _smooth1d(values: np.ndarray, valid: np.ndarray, radius: int) -> np.ndarray:
    v = np.where(valid, values, 0.0).astype(np.float64)
    wts = valid.astype(np.float64)
    k = np.ones(2 * radius + 1)
    num = np.convolve(v, k, mode="same")
    den = np.convolve(wts, k, mode="same")
    out = np.where(den > 0, num / np.maximum(den, 1e-9), np.nan)
    return out


def point_in_polygon(px: np.ndarray, pz: np.ndarray, poly: Sequence[Sequence[float]]) -> np.ndarray:
    """Vectorised even-odd test of points (px, pz) against a closed polygon [(x, z), ...]."""
    px = np.asarray(px, dtype=np.float64)
    pz = np.asarray(pz, dtype=np.float64)
    poly = np.asarray(poly, dtype=np.float64)
    inside = np.zeros(px.shape, dtype=bool)
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, zi = poly[i]
        xj, zj = poly[j]
        cond = (zi > pz) != (zj > pz)
        with np.errstate(divide="ignore", invalid="ignore"):
            xcross = (xj - xi) * (pz - zi) / ((zj - zi) if zj != zi else 1e-30) + xi
        inside ^= cond & (px < xcross)
        j = i
    return inside


def closest_point_on_polyline(p: Tuple[float, float], poly: Sequence[Sequence[float]], closed: bool = True) -> Tuple[float, float, float]:
    """Closest point (x, z) on a polyline and its distance."""
    P = np.asarray(poly, dtype=np.float64)
    A = P
    B = np.roll(P, -1, axis=0) if closed else P[1:]
    if not closed:
        A = P[:-1]
    q = np.asarray(p, dtype=np.float64)
    d = B - A
    dd = np.einsum("ij,ij->i", d, d)
    t = np.clip(np.einsum("ij,ij->i", q - A, d) / np.maximum(dd, 1e-18), 0.0, 1.0)
    c = A + d * t[:, None]
    dist = np.linalg.norm(c - q, axis=1)
    k = int(np.argmin(dist))
    return float(c[k, 0]), float(c[k, 1]), float(dist[k])


# --------------------------------------------------------------------------------------
# Rasterizer
# --------------------------------------------------------------------------------------

def rasterize_front(
    coords: np.ndarray,
    tris: np.ndarray,
    tri_uvs: Optional[np.ndarray],
    texture: Optional[np.ndarray],
    forward_sign: float,
    window: Tuple[float, float, float, float],
    pixel_size: float,
    max_pixels: int = 640,
    exclude_tris: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Orthographic front rasterization with z-buffer.

    coords: (N, 3) world vertices. tris: (T, 3) indices. tri_uvs: (T, 3, 2) corner UVs.
    texture: (H, W, >=3) float array in Blender row order (row 0 = v 0).
    window: (x_min, x_max, z_min, z_max) in world units.
    exclude_tris: triangle indices (into tris) omitted from this pass; used to build a
    second depth layer behind occluders such as hat brims or hair bangs.
    """
    x0, x1, z0, z1 = [float(v) for v in window]
    px = float(pixel_size)
    w = int(math.ceil((x1 - x0) / px))
    h = int(math.ceil((z1 - z0) / px))
    if max(w, h) > max_pixels:
        px *= max(w, h) / float(max_pixels)
        w = int(math.ceil((x1 - x0) / px))
        h = int(math.ceil((z1 - z0) / px))
    w = max(w, 4)
    h = max(h, 4)
    depth = np.full((h, w), -np.inf, dtype=np.float64)
    tri_id = np.full((h, w), -1, dtype=np.int64)
    bary = np.zeros((h, w, 3), dtype=np.float32)

    C = np.asarray(coords, dtype=np.float64)
    T = np.asarray(tris, dtype=np.int64)
    tri_map = np.arange(len(T), dtype=np.int64)
    if exclude_tris is not None and len(exclude_tris):
        keep_idx = np.ones(len(T), dtype=bool)
        keep_idx[np.asarray(list(exclude_tris), dtype=np.int64)] = False
        tri_map = np.nonzero(keep_idx)[0]
        T = T[keep_idx]
        if tri_uvs is not None:
            tri_uvs = np.asarray(tri_uvs, dtype=np.float64)[keep_idx]
    if len(T) == 0:
        return {"depth": depth, "tri": tri_id, "rgb": None, "tri_map": tri_map,
                "window": (x0, x0 + w * px, z1 - h * px, z1),
                "pixel": px, "shape": (h, w)}
    sx = (C[:, 0] - x0) / px
    sy = (z1 - C[:, 2]) / px
    dz = C[:, 1] * float(forward_sign)
    tx = sx[T]
    ty = sy[T]
    td = dz[T]
    keep = (tx.max(1) >= 0) & (tx.min(1) < w) & (ty.max(1) >= 0) & (ty.min(1) < h)
    for t in np.nonzero(keep)[0].tolist():
        xs = tx[t]
        ys = ty[t]
        xa = max(0, int(math.floor(xs.min())))
        xb = min(w - 1, int(math.ceil(xs.max())))
        ya = max(0, int(math.floor(ys.min())))
        yb = min(h - 1, int(math.ceil(ys.max())))
        if xb < xa or yb < ya:
            continue
        den = (ys[1] - ys[2]) * (xs[0] - xs[2]) + (xs[2] - xs[1]) * (ys[0] - ys[2])
        if abs(den) < 1e-12:
            continue
        gx, gy = np.meshgrid(np.arange(xa, xb + 1) + 0.5, np.arange(ya, yb + 1) + 0.5)
        w0 = ((ys[1] - ys[2]) * (gx - xs[2]) + (xs[2] - xs[1]) * (gy - ys[2])) / den
        w1 = ((ys[2] - ys[0]) * (gx - xs[2]) + (xs[0] - xs[2]) * (gy - ys[2])) / den
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not inside.any():
            continue
        d = w0 * td[t, 0] + w1 * td[t, 1] + w2 * td[t, 2]
        sub = depth[ya:yb + 1, xa:xb + 1]
        upd = inside & (d > sub)
        if not upd.any():
            continue
        sub[upd] = d[upd]
        tri_id[ya:yb + 1, xa:xb + 1][upd] = t
        bsub = bary[ya:yb + 1, xa:xb + 1]
        bsub[..., 0][upd] = w0[upd]
        bsub[..., 1][upd] = w1[upd]
        bsub[..., 2][upd] = w2[upd]

    rgb = None
    if texture is not None and tri_uvs is not None:
        tex = np.asarray(texture)
        th, tw = tex.shape[0], tex.shape[1]
        rgb = np.full((h, w, 3), np.nan, dtype=np.float32)
        hit = tri_id >= 0
        if hit.any():
            U = np.asarray(tri_uvs, dtype=np.float64)[tri_id[hit]]
            b = bary[hit].astype(np.float64)
            uv = (U * b[:, :, None]).sum(1)
            ix = np.clip(((uv[:, 0] % 1.0) * tw).astype(np.int64), 0, tw - 1)
            iy = np.clip(((uv[:, 1] % 1.0) * th).astype(np.int64), 0, th - 1)
            rgb[hit] = tex[iy, ix, :3]
    return {"depth": depth, "tri": tri_id, "rgb": rgb, "tri_map": tri_map,
            "window": (x0, x0 + w * px, z1 - h * px, z1),
            "pixel": px, "shape": (h, w)}


class FrontImage:
    """Convenience wrapper mapping between pixel and world coordinates."""

    def __init__(self, raster: Dict[str, Any]):
        self.depth = raster["depth"]
        self.tri = raster["tri"]
        self.tri_map = raster.get("tri_map")
        self.rgb = raster["rgb"]
        self.x0, self.x1, self.z0, self.z1 = raster["window"]
        self.px = raster["pixel"]
        self.h, self.w = raster["shape"]
        self.valid = np.isfinite(self.depth) & (self.tri >= 0)

    def col(self, x: float) -> int:
        return int(round((x - self.x0) / self.px - 0.5))

    def row(self, z: float) -> int:
        return int(round((self.z1 - z) / self.px - 0.5))

    def x(self, c) -> Any:
        return self.x0 + (np.asarray(c, dtype=np.float64) + 0.5) * self.px

    def z(self, r) -> Any:
        return self.z1 - (np.asarray(r, dtype=np.float64) + 0.5) * self.px

    def depth_at(self, x: float, z: float, radius_px: int = 2) -> Optional[float]:
        c, r = self.col(x), self.row(z)
        ra, rb = max(0, r - radius_px), min(self.h, r + radius_px + 1)
        ca, cb = max(0, c - radius_px), min(self.w, c + radius_px + 1)
        if ra >= rb or ca >= cb:
            return None
        d = self.depth[ra:rb, ca:cb]
        d = d[np.isfinite(d)]
        return float(np.median(d)) if d.size else None

    def clip_rows(self, za: float, zb: float) -> Tuple[int, int]:
        r0 = max(0, min(self.h - 1, self.row(max(za, zb))))
        r1 = max(0, min(self.h - 1, self.row(min(za, zb))))
        return r0, r1 + 1

    def clip_cols(self, xa: float, xb: float) -> Tuple[int, int]:
        c0 = max(0, min(self.w - 1, self.col(min(xa, xb))))
        c1 = max(0, min(self.w - 1, self.col(max(xa, xb))))
        return c0, c1 + 1


# --------------------------------------------------------------------------------------
# Colour statistics
# --------------------------------------------------------------------------------------

def luminance(rgb: np.ndarray) -> np.ndarray:
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def estimate_skin_rgb(img: FrontImage, region: Tuple[float, float, float, float]) -> Optional[np.ndarray]:
    """Dominant mid-tone colour mode inside a world-space region (x0, x1, z0, z1)."""
    if img.rgb is None:
        return None
    r0, r1 = img.clip_rows(region[2], region[3])
    c0, c1 = img.clip_cols(region[0], region[1])
    sub = img.rgb[r0:r1, c0:c1].reshape(-1, 3)
    ok = np.isfinite(sub).all(1)
    sub = sub[ok]
    if len(sub) < 50:
        return None
    lum = luminance(sub)
    sub = sub[(lum > 0.18) & (lum < 0.97)]
    if len(sub) < 50:
        return None
    q = np.clip((sub * 12).astype(np.int64), 0, 11)
    key = q[:, 0] * 144 + q[:, 1] * 12 + q[:, 2]
    counts = np.bincount(key, minlength=12 ** 3)
    best = int(np.argmax(counts))
    centre = np.array([best // 144, (best // 12) % 12, best % 12], dtype=np.float64) + 0.5
    centre /= 12.0
    for _ in range(3):
        d = np.linalg.norm(sub - centre, axis=1)
        sel = sub[d < 0.12]
        if len(sel) < 20:
            break
        centre = np.median(sel, axis=0)
    return centre.astype(np.float64)


# --------------------------------------------------------------------------------------
# Painted eye detection
# --------------------------------------------------------------------------------------

def _eye_masks(rgb: np.ndarray, skin: np.ndarray) -> Dict[str, np.ndarray]:
    ok = np.isfinite(rgb).all(-1)
    safe = np.where(ok[..., None], rgb, 0.0)
    lum = luminance(safe)
    sat = safe.max(-1) - safe.min(-1)
    red = safe[..., 0] - safe[..., 2]
    s_lum = float(luminance(skin[None])[0])
    s_red = float(skin[0] - skin[2])
    s_sat = float(skin.max() - skin.min())
    cdist = np.linalg.norm(safe - skin[None, None, :], axis=-1)
    # Chromaticity distance ignores baked shading (which scales all channels alike);
    # needed to isolate coloured paint from a shaded skin gradient.
    sums = safe.sum(-1)
    chroma = safe / np.maximum(sums[..., None], 1e-6)
    skin_chroma = skin / max(float(skin.sum()), 1e-6)
    cdist_chroma = np.linalg.norm(chroma - skin_chroma[None, None, :], axis=-1)
    # Sclera: bright, desaturated and clearly less red than the skin.
    white = ok & (lum > max(0.42, 0.66 * s_lum)) & (sat < max(0.10, 0.62 * s_sat)) & (red < max(0.06, 0.55 * s_red)) & (cdist > 0.09)
    dark = ok & (lum < 0.46 * s_lum)
    very_dark = ok & (lum < 0.30 * s_lum)
    nonskin = ok & ((cdist > 0.16) | (lum < 0.72 * s_lum))
    return {"ok": ok, "lum": lum, "sat": sat, "white": white, "dark": dark,
            "very_dark": very_dark, "nonskin": nonskin, "cdist": cdist,
            "cdist_chroma": cdist_chroma}


def _component_stats(labels: np.ndarray, n: int, img: FrontImage) -> List[Dict[str, Any]]:
    out = []
    for k in range(1, n + 1):
        ys, xs = np.nonzero(labels == k)
        if len(ys) == 0:
            continue
        out.append({"label": k, "n": int(len(ys)), "r0": int(ys.min()), "r1": int(ys.max()),
                    "c0": int(xs.min()), "c1": int(xs.max()),
                    "cx": float(img.x(xs.mean())), "cz": float(img.z(ys.mean())),
                    "w": float((xs.max() - xs.min() + 1) * img.px), "h": float((ys.max() - ys.min() + 1) * img.px)})
    return out


def _interp_cols(values: np.ndarray, ok: np.ndarray, cols: np.ndarray) -> np.ndarray:
    """Linear interpolation (constant extrapolation) of per-column values."""
    known = np.nonzero(ok)[0]
    if len(known) == 0:
        return np.full(len(cols), np.nan)
    return np.interp(cols, known, values[known])


def _hull_curve(xs: np.ndarray, ys: np.ndarray, lower: bool) -> np.ndarray:
    """Evaluate the lower (or upper) convex hull of samples (xs, ys) at xs.

    Used to replace small notches of a painted lid line by the smooth convex arch
    that still contains every painted sclera/iris sample.
    """
    pts = sorted(zip(xs.tolist(), ys.tolist()))
    hull: List[Tuple[float, float]] = []
    for p in pts:
        while len(hull) >= 2:
            (x1, y1), (x2, y2) = hull[-2], hull[-1]
            cross = (x2 - x1) * (p[1] - y1) - (y2 - y1) * (p[0] - x1)
            if (cross <= 0) if lower else (cross >= 0):
                hull.pop()
            else:
                break
        hull.append(p)
    hx = np.array([h[0] for h in hull])
    hy = np.array([h[1] for h in hull])
    return np.interp(xs, hx, hy)


def _longest_run(idx: np.ndarray, gap: int = 1) -> np.ndarray:
    if len(idx) == 0:
        return idx
    runs = np.split(idx, np.nonzero(np.diff(idx) > gap)[0] + 1)
    return max(runs, key=len)


def _measure_eye(img: FrontImage, masks: Dict[str, np.ndarray], comp_mask: np.ndarray,
                 side: str, center_x: float) -> Optional[Dict[str, Any]]:
    """Measure aperture contour, canthi and iris inside one painted eye region.

    Upper lid = bottom of the painted lash line, lower lid = top of the lower-lid
    shading. On sclera columns these are read directly (white run limits). Over the
    iris the lash/lid band thickness is interpolated from the neighbouring sclera
    columns. Specular highlights inside the iris are excluded from the sclera.
    """
    ys, xs = np.nonzero(comp_mask)
    if len(xs) < 12:
        return None
    pad = max(3, int(0.25 * (xs.max() - xs.min() + 1)))
    r0, r1 = max(0, ys.min() - pad), min(img.h, ys.max() + pad + 1)
    c0, c1 = max(0, xs.min() - 2), min(img.w, xs.max() + 3)
    white_all = masks["white"][r0:r1, c0:c1]
    dark = masks["dark"][r0:r1, c0:c1]
    nonskin = masks["nonskin"][r0:r1, c0:c1] & masks["ok"][r0:r1, c0:c1]
    region = dilate(comp_mask[r0:r1, c0:c1], 1)
    hh, ww = white_all.shape
    # Drop specular highlights: white blobs enclosed by dark iris paint.
    wl, wn = label_components(white_all & region)
    sclera = np.zeros_like(white_all)
    sizes = [int((wl == k).sum()) for k in range(1, wn + 1)]
    big = max(sizes) if sizes else 0
    for k in range(1, wn + 1):
        blob = wl == k
        ring = dilate(blob, 2) & ~blob
        dark_ring = float((dark & ring).sum()) / max(1, int(ring.sum()))
        if sizes[k - 1] < 0.35 * big and dark_ring > 0.6:
            continue
        sclera |= blob
    sy, sx = np.nonzero(sclera)
    if len(sy) < 6:
        return None
    mid_row = int(np.median(sy))
    top_n = np.full(ww, np.nan)
    bot_n = np.full(ww, np.nan)
    top_w = np.full(ww, np.nan)
    bot_w = np.full(ww, np.nan)
    for c in range(ww):
        colmask = nonskin[:, c]
        near = [r for r in range(max(0, mid_row - 2), min(hh, mid_row + 3)) if colmask[r]]
        if not near:
            continue
        a = b = near[len(near) // 2]
        while a - 1 >= 0 and colmask[a - 1]:
            a -= 1
        while b + 1 < hh and colmask[b + 1]:
            b += 1
        top_n[c] = a
        bot_n[c] = b
        wr = np.nonzero(sclera[a:b + 1, c])[0]
        if len(wr) >= 2:
            top_w[c] = a + wr.min()
            bot_w[c] = a + wr.max()
    cols_all = np.arange(ww)
    have_n = np.isfinite(top_n)
    have_w = np.isfinite(top_w)
    if have_n.sum() < 6 or have_w.sum() < 3:
        return None
    # Longest contiguous painted run (drops detached lash/brow fragments).
    run = _longest_run(np.nonzero(have_n)[0], gap=2)
    ca, cb = int(run[0]), int(run[-1])
    if cb - ca + 1 < 6:
        return None
    up_band = np.where(have_w, top_w - top_n, np.nan)
    lo_band = np.where(have_w, bot_n - bot_w, np.nan)
    h_med = float(np.nanmedian((bot_n - top_n)[ca:cb + 1]))
    up_band = np.clip(up_band, 0, 0.45 * h_med)
    lo_band = np.clip(lo_band, 0, 0.30 * h_med)
    up_i = _interp_cols(up_band, np.isfinite(up_band), cols_all)
    lo_i = _interp_cols(lo_band, np.isfinite(lo_band), cols_all)
    upper = np.where(have_w, top_w, top_n + up_i)
    lower = np.where(have_w, bot_w + 0.5, bot_n - lo_i)
    valid = have_n & np.isfinite(upper) & np.isfinite(lower) & (lower - upper >= 0.5)
    valid[:ca] = False
    valid[cb + 1:] = False
    vcols = np.nonzero(valid)[0]
    if len(vcols) < 6:
        return None
    ca, cb = int(vcols[0]), int(vcols[-1])
    span = cb - ca + 1
    rad = max(1, int(round(span / 12.0)))
    up_s = _smooth1d(upper, valid, rad)
    lo_s = _smooth1d(lower, valid, rad)
    # Iris: columns whose middle aperture band is mostly dark paint.
    iris = None
    frac = np.zeros(ww)
    for c in range(ca, cb + 1):
        if not (np.isfinite(up_s[c]) and np.isfinite(lo_s[c])):
            continue
        hgt = lo_s[c] - up_s[c]
        ra_ = int(round(up_s[c] + 0.30 * hgt))
        rb_ = int(round(lo_s[c] - 0.30 * hgt))
        if rb_ < ra_:
            ra_ = rb_ = int(round(0.5 * (up_s[c] + lo_s[c])))
        seg = dark[max(0, ra_):min(hh, rb_ + 1), c] & ~sclera[max(0, ra_):min(hh, rb_ + 1), c]
        frac[c] = float(seg.mean()) if seg.size else 0.0
    icols = _longest_run(np.nonzero(frac >= 0.6)[0], gap=1)
    if len(icols) >= 3:
        R_px = 0.5 * float(icols[-1] - icols[0] + 1)
        icx = 0.5 * float(icols[0] + icols[-1])
        # The lower iris edge is rarely hidden by lash paint: bottom of the dark run in the
        # central iris columns + radius gives the circle centre.
        bots = []
        mid_cols = [c for c in icols.tolist() if abs(c - icx) <= 0.4 * R_px]
        for c in mid_cols:
            if not np.isfinite(bot_n[c]):
                continue
            rr = np.nonzero(dark[:int(bot_n[c]) + 1, c] & ~sclera[:int(bot_n[c]) + 1, c])[0]
            if len(rr):
                bots.append(rr.max())
        icz = (float(np.median(bots)) - R_px + 0.5) if bots else 0.5 * float(np.nanmedian(up_s[icols]) + np.nanmedian(lo_s[icols]))
        iris_mask = np.zeros((hh, ww), dtype=bool)
        for c in icols.tolist():
            ra_, rb_ = int(math.ceil(up_s[c])), int(math.floor(lo_s[c]))
            iris_mask[max(0, ra_):min(hh, rb_ + 1), c] = dark[max(0, ra_):min(hh, rb_ + 1), c]
        # Lids may cover at most ~12% of the iris radius: never leave painted iris on a lid.
        for c in range(ca, cb + 1):
            dxc = c - icx
            if abs(dxc) >= R_px or not np.isfinite(up_s[c]):
                continue
            half = math.sqrt(max(R_px * R_px - dxc * dxc, 0.0))
            up_s[c] = min(up_s[c], icz - half + 0.12 * R_px)
            lo_s[c] = max(lo_s[c], icz + half - 0.06 * R_px)
        iy, ix = np.nonzero(iris_mask)
        if len(iy) >= 6:
            rgb = img.rgb[r0:r1, c0:c1]
            cols_rgb = rgb[iris_mask]
            lum = luminance(cols_rgb)
            ring = cols_rgb[(lum > np.percentile(lum, 35)) & (lum < np.percentile(lum, 92))]
            iris_rgb = np.median(ring if len(ring) >= 6 else cols_rgb, axis=0)
            n_pupil = int((iris_mask & masks["very_dark"][r0:r1, c0:c1]).sum())
            iris = {
                "center_x": float(img.x(c0 + icx)),
                "center_z": float(img.z(r0 + icz)),
                "diameter": float(2.0 * R_px * img.px),
                "rgb": [float(v) for v in np.clip(iris_rgb, 0, 1)],
                "pupil_area_fraction": float(n_pupil / max(1, len(ix))),
            }
    # Re-smooth lightly and keep every painted sclera pixel inside the aperture.
    fin = np.isfinite(up_s) & np.isfinite(lo_s)
    up2 = _smooth1d(up_s, fin, 2)
    lo2 = _smooth1d(lo_s, fin, 2)
    up_s = np.where(fin, np.fmin(up2, np.where(have_w, top_w, np.inf)), np.nan)
    up_s = np.where(fin, np.fmin(up_s, up2), np.nan)
    lo_s = np.where(fin, np.fmax(lo2, np.where(have_w, bot_w + 0.5, -np.inf)), np.nan)
    fin = np.isfinite(up_s) & np.isfinite(lo_s)
    fc = np.nonzero(fin)[0]
    if len(fc) >= 3:
        # Image rows grow downward: the upper lid is a U-shaped function of the column
        # (lower hull), the lower lid an inverted U (upper hull).
        up_s[fc] = _hull_curve(fc.astype(float), up_s[fc], lower=True)
        lo_s[fc] = _hull_curve(fc.astype(float), lo_s[fc], lower=False)
    xs_cols = np.arange(ca, cb + 1)
    keep = np.isfinite(up_s[xs_cols]) & np.isfinite(lo_s[xs_cols])
    xs_cols = xs_cols[keep]
    if len(xs_cols) < 6:
        return None
    n_samp = 14
    samp = np.unique(np.linspace(0, len(xs_cols) - 1, n_samp + 2).round().astype(int))[1:-1]
    sc = xs_cols[samp]
    left_c = xs_cols[0] - 0.5
    right_c = xs_cols[-1] + 0.5
    mid_left = 0.5 * (up_s[xs_cols[0]] + lo_s[xs_cols[0]])
    mid_right = 0.5 * (up_s[xs_cols[-1]] + lo_s[xs_cols[-1]])
    pts_px: List[Tuple[float, float]] = [(left_c, mid_left)]
    pts_px += [(float(c), float(up_s[c])) for c in sc]
    pts_px += [(right_c, mid_right)]
    pts_px += [(float(c), float(lo_s[c])) for c in sc[::-1]]
    contour = [(float(img.x(c0 + px_)), float(img.z(r0 + py_))) for px_, py_ in pts_px]
    xs_w = [p[0] for p in contour]
    zs_w = [p[1] for p in contour]
    end_a = contour[0]
    end_b = contour[len(sc) + 1]
    medial, lateral = (end_a, end_b) if abs(end_a[0] - center_x) < abs(end_b[0] - center_x) else (end_b, end_a)
    open_h = (lo_s[xs_cols] - up_s[xs_cols]) * img.px
    area_px = float(np.sum(np.clip(lo_s[xs_cols] - up_s[xs_cols], 0, None)))
    return {
        "side": side,
        "contour": contour,
        "x_min": float(min(xs_w)), "x_max": float(max(xs_w)),
        "z_min": float(min(zs_w)), "z_max": float(max(zs_w)),
        "width": float(max(xs_w) - min(xs_w)),
        "height": float(np.nanmax(open_h)) if len(open_h) else 0.0,
        "medial_canthus": [float(medial[0]), float(medial[1])],
        "lateral_canthus": [float(lateral[0]), float(lateral[1])],
        "lash_band": float(np.nanmedian(up_band) * img.px) if np.isfinite(up_band).any() else 0.0,
        "white_fraction": float(int(sclera.sum()) / max(1.0, area_px)),
        "iris": iris,
    }


def _stylized_aperture(img: FrontImage, masks: Dict[str, np.ndarray], comp_mask: np.ndarray,
                       side: str, center_x: float) -> Optional[Dict[str, Any]]:
    """Build a painted-aperture entry from a whole painted eye blob (coloured sclera)."""
    ys, xs = np.nonzero(comp_mask)
    if len(xs) < 20:
        return None
    iris = None
    sclera_rgb = None
    shape = comp_mask
    lum_local = masks["lum"][comp_mask]
    core = None
    if lum_local.size:
        thr = float(np.percentile(lum_local, 22))
        core = comp_mask & (masks["lum"] <= max(thr, 0.03))
        clab, cn = label_components(core)
        if cn:
            sizes = [(k, int((clab == k).sum())) for k in range(1, cn + 1)]
            k_best, _ = max(sizes, key=lambda t: t[1])
            core = clab == k_best
    if core is not None and int(core.sum()) >= 8:
        # Mascot eyes are one coloured disc: the pale "sclera" is paint, not white.
        # Measure that whole disc (dark core + coloured ring) so the generated iris
        # covers it instead of inserting a white sclera ring around a small iris.
        floor = max(0.10, 0.45 * float(np.median(masks["lum"][core])))
        ring_mask = (comp_mask & masks["ok"] & ~core & (masks["cdist_chroma"] > 0.045)
                     & (masks["lum"] > floor))
        disc = fill_holes(ring_mask | core) & comp_mask
        if int(disc.sum()) < int(core.sum()):
            disc = core.copy()
        dy_, dx_ = np.nonzero(disc)
        disc_w = float(img.x(dx_.max()) - img.x(dx_.min()))
        disc_h = float(img.z(dy_.min()) - img.z(dy_.max()))
        d = max(disc_w, disc_h,
                2.0 * math.sqrt(float(disc.sum()) / math.pi) * float(img.px))
        ring = disc & ~core & masks["ok"]
        ry, rx = np.nonzero(ring)
        if len(ry) >= max(12, int(0.10 * int(disc.sum()))):
            cols_rgb = img.rgb[ry, rx]
            lum_r = masks["lum"][ry, rx]
            sel = lum_r >= float(np.percentile(lum_r, 25))
            rgb_i = np.median(cols_rgb[sel] if int(sel.sum()) >= 6 else cols_rgb, axis=0)
        else:
            rgb_i = np.median(img.rgb[dy_, dx_], axis=0)
        n_pupil = int((masks["very_dark"] & disc).sum())
        iris = {"center_x": round(0.5 * (float(img.x(dx_.min())) + float(img.x(dx_.max()))), 5),
                "center_z": round(0.5 * (float(img.z(dy_.min())) + float(img.z(dy_.max()))), 5),
                "diameter": round(float(d), 5),
                "rgb": [round(float(np.clip(v, 0.0, 1.0)), 4) for v in rgb_i],
                "pupil_area_fraction": float(n_pupil / max(1, int(disc.sum())))}
        # Sclera paint = the outer ring of the disc: mascots tint the sclera like the
        # iris (pale sage/cream), anime faces may still carry true white. Sampling the
        # brightest texels instead would pick up yellow speculars and merge with the skin.
        if int(disc.sum()) >= 20:
            dd = np.hypot(img.x(dx_) - 0.5 * (float(img.x(dx_.min())) + float(img.x(dx_.max()))),
                          img.z(dy_) - 0.5 * (float(img.z(dy_.min())) + float(img.z(dy_.max()))))
            rad_d = 0.5 * max(float(img.x(dx_.max()) - img.x(dx_.min())),
                              float(img.z(dy_.min()) - img.z(dy_.max())))
            outer = (dd >= 0.62 * rad_d) & (dd <= 0.95 * rad_d)
            if int(outer.sum()) >= max(10, int(0.15 * len(dd))):
                sclera_rgb = np.median(img.rgb[dy_[outer], dx_[outer]], axis=0)
    up = np.zeros_like(shape)
    up[1:] = shape[:-1]
    dn = np.zeros_like(shape)
    dn[:-1] = shape[1:]
    lf = np.zeros_like(shape)
    lf[:, 1:] = shape[:, :-1]
    rt = np.zeros_like(shape)
    rt[:, :-1] = shape[:, 1:]
    bnd = shape & ~(up & dn & lf & rt)
    by, bx = np.nonzero(bnd)
    if len(bx) < 8:
        return None
    cx0 = float(bx.mean())
    cz0 = float(by.mean())
    ang = np.arctan2(by - cz0, bx - cx0)
    order = np.argsort(ang)
    take = np.unique(np.linspace(0, len(order) - 1, 28).round().astype(int))
    contour = [[round(float(img.x(bx[i])), 5), round(float(img.z(by[i])), 5)] for i in order[take]]
    ys, xs = np.nonzero(shape)
    x_min_w = float(img.x(xs.min()))
    x_max_w = float(img.x(xs.max()))
    z_min_w = float(img.z(ys.max()))
    z_max_w = float(img.z(ys.min()))
    width = x_max_w - x_min_w
    height = z_max_w - z_min_w
    if width <= 1e-6 or height <= 1e-6:
        return None
    medial = min(contour, key=lambda p: abs(p[0] - center_x))
    lateral = max(contour, key=lambda p: p[0] if side == "L" else -p[0])
    front = img.depth[ys, xs]
    front = front[np.isfinite(front)]
    return {
        "side": side,
        "contour": contour,
        "x_min": round(x_min_w, 5), "x_max": round(x_max_w, 5),
        "z_min": round(z_min_w, 5), "z_max": round(z_max_w, 5),
        "width": round(width, 5), "height": round(height, 5),
        "medial_canthus": [float(medial[0]), float(medial[1])],
        "lateral_canthus": [float(lateral[0]), float(lateral[1])],
        "lash_band": 0.0,
        "white_fraction": float((masks["lum"][comp_mask] > 0.55 * float(np.mean(masks["lum"][comp_mask]))).mean()),
        "front_depth": float(np.percentile(front, 95)) if front.size else None,
        "iris": iris,
        "sclera_rgb": (None if sclera_rgb is None
                       else [round(float(np.clip(v, 0.0, 1.0)), 4) for v in sclera_rgb]),
    }


def _grow_pupil_aperture(img: FrontImage, masks: Dict[str, np.ndarray], comp: Dict[str, Any]) -> np.ndarray:
    """Grow a painted pupil seed into the surrounding sclera inside a local box."""
    m = comp["mask"]
    bw = max(1.0, comp["w"] / max(img.px, 1e-9))
    bh = max(1.0, comp["h"] / max(img.px, 1e-9))
    pad_x = int(round(2.0 * bw)) + 3
    pad_y = int(round(1.2 * bh)) + 3
    r0 = max(0, int(comp["r0"]) - pad_y)
    r1 = min(img.h, int(comp["r1"]) + pad_y + 1)
    ca = max(0, int(comp["c0"]) - pad_x)
    cb = min(img.w, int(comp["c1"]) + pad_x + 1)
    box = np.zeros_like(m)
    box[r0:r1, ca:cb] = True
    grown = ((masks["cdist_chroma"] > 0.055) | m) & masks["ok"] & box
    grown = dilate(grown, 1) & box
    lab, n = label_components(grown)
    if n == 0:
        return m
    keep = np.unique(lab[m])
    keep = keep[keep > 0]
    if len(keep) == 0:
        return m
    ap = fill_holes(np.isin(lab, keep)) & box
    # Painted eyes often carry a dark socket/eyelid shadow ring; the growth can also
    # escape along a shading gradient. Cap the aperture to ~2.2 pupil widths / 1.9
    # pupil heights around the pupil: cartoon eye openings never exceed that ratio.
    bw_px = max(1.0, float(comp["c1"] - comp["c0"] + 1))
    bh_px = max(1.0, float(comp["r1"] - comp["r0"] + 1))
    my, mx = np.nonzero(m)
    if not len(mx):
        return m
    cy_px = float(my.mean())
    cx_px = float(mx.mean())
    yy, xx = np.mgrid[0:img.h, 0:img.w]
    ell = (((xx - cx_px) / (1.10 * bw_px)) ** 2
           + ((yy - cy_px) / (0.95 * bh_px)) ** 2) <= 1.0
    ap = ap & ell
    if int(ap.sum()) < int(m.sum()):
        return m
    return ap


def _detect_stylized_eyes(img: FrontImage, masks: Dict[str, np.ndarray], roi: np.ndarray,
                          center_x: float,
                          search: Tuple[float, float, float, float]) -> Dict[str, Any]:
    """Pair two symmetric painted eyes whose sclera is not white (cartoon / mascot).

    The sclera-based detector assumes white sclera and a thin dark iris. Stylized models
    (Tripo mascots, anime faces) paint pale green/grey/blue sclera with huge pupils and
    sometimes no "white" pixels at all. Seeds are the dark painted pupils (compact,
    roughly round blobs in the eye band); each seed is grown into the surrounding
    non-skin paint, which recovers the coloured sclera around it.
    """
    seeds = masks["dark"] & masks["ok"] & roi
    sl, sn = label_components(seeds)
    if sn == 0:
        return {}
    sc = _component_stats(sl, sn, img)
    c0, c1 = img.clip_cols(search[0], search[1])
    roi_w = max(1e-6, float(img.x(c1 - 1) - img.x(c0)))
    cands = []
    for c in sc:
        if c["n"] < 14:
            continue
        if not (0.018 * roi_w <= c["w"] <= 0.30 * roi_w):
            continue
        if not (0.38 <= c["w"] / max(c["h"], 1e-9) <= 2.6):
            continue
        if c["c0"] <= 1 or c["c1"] >= img.w - 2:
            continue
        c2 = dict(c)
        c2["mask"] = sl == c["label"]
        cands.append(c2)
    if len(cands) < 2:
        return {}
    best = None
    best_score = -1e9
    for a in cands:
        for b in cands:
            if a is b or a["cx"] <= b["cx"]:
                continue
            if not (a["cx"] > center_x > b["cx"]):
                continue
            da = a["cx"] - center_x
            db = center_x - b["cx"]
            sym = abs(da - db) / max(da, db)
            dz = abs(a["cz"] - b["cz"]) / max(a["w"], b["w"])
            dw = abs(a["w"] - b["w"]) / max(a["w"], b["w"])
            sep = a["cx"] - b["cx"]
            if sym > 0.28 or dz > 0.50 or dw > 0.45:
                continue
            if not (max(1.5 * max(a["w"], b["w"]), 0.22 * roi_w) <= sep
                    <= 9.0 * max(a["w"], b["w"])):
                continue
            score = math.log(1 + min(a["n"], b["n"])) - 2.5 * sym - 1.6 * dz - 1.6 * dw
            if score > best_score:
                best_score = score
                best = (a, b)
    if best is None:
        return {}
    out: Dict[str, Any] = {}
    for side, comp in (("L", best[0]), ("R", best[1])):
        ap = _grow_pupil_aperture(img, masks, comp)
        ent = _stylized_aperture(img, masks, ap, side, center_x)
        if ent is None:
            return {}
        ent["pupil_fraction"] = round(float(comp["n"]) / max(1.0, float(ap.sum())), 4)
        out[side] = ent
    wl, wr = out["L"]["width"], out["R"]["width"]
    if wl <= 0 or wr <= 0:
        return {}
    sym_w = abs(wl - wr) / max(wl, wr)
    df = min(out["L"]["pupil_fraction"], out["R"]["pupil_fraction"])
    conf = max(0.0, min(1.0, 1.0 - 1.2 * sym_w)) * min(1.0, 0.35 + 1.5 * df)
    if conf < 0.32:
        return {}
    out["confidence"] = round(float(conf), 3)
    out["source"] = "stylized_blob"
    return out


def detect_painted_eyes(img: FrontImage, skin: np.ndarray, center_x: float,
                        search: Tuple[float, float, float, float]) -> Dict[str, Any]:
    """Locate a symmetric pair of painted eyes (sclera + iris + lids) on the skin shell.

    search: world region (x0, x1, z0, z1) to examine (eye band of the head).
    Returns {"L": {...}, "R": {...}, "confidence": float} or {} if not found.
    """
    if img.rgb is None or skin is None:
        return {}
    masks = _eye_masks(img.rgb, np.asarray(skin, dtype=np.float64))
    r0, r1 = img.clip_rows(search[2], search[3])
    c0, c1 = img.clip_cols(search[0], search[1])
    roi = np.zeros((img.h, img.w), dtype=bool)
    roi[r0:r1, c0:c1] = True
    white = masks["white"] & roi
    # Sclera blobs grouped with the whole adjacent dark iris/lash paint. A dark iris
    # usually splits the sclera into a medial and a lateral blob, so complete dark
    # components touching the sclera are added (eyebrows/hair do not touch sclera).
    seed = dilate(white, 2)
    eye_like = white.copy()
    dlab, nd = label_components(masks["dark"] & roi)
    if nd:
        touching = np.unique(dlab[seed & (dlab > 0)])
        max_h = 0.42 * max(1e-6, (search[3] - search[2])) / img.px
        for k in touching.tolist():
            ys_k, xs_k = np.nonzero(dlab == k)
            if len(ys_k) == 0:
                continue
            hk = ys_k.max() - ys_k.min() + 1
            wk = xs_k.max() - xs_k.min() + 1
            if hk <= max_h and hk <= 1.6 * wk + 4:
                eye_like[ys_k, xs_k] = True
    eye_like = fill_holes(dilate(eye_like & roi, 1))
    labels, n = label_components(eye_like)
    comps = [c for c in _component_stats(labels, n, img)
             if c["n"] >= 12 and seed[labels == c["label"]].any()]
    if not comps:
        return {}
    px = img.px
    cands = []
    for c in comps:
        sub = labels == c["label"]
        wcount = int((white & sub).sum())
        if wcount < 4:
            continue
        aspect = c["w"] / max(c["h"], px)
        if not (1.15 <= aspect <= 6.5):
            continue
        c["white"] = wcount
        c["aspect"] = aspect
        cands.append(c)
    best = None
    best_score = -1e9
    for a in cands:
        for b in cands:
            if a is b or a["cx"] <= b["cx"]:
                continue
            # a: +X (character left), b: -X (character right)
            if not (a["cx"] > center_x > b["cx"]):
                continue
            da = a["cx"] - center_x
            db = center_x - b["cx"]
            sym = abs(da - db) / max(da, db)
            dz = abs(a["cz"] - b["cz"]) / max(a["w"], b["w"])
            dw = abs(a["w"] - b["w"]) / max(a["w"], b["w"])
            sep = a["cx"] - b["cx"]
            if sym > 0.35 or dz > 0.45 or dw > 0.45:
                continue
            if not (1.2 * max(a["w"], b["w"]) <= sep <= 4.5 * max(a["w"], b["w"])):
                continue
            score = math.log(1 + a["white"] + b["white"]) - 3.0 * sym - 2.0 * dz - 2.0 * dw
            if score > best_score:
                best_score = score
                best = (a, b)
    if best is not None:
        out: Dict[str, Any] = {}
        ok_white = True
        for side, comp in (("L", best[0]), ("R", best[1])):
            meas = _measure_eye(img, masks, labels == comp["label"], side, center_x)
            if meas is None:
                ok_white = False
                break
            d = img.depth_at(0.5 * (meas["x_min"] + meas["x_max"]), 0.5 * (meas["z_min"] + meas["z_max"]), 3)
            meas["front_depth"] = d
            out[side] = meas
        if ok_white:
            wl, wr = out["L"]["width"], out["R"]["width"]
            sym_w = abs(wl - wr) / max(wl, wr)
            conf = max(0.0, min(1.0, 1.0 - 1.5 * sym_w)) * min(1.0, 0.5 + min(out["L"]["white_fraction"], out["R"]["white_fraction"]))
            # A weak "white" pair is often a pair of specular highlights on coloured
            # stylized sclera; let the blob detector compete on confidence.
            if conf < 0.55:
                styl = _detect_stylized_eyes(img, masks, roi, center_x, search)
                if styl and float(styl.get("confidence", 0.0)) > conf + 0.05:
                    return styl
            out["confidence"] = round(float(conf), 3)
            return out
    return _detect_stylized_eyes(img, masks, roi, center_x, search)


# --------------------------------------------------------------------------------------
# Painted mouth detection
# --------------------------------------------------------------------------------------

def _detect_lipped_mouth(img: FrontImage, skin: np.ndarray, center_x: float,
                         search: Tuple[float, float, float, float]) -> Dict[str, Any]:
    """Find a lip region painted redder than the skin and its parting line."""
    if img.rgb is None or skin is None:
        return {}
    skin = np.asarray(skin, dtype=np.float64)
    rgb = img.rgb
    ok = np.isfinite(rgb).all(-1)
    safe = np.where(ok[..., None], rgb, 0.0)
    lum = luminance(safe)
    rg = safe[..., 0] - safe[..., 1]
    s_rg = float(skin[0] - skin[1])
    s_lum = float(luminance(skin[None])[0])
    r0, r1 = img.clip_rows(search[2], search[3])
    c0, c1 = img.clip_cols(search[0], search[1])
    roi = np.zeros(ok.shape, dtype=bool)
    roi[r0:r1, c0:c1] = True
    lipness = rg - s_rg
    sel = roi & ok
    if sel.sum() < 30:
        return {}
    thr = max(0.045, 0.5 * float(np.percentile(lipness[sel], 97)))
    lip = sel & (lipness > thr) & (lum > 0.15 * s_lum)
    lip = erode(dilate(lip, 1), 1)
    labels, n = label_components(dilate(lip, 1))
    comps = _component_stats(labels, n, img)
    comps = [c for c in comps if c["n"] >= 15 and c["w"] > 1.4 * c["h"]]
    if not comps:
        return {}
    # Prefer large, central components.
    comp = max(comps, key=lambda c: c["n"] / (1.0 + 6.0 * abs(c["cx"] - center_x) / max(c["w"], img.px)))
    m = (labels == comp["label"]) & lip
    ys, xs = np.nonzero(m)
    ca, cb = int(xs.min()), int(xs.max())
    span = cb - ca + 1
    if span < 8:
        return {}
    # Parting line per column: darkest row inside the lip band, refined by depth valley.
    line = np.full(img.w, np.nan)
    strength = np.zeros(img.w)
    for c in range(ca, cb + 1):
        rows = np.nonzero(m[:, c])[0]
        if len(rows) < 2:
            continue
        a, b = int(rows.min()), int(rows.max())
        a2, b2 = max(0, a - 1), min(img.h - 1, b + 1)
        seg = lum[a2:b2 + 1, c].copy()
        dep = img.depth[a2:b2 + 1, c]
        if len(seg) < 3:
            continue
        # Penalise the very borders of the lip band (outer vermilion edge shading).
        k = np.arange(len(seg))
        border = np.minimum(k, len(seg) - 1 - k)
        seg = seg + np.where(border < 1, 0.08, 0.0)
        d_ok = np.isfinite(dep)
        if d_ok.sum() >= 3:
            dn = (dep - np.nanmax(dep)) / max(1e-6, float(np.nanmax(dep) - np.nanmin(dep[d_ok])) + 1e-6)
            seg = seg + 0.06 * np.nan_to_num(dn, nan=0.0)
        j = int(np.argmin(seg))
        line[c] = a2 + j
        strength[c] = float(np.mean(lum[a2:b2 + 1, c]) - lum[a2 + j, c])
    cols = np.nonzero(np.isfinite(line))[0]
    if len(cols) < 6:
        return {}
    med = np.copy(line)
    for c in cols:
        lo, hi = max(ca, c - 2), min(cb, c + 2)
        w = line[lo:hi + 1]
        w = w[np.isfinite(w)]
        med[c] = float(np.median(w))
    rad = max(1, int(round(span / 20.0)))
    valid = np.isfinite(med)
    sm = _smooth1d(med, valid, rad)
    # Trim the ends where the painted lip has faded into skin (weak parting signal).
    good = cols[strength[cols] > 0.25 * np.percentile(strength[cols], 75)]
    if len(good) >= 6:
        ca2, cb2 = int(good.min()), int(good.max())
        ca, cb = max(ca, ca2 - 1), min(cb, cb2 + 1)
    n_samp = 15
    sc = np.unique(np.linspace(ca, cb, n_samp).round().astype(int))
    curve = [[float(img.x(c)), float(img.z(sm[c]))] for c in sc if np.isfinite(sm[c])]
    if len(curve) < 5:
        return {}
    center_c = img.col(center_x)
    cz = float(img.z(sm[center_c])) if ca <= center_c <= cb and np.isfinite(sm[center_c]) else float(np.median([p[1] for p in curve]))
    upper_z = float(img.z(ys.min()))
    lower_z = float(img.z(ys.max()))
    front = img.depth[ys, xs]
    front = front[np.isfinite(front)]
    lip_front = float(np.percentile(front, 95)) if front.size else None
    sym = abs((curve[-1][0] - center_x) - (center_x - curve[0][0])) / max(1e-6, curve[-1][0] - curve[0][0])
    conf = max(0.0, min(1.0, 1.0 - 2.5 * sym)) * min(1.0, float(np.median(strength[cols])) / 0.05 + 0.3)
    return {
        "curve": curve,
        "corner_L": curve[-1] if curve[-1][0] > curve[0][0] else curve[0],
        "corner_R": curve[0] if curve[-1][0] > curve[0][0] else curve[-1],
        "center_z": cz,
        "upper_z": upper_z,
        "lower_z": lower_z,
        "lip_front_depth": lip_front,
        "confidence": round(float(conf), 3),
    }


def _detect_darkline_mouth(img: FrontImage, skin: np.ndarray, center_x: float,
                           search: Tuple[float, float, float, float]) -> Dict[str, Any]:
    """Find a thin painted dark mouth line on skin whose lips are not coloured.

    Many stylized / cartoon models (Tripo, Meshy faces with fused lips) paint the
    mouth as a dark parting line on the same cream skin. The lip-colour detector
    above cannot see these; this fallback looks for the darkest thin painted curve
    inside the mouth search band and reconstructs the same curve structure.
    """
    if img.rgb is None or skin is None:
        return {}
    skin = np.asarray(skin, dtype=np.float64)
    rgb = img.rgb
    ok = np.isfinite(rgb).all(-1)
    safe = np.where(ok[..., None], rgb, 0.0)
    lum = luminance(safe)
    s_lum = float(luminance(skin[None])[0])
    if s_lum <= 0.05:
        return {}
    r0, r1 = img.clip_rows(search[2], search[3])
    c0, c1 = img.clip_cols(search[0], search[1])
    if r1 - r0 < 6 or c1 - c0 < 12:
        return {}
    roi = np.zeros(ok.shape, dtype=bool)
    roi[r0:r1, c0:c1] = True
    dark = roi & ok & (lum < 0.62 * s_lum)
    dark = erode(dilate(dark, 1), 1)
    # Bridge hairline gaps (antialiasing / faint centre pixels) so one smile line is
    # one component rather than several collinear fragments.
    labels, n = label_components(dilate(dark, 2))
    comps = _component_stats(labels, n, img)
    wid_lo = float(img.x(c0))
    wid_hi = float(img.x(c1 - 1))
    roi_w = max(1e-6, wid_hi - wid_lo)
    cands = []
    for c in comps:
        if c["n"] < 18:
            continue
        if c["w"] < 1.6 * c["h"]:
            continue
        if not (0.16 * roi_w <= c["w"] <= 0.97 * roi_w):
            continue
        if abs(c["cx"] - center_x) > 0.30 * roi_w:
            continue
        m = (labels == c["label"]) & dark
        vals = lum[m]
        if vals.size < 12:
            continue
        core = float(np.percentile(vals, 25))
        contrast = s_lum - core
        if contrast < 0.13 * s_lum:
            continue
        c2 = dict(c)
        c2["core"] = core
        c2["contrast"] = contrast
        cands.append(c2)
    if not cands:
        return {}
    comp = max(cands, key=lambda c: c["n"] * (1.0 - 2.5 * abs(c["cx"] - center_x) / roi_w))
    m = (labels == comp["label"]) & dark
    ys, xs = np.nonzero(m)
    ca, cb = int(xs.min()), int(xs.max())
    span = cb - ca + 1
    if span < 8:
        return {}
    line = np.full(img.w, np.nan)
    strength = np.zeros(img.w)
    for c in range(ca, cb + 1):
        rows = np.nonzero(m[:, c])[0]
        if len(rows) < 1:
            continue
        vals = lum[rows, c]
        j = int(rows[int(np.argmin(vals))])
        line[c] = j
        strength[c] = float(np.median(lum[r0:r1, c]) - lum[j, c])
    cols = np.nonzero(np.isfinite(line))[0]
    if len(cols) < 6:
        return {}
    med = np.copy(line)
    for c in cols:
        lo, hi = max(ca, c - 2), min(cb, c + 2)
        w = line[lo:hi + 1]
        w = w[np.isfinite(w)]
        med[c] = float(np.median(w))
    sm = _smooth1d(med, np.isfinite(med), max(1, int(round(span / 20.0))))
    sc = np.unique(np.linspace(ca, cb, 15).round().astype(int))
    curve = [[float(img.x(c)), float(img.z(sm[c]))] for c in sc if np.isfinite(sm[c])]
    if len(curve) < 5:
        return {}
    center_c = img.col(center_x)
    cz = (float(img.z(sm[center_c])) if ca <= center_c <= cb and np.isfinite(sm[center_c])
          else float(np.median([p[1] for p in curve])))
    front = img.depth[ys, xs]
    front = front[np.isfinite(front)]
    lip_front = float(np.percentile(front, 95)) if front.size else None
    sym = abs((curve[-1][0] - center_x) - (center_x - curve[0][0])) / max(1e-6, curve[-1][0] - curve[0][0])
    cont = float(np.median(strength[cols])) / max(0.35 * s_lum, 1e-6)
    conf = max(0.0, min(1.0, 1.0 - 2.0 * sym)) * min(1.0, 0.35 + 0.85 * cont)
    if conf < 0.32:
        return {}
    return {
        "curve": curve,
        "corner_L": curve[-1] if curve[-1][0] > curve[0][0] else curve[0],
        "corner_R": curve[0] if curve[-1][0] > curve[0][0] else curve[-1],
        "center_z": cz,
        "upper_z": float(img.z(ys.max())),
        "lower_z": float(img.z(ys.min())),
        "lip_front_depth": lip_front,
        "confidence": round(float(conf), 3),
    }


def detect_painted_mouth(img: FrontImage, skin: np.ndarray, center_x: float,
                         search: Tuple[float, float, float, float]) -> Dict[str, Any]:
    """Find the painted mouth: reddish lip bands first, dark parting line as fallback.

    Returns {"curve": [[x, z], ...], "corner_L": [x, z], "corner_R": [x, z], "center_z",
             "upper_z", "lower_z", "lip_front_depth", "source", "confidence"} or {}.
    """
    best: Dict[str, Any] = {}
    try:
        best = _detect_lipped_mouth(img, skin, center_x, search) or {}
    except Exception:
        best = {}
    if best and float(best.get("confidence", 0.0)) >= 0.40:
        best["source"] = "lip_color"
        return best
    line: Dict[str, Any] = {}
    try:
        line = _detect_darkline_mouth(img, skin, center_x, search) or {}
    except Exception:
        line = {}
    if line and (not best or float(line.get("confidence", 0.0)) >= float(best.get("confidence", 0.0))):
        line["source"] = "dark_line"
        return line
    if best:
        best["source"] = "lip_color"
    return best


# --------------------------------------------------------------------------------------
# Eyeball fit for a painted aperture
# --------------------------------------------------------------------------------------

def fit_eyeball_behind_aperture(rim_xyz: np.ndarray, center_x: float, center_z: float,
                                radius: float, forward_sign: float, clearance: float = 0.012,
                                interior_front: Optional[float] = None) -> Tuple[np.ndarray, Dict[str, float]]:
    """Place a sphere of the given radius so the eyelid margins rest on it.

    rim_xyz: (K, 3) world rim points. Only points whose lateral offset is < 0.92 r
    constrain the depth; the canthi are allowed to lie beyond the silhouette.
    interior_front: forward coordinate of the original painted eye surface (bulge top);
    the cornea apex is kept from protruding more than a small margin beyond it.
    Returns (center (3,), info).
    """
    P = np.asarray(rim_xyz, dtype=np.float64)
    r = float(radius) * (1.0 + clearance)
    lat2 = (P[:, 0] - center_x) ** 2 + (P[:, 2] - center_z) ** 2
    use = lat2 < (0.92 * r) ** 2
    if use.sum() < 3:
        use = lat2 < np.percentile(lat2, 40) + 1e-12
    fwd = P[:, 1] * forward_sign
    cand = fwd[use] - np.sqrt(np.maximum(r * r - lat2[use], 0.0))
    c_fwd = float(np.median(cand))
    info = {"rim_points": int(use.sum()), "fit_spread": float(np.std(cand)) if len(cand) > 1 else 0.0}
    if interior_front is not None:
        apex = c_fwd + float(radius)
        limit = float(interior_front) + 0.06 * float(radius)
        if apex > limit:
            c_fwd -= apex - limit
            info["tucked"] = float(apex - limit)
    return np.array([center_x, c_fwd * forward_sign, center_z]), info
