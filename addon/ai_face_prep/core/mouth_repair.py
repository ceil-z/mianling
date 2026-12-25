# Modified 2026-12-06: pre-cut oral sheet removal using original facial depth reference.
# Modified 2026-12-06: conservative mouth-local detached fragment cleanup, GPL-3.0-or-later.
"""Surgical Mouth, Lip Separation, Oral Cavity, 3D Teeth & Solid Tongue Generator.

Handles both:
1. Tripo-style character meshes with tangled/welded inner mouth cavities, broken single-sided
   teeth curtains, non-manifold edges, thin open tongue shells, and touching/fused lips.
2. Watertight sealed AI meshes with no mouth slit or oral cavity.

Replaces defective interior geometry with a clean, watertight, quad-ring oral cavity bag
assigned to a dedicated mucosa material, cleanly parts upper & lower lips with topological
chain precision (preventing Faceit weight cross-bleeding), and builds sculpted 3D Upper Teeth,
Lower Teeth, and a watertight manifold 3D Tongue ready for Faceit rigging.
"""

from __future__ import annotations

import heapq
import json
import math
import numpy as np

from .jaw_geometry import collapsed_fan, jaw_weights, solve_jaw
from .oral_island_cleanup import select_oral_fragments
from .oral_depth_cleanup import build_oral_reference, select_recessed_oral_sheets
from .generic_face_rules import mouth_loop_max_x_span
from .feature_controls import geometry_features
from .oral_profiles import tooth_variant, tongue_factors, capture_proposal, apply_guarded_profiles
from .model_adaptation import choose_human_profile, human_canine_height, canine_bite_tip, tongue_vertical_delta
from .tongue_shape import choose_tongue_profile, rounded_tongue_point, blend_root
from typing import Any, Dict, List, Optional, Set, Tuple

import bmesh
import bpy
from mathutils import Vector

from .eye_repair import _add_body_head_rigging, _set_mianling_vgroup
from .face_analyzer import (
    _load_main_albedo_pixels,
    clear_stale_custom_normals,
    find_body_armature,
    world_normal_matrix,
)



def _prepare_mouth_layers(bm, needs_deform):
    """Allocate every required CustomData layer before retaining BMesh element handles.

    Adding a layer can invalidate existing Python BMesh wrappers. Do not add a
    vertex/loop layer later while rim, bind-offset or cavity handles are live.
    """
    if bm.verts.layers.float.get("afp_jaw_weight") is None:
        bm.verts.layers.float.new("afp_jaw_weight")
    if bm.verts.layers.int.get("afp_lip_side") is None:
        bm.verts.layers.int.new("afp_lip_side")
    if bm.loops.layers.uv.active is None:
        bm.loops.layers.uv.new("UVMap")
    if needs_deform:
        bm.verts.layers.deform.verify()
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()


def _delete_faces_local(bm, faces, preserve=()):
    """Remove only the selected faces and their now-unused edges/vertices.

    Never use a cascading face-delete while retaining the lip rim; never
    sweep unrelated loose geometry elsewhere on the character.
    """
    faces = list(faces)
    if any(not f.is_valid for f in faces):
        raise ValueError("待清理口腔包含失效面，未提交网格修改。")
    protected = set(preserve)
    touched_edges = list({e for f in faces for e in f.edges})
    touched_verts = list({v for f in faces for v in f.verts})
    face_set = set(faces)
    for v in protected:
        if not v.is_valid or not any(f not in face_set for f in v.link_faces):
            raise ValueError("唇缘顶点缺少外侧皮肤连接，停止切割。")
    for f in faces:
        if not f.is_valid:
            raise ValueError("清理口腔时面引用失效，停止切割。")
        bm.faces.remove(f)
    for e in touched_edges:
        if e.is_valid and not e.link_faces:
            bm.edges.remove(e)
    for v in touched_verts:
        if v.is_valid and not v.link_faces and not v.link_edges:
            if v in protected:
                raise ValueError("清理内腔会破坏唇缘，停止切割。")
            bm.verts.remove(v)
    if any(not v.is_valid for v in preserve):
        raise ValueError("清理后唇缘顶点已失效，停止切割。")
    return len(faces)


def _append_cavity_ring(bm, ring):
    """Create a single connected quad ring without a bulk extrusion operator.

    The example vertex copies source CustomData, including deform weights.
    Exact old-to-new correspondence is kept instead of guessing by position.
    """
    if len(ring) < 3 or any(not v.is_valid for v in ring):
        raise ValueError("生成口腔内壁前检测到失效唇缘。")
    if len(set(ring)) != len(ring):
        raise ValueError("口腔内壁环存在重复顶点。")
    for a, b in zip(ring, ring[1:] + ring[:1]):
        edge = bm.edges.get((a, b))
        if edge is None or not edge.is_boundary:
            raise ValueError("口腔挤出环不是有效边界。")
    new_ring = [bm.verts.new(v.co.copy(), v) for v in ring]
    faces = []
    n = len(ring)
    for i in range(n):
        j = (i + 1) % n
        faces.append(bm.faces.new((ring[i], ring[j], new_ring[j], new_ring[i])))
    edges = [bm.edges.get((new_ring[i], new_ring[(i+1)%n])) for i in range(n)]
    if any(e is None or not e.is_valid or not e.is_boundary for e in edges):
        raise ValueError("口腔内壁新环生成失败。")
    return new_ring, edges, faces


def _order_boundary_loop(loop_edges: List[bmesh.types.BMEdge]) -> List[bmesh.types.BMVert]:
    """Return vertices of a boundary edge loop/chain in order (handles degree-1 endpoints safely)."""
    if not loop_edges:
        return []
    adj: Dict[bmesh.types.BMVert, List[bmesh.types.BMVert]] = {}
    for e in loop_edges:
        v0, v1 = e.verts[0], e.verts[1]
        adj.setdefault(v0, []).append(v1)
        adj.setdefault(v1, []).append(v0)

    # Start at a degree-1 endpoint if open chain; otherwise start at a clean degree-2 vertex
    endpoints = [v for v, nbrs in adj.items() if len(nbrs) == 1]
    deg2 = [v for v, nbrs in adj.items() if len(nbrs) == 2]
    start = endpoints[0] if endpoints else (deg2[0] if deg2 else next(iter(adj.keys())))
    ordered = [start]
    visited = {start}
    cur = start
    while True:
        nbrs = [n for n in adj.get(cur, []) if n not in visited]
        if not nbrs:
            break
        # Prefer continuing along degree-2 vertices before branching
        nbrs.sort(key=lambda n: abs(len(adj.get(n, [])) - 2))
        cur = nbrs[0]
        ordered.append(cur)
        visited.add(cur)
    return ordered


def _get_main_shell_verts(bm: bmesh.types.BMesh) -> Set[bmesh.types.BMVert]:
    """Return the vertex set of the single largest connected component of `bm`.
    Prevents mouth slit cutting & boundary loop detection from ever snapping onto detached
    whisker strips, cheek fur cards, beard islands, or floating accessories!"""
    visited: Set[bmesh.types.BMVert] = set()
    best: Set[bmesh.types.BMVert] = set()
    for v in bm.verts:
        if v in visited:
            continue
        st = [v]
        visited.add(v)
        comp: Set[bmesh.types.BMVert] = set()
        while st:
            cur = st.pop()
            comp.add(cur)
            for e in cur.link_edges:
                o = e.other_vert(cur)
                if o not in visited:
                    visited.add(o)
                    st.append(o)
        if len(comp) > len(best):
            best = comp
    return best


def _find_mouth_boundary_loop(
    bm: bmesh.types.BMesh,
    mw,
    cx: float,
    mouth_z: float,
    head_h: float,
    head_w: float,
    lip_outer_y: Optional[float] = None,
    forward_sign: float = -1.0,
    head_d: float = 0.20,
    main_shell_verts: Optional[Set[bmesh.types.BMVert]] = None,
    mouth_w: Optional[float] = None,
) -> Tuple[List[bmesh.types.BMEdge], List[bmesh.types.BMVert]]:
    """Find the largest boundary edge loop strictly on the FRONT mouth opening zone of the main
    head shell (ignoring open back-of-head hair/fur-card loops & detached whisker strips!)."""
    bm.edges.index_update()
    bm.edges.ensure_lookup_table()
    if main_shell_verts is None:
        main_shell_verts = _get_main_shell_verts(bm)
    visited_e: Set[int] = set()
    best_edges: List[bmesh.types.BMEdge] = []
    lip_fwd = (lip_outer_y * forward_sign) if lip_outer_y is not None else None
    for e in bm.edges:
        if not e.is_boundary or e.index in visited_e:
            continue
        if main_shell_verts and e.verts[0] not in main_shell_verts:
            continue
        stack = [e]
        visited_e.add(e.index)
        comp_edges = []
        comp_verts = set()
        while stack:
            ce = stack.pop()
            comp_edges.append(ce)
            for v in ce.verts:
                comp_verts.add(v)
                for ne in v.link_edges:
                    if ne.is_boundary and ne.index not in visited_e:
                        visited_e.add(ne.index)
                        stack.append(ne)
        cs = [mw @ v.co for v in comp_verts]
        ctr = sum(cs, Vector()) / max(len(cs), 1)
        x_span = (max(p.x for p in cs) - min(p.x for p in cs)) if cs else 0.0
        # 3.2.9: wide animal mouths (frog/toad/beak) can span almost the full head width;
        # scale the cap with the measured mouth width instead of rejecting them outright.
        max_x_span = mouth_loop_max_x_span(head_w, mouth_w)
        if x_span > max_x_span:
            continue
        if lip_fwd is not None and (ctr.y * forward_sign) < (lip_fwd - 0.34 * head_d):
            continue
        if abs(ctr.z - mouth_z) < 0.16 * head_h and abs(ctr.x - cx) < 0.25 * head_w:
            if len(comp_edges) > len(best_edges):
                best_edges = comp_edges

    ordered_verts = _order_boundary_loop(best_edges)
    return best_edges, ordered_verts


def _remove_detached_tongue_islands(
    bm: bmesh.types.BMesh,
    mw,
    cx: float,
    mouth_z: float,
    lip_outer_y: float,
    forward_sign: float,
    head_h: float,
    head_w: float,
    head_d: float,
    protected=(),
) -> int:
    """Remove any small disconnected low-poly tongue/teeth islands sitting inside the mouth."""
    bm.verts.index_update()
    bm.verts.ensure_lookup_table()
    visited: Set[int] = set()
    comps: List[List[bmesh.types.BMVert]] = []
    for v in bm.verts:
        if v.index in visited:
            continue
        stack = [v]
        visited.add(v.index)
        comp = []
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for e in cur.link_edges:
                o = e.other_vert(cur)
                if o.index not in visited:
                    visited.add(o.index)
                    stack.append(o)
        comps.append(comp)

    comps.sort(key=len, reverse=True)
    to_delete = []
    protected = set(protected)
    for comp in comps[1:]:
        if any(v in protected for v in comp):
            continue
        if not (10 <= len(comp) <= 700):
            continue
        cs = [mw @ v.co for v in comp]
        ctr = sum(cs, Vector()) / len(cs)
        if (
            abs(ctr.z - mouth_z) < 0.16 * head_h
            and abs(ctr.x - cx) < 0.20 * head_w
            and (ctr.y - lip_outer_y) * forward_sign < 0.08 * head_d
            and (ctr.y - lip_outer_y) * forward_sign > -0.60 * head_d
        ):
            to_delete.extend(comp)
    # One operation, after all components have been classified.
    count = len(to_delete)
    if to_delete:
        bmesh.ops.delete(bm, geom=to_delete, context="VERTS")
    return count




def _oral_topology_snapshot(bm, mw, forward_sign):
    bm.verts.index_update()
    bm.verts.ensure_lookup_table()
    handles = list(bm.verts)
    points = []
    for v in handles:
        p = mw @ v.co
        points.append((float(p.x), float(p.y)*forward_sign, float(p.z)))
    edges = [tuple(v.index for v in e.verts) for e in bm.edges]
    faces = [tuple(v.index for v in f.verts) for f in bm.faces]
    return handles, points, edges, faces


def _capture_original_oral_reference(bm, mw, cx, mouth_z, mouth_w,
                                    lip_outer_y, forward_sign,
                                    head_h, head_w, head_d, z_chin):
    # The original mouth may be sealed, so an estimated reference is allowed
    # only if the measured facial shell gives enough local support.
    edges, rim = _find_mouth_boundary_loop(
        bm, mw, cx, mouth_z, head_h, head_w,
        lip_outer_y=lip_outer_y, forward_sign=forward_sign, head_d=head_d,
        mouth_w=mouth_w)
    if not _valid_lip_loop(edges, rim, mw, mouth_w):
        rim = []
    handles, points, edges, faces = _oral_topology_snapshot(bm, mw, forward_sign)
    reference = build_oral_reference(
        points, edges, faces, [v.index for v in rim], cx, mouth_z, mouth_w,
        lip_outer_y*forward_sign, head_h, head_d, z_chin)
    # build_oral_reference may reject the candidate loop; then its own
    # estimated facial-shell anchor is used, without protecting that loop.
    if reference is None or not reference["used_measured_rim"]:
        rim = []
    return reference, rim


def _remove_depth_confirmed_oral_sheets(bm, mw, rim, protected,
                                       forward_sign, reference, original=False):
    # Preserve valid handles. The legacy flood can legitimately remove
    # portions of a pre-existing seam during its own surgical cut.
    rim = list(rim)
    protected = set(rim) | {v for v in protected if v.is_valid}
    if any(not v.is_valid for v in rim):
        raise ValueError("口腔深度复检前唇缘失效，未提交网格。")
    handles, points, edges, faces = _oral_topology_snapshot(bm, mw, forward_sign)
    selected, report = select_recessed_oral_sheets(
        points, edges, faces, [v.index for v in rim], [v.index for v in protected],
        reference, original=original)
    retained = {handles[i] for i in report.pop("seam_vertex_indices", [])}
    protected.update(retained)
    remove = [handles[i] for comp in selected for i in comp]
    if any(v in protected for v in remove):
        raise RuntimeError("口腔深度检测触及保护顶点，停止提交。")
    if remove:
        bmesh.ops.delete(bm, geom=remove, context="VERTS")
    if any(not v.is_valid for v in protected):
        raise RuntimeError("口腔深度清理损伤保护顶点，停止提交。")
    bm.verts.index_update()
    bm.verts.ensure_lookup_table()
    bm.edges.index_update()
    bm.edges.ensure_lookup_table()
    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    return report, retained


def _remove_local_oral_fragments(bm, mw, rim, protected, forward_sign,
                                  head_h, head_d, z_chin):
    """Remove only small, disconnected open mouth-local surfaces.

    Called before new oral geometry and again before committing the BMesh.
    All protected vertex handles must survive the operation.
    """
    rim = list(rim)
    protected = set(protected) | set(rim)
    if len(rim) < 4 or any(not v.is_valid for v in protected):
        raise ValueError("口腔孤岛复检前唇缘或保护顶点已失效，未提交切割。")
    bm.verts.index_update()
    bm.verts.ensure_lookup_table()
    handles = list(bm.verts)
    positions = []
    for v in handles:
        p = mw @ v.co
        positions.append((float(p.x), float(p.y) * forward_sign, float(p.z)))
    edges = [tuple(v.index for v in e.verts) for e in bm.edges]
    faces = [tuple(v.index for v in f.verts) for f in bm.faces]
    components, report = select_oral_fragments(
        positions, edges, faces, [v.index for v in rim],
        [v.index for v in protected], head_h, head_d, z_chin)
    retained_seams = {handles[i] for i in report.pop("seam_vertex_indices", [])}
    protected.update(retained_seams)
    remove = [handles[i] for component in components for i in component]
    if any(v in protected for v in remove):
        raise RuntimeError("口腔孤岛分类触及保护顶点，已停止提交。")
    if remove:
        bmesh.ops.delete(bm, geom=remove, context="VERTS")
    if any(not v.is_valid for v in protected):
        raise RuntimeError("清理孤岛后唇缘或保护顶点失效，已停止提交。")
    bm.verts.index_update()
    bm.verts.ensure_lookup_table()
    bm.edges.index_update()
    bm.edges.ensure_lookup_table()
    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    return report, retained_seams


