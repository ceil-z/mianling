"""Conservative local oral-fragment cleanup (GPL-3.0-or-later).

Positions are world-space (x, forward, z), with forward positive.
This does not weld, dissolve, reproject or edit any connected facial surface.
"""
# Modified 2026-12-06 for MianLing / AI Face Prep 3.1.1.
import math
from collections import Counter, defaultdict
from itertools import product


def _edge(a, b):
    return (a, b) if a < b else (b, a)


def _components(n, edges):
    adjacency = [[] for _ in range(n)]
    for a, b in edges:
        adjacency[a].append(b)
        adjacency[b].append(a)
    labels = [-1] * n
    components = []
    for start in range(n):
        if labels[start] != -1:
            continue
        label = len(components)
        stack = [start]
        labels[start] = label
        vertices = []
        while stack:
            v = stack.pop()
            vertices.append(v)
            for other in adjacency[v]:
                if labels[other] == -1:
                    labels[other] = label
                    stack.append(other)
        components.append(vertices)
    return components, labels


def select_oral_fragments(positions, edges, faces, rim, protected,
                          head_height, head_depth, chin_z,
                          max_vertices=128, max_faces=192):
    """Return detached open sheets eligible for removal, plus diagnostic counts.

    Require a reliable measured rim, whole-component containment, actual faces
    and open boundary edges. Protect the principal shell, every component
    connected to any rim/protected vertex, and sheets that share a coincident
    boundary edge with protected skin (e.g. UV-split geometry). Components
    touching another component at only a position are not topologically joined.
    Uncertain, oversized, closed or out-of-region components are left alone.
    """
    report = {"islands": 0, "vertices": 0, "faces": 0,
              "seam_protected": 0, "closed_protected": 0,
              "seam_vertex_indices": []}
    if not positions or len(set(rim)) < 4 or not faces:
        return [], report
    if not all(math.isfinite(float(v)) and float(v) > 0
               for v in (head_height, head_depth)):
        return [], report
    if any(i < 0 or i >= len(positions) for i in rim):
        return [], report

    rim_points = [positions[i] for i in rim]
    if not all(math.isfinite(v) for p in rim_points for v in p):
        return [], report
    xs, fs, zs = zip(*rim_points)
    width = max(xs) - min(xs)
    if not (0.018 * head_height < width < 1.25 * head_height):
        return [], report

    # The measured rim rather than a global head-centered box is the anchor.
    # A small margin permits the cut-off lower-lip flaps seen on stylized heads.
    x_pad = min(0.09 * width, 0.035 * head_height)
    z_pad = min(0.075 * head_height, max(0.034 * head_height, 0.12 * width))
    low_z = max(float(chin_z) + 0.018 * head_height, min(zs) - z_pad)
    high_z = max(zs) + z_pad
    low_f = min(fs) - 0.38 * head_depth
    high_f = max(fs) + 0.055 * head_depth
    bounds = ((min(xs) - x_pad, max(xs) + x_pad),
              (low_f, high_f), (low_z, high_z))
    if low_z >= high_z:
        return [], report

    def inside(p, margin=0.0):
        return all(math.isfinite(v) and lo - margin <= v <= hi + margin
                   for v, (lo, hi) in zip(p, bounds))

    components, labels = _components(len(positions), edges)
    if len(components) < 2:
        return [], report
    protected_labels = {max(range(len(components)), key=lambda k: len(components[k]))}
    protected_labels.update(labels[i] for i in set(rim) | set(protected)
                            if 0 <= i < len(positions))

    # Only a limited number of small, fully local components can be candidates.
    candidates = {}
    for label, vertices in enumerate(components):
        if label in protected_labels or not 3 <= len(vertices) <= max_vertices:
            continue
        if not all(inside(positions[i]) for i in vertices):
            continue
        candidates[label] = vertices
    if not candidates:
        return [], report

    face_counts = Counter()
    edge_face_counts = Counter()
    for face in faces:
        if len(face) < 3:
            continue
        label = labels[face[0]]
        face_counts[label] += 1
        for a, b in zip(face, face[1:] + face[:1]):
            edge_face_counts[_edge(a, b)] += 1
    boundaries = defaultdict(list)
    for edge, count in edge_face_counts.items():
        if count == 1:
            boundaries[labels[edge[0]]].append(edge)

    # Geometric seam safeguard: a split UV seam can be a disconnected BMesh
    # component despite sharing the same real skin boundary. Never delete it.
    tolerance = max(1e-9, 0.00004 * head_height)
    offsets = tuple(product((-1, 0, 1), repeat=3))
    def cell(p):
        return tuple(math.floor(v / tolerance) for v in p)
    def near(a, b):
        return sum((x-y)**2 for x, y in zip(a, b)) <= tolerance**2

    skin_boundary = defaultdict(list)
    # Include genuine rim edges even when extrusion has made them internal.
    protected_edges = {_edge(a, b) for a, b in zip(rim, rim[1:] + rim[:1])}
    for label in protected_labels:
        protected_edges.update(boundaries.get(label, ()))
    for a, b in protected_edges:
        pa, pb = positions[a], positions[b]
        if not all(math.isfinite(v) for p in (pa, pb) for v in p):
            continue
        if inside(pa, tolerance) or inside(pb, tolerance):
            skin_boundary[cell(pa)].append((pa, pb))
            skin_boundary[cell(pb)].append((pb, pa))

    def shares_skin_edge(label):
        for a, b in boundaries.get(label, ()):
            pa, pb = positions[a], positions[b]
            c = cell(pa)
            for delta in offsets:
                key = tuple(x+y for x, y in zip(c, delta))
                if any(near(pa, qa) and near(pb, qb)
                       for qa, qb in skin_boundary.get(key, ())):
                    return True
        return False

    accepted = []
    for label, vertices in candidates.items():
        nf = face_counts[label]
        if not 1 <= nf <= max_faces:
            continue
        if not boundaries.get(label):
            report["closed_protected"] += 1
            continue
        if shares_skin_edge(label):
            report["seam_protected"] += 1
            report["seam_vertex_indices"].extend(vertices)
            continue
        accepted.append(vertices)
        report["islands"] += 1
        report["vertices"] += len(vertices)
        report["faces"] += nf
    return accepted, report
