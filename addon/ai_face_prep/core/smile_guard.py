"""Mouth-smile crease self-check and idempotent chin protection (pure NumPy, no bpy).

`FoldMetric` reproduces the face_diag crease metric on adjacent polygon normals:
`fold_new` = edges with normal angle > 100 deg whose angle grew more than 45 deg from rest,
`fold_gt140` = edges with normal angle > 140 deg.

`damp_new_folds` damps the smile deltas on folded edges and their one-ring neighbours until the
new-crease count reaches the target, so a refined smile never leaves the corner folds behind.
It is idempotent: once `fold_new <= target` it does nothing.
"""
from __future__ import annotations

import numpy as np


class FoldMetric:
    """Crease metric over polygon adjacency for a given mesh topology."""

    def __init__(self, polys):
        self.polys = [list(map(int, p)) for p in polys if len(p) >= 3]
        tri = []
        tri_poly = []
        for pi, vs in enumerate(self.polys):
            for i in range(1, len(vs) - 1):
                tri.append((vs[0], vs[i], vs[i + 1]))
                tri_poly.append(pi)
        self.tri = np.asarray(tri, dtype=np.int64).reshape(-1, 3)
        self.tri_poly = np.asarray(tri_poly, dtype=np.int64)
        self.n_polys = len(self.polys)
        e2p = {}
        for pi, vs in enumerate(self.polys):
            k = len(vs)
            for i in range(k):
                a, b = vs[i], vs[(i + 1) % k]
                key = (a, b) if a < b else (b, a)
                e2p.setdefault(key, []).append(pi)
        ea, eb, pa, pb = [], [], [], []
        n_verts = max((max(vs) for vs in self.polys), default=-1) + 1
        nbr = [set() for _ in range(n_verts)]
        for vs in self.polys:
            for v in vs:
                nbr[v].update(vs)
        for v in range(n_verts):
            nbr[v].discard(v)
        for (a, b), ps in e2p.items():
            if len(ps) == 2:
                ea.append(a)
                eb.append(b)
                pa.append(ps[0])
                pb.append(ps[1])
        self.edge_a = np.asarray(ea, dtype=np.int64)
        self.edge_b = np.asarray(eb, dtype=np.int64)
        self.edge_pa = np.asarray(pa, dtype=np.int64)
        self.edge_pb = np.asarray(pb, dtype=np.int64)
        self.nbr = [np.fromiter(sorted(s), dtype=np.int64) for s in nbr]

    def normals(self, pts):
        p = np.asarray(pts, dtype=float)
        if self.n_polys == 0 or len(p) == 0:
            return np.zeros((self.n_polys, 3))
        a = p[self.tri[:, 0]]
        b = p[self.tri[:, 1]]
        c = p[self.tri[:, 2]]
        tn = np.cross(b - a, c - a)
        pn = np.zeros((self.n_polys, 3))
        np.add.at(pn, self.tri_poly, tn)
        ln = np.linalg.norm(pn, axis=1, keepdims=True)
        return pn / np.where(ln > 1e-12, ln, 1.0)

    def pair_angles(self, pts):
        if len(self.edge_a) == 0:
            return np.zeros(0)
        n = self.normals(pts)
        dots = np.einsum('ij,ij->i', n[self.edge_pa], n[self.edge_pb])
        return np.degrees(np.arccos(np.clip(dots, -1.0, 1.0)))

    def report(self, rest_pts, pose_pts):
        a0 = self.pair_angles(rest_pts)
        a1 = self.pair_angles(pose_pts)
        fold_new = (a1 > 100.0) & ((a1 - a0) > 45.0)
        return {
            'fold_new': int(fold_new.sum()),
            'fold_gt140': int((a1 > 140.0).sum()),
            'rest_gt140': int((a0 > 140.0).sum()),
            'max_crease_inc': float((a1 - a0).max()) if len(a1) else 0.0,
            'fold_new_edges': fold_new,
        }