def _flood_clear_existing_cavity(
    bm: bmesh.types.BMesh,
    mw,
    cx: float,
    mouth_z: float,
    z_chin: float,
    chin_tip_y: float,
    mouth_half_w: float,
    lip_outer_y: float,
    forward_sign: float,
    head_h: float,
    head_d: float,
) -> int:
    """Flood-fill from interior oral cavity / broken teeth boundary seeds & delete all tangled
    interior cavity/teeth faces strictly behind the clean curved inner-lip perimeter.

    Exterior-skin-safe for receding chins (cartoon/Pixar) AND protruding chins (realistic):
    uses world-space normals + interpolated front facial profile (lip_outer_y -> chin_tip_y)
    so outer lower lip, chin front, cheeks, and neck skin can NEVER be eroded!
    """
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    nmat = world_normal_matrix(mw)

    lip_cut_depth = 0.022 * head_d
    corner_curve = 0.036 * head_d

    def front_profile_fwd(z: float) -> float:
        """Approximate frontmost outer facial surface forward-coord at height z (handles receding chins!)."""
        if z >= mouth_z:
            return lip_outer_y * forward_sign
        t_ch = min(1.0, (mouth_z - z) / max(mouth_z - z_chin, 1e-4))
        y_interp = lip_outer_y * (1.0 - t_ch) + chin_tip_y * t_ch
        return y_interp * forward_sign

    def is_behind_lip_cut(pt: Vector) -> bool:
        t = min(1.25, abs(pt.x - cx) / max(mouth_half_w, 1e-5))
        cut_fwd = front_profile_fwd(pt.z) - lip_cut_depth - corner_curve * (t * t)
        return (pt.y * forward_sign) < cut_fwd

    def is_exterior_face_skin(c: Vector, wn: Vector, is_boundary_sheet: bool = False) -> bool:
        """True if face belongs to outer facial skin (lower lip, receding chin, cheeks, or neck)."""
        cf = c.y * forward_sign
        # 1. Outer chin underside (below mouth_z pointing downward)
        if c.z < mouth_z - 0.020 * head_h and wn.z < -0.30:
            return True
        # 2. Forward-facing outer lip / receding chin / philtrum skin!
        #    Note: interior cavity roof points DOWN (wn.z < -0.3), floor points UP (wn.z > +0.3),
        #    side walls point INWARD ((c.x-cx)*wn.x < 0), and deep throat sits > 0.14*head_d behind face!
        if not is_boundary_sheet and (wn.y * forward_sign) > 0.32:
            if cf > front_profile_fwd(c.z) - 0.085 * head_d:
                return True
        # 3. Outer lateral cheeks (pointing outward laterally + forward, strictly near outer front skin!)
        if abs(c.x - cx) > mouth_half_w * 0.72 and (c.x - cx) * wn.x > 0.0 and (wn.y * forward_sign) > 0.20:
            if cf > front_profile_fwd(c.z) - 0.085 * head_d:
                return True
        # 4. Back/side of neck behind jaw
        if (wn.y * forward_sign) < -0.45 and cf < (lip_outer_y * forward_sign) - 0.25 * head_d:
            return True
        return False

    # Strict vertical & depth guard: stay well above chin underside, below nose, and IN FRONT OF neck!
    z_lo = max(z_chin + 0.045 * head_h, mouth_z - 0.16 * head_h)
    z_hi = mouth_z + 0.14 * head_h
    # 3.2.7: cover the full original cavity bag (Tripo/Meshy bags can reach ~0.44*head_d deep);
    # leftover deep bag walls otherwise get jawOpen weights and swing up into the open mouth roof.
    max_cav_depth = min(0.50 * head_d, 0.48 * head_h)
    back_limit_fwd = (lip_outer_y * forward_sign) - max_cav_depth

    # 3.2.9: protect the front-visible outer skin with ray-cast visibility.
    # The flat-plane heuristics above assume a narrow/frontally flat mouth; on wide
    # curved mouths (frog/toad/muzzle animals) the outer cheeks recede far behind the
    # center plane and were misclassified as "deep cavity", punching huge holes in the face.
    # A front-facing orthographic ray from each local face center hits the first visible
    # surface at that pixel: outer skin/cavity faces that the ray hits are protected, while
    # the occluded old cavity bag behind the skin is still cleared.
    from mathutils.bvhtree import BVHTree
    bm.faces.index_update()
    bm.verts.index_update()
    _bvh = BVHTree.FromBMesh(bm)
    _world_fwd = Vector((0.0, float(forward_sign), 0.0))
    _mw_inv = mw.inverted()
    _local_fwd_vec = _mw_inv.to_3x3() @ (_world_fwd * (0.5 * head_d))
    _ray_len = max(_local_fwd_vec.length, 1e-6)
    _ray_dir = -_local_fwd_vec.normalized()
    _vis_win_lo = z_lo - 0.05 * head_h
    _vis_win_hi = z_hi + 0.03 * head_h
    _vis_x = mouth_half_w * 1.45
    visible_outer: Set[bmesh.types.BMFace] = set()
    for f in bm.faces:
        c = mw @ f.calc_center_median()
        if abs(c.x - cx) > _vis_x or not (_vis_win_lo < c.z < _vis_win_hi):
            continue
        lc = f.calc_center_median()
        hit = _bvh.ray_cast(lc + _local_fwd_vec, _ray_dir, _ray_len * 2.0)
        if hit[0] is not None and hit[2] == f.index:
            visible_outer.add(f)

    # 1. Seed from interior mouth boundary edges (Thanos 52-vert broken teeth OR Boy 28-vert upper teeth plate)
    seeds: Set[bmesh.types.BMFace] = set()
    boundary_seed_faces: Set[bmesh.types.BMFace] = set()
    for e in bm.edges:
        if not e.is_boundary:
            continue
        ec = mw @ (0.5 * (e.verts[0].co + e.verts[1].co))
        ecf = ec.y * forward_sign
        if (
            abs(ec.x - cx) < mouth_half_w * 1.15
            and z_lo <= ec.z <= z_hi
            and back_limit_fwd < ecf < (front_profile_fwd(ec.z) - 0.02 * head_d)
        ):
            for f in e.link_faces:
                fc = mw @ f.calc_center_median()
                wn = (nmat @ f.normal).normalized()
                if z_lo <= fc.z <= z_hi and is_behind_lip_cut(fc) and not is_exterior_face_skin(fc, wn, is_boundary_sheet=True) and f not in visible_outer:
                    seeds.add(f)
                    boundary_seed_faces.add(f)

    # 2. Also seed deep interior cavity faces (handles closed original oral cavity bags behind
    #    sealed/touching lips, while strictly excluding receding outer lower lip, chin, cheeks & neck!)
    for f in bm.faces:
        c = mw @ f.calc_center_median()
        cf = c.y * forward_sign
        if not (
            abs(c.x - cx) < mouth_half_w * 0.95
            and z_lo < c.z < z_hi
            and back_limit_fwd < cf < (front_profile_fwd(c.z) - 0.095 * head_d)
        ):
            continue
        wn = (nmat @ f.normal).normalized()
        if f in visible_outer or is_exterior_face_skin(c, wn, is_boundary_sheet=False):
            continue
        seeds.add(f)

    if not seeds:
        return 0

    in_cavity: Set[bmesh.types.BMFace] = set(seeds)
    stack = list(seeds)
    while stack:
        cf = stack.pop()
        from_bdry = cf in boundary_seed_faces
        for e in cf.edges:
            is_t_junction = len(e.link_faces) > 2
            for nf in e.link_faces:
                if nf in in_cavity or nf in visible_outer:
                    continue
                c = mw @ nf.calc_center_median()
                if not (
                    abs(c.x - cx) < mouth_half_w * 1.18
                    and z_lo <= c.z <= z_hi
                    and (c.y * forward_sign) > back_limit_fwd
                    and is_behind_lip_cut(c)
                ):
                    continue
                wn = (nmat @ nf.normal).normalized()
                # NEVER jump across a non-manifold T-junction onto forward-facing outer lip skin!
                if is_t_junction and (wn.y * forward_sign) > 0.25:
                    continue
                if is_exterior_face_skin(c, wn, is_boundary_sheet=from_bdry and (c.y * forward_sign) < front_profile_fwd(c.z) - 0.045 * head_d):
                    continue
                in_cavity.add(nf)
                if from_bdry:
                    boundary_seed_faces.add(nf)
                stack.append(nf)

    deleted_faces = len(in_cavity)
    _delete_faces_local(bm, in_cavity)

    # Iterative stray interior corner-flap cleanup: removes leftover dangling ear-triangles
    # hanging inside the left/right mouth corners strictly behind the outer lip perimeter!
    for _ in range(6):
        bm.faces.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        stray_flaps: List[bmesh.types.BMFace] = []
        for f in bm.faces:
            c = mw @ f.calc_center_median()
            cf = c.y * forward_sign
            if not (
                abs(c.x - cx) < mouth_half_w * 1.18
                and z_lo <= c.z <= z_hi
                and back_limit_fwd < cf < (front_profile_fwd(c.z) - 0.048 * head_d)
                and is_behind_lip_cut(c)
            ):
                continue
            n_bdry_edges = sum(1 for e in f.edges if e.is_boundary)
            all_verts_bdry = all(v.is_boundary for v in f.verts)
            if f in visible_outer:
                continue
            if n_bdry_edges >= 2 or (all_verts_bdry and cf < front_profile_fwd(c.z) - 0.068 * head_d):
                wn = (nmat @ f.normal).normalized()
                if not is_exterior_face_skin(c, wn, is_boundary_sheet=False):
                    stray_flaps.append(f)
        if not stray_flaps:
            break
        deleted_faces += len(stray_flaps)
        _delete_faces_local(bm, stray_flaps)

    return deleted_faces


def _edge_face_pairs(e) -> List[Tuple[bmesh.types.BMFace, bmesh.types.BMFace]]:
    """Face pairs that should stay connected across edge e.

    A manifold edge joins its two faces. Across a non-manifold edge (3+ faces, typical of
    fused AI lip corners) only the most continuous pairs are kept: consistent winding first,
    then the smallest bend. The odd fold faces end up in their own fan and get ripped.
    """
    lf = list(e.link_faces)
    if len(lf) < 2:
        return []
    if len(lf) == 2:
        return [(lf[0], lf[1])]
    a, b = e.verts[0], e.verts[1]

    def direction(f):
        for lp in f.loops:
            if lp.edge == e:
                return 1 if lp.vert == a else -1
        return 0

    dirs = {f: direction(f) for f in lf}
    cands = []
    for i in range(len(lf)):
        for j in range(i + 1, len(lf)):
            fi, fj = lf[i], lf[j]
            consistent = dirs[fi] != 0 and dirs[fi] == -dirs[fj]
            cands.append(((1.0 if consistent else 0.0) + float(fi.normal.dot(fj.normal)), fi, fj))
    cands.sort(key=lambda t: -t[0])
    used: Set[bmesh.types.BMFace] = set()
    pairs = []
    for _score, fi, fj in cands:
        if fi in used or fj in used:
            continue
        used.add(fi)
        used.add(fj)
        pairs.append((fi, fj))
    return pairs


def _manifold_fans(v) -> List[List[bmesh.types.BMFace]]:
    """Group the faces around v into fans joined across manifold edges and the best
    continuous pairs of non-manifold edges."""
    faces = list(v.link_faces)
    fset = set(faces)
    nbr: Dict[bmesh.types.BMFace, List[bmesh.types.BMFace]] = {f: [] for f in faces}
    for e in v.link_edges:
        for fa, fb in _edge_face_pairs(e):
            if fa in fset and fb in fset:
                nbr[fa].append(fb)
                nbr[fb].append(fa)
    seen: Set[bmesh.types.BMFace] = set()
    groups: List[List[bmesh.types.BMFace]] = []
    for f in faces:
        if f in seen:
            continue
        grp = []
        stack = [f]
        seen.add(f)
        while stack:
            g = stack.pop()
            grp.append(g)
            for h in nbr[g]:
                if h not in seen:
                    seen.add(h)
                    stack.append(h)
        groups.append(grp)
    return groups


def _rip_vertex_fans(bm, v) -> int:
    """Give every extra fan around v its own coincident vertex (UV/weights/attributes kept).

    Implemented with plain BMesh primitives on purpose: Blender's bmesh.utils.vert_separate
    keeps fans joined through NON-manifold edges (3+ faces), which is exactly the situation
    at the corners of fused AI-model lips.
    """
    groups = _manifold_fans(v)
    if len(groups) < 2:
        return 0
    groups.sort(key=len, reverse=True)
    made = 0
    for grp in groups[1:]:
        nv = bm.verts.new(v.co, v)
        moved = False
        for f in grp:
            if not f.is_valid:
                continue
            verts = [nv if x == v else x for x in f.verts]
            old_loops = list(f.loops)
            try:
                nf = bm.faces.new(verts, f)
            except ValueError:
                continue
            for lo, ln in zip(old_loops, nf.loops):
                ln.copy_from(lo)
            nf.normal_update()
            bm.faces.remove(f)
            moved = True
        if moved:
            made += 1
        elif nv.is_valid and not nv.link_edges:
            bm.verts.remove(nv)
    for e in list(v.link_edges):
        if e.is_valid and not e.link_faces:
            bm.edges.remove(e)
    if v.is_valid and not v.link_edges:
        bm.verts.remove(v)
    return made


def _separate_pinched_lip_verts(bm, mw, cx: float, mouth_z: float, mouth_half_w: float,
                                head_h: float, forward_sign: float, lip_outer_y: float,
                                head_d: float) -> int:
    """3.2.1: rip vertices shared by the upper and lower lip after the cavity is cleared.

    Realistic AI heads often close the mouth with lips that touch at single vertices (and
    3-4 face edges at the corners) in front of a hollow cavity bag. Once the bag is removed
    the lip rim forms pinched or broken chains instead of one closed mouth loop. Every
    vertex in the lip zone whose faces form more than one manifold fan is ripped.
    """
    count = 0
    for _ in range(3):
        pinched = []
        for v in bm.verts:
            if not v.is_valid or not v.link_faces:
                continue
            p = mw @ v.co
            if abs(p.x - cx) > 1.35 * mouth_half_w or abs(p.z - mouth_z) > 0.08 * head_h:
                continue
            if (p.y * forward_sign) < (lip_outer_y * forward_sign) - 0.30 * head_d:
                continue
            n_open = sum(1 for e in v.link_edges if e.is_boundary)
            has_nm = any(len(e.link_faces) > 2 for e in v.link_edges)
            if n_open > 2 or has_nm or (n_open and len(_manifold_fans(v)) > 1):
                pinched.append(v)
        if not pinched:
            break
        done = 0
        for v in pinched:
            if v.is_valid:
                done += _rip_vertex_fans(bm, v)
        count += done
        bm.verts.index_update(); bm.edges.index_update(); bm.faces.index_update()
        if not done:
            break
    bm.verts.index_update(); bm.edges.index_update(); bm.faces.index_update()
    return count


def _open_sealed_mouth_slit(
    bm: bmesh.types.BMesh,
    mw,
    cx: float,
    mouth_z: float,
    mouth_half_w: float,
    lip_outer_y: float,
    forward_sign: float,
    head_h: float,
    head_d: float,
    painted_seam_curve: Optional[List[List[float]]] = None,
    mesh_obj: Optional[bpy.types.Object] = None,
) -> int:
    """Open a razor-clean sealed mouth slit by splitting edges along the Dijkstra lip-crease path!

    Deletes ZERO outer skin faces (preserving 100% of face texture & smiling lip curve) and
    produces a clean closed double-sided inner-lip boundary loop stitched at both mouth corners.
    When `painted_seam_curve` / albedo texture is available, tracks the exact painted dark lip
    parting seam from painted corner to painted corner (preventing upper-lip or cheek over-cuts!).
    """
    bm.normal_update()
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    nmat = world_normal_matrix(mw)

    main_shell_verts = _get_main_shell_verts(bm)
    wcos = {v: mw @ v.co for v in main_shell_verts}
    wnorms = {v: (nmat @ v.normal).normalized() for v in main_shell_verts}

    front_mouth_verts = [
        v for v in main_shell_verts
        if abs(wcos[v].x - cx) <= mouth_half_w * 1.24
        and (mouth_z - 0.09 * head_h) <= wcos[v].z <= (mouth_z + 0.11 * head_h)
        and (wcos[v].y * forward_sign) >= (lip_outer_y * forward_sign) - 0.30 * head_d
    ]

    if len(front_mouth_verts) >= 8:
        has_painted = bool(painted_seam_curve and len(painted_seam_curve) >= 3)
        vlum: Dict[bmesh.types.BMVert, float] = {}
        min_lip_lum = 0.35
        uv_layer = bm.loops.layers.uv.active
        if mesh_obj is not None and uv_layer is not None:
            tex_pack = _load_main_albedo_pixels(mesh_obj)
            if tex_pack is not None:
                arr, tw, th = tex_pack
                for v in front_mouth_verts:
                    if not v.link_loops:
                        continue
                    uv = v.link_loops[0][uv_layer].uv
                    px = int(max(0, min(tw - 1, round((uv.x % 1.0) * (tw - 1)))))
                    py = int(max(0, min(th - 1, round((uv.y % 1.0) * (th - 1)))))
                    c = arr[py, px]
                    vlum[v] = 0.299 * float(c[0]) + 0.587 * float(c[1]) + 0.114 * float(c[2])
                if vlum:
                    min_lip_lum = min(vlum.values())

        if has_painted:
            curve_pts = sorted([(float(p[0]), float(p[1])) for p in painted_seam_curve], key=lambda t: t[0])
            x_start_t, z_start_t = curve_pts[0]
            x_end_t, z_end_t = curve_pts[-1]

            def target_z(x: float) -> float:
                if x <= curve_pts[0][0]:
                    return curve_pts[0][1]
                if x >= curve_pts[-1][0]:
                    return curve_pts[-1][1]
                for ci in range(len(curve_pts) - 1):
                    x0, z0 = curve_pts[ci]
                    x1, z1 = curve_pts[ci + 1]
                    if x0 <= x <= x1:
                        f = (x - x0) / max(x1 - x0, 1e-6)
                        return z0 * (1.0 - f) + z1 * f
                return curve_pts[-1][1]
        else:
            # Measure natural lip crease Z at right corner, center, and left corner (handles smiling & straight mouths!)
            def crease_z_at_x(x_val: float, fallback_z: float) -> float:
                sl = [v for v in front_mouth_verts if abs(wcos[v].x - x_val) < max(0.004, mouth_half_w * 0.18)]
                if not sl:
                    return fallback_z
                max_fwd = max(wcos[v].y * forward_sign for v in sl)
                sl.sort(
                    key=lambda v: -(
                        abs(wnorms[v].z) * 1.4
                        + min(0.008, max(0.0, max_fwd - (wcos[v].y * forward_sign))) * 220.0
                    )
                )
                top = sl[:3]
                return sum(wcos[v].z for v in top) / len(top)

            z_m = mouth_z
            z_r = crease_z_at_x(cx - mouth_half_w * 0.90, mouth_z)
            z_l = crease_z_at_x(cx + mouth_half_w * 0.90, mouth_z)
            z_corner = 0.5 * (z_r + z_l)
            z_corner = max(z_m - 0.04 * head_h, min(z_m + 0.06 * head_h, z_corner))
            x_start_t, z_start_t = cx - mouth_half_w * 0.90, z_corner
            x_end_t, z_end_t = cx + mouth_half_w * 0.90, z_corner

            def target_z(x: float) -> float:
                t = max(-1.0, min(1.0, (x - cx) / max(mouth_half_w * 0.90, 1e-5)))
                return z_m * (1.0 - t * t) + z_corner * (t * t)

        v_start = min(
            front_mouth_verts,
            key=lambda v: (wcos[v].x - x_start_t) ** 2 + ((wcos[v].z - z_start_t) * 2.8) ** 2,
        )
        v_end = min(
            front_mouth_verts,
            key=lambda v: (wcos[v].x - x_end_t) ** 2 + ((wcos[v].z - z_end_t) * 2.8) ** 2,
        )
        # Anchor front-center midline seam vertex `v_mid` so Dijkstra on deeply curved 3D U-shaped
        # animal snouts (e.g. Rocket Raccoon) ALWAYS walks around the front snout lip seam instead
        # of shortcutting straight across the back of the mouth crease!
        z_mid_t = target_z(cx)
        mid_cands = [
            v for v in front_mouth_verts
            if abs(wcos[v].x - cx) <= max(0.008, mouth_half_w * 0.35)
            and abs(wcos[v].z - z_mid_t) <= max(0.005, 0.045 * head_h)
        ]
        v_mid = None
        if mid_cands:
            mid_max_fwd = max(wcos[v].y * forward_sign for v in mid_cands)
            v_mid = min(
                mid_cands,
                key=lambda v: (
                    (wcos[v].x - cx) ** 2 * 1.5
                    + ((wcos[v].z - z_mid_t) * 3.5) ** 2
                    + max(0.0, mid_max_fwd - (wcos[v].y * forward_sign)) ** 2 * 1.2
                ),
            )
            if v_mid == v_start or v_mid == v_end:
                v_mid = None

        allowed = set(front_mouth_verts)
        dz_weight = 44.0 if has_painted else 22.0

        def _dijkstra_leg(src_v: bmesh.types.BMVert, dst_v: bmesh.types.BMVert) -> Tuple[List[bmesh.types.BMVert], List[bmesh.types.BMEdge]]:
            dist_map: Dict[bmesh.types.BMVert, float] = {src_v: 0.0}
            prev_map: Dict[bmesh.types.BMVert, Tuple[bmesh.types.BMVert, bmesh.types.BMEdge]] = {}
            pq = [(0.0, src_v.index, src_v)]
            while pq:
                d, _, cur = heapq.heappop(pq)
                if cur == dst_v:
                    break
                if d > dist_map.get(cur, 1e18):
                    continue
                cc = wcos[cur]
                for e in cur.link_edges:
                    o = e.other_vert(cur)
                    if o not in allowed:
                        continue
                    oc = wcos[o]
                    elen = (oc - cc).length
                    mid = 0.5 * (cc + oc)
                    dz_pen = abs(mid.z - target_z(mid.x)) * dz_weight
                    zig_pen = abs(oc.z - cc.z) * 14.0
                    crease_pen = max(0.0, 0.45 - abs(wnorms[o].z)) * (0.0012 if has_painted else 0.003)
                    lum_pen = 0.0
                    if has_painted and cur in vlum and o in vlum:
                        mid_lum = 0.5 * (vlum[cur] + vlum[o])
                        lum_pen = max(0.0, mid_lum - min_lip_lum) * 0.016
                    back_pen = max(0.0, cc.x - oc.x) * 10.0
                    nd = d + elen + dz_pen + zig_pen + crease_pen + lum_pen + back_pen
                    if nd < dist_map.get(o, 1e18):
                        dist_map[o] = nd
                        prev_map[o] = (cur, e)
                        heapq.heappush(pq, (nd, o.index, o))
            if dst_v not in prev_map:
                return [], []
            p_edges: List[bmesh.types.BMEdge] = []
            p_verts: List[bmesh.types.BMVert] = [dst_v]
            cv = dst_v
            while cv in prev_map:
                pv, pe = prev_map[cv]
                p_edges.append(pe)
                p_verts.append(pv)
                cv = pv
            p_edges.reverse()
            p_verts.reverse()
            return p_verts, p_edges

        path_verts: List[bmesh.types.BMVert] = []
        path_edges: List[bmesh.types.BMEdge] = []
        if v_mid is not None:
            v1, e1 = _dijkstra_leg(v_start, v_mid)
            v2, e2 = _dijkstra_leg(v_mid, v_end)
            if e1 and e2:
                seen_pe: Set[bmesh.types.BMEdge] = set()
                for pe in e1 + e2:
                    if pe not in seen_pe:
                        seen_pe.add(pe)
                        path_edges.append(pe)
                path_verts = v1 + v2[1:]
        if len(path_edges) < 2:
            path_verts, path_edges = _dijkstra_leg(v_start, v_end)

        if len(path_edges) >= 2:
            # Smoothly straighten the triangulated cut path in Z BEFORE splitting edges so upper & lower
            # twin vertices stay 100% coincident (0.000mm neutral gap!) while eliminating jagged torn-paper edges!
            if len(path_verts) >= 4:
                mw_inv = mw.inverted()
                max_shift = 0.0009 if has_painted else 0.0022
                for _ in range(3):
                    new_zs = {}
                    for k in range(1, len(path_verts) - 1):
                        v_cur = path_verts[k]
                        wc = mw @ v_cur.co
                        z_nbr = 0.5 * ((mw @ path_verts[k - 1].co).z + (mw @ path_verts[k + 1].co).z)
                        z_tgt = (0.45 * z_nbr + 0.55 * target_z(wc.x)) if has_painted else (0.55 * z_nbr + 0.45 * target_z(wc.x))
                        dz = max(-max_shift, min(max_shift, (z_tgt - wc.z) * 0.65))
                        new_zs[v_cur] = Vector((wc.x, wc.y, wc.z + dz))
                    for v_cur, nwc in new_zs.items():
                        v_cur.co = mw_inv @ nwc
            bmesh.ops.split_edges(bm, edges=path_edges)
            return len(path_edges)

    # Fallback (e.g. coarse synthetic sphere): narrow horizontal strip delete
    slit_half_h = 0.018 * head_h
    slit_faces = []
    for f in bm.faces:
        c = mw @ f.calc_center_median()
        if (c.y * forward_sign) < (lip_outer_y * forward_sign) - 0.16 * head_d:
            continue
        wn = (nmat @ f.normal).normalized()
        if wn.y * forward_sign < 0.25:
            continue
        dx = abs(c.x - cx)
        if dx <= mouth_half_w * 0.92:
            t = dx / max(mouth_half_w, 1e-5)
            local_h = slit_half_h * max(0.35, math.cos(0.5 * math.pi * min(1.0, t)))
            if abs(c.z - mouth_z) <= local_h:
                slit_faces.append(f)

    if slit_faces:
        _delete_faces_local(bm, slit_faces)
    return len(slit_faces)


def _part_upper_and_lower_lips(
    bm: bmesh.types.BMesh,
    mw,
    ordered_loop: List[bmesh.types.BMVert],
    cx: float,
    mouth_half_w: float,
    lip_parting_m: float,
    from_sealed_split: bool = False,
    forced_chains=None,
) -> Tuple[Set[bmesh.types.BMVert], Set[bmesh.types.BMVert], bmesh.types.BMVert, bmesh.types.BMVert, Dict[bmesh.types.BMVert, Vector]]:
    """Topologically split the inner-lip boundary loop into upper vs lower lip chains.

    1. Uncrosses any interpenetrating inner-lip rims while keeping the neutral (Basis) mouth
       100% naturally closed (zero visible teeth peeking in rest pose!).
    2. Computes generous bind-only local-space separation offsets (`bind_offsets`) stored on
       the mesh for Faceit Smart Bind so Bone Heat Weighting achieves 0% lip cross-bleeding,
       then snaps right back to the sealed closed neutral mouth before baking ARKit shapes!
    """
    n = len(ordered_loop)
    if n < 4:
        return set(), set(), ordered_loop[0], ordered_loop[-1], {}

    mw_inv = mw.inverted()
    wcoords = [mw @ v.co for v in ordered_loop]

    idx_l = max(range(n), key=lambda i: wcoords[i].x)
    idx_r = min(range(n), key=lambda i: wcoords[i].x)
    corner_l = ordered_loop[idx_l]
    corner_r = ordered_loop[idx_r]

    # Split cyclic loop into two chains strictly between idx_r and idx_l
    chain_a: List[bmesh.types.BMVert] = []
    i = (idx_r + 1) % n
    while i != idx_l:
        chain_a.append(ordered_loop[i])
        i = (i + 1) % n

    chain_b: List[bmesh.types.BMVert] = []
    i = (idx_l + 1) % n
    while i != idx_r:
        chain_b.append(ordered_loop[i])
        i = (i + 1) % n

    corners = {corner_l, corner_r}

    # Expand 3 topological rings outward strictly on each side (never crossing corners or opposite chain!)
    def expand_side(ring0: Set[bmesh.types.BMVert], forbidden: Set[bmesh.types.BMVert]) -> List[Set[bmesh.types.BMVert]]:
        rings = [set(ring0)]
        seen = set(ring0) | forbidden | corners
        for _ in range(3):
            nxt: Set[bmesh.types.BMVert] = set()
            for v in rings[-1]:
                for e in v.link_edges:
                    o = e.other_vert(v)
                    if o not in seen:
                        nxt.add(o)
            seen.update(nxt)
            rings.append(nxt)
        return rings

    rings_a = expand_side(set(chain_a), set(chain_b))
    rings_b = expand_side(set(chain_b), set(chain_a))
    # Remove any accidental overlap between outer rings of chain_a & chain_b near corners
    overlap = (rings_a[1] | rings_a[2] | rings_a[3]) & (rings_b[1] | rings_b[2] | rings_b[3])
    for r in (rings_a[1], rings_a[2], rings_a[3], rings_b[1], rings_b[2], rings_b[3]):
        r.difference_update(overlap)

    def outer_ring_z(rings: List[Set[bmesh.types.BMVert]]) -> float:
        """Classify upper vs lower lip strictly from outer face rings (ring 2 & 3 toward philtrum/chin!).
        Immune to overlapping/interpenetrating inner lips where ring 0 is inverted in Z!"""
        outer = rings[2] | rings[3]
        if len(outer) < 3:
            outer = rings[1] if rings[1] else rings[0]
        if not outer:
            return 0.0
        return sum((mw @ v.co).z for v in outer) / len(outer)

    if (set(chain_a) == set(forced_chains[0]) if forced_chains else outer_ring_z(rings_a) >= outer_ring_z(rings_b)):
        upper_rings, lower_rings = rings_a, rings_b
    else:
        upper_rings, lower_rings = rings_b, rings_a
    upper_ring0 = upper_rings[0]
    lower_ring0 = lower_rings[0]

    # Build smooth curved lip midline Z(x) from center average to smiling/frowning corner Z
    z_corner_avg = 0.5 * (wcoords[idx_l].z + wcoords[idx_r].z)
    center_loop_zs = [
        (mw @ v.co).z for v in (upper_ring0 | lower_ring0)
        if abs((mw @ v.co).x - cx) < max(0.008, 0.35 * mouth_half_w)
    ]
    z_mid_ctr = (sum(center_loop_zs) / len(center_loop_zs)) if center_loop_zs else z_corner_avg
    eff_half_w = max(0.5 * (wcoords[idx_l].x - wcoords[idx_r].x), mouth_half_w, 1e-5)

    def lip_mid_z(x: float) -> float:
        t = min(1.0, abs(x - cx) / eff_half_w)
        return z_mid_ctr * (1.0 - t * t) + z_corner_avg * (t * t)

    # 1. Neutral (Basis) pose: strictly uncross any interpenetrating inner-lip vertices ONLY
    #    with microscopic 0.12mm seal clearance so the resting mouth stays 100% naturally closed
    #    (ZERO visible slit or teeth peeking in rest pose!).
    # 2. Bind-time pose: record generous temporary separation offsets (~2.8mm each side = ~5.6mm gap)
    #    applied ONLY during Faceit Smart Bind for zero-bleed lip heat weights, then restored!
    seal_eps = min(0.00012, 0.002*eff_half_w)
    bind_amp = max(lip_parting_m * 1.45, 0.0026)
    bind_ring_weights = (0.90, 0.52, 0.20, 0.05)
    bind_offsets: Dict[bmesh.types.BMVert, Vector] = {}

    for rings, sign_z in ((upper_rings, +1.0), (lower_rings, -1.0)):
        for r_idx, bw in enumerate(bind_ring_weights):
            for v in rings[r_idx]:
                wc = mw @ v.co
                t = min(1.0, abs(wc.x - cx) / eff_half_w)
                bell = math.cos(0.5 * math.pi * t) ** 1.4
                mz = lip_mid_z(wc.x)

                # Uncross inner lip rim strictly on existing open-cavity meshes; on freshly split
                # sealed mouths, upper & lower twin verts already meet at 0.000mm seamlessly, so
                # leave their neutral Basis coordinates 100% untouched (zero neutral lip crack!).
                if not from_sealed_split:
                    if r_idx == 0:
                        if sign_z > 0:
                            if wc.z < mz + seal_eps:
                                wc.z = mz + seal_eps
                        else:
                            if wc.z > mz - seal_eps:
                                wc.z = mz - seal_eps
                        v.co = mw_inv @ wc
                    elif r_idx == 1:
                        # Only fix actual lip inversion on ring 1 (never widen an already-closed lip!)
                        if sign_z > 0 and wc.z < mz:
                            wc.z = mz + 0.5 * seal_eps
                            v.co = mw_inv @ wc
                        elif sign_z < 0 and wc.z > mz:
                            wc.z = mz - 0.5 * seal_eps
                            v.co = mw_inv @ wc

                # Record temporary bind-only opening delta in local mesh space
                dz_bind = sign_z * bind_amp * bw * bell
                if abs(dz_bind) > 1e-6:
                    wc_open = Vector((wc.x, wc.y, wc.z + dz_bind))
                    bind_offsets[v] = (mw_inv @ wc_open) - v.co

    return upper_ring0, lower_ring0, corner_l, corner_r, bind_offsets