def damp_new_folds(basis_pts, delta, metric, *, target=0, max_iters=30, lam=0.7, lam_nbr=0.3,
                   stall_iters=6):
    """Flatten new creases in a displacement field by Laplacian smoothing around folded edges.

    `delta` is the combined displacement (world/object space) of the keys being refined.
    Folded-edge vertices move toward their neighbours' delta and one-ring neighbours blend
    partway, so the field stays continuous. The best state is kept and returned; once no
    smoothing step lowers the fold count the input is returned unchanged (idempotent re-runs).

    3.2.11 first shipped a multiplicative shrink (delta *= 0.65 on folded vertices). It cleared
    smile-only folds but made smile+jawOpen combinations crease more: local shrinking creates a
    kink. Smoothing the displacement vector itself improved every face_diag combo on Thanos
    (smile 6->1, smile+jawOpen 20->17 / 32->27) instead of trading one pose for another.
    """
    basis = np.asarray(basis_pts, dtype=float)
    d = np.asarray(delta, dtype=float).copy()
    rep = metric.report(basis, basis + d)
    info = {
        'fold_new_rest': 0,
        'fold_new_before': rep['fold_new'],
        'fold_gt140_before': rep['fold_gt140'],
        'fold_new_after': rep['fold_new'],
        'fold_gt140_after': rep['fold_gt140'],
        'iters': 0,
        'target': int(target),
        'lam': float(lam),
        'lam_nbr': float(lam_nbr),
    }
    n = len(basis)
    if n == 0:
        return d, info
    if rep['fold_new'] <= target:
        info['max_delta_mm'] = float(np.linalg.norm(d, axis=1).max() * 1000.0)
        info['change_mm'] = 0.0
        return d, info

    best_d = d.copy()
    best_folds = rep['fold_new']
    stall = 0
    for it in range(1, max_iters + 1):
        edges = np.flatnonzero(rep['fold_new_edges'])
        if len(edges) == 0:
            break
        folded = np.unique(np.concatenate([metric.edge_a[edges], metric.edge_b[edges]]))
        nd = d.copy()
        ring = set()
        for v in folded.tolist():
            nbr = metric.nbr[v]
            if len(nbr):
                nd[v] = (1.0 - lam) * d[v] + lam * d[nbr].mean(axis=0)
                ring.update(nbr.tolist())
        ring -= set(folded.tolist())
        for u in ring:
            nbr = metric.nbr[u]
            if len(nbr):
                nd[u] = (1.0 - lam_nbr) * d[u] + lam_nbr * d[nbr].mean(axis=0)
        d = nd
        rep = metric.report(basis, basis + d)
        info['iters'] = it
        if rep['fold_new'] < best_folds:
            best_folds = rep['fold_new']
            best_d = d.copy()
            stall = 0
        else:
            stall += 1
            if stall >= stall_iters:
                break
        if rep['fold_new'] <= target:
            best_d = d.copy()
            break
    d = best_d
    rep = metric.report(basis, basis + d)
    info['fold_new_after'] = rep['fold_new']
    info['fold_gt140_after'] = rep['fold_gt140']
    info['max_delta_mm'] = float(np.linalg.norm(d, axis=1).max() * 1000.0)
    info['change_mm'] = float(np.linalg.norm(d - np.asarray(delta, dtype=float), axis=1).max() * 1000.0)
    return d, info


def chin_keep_factors(zs, z_chin, head_h):
    """Return (keep, chin_hi): smooth chin protection factor, 0 at chin_lo, 1 at chin_hi."""
    zs = np.asarray(zs, dtype=float)
    chin_lo = float(z_chin) + 0.015 * float(head_h)
    chin_hi = float(z_chin) + 0.165 * float(head_h)
    span = max(chin_hi - chin_lo, 1e-5)
    t = np.clip((zs - chin_lo) / span, 0.0, 1.0)
    return t ** 1.65, chin_hi


def cap_chin_delta(basis_z, delta, z_chin, head_h):
    """Idempotent chin protection: cap |delta| at d_ref * keep(z) below chin_hi.

    `d_ref` is the largest displacement among vertices above chin_hi, so the chin keeps a natural
    fraction of the smile instead of being clamped by repeated multiplication on re-runs.
    """
    basis_z = np.asarray(basis_z, dtype=float)
    d = np.asarray(delta, dtype=float).copy()
    if len(d) == 0:
        return d, {'d_ref': 0.0, 'capped': 0}
    keep, chin_hi = chin_keep_factors(basis_z, z_chin, head_h)
    mag = np.linalg.norm(d, axis=1)
    above = (basis_z >= chin_hi) & (mag > 1e-12)
    d_ref = float(mag[above].max()) if above.any() else float(mag.max())
    cap = d_ref * keep
    below = basis_z < chin_hi
    scale = np.ones(len(d), dtype=float)
    over = below & (mag > 1e-12) & (mag > cap + 1e-12)
    scale[over] = cap[over] / mag[over]
    d *= scale[:, None]
    return d, {'d_ref': d_ref, 'capped': int(over.sum()), 'chin_hi': float(chin_hi)}