def _remove_fold_curtain_faces(
    bm: bmesh.types.BMesh,
    mw,
    cx: float,
    mouth_z: float,
    mouth_w: float,
    lip_outer_y: float,
    forward_sign: float,
    head_h: float,
    head_d: float,
    mucosa_mat_index: int,
    jaw_layer,
    loop_verts=None,
    jaw_pivot=None,
    jaw_angle: float = 0.0,
) -> int:
    """3.2.6: drop leftover original skin faces that would be stretched across the open mouth.

    Zipped/overlapping painted mouths keep an original fold behind the lip line: pocket walls
    facing into the head, flat-colour inner-lip faces, and hinge triangles that connect the
    stationary upper lip to the jaw-weighted lower lip. While jawOpen plays those hinge faces
    stretch into a skin membrane in front of the new mucosa cavity. Removing them leaves the
    outer lips and the extruded mucosa as the only surfaces of the open mouth.
    """
    nmat = world_normal_matrix(mw)
    lip_fwd = lip_outer_y * forward_sign
    half_w = 0.5 * mouth_w
    doomed: List[bmesh.types.BMFace] = []

    # 3.2.7: aperture curtain test at the previewed jawOpen pose. The rim loop (upper chain
    # static, lower chain jaw-weighted) projected on the front plane encloses the visible
    # opening. Any original skin face whose previewed centre lands inside that polygon hangs
    # in front of the mucosa cavity and shows as a skin sliver / stretched fold inside the
    # open mouth (painted folded corners, inner-lip pockets), so it must go.
    cos_a = math.cos(jaw_angle)
    sin_a = math.sin(jaw_angle)
    poly: List[Tuple[float, float]] = []
    if loop_verts and jaw_layer is not None and jaw_pivot is not None:
        py, pz = float(jaw_pivot[1]), float(jaw_pivot[2])
        for v in loop_verts:
            if not v.is_valid:
                poly = []
                break
            p = mw @ v.co
            w = float(v[jaw_layer])
            dy = p.y * forward_sign - py
            dz = p.z - pz
            tz = pz - sin_a * dy + cos_a * dz
            poly.append((p.x, p.z + w * (tz - p.z)))
        if len(poly) < 3:
            poly = []

    def _inside_poly(x: float, z: float) -> bool:
        inside = False
        n = len(poly)
        j = n - 1
        for i in range(n):
            xi, zi = poly[i]
            xj, zj = poly[j]
            if (zi > z) != (zj > z) and x < (xj - xi) * (z - zi) / (zj - zi) + xi:
                inside = not inside
            j = i
        return inside

    for f in bm.faces:
        if f.material_index == mucosa_mat_index or not f.is_valid:
            continue
        c = mw @ f.calc_center_median()
        cf = c.y * forward_sign
        dx = abs(c.x - cx)
        if dx > 1.5 * half_w or abs(c.z - mouth_z) > 0.09 * head_h:
            continue
        if not (lip_fwd - 0.30 * head_d <= cf <= lip_fwd + 0.006):
            continue
        uvs = set()
        for lp in f.loops:
            uv = lp[bm.loops.layers.uv.active].uv if bm.loops.layers.uv.active else None
            if uv is not None:
                uvs.add((round(uv.x, 3), round(uv.y, 3)))
        const_uv = len(uvs) == 1
        wv = [float(v[jaw_layer]) for v in f.verts] if jaw_layer is not None else [0.0]
        # 3.2.7: any fold face that bridges a near-zero vertex and a strongly jaw-weighted vertex
        # shears across its (tiny) edges on jawOpen; the threshold is 0.55 because the widened
        # commissure taper gives the corner-adjacent rim weights ~0.55-0.8 instead of 1.0.
        straddle = min(wv) <= 0.12 and max(wv) >= 0.55
        nf = (nmat @ f.normal).normalized().y * forward_sign
        inner_back = nf < 0.0 and cf < lip_fwd - 0.0008 and dx <= 1.1 * half_w
        in_aperture = False
        if poly:
            pz_sum = 0.0
            for v, w in zip(f.verts, wv):
                p = mw @ v.co
                dy = p.y * forward_sign - py
                dz = p.z - pz
                tz = pz - sin_a * dy + cos_a * dz
                pz_sum += p.z + w * (tz - p.z)
            in_aperture = _inside_poly(c.x, pz_sum / len(wv))
        if const_uv or straddle or inner_back or in_aperture:
            doomed.append(f)
    if not doomed:
        return 0
    _delete_faces_local(bm, doomed)
    return len(doomed)


def _extrude_clean_oral_cavity(
    bm: bmesh.types.BMesh,
    mw,
    loop_edges: List[bmesh.types.BMEdge],
    upper_ring0: Set[bmesh.types.BMVert],
    lower_ring0: Set[bmesh.types.BMVert],
    cx: float,
    mouth_z: float,
    z_chin: float,
    mouth_half_w: float,
    cavity_depth: float,
    forward_sign: float,
    head_h: float,
    mucosa_mat_index: int,
    jaw_layer=None,
) -> int:
    """Extrude a clean, watertight, quad-ring oral cavity bag from the inner-lip boundary loop."""
    if not loop_edges:
        return 0
    mw_inv = mw.inverted()
    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        raise RuntimeError("口腔 UV 数据层未预初始化。")

    # Classify every vertex of the loop by parametric angle around the mouth opening
    # so the cavity expands smoothly into an anatomically roomy roof/floor/cheeks/throat!
    loop_verts = _order_boundary_loop(loop_edges)
    if len(loop_verts) != len(loop_edges):
        raise ValueError("口腔边界不是单一闭环。")
    vert_side: Dict[bmesh.types.BMVert, float] = {}
    for v in loop_verts:
        if v in upper_ring0:
            vert_side[v] = +1.0
        elif v in lower_ring0:
            vert_side[v] = -1.0
        else:
            vert_side[v] = 0.0

    # Extrusion profile: (depth_frac, width_scale, roof_offset_h, floor_offset_h)
    # Clamp cavity floor strictly above chin bottom so small-chinned cartoon heads never poke through!
    max_floor_drop = max(0.045 * head_h, min(0.125 * head_h, (mouth_z - z_chin) * 0.68))
    stages = [
        (0.06, 0.96, 0.0, 0.0),
        (0.16, 1.02, +0.040 * head_h, -min(0.040 * head_h, max_floor_drop * 0.44)),
        (0.38, 1.08, +0.095 * head_h, -max_floor_drop * 0.92),
        (0.70, 1.05, +0.105 * head_h, -max_floor_drop),
        (0.95, 0.82, +0.070 * head_h, -max_floor_drop * 0.78),
    ]

    cur_edges = list(loop_edges)
    prev_verts = list(loop_verts)
    new_faces_all: List[bmesh.types.BMFace] = []
    # Track vertical side sign across extruded rings via correspondence
    cur_side = dict(vert_side)
    # Record initial lip front Y per vertex for smooth backward progression
    cur_base_y = {v: (mw @ v.co).y for v in loop_verts}
    cur_base_x = {v: (mw @ v.co).x for v in loop_verts}
    cur_base_z = {v: (mw @ v.co).z for v in loop_verts}

    for st_idx, (df, ws, roof_off, floor_off) in enumerate(stages):
        new_verts, new_edges, new_faces = _append_cavity_ring(bm, prev_verts)
        new_faces_all.extend(new_faces)

        # Propagate metadata from previous ring vertex across each bridging edge
        nxt_side: Dict[bmesh.types.BMVert, float] = {}
        nxt_base_y: Dict[bmesh.types.BMVert, float] = {}
        nxt_base_x: Dict[bmesh.types.BMVert, float] = {}
        nxt_base_z: Dict[bmesh.types.BMVert, float] = {}
        for src_v, nv in zip(prev_verts, new_verts):
            s_val = cur_side[src_v]
            bx = cur_base_x[src_v]
            by = cur_base_y[src_v]
            bz = cur_base_z[src_v]
            nxt_side[nv] = s_val
            nxt_base_x[nv] = bx
            nxt_base_y[nv] = by
            nxt_base_z[nv] = bz

            # Compute clean anatomically rounded target position
            dx = bx - cx
            tx = cx + dx * ws
            # Keep stage 0 strictly behind EACH individual lip vertex (prevents mucosa from poking
            # forward through thin curved outer vermilion lips on realistic sealed meshes like ipme!)
            lip_mid_y = sum(cur_base_y.values()) / max(len(cur_base_y), 1)
            if st_idx == 0:
                ty = by - forward_sign * (cavity_depth * df)
            else:
                ty = (by * (1.0 - df) + lip_mid_y * df) - forward_sign * (cavity_depth * df)
            # Smooth arch height anchored to actual lip Z near the front (handles smiling mouths cleanly!)
            anchor_z = bz * (1.0 - df) + mouth_z * df
            t_lat = min(1.0, abs(dx) / max(mouth_half_w, 1e-5))
            arch = math.sqrt(max(0.08, 1.0 - 0.72 * t_lat * t_lat))
            # 3.2.7: roof/floor separation fades to zero at the commissures so the cavity closes
            # into a smooth lens there instead of extruding a thin fin past the mouth corner.
            corner_fade = 1.0
            if t_lat > 0.70:
                cf_t = max(0.0, min(1.0, (1.0 - t_lat) / 0.30))
                corner_fade = cf_t * cf_t * (3.0 - 2.0 * cf_t)
            if s_val > 0.0:
                tz = anchor_z + roof_off * arch * corner_fade
            elif s_val < 0.0:
                tz = max(z_chin + 0.0025, anchor_z + floor_off * arch * corner_fade)
            else:
                tz = max(z_chin + 0.0025, anchor_z - 0.008 * head_h * df * corner_fade)
            nv.co = mw_inv @ Vector((tx, ty, tz))
            if jaw_layer is not None:
                nv[jaw_layer] = float(src_v[jaw_layer]) * (0.72 if st_idx >= 3 else 1.0) if src_v is not None else 0.0

        # Next boundary edges are those purely among new_verts
        cur_edges = new_edges
        prev_verts = new_verts
        cur_side = nxt_side
        cur_base_x = nxt_base_x
        cur_base_y = nxt_base_y
        cur_base_z = nxt_base_z

    # Close the back throat cleanly with a centered throat cap vertex (guaranteed manifold!)
    throat_faces: List[bmesh.types.BMFace] = []
    if cur_edges:
        back_verts = _order_boundary_loop(cur_edges)
        if len(back_verts) >= 3:
            # Smooth any irregular open-cavity corner zig-zags along the deepest back throat ring
            # so the back throat cap fan is 100% convex and every triangle faces cleanly forward!
            n_bv = len(back_verts)
            for _ in range(4):
                w_ring = [mw @ v.co for v in back_verts]
                for i in range(n_bv):
                    p_prev = w_ring[(i - 1) % n_bv]
                    p_next = w_ring[(i + 1) % n_bv]
                    sm = w_ring[i].lerp(0.5 * (p_prev + p_next), 0.45)
                    back_verts[i].co = mw_inv @ sm
            bcs = [mw @ v.co for v in back_verts]
            throat_ctr = sum(bcs, Vector()) / len(bcs)
            throat_ctr.y -= forward_sign * (cavity_depth * 0.14)
            v_throat = bm.verts.new(mw_inv @ throat_ctr)
            if jaw_layer is not None:
                v_throat[jaw_layer] = 0.0
            for i in range(n_bv):
                va = back_verts[i]
                vb = back_verts[(i + 1) % n_bv]
                try:
                    f = bm.faces.new([va, vb, v_throat])
                    new_faces_all.append(f)
                    throat_faces.append(f)
                except ValueError:
                    pass

    # CRITICAL: Update BMesh geometric normals BEFORE checking face orientation!
    # Newly extruded/created BMesh faces have zero normal (0,0,0) until bm.normal_update() is called.
    bm.normal_update()

    # Orient EVERY face of the connected oral cavity sheet consistently INWARD into the mouth:
    # 1. Seed back-throat fan triangles strictly FORWARD (pointing toward the open mouth / camera).
    # 2. Propagate consistent manifold winding outward across stages 4 -> 3 -> 2 -> 1 -> 0 via BFS
    #    on shared edges (guarantees 0 inverted mucosa faces AND 0 inverted lip-roll faces even on
    #    deeply curved/smiling mouths!).
    nmat = world_normal_matrix(mw)
    valid_new_set: Set[bmesh.types.BMFace] = {f for f in new_faces_all if f.is_valid}
    oriented: Set[bmesh.types.BMFace] = set()

    def _edge_dir_in_face(face: bmesh.types.BMFace, edge: bmesh.types.BMEdge) -> int:
        v0, v1 = edge.verts[0], edge.verts[1]
        for lp in face.loops:
            if lp.edge == edge:
                return +1 if (lp.vert == v0 and lp.link_loop_next.vert == v1) else -1
        return 0

    # Seed BFS from ONE SINGLE unambiguous throat triangle (largest |wn.y|), never multiple faces
    # independently — since the extruded cavity + throat cap is a single orientable manifold disk,
    # propagating from 1 seed guarantees EXACTLY 0 inconsistent winding seams across all 5 rings + cap!
    bfs_queue: List[bmesh.types.BMFace] = []
    valid_throat = [tf for tf in throat_faces if tf.is_valid]
    if valid_throat:
        seed_f = max(valid_throat, key=lambda tf: abs((nmat @ tf.normal).normalized().y))
        wn = (nmat @ seed_f.normal).normalized()
        if wn.y * forward_sign < 0.0:
            seed_f.normal_flip()
        oriented.add(seed_f)
        bfs_queue.append(seed_f)

    q_head = 0
    while q_head < len(bfs_queue):
        cur_f = bfs_queue[q_head]
        q_head += 1
        # Snapshot edges & link_faces as Python lists BEFORE calling nb_f.normal_flip()!
        # BM_face_normal_flip rewrites C radial loop links, which otherwise corrupts live BMesh iterators!
        for edge in list(cur_f.edges):
            d_cur = _edge_dir_in_face(cur_f, edge)
            if d_cur == 0:
                continue
            for nb_f in list(edge.link_faces):
                if nb_f in oriented or nb_f not in valid_new_set:
                    continue
                d_nb = _edge_dir_in_face(nb_f, edge)
                if d_nb == d_cur:
                    nb_f.normal_flip()
                oriented.add(nb_f)
                bfs_queue.append(nb_f)

    bm.normal_update()

    cav_center = Vector((cx, (sum(cur_base_y.values()) / max(len(cur_base_y), 1)) - forward_sign * 0.45 * cavity_depth, mouth_z))
    for f in new_faces_all:
        if not f.is_valid:
            continue
        f.smooth = True
        if f not in oriented:
            fc = mw @ f.calc_center_median()
            to_inside = cav_center - fc
            wn = (nmat @ f.normal).normalized()
            if wn.dot(to_inside) < 0.0:
                f.normal_flip()
        # 3.2.6: every extruded ring, including the first lip-roll bevel, is mucosa with planar UVs.
        # The bevel used to keep slot 0 with default (0,0) UVs and rendered as a flat skin-coloured
        # (yellow) curtain inside the opened mouth.
        f.material_index = mucosa_mat_index
        # Clean planar UVs inside [0.05, 0.95] so mucosa gradient runs front->throat along V!
        for loop in f.loops:
            vc = mw @ loop.vert.co
            u = 0.5 + ((vc.x - cx) / max(mouth_half_w * 2.5, 1e-5))
            v_coord = 1.0 - max(0.0, min(1.0, ((cav_center.y + forward_sign * 0.45 * cavity_depth) - vc.y) * forward_sign / max(cavity_depth * 1.15, 1e-5)))
            loop[uv_layer].uv = (max(0.02, min(0.98, u)), max(0.02, min(0.98, v_coord)))

    return len(new_faces_all)


def _create_dental_arch_object(
    name: str,
    is_upper: bool,
    cx: float,
    front_y: float,
    bite_z: float,
    arch_half_w: float,
    arch_depth: float,
    tooth_height: float,
    forward_sign: float,
    squareness: float = 0.65,
    teeth_count: int = 12,
    material: Optional[bpy.types.Material] = None,
    collection: Optional[bpy.types.Collection] = None,
    long_muzzle: bool = False,
    features: Optional[Dict[str, Any]] = None,
    proposals: Optional[Dict[str, Any]] = None,
) -> bpy.types.Object:
    """Generate a sculpted 3D dental arch (horseshoe gum ridge + individually shaped 3D teeth)."""
    old = bpy.data.objects.get(name)
    if old is not None:
        old_data = old.data
        bpy.data.objects.remove(old, do_unlink=True)
        if old_data and old_data.users == 0:
            bpy.data.meshes.remove(old_data)

    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    # Keep vertices directly in world/character space (origin=(0,0,0)) matching main_mesh & Armature
    z_dir = +1.0 if is_upper else -1.0  # direction from bite edge toward gum root
    origin = Vector((0.0, 0.0, 0.0))

    # Superellipse dental arch curve parameterized by s in [-1, +1] (angle -pi/2 .. +pi/2)
    # p in [0.55..0.95]: smaller p => squarer jaw arch (like Thanos!)
    p_exp = max(0.52, min(0.95, 1.05 - 0.50 * squareness))

    def arch_point_and_normal(s: float) -> Tuple[Vector, Vector, Vector]:
        """Return (world_pos_at_gumline, outward_labial_normal, tangent_along_arch)."""
        ang = s * (0.48 * math.pi)  # -86 deg to +86 deg
        sa = math.sin(ang)
        ca = math.cos(ang)
        sx = math.copysign(abs(sa) ** p_exp, sa)
        cy = abs(ca) ** p_exp
        x = cx + arch_half_w * sx
        y = front_y - forward_sign * arch_depth * (1.0 - cy)
        pos = Vector((x, y, bite_z))

        # Numerical tangent & outward normal in XY plane
        eps = 0.005
        ang2 = (s + eps) * (0.48 * math.pi)
        sa2, ca2 = math.sin(ang2), math.cos(ang2)
        x2 = cx + arch_half_w * math.copysign(abs(sa2) ** p_exp, sa2)
        y2 = front_y - forward_sign * arch_depth * (1.0 - (abs(ca2) ** p_exp))
        tang = Vector((x2 - x, y2 - y, 0.0))
        if tang.length < 1e-6:
            tang = Vector((1.0, 0.0, 0.0))
        tang.normalize()
        # Outward labial normal points toward +forward_sign at s=0
        if forward_sign < 0:
            out_n = Vector((tang.y, -tang.x, 0.0)).normalized()
        else:
            out_n = Vector((-tang.y, tang.x, 0.0)).normalized()
        if s == 0.0 and out_n.y * forward_sign < 0:
            out_n = -out_n
        return pos, out_n, tang

    # ---- 1. HORSESHOE GUM RIDGE (closed manifold tube along arch, UV V in [0.04, 0.44]) ----
    gum_segs = 28
    gum_profile_n = 10
    gum_thick = tooth_height * 0.42
    gum_height = tooth_height * 1.15
    gum_z_base = bite_z + z_dir * (tooth_height * 0.72)

    gum_rings: List[List[bmesh.types.BMVert]] = []
    for gi in range(gum_segs + 1):
        s = -1.0 + 2.0 * (gi / float(gum_segs))
        pt, out_n, _ = arch_point_and_normal(s)
        # Slightly thicker gum ridge toward back molars
        thick = gum_thick * (0.95 + 0.30 * abs(s))
        ring = []
        for pi in range(gum_profile_n):
            phi = 2.0 * math.pi * (pi / float(gum_profile_n))
            # Rounded gum cross-section: flat-ish toward tooth collar, rounded toward root
            rad_n = thick * math.cos(phi)
            rad_z = z_dir * (0.5 * gum_height * (1.0 + math.sin(phi)))
            wpos = Vector((pt.x, pt.y, gum_z_base)) + out_n * rad_n + Vector((0.0, 0.0, rad_z - z_dir * 0.25 * gum_height))
            ring.append(bm.verts.new(wpos - origin))
        gum_rings.append(ring)

    gum_faces: List[bmesh.types.BMFace] = []
    for gi in range(gum_segs):
        ra = gum_rings[gi]
        rb = gum_rings[gi + 1]
        for pi in range(gum_profile_n):
            pn = (pi + 1) % gum_profile_n
            try:
                f = bm.faces.new([ra[pi], rb[pi], rb[pn], ra[pn]])
                f.smooth = True
                gum_faces.append(f)
            except ValueError:
                pass
    # Cap both ends of gum horseshoe so it is 100% manifold!
    for end_ring, rev in ((gum_rings[0], True), (gum_rings[-1], False)):
        try:
            f = bm.faces.new(list(reversed(end_ring)) if rev else end_ring)
            f.smooth = True
            gum_faces.append(f)
        except ValueError:
            pass

    for f in gum_faces:
        for loop in f.loops:
            # Map gums to bottom half of Teeth/Gums texture (V in [0.05, 0.44])
            co = loop.vert.co
            u = 0.5 + ((co.x - cx) / max(arch_half_w * 2.2, 1e-5))
            rel_z = ((co.z + origin.z) - bite_z) * z_dir / max(tooth_height * 2.2, 1e-5)
            v_uv = 0.44 - 0.38 * max(0.0, min(1.0, rel_z))
            loop[uv_layer].uv = (max(0.03, min(0.97, u)), max(0.03, min(0.45, v_uv)))

    features = features or {}
    gum_only = features.get("teeth_style") == "toothless"
    delta_by_vert = {}
    if not gum_only:
        # ---- 2. INDIVIDUALLY SCULPTED 3D TEETH (12-14 per arch, UV V in [0.54, 0.96]) ----
        # Tooth type profiles from midline outward: [central_incisor, lateral_incisor, canine, premolar1, premolar2, molar1, molar2]
        half_n = max(5, teeth_count // 2)
        base_widths = [1.18, 0.92, 0.96, 0.94, 0.98, 1.22, 1.25][:half_n]
        base_heights = [1.05, 0.95, 1.10, 0.92, 0.88, 0.82, 0.78][:half_n]
        base_thicks = [0.42, 0.40, 0.48, 0.56, 0.62, 0.74, 0.76][:half_n]
        if long_muzzle:
            base_widths[0]=0.76; base_widths[1]=0.72; base_widths[2]=0.90
            base_heights[0]=0.88; base_heights[1]=0.84; base_heights[2]=1.28
        human_profile = features.get("teeth_style", "default")
        base_heights[2] = human_canine_height(human_profile, base_heights[2])
        canine_w, canine_t, canine_drop = canine_bite_tip(human_profile, long_muzzle)
        if not is_upper:
            # Lower incisors are slightly narrower & more uniform than upper central incisors
            base_widths[0] = 0.72 if long_muzzle else 0.86
            base_widths[1] = 0.72 if long_muzzle else 0.88

        # Pre-sample the half-arch by TRUE UNIFORM ARC LENGTH so teeth sit tightly shoulder-to-shoulder
        # even on high-squareness jaws (eliminates any central incisor gap!).
        n_arc_samples = 200
        arc_s_vals = [0.94 * (k / float(n_arc_samples)) for k in range(n_arc_samples + 1)]
        arc_pts = [arch_point_and_normal(sv)[0] for sv in arc_s_vals]
        cum_len = [0.0]
        for k in range(1, len(arc_pts)):
            cum_len.append(cum_len[-1] + (arc_pts[k] - arc_pts[k - 1]).length)
        arc_len = max(cum_len[-1], 1e-5)

        def s_at_arc_dist(dist: float) -> float:
            d_clamped = max(0.0, min(arc_len, dist))
            # Binary search in cum_len
            lo, hi = 0, len(cum_len) - 1
            while lo + 1 < hi:
                mid = (lo + hi) // 2
                if cum_len[mid] <= d_clamped:
                    lo = mid
                else:
                    hi = mid
            seg = max(cum_len[hi] - cum_len[lo], 1e-8)
            frac = (d_clamped - cum_len[lo]) / seg
            return arc_s_vals[lo] * (1.0 - frac) + arc_s_vals[hi] * frac

        # Compute exact arc-length intervals along each half of the arch starting tight at midline!
        w_sum = sum(base_widths)
        tooth_specs: List[Tuple[float, float, float, float, int]] = []
        for side_s in (-1.0, +1.0):
            acc = 0.0
            for ti in range(half_n):
                tw = base_widths[ti]
                d_center = ((acc + 0.5 * tw) / w_sum) * arc_len
                d_width = (tw / w_sum) * arc_len
                s_center = side_s * s_at_arc_dist(d_center)
                tooth_specs.append((s_center, d_width, base_heights[ti], base_thicks[ti], ti))
                acc += tw

        for s_ctr, d_width, h_mul, th_mul, t_type in tooth_specs:
            pt, out_n, tang = arch_point_and_normal(s_ctr)
            t_width = max(0.0012, d_width * 1.035)  # snug contact eliminates harsh dark vertical interdental slots!
            t_height = tooth_height * h_mul
            t_thick = tooth_height * th_mul

            # Build a smoothly rounded 3D tooth crown using 4 vertical slices (root -> collar -> mid -> bite edge)
            # x_local along tang, y_local along out_n, z_local along z_dir (0 = bite edge, 1 = root inside gum)
            v_slices = [
                # (z_frac, width_scale, thick_scale, labial_curve)
                (0.00, canine_w if t_type == 2 else 0.90, canine_t if t_type == 2 else (0.42 if t_type < 3 else 0.72), +0.05),  # softly beveled incisal edge
                (0.28, 0.99, 0.88, +0.16),                                                   # convex crown bulge
                (0.68, 0.97, 1.00, +0.10),                                                   # upper crown
                (1.12, 0.84, 0.86, -0.05),                                                   # root embedded into gum!
            ]
            # 8-vertex soft oval-squircle cross-section per slice (smooth natural teeth, never harsh square blocks!)
            ring_angles = [0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75]
            crown_rings: List[List[bmesh.types.BMVert]] = []
            custom_slices = tooth_variant(v_slices, features.get("teeth_style", "default"),
                                          is_upper, t_type, features.get("fang_strength", .65))
            for si, (zf, ws_l, ts_l, lcurve) in enumerate(v_slices):
                ring = []
                for a_i in ring_angles:
                    ang = a_i * math.pi
                    ca = math.cos(ang)
                    sa = math.sin(ang)
                    lx = math.copysign(abs(ca) ** 0.78, ca) * (0.5 * t_width * ws_l)
                    ly = math.copysign(abs(sa) ** 0.78, sa) * (0.5 * t_thick * ts_l) + lcurve * t_thick
                    # Canine subtle pointed tip at zf=0, lx≈0
                    point_drop = 0.0
                    if t_type == 2 and zf == 0.0:
                        point_drop = -z_dir * (canine_drop * t_height) * max(0.0, 1.0 - abs(ca))
                    # Bite edge sits at bite_z; root goes into gum along z_dir
                    z_val = bite_z + z_dir * (zf * t_height) + point_drop
                    wpos = Vector((pt.x, pt.y, z_val)) + tang * lx + out_n * ly
                    vert = bm.verts.new(wpos - origin)
                    ring.append(vert)
                    if custom_slices is not None:
                        zz, ww, tt, cc = custom_slices[si]
                        new_lx = math.copysign(abs(ca) ** .78, ca) * (.5*t_width*ww)
                        new_ly = math.copysign(abs(sa) ** .78, sa) * (.5*t_thick*tt) + cc*t_thick
                        # Root/collar are fixed. Existing canine-point offset fades
                        # into a narrower rounded fang, without moving the gums.
                        new_z = bite_z + z_dir*(zz*t_height) + point_drop
                        target = Vector((pt.x, pt.y, new_z)) + tang*new_lx + out_n*new_ly
                        delta_by_vert[vert] = target - wpos
                crown_rings.append(ring)

            tooth_faces: List[bmesh.types.BMFace] = []
            for ri in range(len(crown_rings) - 1):
                ra = crown_rings[ri]
                rb = crown_rings[ri + 1]
                rn = len(ra)
                for k in range(rn):
                    kn = (k + 1) % rn
                    try:
                        f = bm.faces.new([ra[k], ra[kn], rb[kn], rb[k]])
                        f.smooth = True
                        tooth_faces.append(f)
                    except ValueError:
                        pass
            # Cap incisal bite face & root face
            for end_r, rev in ((crown_rings[0], True), (crown_rings[-1], False)):
                try:
                    f = bm.faces.new(list(reversed(end_r)) if rev else end_r)
                    f.smooth = True
                    tooth_faces.append(f)
                except ValueError:
                    pass

            # Assign root-to-tip UVs in upper half of Teeth/Gums texture (V in [0.54, 0.96])
            for f in tooth_faces:
                for loop in f.loops:
                    co = loop.vert.co
                    wco = co + origin
                    rel_z = max(0.0, min(1.0, ((wco.z - bite_z) * z_dir) / max(t_height, 1e-5)))
                    # V=0.95 at incisal tip (rel_z=0), V=0.55 at gumline root (rel_z=1)
                    v_uv = 0.95 - 0.40 * rel_z
                    # Local horizontal position across tooth width -> U in [0.1, 0.9] for subtle side shading!
                    local_x = (wco - Vector((pt.x, pt.y, wco.z))).dot(tang)
                    u_uv = 0.5 + 0.42 * max(-1.0, min(1.0, local_x / max(0.5 * t_width, 1e-5)))
                    loop[uv_layer].uv = (u_uv, v_uv)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    capture_proposal(bm, delta_by_vert, proposals, name)
    bm.to_mesh(me)
    bm.free()

    obj = bpy.data.objects.new(name, me)
    obj.location = origin
    target_coll = collection or bpy.context.scene.collection
    target_coll.objects.link(obj)
    if material is not None:
        obj.data.materials.append(material)
    if gum_only:
        # Retain internal names/groups for Faceit upper/lower jaw binding;
        # these objects are actual gum ridges, with zero tooth crowns.
        obj["afp_gum_only"] = True
        obj["afp_crown_count"] = 0
    return obj


def _create_solid_tongue_object(
    name: str,
    cx: float,
    tip_y: float,
    root_y: float,
    base_z: float,
    max_half_w: float,
    max_thick: float,
    forward_sign: float,
    material: Optional[bpy.types.Material] = None,
    collection: Optional[bpy.types.Collection] = None,
    features: Optional[Dict[str, Any]] = None,
    width_ratio: float = 1.0,
    proposals: Optional[Dict[str, Any]] = None,
    fallback_proposals: Optional[Dict[str, Any]] = None,
) -> bpy.types.Object:
    """Create a broad, plump, rounded U-shaped watertight manifold 3D tongue with soft dorsal sulcus.

    Uses dense concentric rounded dome rings at the front tip (zero sharp/pointy spear pole!)
    and smooth anatomical stadium cross-sections so Faceit bone heat weighting & tongueOut look natural.
    """
    old = bpy.data.objects.get(name)
    if old is not None:
        old_data = old.data
        bpy.data.objects.remove(old, do_unlink=True)
        if old_data and old_data.users == 0:
            bpy.data.meshes.remove(old_data)

    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    # Keep vertices directly in world/character space (origin=(0,0,0)) matching main_mesh & Armature
    origin = Vector((0.0, 0.0, 0.0))
    # Dense longitudinal stations clustered near the rounded front U-tip for a lush soft cushion contour
    t_stations = [
        0.04, 0.11, 0.19, 0.27, 0.36, 0.45, 0.54, 0.63,
        0.71, 0.78, 0.84, 0.895, 0.935, 0.965, 0.984, 0.994, 0.9985,
    ]
    n_prof = 20

    features = features or {}
    delta_by_vert = {}
    legacy_delta = {}
    rounded = features.get("tongue_contour") == "rounded_volume"
    custom = (features.get("tongue_style", "default") != "default" or
              abs(features.get("tongue_thickness_scale", 1.0)-1.) > 1e-6 or
              abs(width_ratio-1.) > 1e-6)
    rings: List[List[bmesh.types.BMVert]] = []
    for t in t_stations:
        # Position along Y from root_y (t=0) to tip_y (t=1)
        y = root_y * (1.0 - t) + tip_y * t

        # Broad U-shaped spatulate width profile: full across mid/front blade, semicircular rounded tip!
        if t < 0.24:
            w_env = 0.78 + 0.22 * math.sin(0.5 * math.pi * (t / 0.24))
        elif t <= 0.62:
            w_env = 1.0 - 0.05 * ((t - 0.24) / 0.38)
        else:
            s_tip = min(1.0, (t - 0.62) / 0.38)
            w_env = 0.95 * math.sqrt(max(0.0, 1.0 - (s_tip ** 2.40)))
        hw = max_half_w * max(0.05, w_env)

        # Plump anatomical thickness profile: thick at back/mid, softly cushioned rounded front rim!
        if t < 0.18:
            th_env = 0.65 + 0.35 * math.sin(0.5 * math.pi * (t / 0.18))
        elif t <= 0.88:
            th_env = 1.0 - 0.36 * ((t - 0.18) / 0.70)
        else:
            s_cap = min(1.0, (t - 0.88) / 0.12)
            th_env = 0.64 * math.sqrt(max(0.0, 1.0 - (s_cap ** 2.30)))
        ht = 0.5 * max_thick * max(0.04, th_env)

        # Gentle anatomical dorsal arch (slightly lifted at mid-blade, soft flat-neutral rounded front tip)
        z_arch = base_z + 0.24 * max_thick * math.sin(math.pi * t) - 0.10 * max_thick * (1.0 - t)

        ring = []
        sulcus_fade = max(0.0, min(1.0, (0.90 - t) / 0.18)) * math.sin(math.pi * t)
        for pi in range(n_prof):
            phi = 2.0 * math.pi * (pi / float(n_prof))
            cp = math.cos(phi)
            sp = math.sin(phi)
            # Soft stadium / rounded-cushion lateral shape
            x = cx + hw * math.copysign(abs(cp) ** 0.84, cp)
            # Subtle dorsal median sulcus fading smoothly before the rounded front cushion
            sulcus = 0.0
            if sp > 0.18 and sulcus_fade > 1e-4:
                sulcus = -0.14 * ht * math.exp(-((cp / 0.30) ** 2)) * sulcus_fade
            # Grounded fuller ventral base toward root/mid-blade (prevents floating-pancake look in jawOpen!)
            # while tapering smoothly under the front blade so partial tongueOut clears lower incisors cleanly!
            ventral_mul = 1.22 - 0.54 * max(0.0, min(1.0, (t - 0.45) / 0.45))
            z_off = (ht * sp) if sp >= 0.0 else (ventral_mul * ht * sp)
            z = z_arch + z_off + sulcus
            vert = bm.verts.new(Vector((x, y, z)) - origin)
            ring.append(vert)
            if custom:
                wf,tf=tongue_factors(t,features.get("tongue_style","default"),width_ratio,
                                    features.get("tongue_thickness_scale",1.0))
                legacy_delta[vert]=Vector(((x-cx)*(wf-1.),0.,tongue_vertical_delta(t,z-z_arch,tf)))
            if rounded:
                target=rounded_tongue_point(t,phi,cx,root_y,tip_y,base_z,max_half_w,max_thick,
                    features.get("tongue_thickness_scale",1.),width_ratio)
                target=blend_root((x,y,z),target,t)
                delta_by_vert[vert]=Vector(target)-Vector((x,y,z))
            elif custom:
                delta_by_vert[vert]=legacy_delta[vert]
        rings.append(ring)

    # Flush manifold closure vertices (0.15% from outermost dome ring -> zero pointy spear tip!)
    root_pole = bm.verts.new(Vector((cx, root_y, base_z - 0.10 * max_thick)) - origin)
    tip_pole = bm.verts.new(Vector((cx, tip_y, base_z)) - origin)
    if rounded:
        target=rounded_tongue_point(1.,0.,cx,root_y,tip_y,base_z,max_half_w,max_thick,
            features.get("tongue_thickness_scale",1.),width_ratio)
        delta_by_vert[tip_pole]=Vector(target)-tip_pole.co

    all_faces: List[bmesh.types.BMFace] = []
    # Root fan
    r0 = rings[0]
    for pi in range(n_prof):
        pn = (pi + 1) % n_prof
        try:
            f = bm.faces.new([root_pole, r0[pn], r0[pi]])
            f.smooth = True
            all_faces.append(f)
        except ValueError:
            pass
    # Body quads
    for ri in range(len(rings) - 1):
        ra = rings[ri]
        rb = rings[ri + 1]
        for pi in range(n_prof):
            pn = (pi + 1) % n_prof
            try:
                f = bm.faces.new([ra[pi], ra[pn], rb[pn], rb[pi]])
                f.smooth = True
                all_faces.append(f)
            except ValueError:
                pass
    # Tip fan
    rl = rings[-1]
    for pi in range(n_prof):
        pn = (pi + 1) % n_prof
        try:
            f = bm.faces.new([tip_pole, rl[pi], rl[pn]])
            f.smooth = True
            all_faces.append(f)
        except ValueError:
            pass

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    # Clean planar dorsal UVs (U across width, V from root=0.05 to tip=0.95)
    y_span = max(abs(tip_y - root_y), 1e-5)
    for f in bm.faces:
        for loop in f.loops:
            wco = loop.vert.co + origin
            u = 0.5 + 0.44 * ((wco.x - cx) / max(max_half_w, 1e-5))
            v_t = ((wco.y - root_y) * forward_sign) / y_span
            v_uv = 0.06 + 0.88 * max(0.0, min(1.0, v_t))
            loop[uv_layer].uv = (max(0.02, min(0.98, u)), v_uv)

    capture_proposal(bm, delta_by_vert, proposals, name)
    if rounded:
        capture_proposal(bm, legacy_delta, fallback_proposals, name)
    bm.to_mesh(me)
    bm.free()

    obj = bpy.data.objects.new(name, me)
    obj.location = origin
    target_coll = collection or bpy.context.scene.collection
    target_coll.objects.link(obj)
    if material is not None:
        obj.data.materials.append(material)
    return obj


def _valid_lip_loop(edges, ring, mw, mouth_w):
    if any(v is None or not v.is_valid for v in ring):
        return False
    if len(ring) < 6 or len(edges) != len(ring) or len(set(ring)) != len(ring):
        return False
    if any(e is None or not e.is_valid or not e.is_boundary for e in edges):
        return False
    edge_set = {frozenset(e.verts) for e in edges}
    if any(frozenset((a,b)) not in edge_set for a,b in zip(ring,ring[1:]+ring[:1])):
        return False
    xs = [(mw@v.co).x for v in ring]
    return max(xs)-min(xs) >= 0.45*mouth_w


def clean_inner_lip_uvs(main_mesh, forward_sign: float, rings: int = 2) -> int:
    """3.2.2: recolour the inner lip surfaces that only become visible when the jaw opens.

    AI textures often paint teeth (white) or a dark gap right behind the lip line. After the
    lips are parted those inner faces show as white/black jagged flaps on an open mouth. Inner
    facing faces within `rings` of the lip rim that sample teeth-white or near-black paint take
    the reddest vermilion texel of the outer lip instead. UV-only: safe on baked meshes.
    """
    me = main_mesh.data
    side = me.attributes.get("afp_lip_side")
    uvl = me.uv_layers.active
    if side is None or side.domain != "POINT" or uvl is None:
        return 0
    tex = _load_main_albedo_pixels(main_mesh)
    if tex is None:
        return 0
    px, w_im, h_im = tex
    rim = {i for i, d in enumerate(side.data) if int(d.value) != 0}
    if len(rim) < 6:
        return 0
    skip_mats = {i for i, m in enumerate(me.materials) if m is not None and m.name.startswith("AI_")}
    v2p: Dict[int, List[int]] = {}
    polys = list(me.polygons)
    for p in polys:
        for vi in p.vertices:
            v2p.setdefault(vi, []).append(p.index)
    region_v = set(rim)
    region_p: Set[int] = set()
    for _ in range(max(1, rings)):
        new_p = {pi for vi in region_v for pi in v2p.get(vi, ())}
        region_p |= new_p
        region_v = {vi for pi in new_p for vi in polys[pi].vertices}
    nmat = world_normal_matrix(main_mesh.matrix_world)

    def texel(uv):
        ix = min(w_im - 1, max(0, int((uv[0] % 1.0) * w_im)))
        iy = min(h_im - 1, max(0, int((uv[1] % 1.0) * h_im)))
        return float(px[iy, ix, 0]), float(px[iy, ix, 1]), float(px[iy, ix, 2])

    outer, inner = [], []
    for pi in region_p:
        p = polys[pi]
        if p.material_index in skip_mats:
            continue
        nf = (nmat @ p.normal).normalized().y * forward_sign
        (outer if nf > 0.30 else inner if nf < 0.15 else []).append(p)
    best = None
    for p in outer:
        for li in range(p.loop_start, p.loop_start + p.loop_total):
            uv = uvl.data[li].uv
            r, g, b = texel(uv)
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            if 0.25 < lum < 0.85 and (best is None or (r - g) > best[0]):
                best = ((r - g), (float(uv[0]), float(uv[1])))
    if best is None or best[0] < 0.08:
        return 0
    lip_uv = best[1]

    import numpy as np
    r_ = px[..., 0].astype(np.float32)
    g_ = px[..., 1].astype(np.float32)
    b_ = px[..., 2].astype(np.float32)
    lum_ = 0.299 * r_ + 0.587 * g_ + 0.114 * b_
    chr_ = np.maximum(np.maximum(r_, g_), b_) - np.minimum(np.minimum(r_, g_), b_)
    bad_mask = ((lum_ > 0.55) & (chr_ < 0.16)) | (lum_ < 0.12)

    def uv_xy(uv):
        ix = min(w_im - 1, max(0, int((uv[0] % 1.0) * w_im)))
        iy = min(h_im - 1, max(0, int((uv[1] % 1.0) * h_im)))
        return ix, iy

    def is_bad_uv(uv):
        ix, iy = uv_xy(uv)
        return bool(bad_mask[iy, ix])

    def nearest_good_uv(uv0, max_px: int = 48):
        ix0, iy0 = uv_xy(uv0)
        if not bad_mask[iy0, ix0]:
            return (float(uv0[0]), float(uv0[1]))
        for rr in range(1, max_px + 1, 2):
            xs_lr = np.arange(-rr, rr + 1)
            ys_tb = np.arange(-rr + 1, rr)
            x_all = np.concatenate([xs_lr, xs_lr, np.full(len(ys_tb), -rr),
                                    np.full(len(ys_tb), rr)])
            y_all = np.concatenate([np.full(len(xs_lr), -rr),
                                    np.full(len(xs_lr), rr), ys_tb, ys_tb])
            xw = (ix0 + x_all) % w_im
            yw = (iy0 + y_all) % h_im
            ok = ~bad_mask[yw, xw]
            if ok.any():
                idx = np.nonzero(ok)[0]
                d2 = x_all * x_all + y_all * y_all
                k = idx[np.argmin(d2[idx])]
                xx = int(xw[k]); yy = int(yw[k])
                return ((xx + 0.5) / float(w_im), (yy + 0.5) / float(h_im))
        return None

    # 3.2.7f: keep the painted vermilion gradient on the inner lip. Corners sampling
    # teeth-white or near-black gap paint collapse onto the same face's clean lip corners
    # (staying inside its own local texture region); fully painted inner faces slide to the
    # nearest non-white/non-black texel around their own UV instead of one global lip texel.
    fixed = 0
    for p in inner:
        lis = list(range(p.loop_start, p.loop_start + p.loop_total))
        bad = [li for li in lis if is_bad_uv(uvl.data[li].uv)]
        if not bad:
            continue
        good = [li for li in lis if li not in set(bad)]
        if good:
            gu = sum((uvl.data[li].uv for li in good), Vector((0.0, 0.0))) / len(good)
            for li in bad:
                uvl.data[li].uv = (float(gu.x), float(gu.y))
                fixed += 1
            continue
        uv0 = sum((uvl.data[li].uv for li in bad), Vector((0.0, 0.0))) / len(bad)
        nu = nearest_good_uv((float(uv0.x), float(uv0.y))) or lip_uv
        for li in lis:
            uvl.data[li].uv = nu
            fixed += 1
    if fixed:
        me.update()
    return fixed


def _smooth_lip_loop(
    bm: bmesh.types.BMesh,
    mw,
    loop_verts: List[bmesh.types.BMVert],
    max_disp: float,
    iters: int = 3,
    lam: float = 0.5,
    mu: float = -0.53,
) -> int:
    """3.2.7b: Taubin-smooth the lip rim loop before building the oral cavity.

    Rim loops recovered from painted/sealed mouths or old cavities often fold back on themselves in
    small zig-zags at the commissures (pleated lip seam). Those folds are invisible while the lips
    are closed, but jawOpen rotates the lower chain away from the pinned upper chain and turns every
    fold into a jagged mucosa spike / skin flap at the mouth corners. Taubin (shrink-free) smoothing
    with capped displacement rounds the rim while keeping the closed-lip silhouette intact.
    """
    n = len(loop_verts)
    if n < 8:
        return 0
    mw_inv = mw.inverted()
    pts = [mw @ v.co for v in loop_verts]
    orig = [p.copy() for p in pts]

    def _lap(X):
        return [0.5 * (X[(i - 1) % n] + X[(i + 1) % n]) - X[i] for i in range(n)]

    for _ in range(iters):
        d1 = _lap(pts)
        pts = [p + lam * d for p, d in zip(pts, d1)]
        d2 = _lap(pts)
        pts = [p + mu * d for p, d in zip(pts, d2)]
    moved = 0
    for v, p, o in zip(loop_verts, pts, orig):
        delta = p - o
        ln = delta.length
        if ln > max_disp and ln > 1e-12:
            delta *= max_disp / ln
        if delta.length > 1e-6:
            v.co = mw_inv @ (o + delta)
            moved += 1
    if moved:
        bm.normal_update()
    return moved


def repair_mouth_and_generate_oral_assets(
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
    plan: Dict[str, Any],
    teeth_material: Optional[bpy.types.Material] = None,
    tongue_material: Optional[bpy.types.Material] = None,
    mucosa_material: Optional[bpy.types.Material] = None,
) -> Dict[str, Any]:
    """Repair mouth/lips/cavity on main_mesh and generate 3D Upper Teeth, Lower Teeth & Tongue."""
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    mw = main_mesh.matrix_world.copy()
    forward_sign = float(analysis["forward_sign"])
    hb = analysis["head_bounds"]
    cx = float(hb["center_x"])
    z_chin = float(hb["z_chin"])
    head_h = float(hb["head_height"])
    head_w = float(hb["head_width"])
    head_d = float(hb["head_depth"])

    minfo = analysis["mouth"]
    mouth_z = float(minfo["mouth_z"])
    lip_outer_y = float(minfo["lip_outer_y"])
    mouth_w = float(analysis["landmarks_summary"]["mouth_width"])
    mouth_half_w = max(0.012, 0.5 * mouth_w)
    cavity_depth = max(0.30 * head_d, min(0.44 * head_d, float(minfo["cavity_depth"])))

    anat = plan["anatomy"]
    if geometry_features(plan).get("tongue_style") == "absent" and bpy.data.objects.get("AI_Tongue") is not None:
        raise ValueError("检测到已有 AI_Tongue 部件；请在原始模型独立工程中执行无舌头修复。")
    # Convert AI lip parting (mm relative to a ~1.7m human, scaled smoothly to character head height!)
    # Standard adult head height ~ 0.23m; Thanos FBX is ~1.0m tall -> head_h ~ 0.13m (ratio ~ 0.56)
    scale_vs_human = head_h / 0.23
    lip_parting_m = (float(anat.get("lip_parting_mm", 1.8)) / 1000.0) * max(0.55, min(2.0, scale_vs_human))
    # Guarantee enough clearance for Blender Bone Heat Weighting (>= 1.2% of head_h)
    lip_parting_m = max(lip_parting_m, 0.014 * head_h)

    # Topology edits must never be applied to already-baked shapes or shared meshes.
    if main_mesh.data.shape_keys is not None:
        raise ValueError("已存在形态键：请使用原始模型，避免再次切割已绑定嘴部。")
    if main_mesh.get("afp_mouth_repaired"):
        raise ValueError("本模型已修复过嘴部，请勿重复切割。")
    if main_mesh.data.users > 1:
        raise ValueError("网格被多个对象共用，请先使其成为单用户数据。")

    # Ensure mucosa material slot exists on main_mesh (and never uses backface culling)
    mucosa_slot_idx = 0
    append_mucosa = False
    if mucosa_material is not None:
        mucosa_material.use_backface_culling = False
        existing_idx = None
        for idx, m in enumerate(main_mesh.data.materials):
            if m == mucosa_material or (m and m.name == mucosa_material.name):
                existing_idx = idx
                break
        if existing_idx is not None:
            mucosa_slot_idx = existing_idx
        else:
            mucosa_slot_idx = len(main_mesh.data.materials)
            append_mucosa = True

    arm_obj, head_bone, _ = find_body_armature(main_mesh)
    head_vg = main_mesh.vertex_groups.get(head_bone) if arm_obj and head_bone else None
    bm = bmesh.new()
    stage = "读取网格及初始化数据层"
    try:
        bm.from_mesh(main_mesh.data)
        _prepare_mouth_layers(bm, head_vg is not None)

        stats: Dict[str, Any] = {
            "removed_tongue_verts": 0,
            "removed_cavity_faces": 0,
            "extruded_cavity_faces": 0,
            "lip_loop_verts": 0,
            "lip_parting_mm_applied": round(lip_parting_m * 1000.0, 2),
        }

        # 3.1.2: capture the original face envelope BEFORE any flood or fan cut.
        # Remove deeply recessed detached mouth plates whole, rather than
        # allowing surgical cutting to leave a few isolated residual faces.
        stage = "切割前识别独立口腔残片"
        oral_reference, original_rim = _capture_original_oral_reference(
            bm, mw, cx, mouth_z, mouth_w, lip_outer_y, forward_sign,
            head_h, head_w, head_d, z_chin)
        stats["oral_depth_reference"] = bool(oral_reference is not None)
        stats["oral_depth_used_rim"] = bool(
            oral_reference is not None and oral_reference["used_measured_rim"])
        stats["oral_depth_original"], original_seams = _remove_depth_confirmed_oral_sheets(
            bm, mw, original_rim, (), forward_sign, oral_reference, original=True)

        # A collapsed triangle fan is a closed, flattened cavity, not a sealed exterior.
        # Recover the exact existing rim before any destructive flood or slit operation.
        bm.verts.index_update(); bm.faces.index_update(); bm.edges.index_update()
        coords = np.array([tuple(mw @ v.co) for v in bm.verts], dtype=float)
        coords[:, 1] *= forward_sign
        fan = collapsed_fan(coords, [[v.index for v in f.verts] for f in bm.faces],
                            cx, mouth_z, lip_outer_y * forward_sign, head_h, head_w, head_d, mouth_w)
        forced_chains = None
        if fan is not None:
            stage = "恢复压扁口腔的真实唇缘"
            rim = [bm.verts[i] for i in fan["ring"]]
            # The already-allocated side layer is temporary stable ID storage here.
            # It is reset to anatomical side labels before committing the mesh.
            id_layer = bm.verts.layers.int.get("afp_lip_side")
            for v in bm.verts:
                v[id_layer] = 0
            for i, v in zip(fan["ring"], rim):
                v[id_layer] = i + 1
            c = coords[fan["ring"]]
            mouth_z = float(np.median(c[:,2])); lip_outer_y = float(c[:,1].max()) * forward_sign
            mouth_w = float(np.ptp(c[:,0])); mouth_half_w = mouth_w / 2
            cx = float((c[:,0].min()+c[:,0].max())/2)
            minfo.update(mouth_z=mouth_z, lip_outer_y=lip_outer_y, has_oral_cavity=True)
            lm = analysis["landmarks_summary"]
            lm.update(mouth_width=mouth_w, mouth_center=[cx,lip_outer_y,mouth_z],
                      mouth_corner_L=list(mw @ max(rim,key=lambda v:(mw@v.co).x).co),
                      mouth_corner_R=list(mw @ min(rim,key=lambda v:(mw@v.co).x).co))
            _delete_faces_local(bm, [bm.faces[i] for i in fan["faces"]], preserve=rim)
            id_layer = bm.verts.layers.int.get("afp_lip_side")
            live_by_id = {int(v[id_layer]) - 1: v for v in bm.verts if int(v[id_layer]) > 0}
            if set(live_by_id) != set(fan["ring"]):
                raise ValueError("口腔清理后无法恢复全部真实唇缘，未提交切割。")
            ordered_loop = [live_by_id[i] for i in fan["ring"]]
            forced_chains = ([live_by_id[i] for i in fan["upper"]], [live_by_id[i] for i in fan["lower"]])
            loop_edges = [bm.edges.get((a,b))
                          for a,b in zip(ordered_loop,ordered_loop[1:]+ordered_loop[:1])]
            stats["removed_cavity_faces"] = len(fan["faces"])
            stats["collapsed_fan_recovered"] = True
            used_sealed_split = False
        else:
            stage = "清理旧口腔或切开封闭嘴缝"
            # Keep the existing human/cartoon repair routes, but enforce a real rim before committing.
            stats["removed_tongue_verts"] = _remove_detached_tongue_islands(
                bm, mw, cx, mouth_z, lip_outer_y, forward_sign, head_h, head_w, head_d,
                protected=original_seams)
            chin_tip_y = float(analysis["landmarks_summary"]["chin_tip"][1])
            painted_seam_curve = minfo.get("painted_seam_curve") or None
            def cut_slit():
                return _open_sealed_mouth_slit(bm, mw, cx, mouth_z, mouth_half_w,
                    lip_outer_y, forward_sign, head_h, head_d, painted_seam_curve=painted_seam_curve, mesh_obj=main_mesh)
            if minfo["has_oral_cavity"]:
                stats["removed_cavity_faces"] = _flood_clear_existing_cavity(
                    bm, mw, cx, mouth_z, z_chin, chin_tip_y, mouth_half_w, lip_outer_y, forward_sign, head_h, head_d)
                stats["pinched_lip_verts_split"] = _separate_pinched_lip_verts(
                    bm, mw, cx, mouth_z, mouth_half_w, head_h, forward_sign, lip_outer_y, head_d)
            else:
                stats["removed_cavity_faces"] = cut_slit()
            used_sealed_split = not minfo["has_oral_cavity"]
            def find_loop():
                bm.edges.index_update()
                return _find_mouth_boundary_loop(bm, mw, cx, mouth_z, head_h, head_w,
                    lip_outer_y=lip_outer_y, forward_sign=forward_sign, head_d=head_d,
                    mouth_w=mouth_w)
            loop_edges, ordered_loop = find_loop()
            if not _valid_lip_loop(loop_edges, ordered_loop, mw, mouth_w) and minfo["has_oral_cavity"]:
                stats["removed_cavity_faces"] += cut_slit()
                stats["pinched_lip_verts_split"] = stats.get("pinched_lip_verts_split", 0) + _separate_pinched_lip_verts(
                    bm, mw, cx, mouth_z, mouth_half_w, head_h, forward_sign, lip_outer_y, head_d)
                loop_edges, ordered_loop = find_loop()
                used_sealed_split = True
        stage = "验证上下唇边界"
        if not _valid_lip_loop(loop_edges, ordered_loop, mw, mouth_w):
            near_open = sum(1 for e in bm.edges if e.is_boundary and
                            abs((mw @ e.verts[0].co).z - mouth_z) < 0.08 * head_h and
                            abs((mw @ e.verts[0].co).x - cx) < 1.35 * mouth_half_w)
            raise ValueError(
                "未找到可靠的闭合唇缘；已停止口腔生成和Faceit绑定，未提交嘴部切割。"
                "（诊断：内腔清理%d面，拆分唇缘夹点%d，嘴部开放边%d，候选唇缘%d点/%d边）" % (
                    int(stats.get("removed_cavity_faces", 0)), int(stats.get("pinched_lip_verts_split", 0)),
                    near_open, len(ordered_loop or []), len(loop_edges or [])))
        stats["lip_loop_verts"] = len(ordered_loop)
        stats["lip_loop_smoothed"] = _smooth_lip_loop(bm, mw, ordered_loop, 0.018 * head_h)

        # 3.1.1: the old tongue-island filter skips 3–9 vertex fragments.
        # Once the real rim has been recovered, clear detached sheets that
        # survived the old cleanup or were isolated by the cut, in both routes.
        stage = "重建前清理口腔残留孤岛"
        stats["oral_depth_after_cut"], cut_seams = _remove_depth_confirmed_oral_sheets(
            bm, mw, ordered_loop, original_seams, forward_sign, oral_reference)
        protected_seams = {v for v in original_seams | cut_seams if v.is_valid}
        stats["oral_islands_before"], retained_oral_seams = _remove_local_oral_fragments(
            bm, mw, ordered_loop, set(ordered_loop) | protected_seams,
            forward_sign, head_h, head_d, z_chin)
        retained_oral_seams.update(protected_seams)

        # 4. Topologically uncross lips (keeping neutral 100% closed!), record bind-only parting offsets,
        #    and extrude clean watertight oral cavity bag!
        stage = "分离上下唇与计算下颌权重"
        bind_offsets: Dict[bmesh.types.BMVert, Vector] = {}
        if len(ordered_loop) >= 4:
            upper_r0, lower_r0, corner_l, corner_r, bind_offsets = _part_upper_and_lower_lips(
                bm, mw, ordered_loop, cx, mouth_half_w, lip_parting_m, from_sealed_split=used_sealed_split,
                forced_chains=forced_chains,
            )
            if min(len(upper_r0),len(lower_r0)) < 2:
                raise ValueError("无法分辨独立上下唇，停止绑定。")
            bm.verts.index_update(); bm.verts.ensure_lookup_table()
            coords = np.array([tuple(mw @ v.co) for v in bm.verts],dtype=float)
            coords[:,1] *= forward_sign
            upper_ids = [v.index for v in upper_r0]; lower_ids = [v.index for v in lower_r0]
            corners_ids = [corner_l.index,corner_r.index]
            weights = jaw_weights(coords, [[v.index for v in f.verts] for f in bm.faces],
                upper_ids,lower_ids,corners_ids,cx,z_chin,mouth_z,head_h,head_d,lip_outer_y*forward_sign)
            jaw_layer = bm.verts.layers.float.get("afp_jaw_weight")
            side_layer = bm.verts.layers.int.get("afp_lip_side")
            if jaw_layer is None or side_layer is None:
                raise RuntimeError("下颌数据层未预初始化。")
            for v in bm.verts:
                v[jaw_layer] = float(weights[v.index]); v[side_layer] = 0
            for v in upper_r0:v[side_layer] = 1
            for v in lower_r0:v[side_layer] = -1
            for v in (corner_l,corner_r):v[side_layer] = 2
            _, pivot, angle, _, gain = solve_jaw(coords,weights,upper_ids,lower_ids,corners_ids,cx,mouth_z,head_h,head_d)
            stats["jaw_open_preview_gain_over_head"] = float(gain/head_h)
            stats["jaw_angle_degrees"] = math.degrees(angle)
            stage = "生成连续口腔内壁"
            stats["extruded_cavity_faces"] = _extrude_clean_oral_cavity(
                bm,
                mw,
                loop_edges,
                upper_r0,
                lower_r0,
                cx,
                mouth_z,
                z_chin,
                mouth_half_w,
                cavity_depth,
                forward_sign,
                head_h,
                mucosa_slot_idx,
                jaw_layer=jaw_layer,
            )
            if not stats["extruded_cavity_faces"]:
                raise ValueError("口腔内壁生成失败，未提交切割。")
            for v in bm.verts:
                if v not in upper_r0 and v not in lower_r0 and v not in (corner_l,corner_r):v[side_layer] = 0
            stage = "移除拉过开口的唇内折叠面"
            stats["fold_curtain_faces_removed"] = _remove_fold_curtain_faces(
                bm, mw, cx, mouth_z, mouth_w, lip_outer_y, forward_sign,
                head_h, head_d, mucosa_slot_idx, jaw_layer,
                loop_verts=ordered_loop, jaw_pivot=pivot, jaw_angle=angle)
            retained_oral_seams = {v for v in retained_oral_seams if v.is_valid}
            bind_offsets = {v: vec for v, vec in bind_offsets.items() if v.is_valid}
            # Propagate 65% of ring0's bind offset onto the first extruded inner lip-roll/mucosa ring so
            # the inner lip tuck opens cleanly alongside the lips during Smart Bind!
            if bind_offsets:
                extra_offsets: Dict[bmesh.types.BMVert, Vector] = {}
                for src_v in (upper_r0 | lower_r0):
                    off = bind_offsets.get(src_v)
                    if off is None:
                        continue
                    src_fwd = (mw @ src_v.co).y * forward_sign
                    for e in src_v.link_edges:
                        o = e.other_vert(src_v)
                        if o not in bind_offsets:
                            is_inner = any(f.material_index == mucosa_slot_idx for f in o.link_faces) or (
                                ((mw @ o.co).y * forward_sign) < src_fwd - 0.0004
                            )
                            if is_inner:
                                extra_offsets[o] = off * 0.65
                bind_offsets.update(extra_offsets)

        # 3.1.1: final local recheck before storing per-vertex arrays or
        # committing topology. Protect the complete rim-connected cavity,
        # both lip chains and every vertex carrying a bind-only offset.
        stage = "重建后复检口腔孤岛"
        final_protected = (set(ordered_loop) | upper_r0 | lower_r0 |
                           {corner_l, corner_r} | set(bind_offsets) | retained_oral_seams)
        stats["oral_depth_after_rebuild"], final_seams = _remove_depth_confirmed_oral_sheets(
            bm, mw, ordered_loop, final_protected, forward_sign, oral_reference)
        stats["oral_islands_after"], _ = _remove_local_oral_fragments(
            bm, mw, ordered_loop, final_protected | final_seams,
            forward_sign, head_h, head_d, z_chin)
        cleanup_passes = ("oral_depth_original", "oral_depth_after_cut",
                          "oral_depth_after_rebuild", "oral_islands_before", "oral_islands_after")
        stats["oral_island_cleanup"] = {
            key: sum(stats[stage_name].get(key, 0) for stage_name in cleanup_passes)
            for key in ("islands", "vertices", "faces", "seam_protected", "closed_protected",
                        "depth_candidates", "depth_rejected")
        }
        stats["oral_island_cleanup"]["original_removed_faces"] = stats["oral_depth_original"]["faces"]
        stats["oral_island_cleanup"]["original_removed_vertices"] = stats["oral_depth_original"]["vertices"]
        stats["oral_island_cleanup"]["reference_ready"] = stats["oral_depth_reference"]
        stats["oral_island_cleanup"]["legacy_removed_tongue_vertices"] = stats["removed_tongue_verts"]

        # Ensure new cavity vertices get Head bone weight cleanly via bmesh deform layer
        stage = "保留身体权重并保存唇缘数据"
        if head_vg is not None:
            dvert_layer = bm.verts.layers.deform.active
            if dvert_layer is None:
                raise RuntimeError("身体权重数据层未预初始化。")
            h_idx = head_vg.index
            for v in bm.verts:
                dvert = v[dvert_layer]
                if len(dvert) == 0:
                    dvert[h_idx] = 1.0

        bm.verts.index_update()
        if any(not v.is_valid for v in bind_offsets):
            raise ValueError("保存唇缘时检测到失效顶点，未提交切割。")
        bind_offset_by_idx: Dict[int, Tuple[float, float, float]] = {
            v.index: (float(vec.x), float(vec.y), float(vec.z))
            for v, vec in bind_offsets.items()
        }

        jaw_values = [0.0] * len(bm.verts); side_values = [0] * len(bm.verts)
        for v in bm.verts:
            jaw_values[v.index] = float(v[jaw_layer]); side_values[v.index] = int(v[side_layer])
        bm.normal_update()
        stage = "提交已检查的口腔网格"
        if append_mucosa:
            main_mesh.data.materials.append(mucosa_material)
        bm.to_mesh(main_mesh.data)
    except ReferenceError as exc:
        raise RuntimeError(f"口部修复阶段【{stage}】顶点引用失效：{exc}") from exc
    except Exception as exc:
        raise RuntimeError(f"口部修复阶段【{stage}】失败：{exc}") from exc
    finally:
        if bm.is_valid:
            bm.free()

    for name,kind,values in (("afp_jaw_weight","FLOAT",jaw_values),("afp_lip_side","INT",side_values)):
        attr=main_mesh.data.attributes.get(name)
        if attr is not None and (attr.domain!="POINT" or attr.data_type!=kind):
            main_mesh.data.attributes.remove(attr);attr=None
        if attr is None:attr=main_mesh.data.attributes.new(name=name,type=kind,domain="POINT")
        attr.data.foreach_set("value",values)
    try:
        stats["inner_lip_uv_fixed"] = clean_inner_lip_uvs(main_mesh, forward_sign)
    except Exception as exc:
        stats["inner_lip_uv_fixed"] = 0
        print("[面灵] inner lip UV cleanup skipped:", exc)
    main_mesh["afp_jaw_pivot"] = [float(x) for x in pivot]
    main_mesh["afp_jaw_matrix"] = [float(x) for row in mw for x in row]
    main_mesh["afp_jaw_angle"] = float(angle)
    main_mesh["afp_mouth_repaired"] = True
    # Fused realistic lips (pinch vertices ripped) or painted lip lines: the measured jaw
    # rotation is preferred over bone-heat weights for jawOpen (checked again after bake).
    main_mesh["afp_prefer_measured_jaw"] = bool(stats.get("pinched_lip_verts_split", 0) or
        (analysis.get("painted_features") or {}).get("mouth_used"))
    main_mesh["afp_oral_island_cleanup"] = json.dumps(
        stats["oral_island_cleanup"], ensure_ascii=False)
    if oral_reference is not None:
        main_mesh["afp_oral_cleanup_bounds"] = json.dumps(
            oral_reference["bounds"], ensure_ascii=False)
    main_mesh["afp_collapsed_fan"] = bool(fan is not None)
    main_mesh["afp_mouth_forward"] = forward_sign
    main_mesh["afp_mouth_head_h"] = head_h
    main_mesh["afp_mouth_cx"] = cx
    clear_stale_custom_normals(main_mesh)
    main_mesh.data.update()

    # Store bind-only lip separation offsets cleanly as a point FLOAT_VECTOR mesh attribute
    attr_name = "ai_lip_bind_offset"
    old_attr = main_mesh.data.attributes.get(attr_name)
    if old_attr is not None:
        main_mesh.data.attributes.remove(old_attr)
    if bind_offset_by_idx:
        attr = main_mesh.data.attributes.new(name=attr_name, type="FLOAT_VECTOR", domain="POINT")
        zero_vec = (0.0, 0.0, 0.0)
        for i in range(len(main_mesh.data.vertices)):
            attr.data[i].vector = bind_offset_by_idx.get(i, zero_vec)

    # ---- 5. BUILD 3D UPPER TEETH, LOWER TEETH & SOLID TONGUE ----
    target_coll = main_mesh.users_collection[0] if main_mesh.users_collection else bpy.context.scene.collection

    squareness = float(anat.get("jaw_arch_squareness", 0.65))
    lm = analysis["landmarks_summary"]
    eye_f = 0.5*(float(lm["eye_center_L"][1])+float(lm["eye_center_R"][1]))*forward_sign
    nose_f = float(lm["nose_tip"][1])*forward_sign
    # A strongly protruding nose relative to the eye plane suggests a tapered muzzle.
    long_muzzle = (nose_f-eye_f) > 0.27*head_d and (lip_outer_y*forward_sign-eye_f)>0.12*head_d
    if long_muzzle: squareness = min(squareness,0.33)
    features = geometry_features(plan)
    features["teeth_style"] = choose_human_profile(
        features.get("teeth_style","default"), analysis,
        plan.get("feature_descriptions",{}).get("general",""))
    stats["effective_teeth_profile"] = features["teeth_style"]
    stats["requested_tongue_thickness"] = features.get("tongue_thickness_scale",1.)
    features["tongue_contour"] = choose_tongue_profile(features,plan.get("feature_descriptions",{}))
    stats["requested_tongue_contour"] = features["tongue_contour"]
    proposals = {}
    fallback_proposals = {}
    teeth_w_scale = float(anat.get("teeth_width_scale", 0.88))
    teeth_h_scale = float(anat.get("teeth_height_scale", 1.0))
    teeth_count = int(anat.get("teeth_count_per_arch", 12))
    tongue_w_scale = float(anat.get("tongue_width_scale", 0.72))
    tongue_l_scale = float(anat.get("tongue_length_scale", 0.82))

    # Fit dental arches precisely INSIDE the freshly built oral cavity (cleanly behind BOTH upper
    # AND lower lips/chin!). On protruding animal snouts or overbite faces (e.g. Rocket Raccoon),
    # the upper snout overhangs 15-25mm in front of the lower lip & chin — measuring the actual
    # lower-lip & lower-jaw front profile ensures AI_Lower_Teeth NEVER protrudes through the chin!
    teeth_front_inset = min(0.115 * head_d, max(0.010, 0.28 * mouth_w))
    lip_outer_fwd = lip_outer_y * forward_sign
    upper_front_fwd = lip_outer_fwd - teeth_front_inset

    lower_jaw_fwds: List[float] = []
    for v_m in main_mesh.data.vertices:
        pm = mw @ v_m.co
        if (
            abs(pm.x - cx) <= max(0.010, 0.42 * mouth_half_w)
            and (z_chin + 0.001) <= pm.z <= (mouth_z - 0.002)
            and (pm.y * forward_sign) > (lip_outer_fwd - 0.42 * head_d)
        ):
            lower_jaw_fwds.append(pm.y * forward_sign)
    if len(lower_jaw_fwds) >= 4:
        lower_jaw_fwds.sort()
        lower_jaw_front_fwd = lower_jaw_fwds[int(0.80 * (len(lower_jaw_fwds) - 1))]
        # Keep front incisors strictly behind the actual lower jaw front skin (>= 4.5mm inset)
        max_safe_teeth_fwd = lower_jaw_front_fwd - max(0.0045, 0.045 * head_h)
        lower_safe_fwd = max_safe_teeth_fwd
    else:
        lower_safe_fwd = upper_front_fwd

    upper_front_y = upper_front_fwd * forward_sign
    upper_arch_hw = mouth_half_w * teeth_w_scale * 0.86
    upper_arch_depth = min(cavity_depth * 0.56, max(0.022, 0.70 * mouth_w))
    tooth_h = (0.044 * head_h) * teeth_h_scale

    # Tapered animal-snout guard (e.g. Rocket Raccoon / fox / wolf): measure the actual live inner
    # front-muzzle half-width around the dental arch zone so wide human U-arches never poke out the
    # narrow sides of a tapered muzzle! Leaves wide human/cartoon faces 100% unchanged.
    muzzle_abs_xs: List[float] = []
    for v_m in main_mesh.data.vertices:
        pm = mw @ v_m.co
        pf = pm.y * forward_sign
        if (
            abs(pm.z - mouth_z) <= max(0.014, 0.14 * head_h)
            and (upper_front_fwd - 0.014) <= pf <= (upper_front_fwd + 0.006)
            and abs(pm.x - cx) <= mouth_half_w * 1.40
        ):
            muzzle_abs_xs.append(abs(pm.x - cx))
    if len(muzzle_abs_xs) >= 12:
        muzzle_abs_xs.sort()
        front_muzzle_hw = muzzle_abs_xs[int(0.88 * (len(muzzle_abs_xs) - 1))]
        if front_muzzle_hw < mouth_half_w * 0.92:
            upper_arch_hw = min(upper_arch_hw, max(0.008, front_muzzle_hw * 0.68))
            squareness = min(squareness, 0.34)
            upper_arch_depth = min(upper_arch_depth, max(0.018, 0.50 * mouth_w))

    # Ensure lower teeth + gum ridge stay strictly above the chin bottom on thin-jawed/stylized heads
    if mouth_z > z_chin:
        tooth_h = min(tooth_h, max(0.0028, (mouth_z - z_chin) * 0.28))

    # 3.2.7: upper incisors hang slightly below the lip seam (mouth_z) so they show as a natural
    # band under the upper lip instead of hiding completely behind it when the jaw opens.
    upper_bite_z = mouth_z - 0.24 * tooth_h
    upper_teeth_obj = _create_dental_arch_object(
        name="AI_Upper_Teeth",
        is_upper=True,
        cx=cx,
        front_y=upper_front_y,
        bite_z=upper_bite_z,
        arch_half_w=upper_arch_hw,
        arch_depth=upper_arch_depth,
        tooth_height=tooth_h,
        forward_sign=forward_sign,
        squareness=squareness,
        teeth_count=teeth_count,
        material=teeth_material,
        collection=target_coll,
        long_muzzle=long_muzzle,
        features=features,
        proposals=proposals,
    )

    # Lower teeth sit slightly behind (natural overbite) & narrower (0.91x) than upper teeth
    lower_front_y = min(lower_safe_fwd, upper_front_fwd - 0.14 * tooth_h) * forward_sign
    # 3.2.7: keep ~0.6mm clearance under the upper incisors so the lower incisors peek above the
    # lower lip rim once the jaw rotates open.
    lower_bite_z = mouth_z - 0.30 * tooth_h
    lower_teeth_obj = _create_dental_arch_object(
        name="AI_Lower_Teeth",
        is_upper=False,
        cx=cx,
        front_y=lower_front_y,
        bite_z=lower_bite_z,
        arch_half_w=upper_arch_hw * 0.91,
        arch_depth=upper_arch_depth * 0.93,
        tooth_height=tooth_h * 0.90,
        forward_sign=forward_sign,
        squareness=squareness,
        teeth_count=teeth_count,
        material=teeth_material,
        collection=target_coll,
        long_muzzle=long_muzzle,
        features=features,
        proposals=proposals,
    )

    # Broad, rounded manifold 3D tongue rests cleanly behind the lingual face of AI_Lower_Teeth
    # (zero overlap in Basis & jawOpen!), seated high enough that linear tongueOut blending
    # clears the lower incisors cleanly even at partial weights (0.4..1.0)!
    lower_arch_hw = upper_arch_hw * 0.91
    tongue_tip_y = lower_front_y - forward_sign * max(0.85 * tooth_h, 0.0040)
    tongue_root_y = lip_outer_y - forward_sign * (cavity_depth * (0.20 + 0.70 * tongue_l_scale))
    # 3.2.7: keep the tongue crown below the bite line so it never plugs the opening or hides the
    # upper teeth on jawOpen (it used to crest 0.28*tooth_h above mouth_z).
    tongue_thick = tooth_h * 0.62
    tongue_z = lower_bite_z - 0.85 * tongue_thick
    tongue_hw = min(lower_arch_hw * 0.72, upper_arch_hw * 0.78 * max(0.76, tongue_w_scale))
    # Do not impose the new contour on a collapsed/reversed oral space.
    if (tongue_tip_y-tongue_root_y)*forward_sign <= 2.0*tongue_thick:
        features["tongue_contour"]="baseline"
    width_ratio = 1.0
    if features.get("tongue_width_custom"):
        desired_hw = min(lower_arch_hw*.72, upper_arch_hw*.78*tongue_w_scale)
        width_ratio = desired_hw / max(tongue_hw, 1e-8)
    tongue_obj = None
    if features.get("tongue_style") != "absent":
        tongue_obj = _create_solid_tongue_object(
            name="AI_Tongue",
            cx=cx,
            tip_y=tongue_tip_y,
            root_y=tongue_root_y,
            base_z=tongue_z,
            max_half_w=tongue_hw,
            max_thick=tongue_thick,
            forward_sign=forward_sign,
            material=tongue_material,
            collection=target_coll,
            features=features,
            width_ratio=width_ratio,
            proposals=proposals,
            fallback_proposals=fallback_proposals,
        )
    bpy.context.view_layer.update()
    oral_assets = tuple(o for o in (upper_teeth_obj, lower_teeth_obj, tongue_obj) if o is not None)
    stats["custom_oral_profiles"] = apply_guarded_profiles(
        main_mesh, oral_assets, proposals,
        mucosa_slot_idx, pivot, angle, forward_sign, head_h,
        fallback_proposals=fallback_proposals)
    selected=stats["custom_oral_profiles"].get("selected_profile",{}).get("AI_Tongue")
    effective_contour=("rounded_volume" if features["tongue_contour"]=="rounded_volume" and
                       selected=="primary" else "baseline")
    stats["custom_oral_profiles"]["requested_tongue_contour"]=stats["requested_tongue_contour"]
    stats["custom_oral_profiles"]["effective_tongue_contour"]=effective_contour
    if tongue_obj is not None:
        tongue_obj["afp_tongue_contour"]=effective_contour
    stats["custom_oral_profiles"]["effective_teeth_profile"] = features["teeth_style"]
    stats["custom_oral_profiles"]["requested_tongue_thickness"] = stats["requested_tongue_thickness"]
    main_mesh["afp_custom_oral_profiles"] = json.dumps(
        stats["custom_oral_profiles"], ensure_ascii=False)

    # Assign Faceit vertex groups & body Head bone rigging to all three oral assets
    _set_mianling_vgroup(upper_teeth_obj, "mianling_upper_teeth")
    _set_mianling_vgroup(lower_teeth_obj, "mianling_lower_teeth")
    if tongue_obj is not None:
        _set_mianling_vgroup(tongue_obj, "mianling_tongue")

    for asset in oral_assets:
        _add_body_head_rigging(asset, main_mesh, arm_obj, head_bone)

    # Persist actual generated anatomy (rather than a possibly edited prompt).
    toothless = bool(upper_teeth_obj.get("afp_gum_only") and lower_teeth_obj.get("afp_gum_only"))
    main_mesh["afp_toothless"] = toothless
    main_mesh["afp_no_tongue"] = tongue_obj is None
    stats["oral_anatomy"] = {
        "toothless": toothless,
        "generated_tooth_crowns": 0 if toothless else teeth_count * 2,
        "has_tongue": tongue_obj is not None,
        "upper_gum": upper_teeth_obj.name,
        "lower_gum": lower_teeth_obj.name,
    }

    return {
        "upper_teeth": upper_teeth_obj,
        "lower_teeth": lower_teeth_obj,
        "tongue": tongue_obj,
        "stats": stats,
    }
