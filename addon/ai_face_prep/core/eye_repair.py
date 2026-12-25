"""Surgical Eye Topology Repair & Full 3D Eyeball Generator.

Handles both:
1. Tripo-style low-poly hemisphere eyeballs (detached OR vertex-welded to eyelids/sockets),
   removing only eyeball faces while preserving clean eyelid quad loops and UVs, relaxing
   repaired eyelid vertices, and deepening inner sockets to enclose full spherical eyeballs.
2. Watertight sealed AI faces without eye openings, opening clean elliptical eyelid rims
   and extruding inner eye sockets.

Generates smooth, full-sphere 3D eyeballs (AI_Eye_L, AI_Eye_R) with anterior corneal bulge,
distortion-free azimuthal iris-centered UVs, body head bone weights, and Faceit vertex groups.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Set, Tuple

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector
from mathutils.bvhtree import BVHTree

from .generic_face_rules import hinge_axis_should_use_gaze
from .face_analyzer import (
    _load_main_albedo_pixels,
    clear_stale_custom_normals,
    find_body_armature,
    partition_manifold_face_shells,
    world_normal_matrix,
)


def _add_body_head_rigging(
    part_obj: bpy.types.Object,
    main_mesh: bpy.types.Object,
    arm_obj: Optional[bpy.types.Object],
    head_bone_name: Optional[str],
) -> None:
    """Attach a generated facial part to the character's existing body armature head bone."""
    if arm_obj is None or not head_bone_name:
        return
    # Remove any duplicate body armature modifiers first
    for m in list(part_obj.modifiers):
        if m.type == "ARMATURE" and m.object == arm_obj:
            part_obj.modifiers.remove(m)
    vg = part_obj.vertex_groups.get(head_bone_name) or part_obj.vertex_groups.new(name=head_bone_name)
    all_idx = [v.index for v in part_obj.data.vertices]
    if all_idx:
        vg.add(all_idx, 1.0, "REPLACE")
    mod = part_obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = arm_obj
    mod.use_vertex_groups = True
    # Match parent & identity transform of main_mesh when parented to body armature!
    if main_mesh.parent == arm_obj:
        bpy.context.view_layer.update()
        mw = part_obj.matrix_world.copy()
        part_obj.parent = arm_obj
        part_obj.matrix_parent_inverse = arm_obj.matrix_world.inverted()
        part_obj.matrix_world = mw


def _set_mianling_vgroup(obj: bpy.types.Object, group_name: str) -> None:
    vg = obj.vertex_groups.get(group_name) or obj.vertex_groups.new(name=group_name)
    all_idx = [v.index for v in obj.data.vertices]
    if all_idx:
        vg.add(all_idx, 1.0, "REPLACE")


def _find_boundary_loops_in_eye_zone(
    bm: bmesh.types.BMesh,
    world_coords: List[Vector],
    eye_ctr: Vector,
    rad: float,
) -> Optional[Set[int]]:
    """Locate the circular back-rim boundary loop of a Tripo hemisphere eyeball."""
    visited_e: Set[int] = set()
    best_loop: Optional[Set[int]] = None
    best_dist = 1e9
    for e in bm.edges:
        if not e.is_boundary or e.index in visited_e:
            continue
        stack = [e]
        visited_e.add(e.index)
        vs: Set[int] = set()
        while stack:
            ce = stack.pop()
            for v in ce.verts:
                vs.add(v.index)
                for ne in v.link_edges:
                    if ne.is_boundary and ne.index not in visited_e:
                        visited_e.add(ne.index)
                        stack.append(ne)
        if not (8 <= len(vs) <= 32):
            continue
        cs = [world_coords[vi] for vi in vs]
        ctr = sum(cs, Vector()) / len(cs)
        d = (ctr - eye_ctr).length
        if d < max(rad * 2.2, 0.015) and d < best_dist:
            best_dist = d
            best_loop = vs
    return best_loop


def _remove_tripo_eyeball_hemisphere(
    bm: bmesh.types.BMesh,
    mw,
    eye_info: Dict[str, Any],
    forward_sign: float,
) -> Tuple[int, int]:
    """Surgically delete Tripo hemisphere eyeball faces while preserving eyelid rim & UVs.

    Returns (deleted_faces_count, relaxed_welded_verts_count).
    """
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    world_coords = [mw @ v.co for v in bm.verts]

    back_ctr = Vector(eye_info["back_rim_center"])
    rad = float(eye_info["radius"])
    back_loop = _find_boundary_loops_in_eye_zone(bm, world_coords, back_ctr, rad)
    if not back_loop:
        return 0, 0

    # Walk concentric rings forward from back_loop toward the front pole!
    # A clean Tripo eyeball has 12 verts per ring (valence=4) until reaching either:
    # - the front pole (valence >= 8, front-most point near back_ctr + forward * r)
    # - a welded vertex on the penultimate ring (valence > 4, sharing edges with eyelid!)
    ring_len = len(back_loop)
    rings: List[Set[int]] = [set(back_loop)]
    visited: Set[int] = set(back_loop)
    welded_verts: Set[int] = set()
    front_pole_idx: Optional[int] = None

    for hop in range(1, 10):
        prev_ring = rings[-1]
        next_ring: Set[int] = set()
        for vi in prev_ring:
            v = bm.verts[vi]
            # Do not expand THROUGH a welded eyelid vertex (its outside edges go into eyelid!)
            if vi in welded_verts:
                continue
            for e in v.link_edges:
                o = e.other_vert(v)
                if o.index in visited:
                    continue
                # Must stay within plausible eyeball hemisphere envelope
                oc = world_coords[o.index]
                if (oc - back_ctr).length > rad * 2.1:
                    continue
                next_ring.add(o.index)
        if not next_ring:
            break

        # Detect front pole: single vertex (or vertex with valence == ring_len / >= 8) that is
        # connected to >= half of prev_ring!
        pole_found = None
        for vi in next_ring:
            v = bm.verts[vi]
            links_to_prev = sum(1 for e in v.link_edges if e.other_vert(v).index in prev_ring)
            if links_to_prev >= max(4, ring_len // 2):
                pole_found = vi
                break

        if pole_found is not None:
            front_pole_idx = pole_found
            rings.append({pole_found})
            visited.add(pole_found)
            break

        # Check for welded vertices in next_ring (valence > 4)
        for vi in next_ring:
            v = bm.verts[vi]
            if len(v.link_edges) > 4:
                # Could be welded to eyelid OR could be the front pole reached early via weld!
                links_to_prev = sum(1 for e in v.link_edges if e.other_vert(v).index in prev_ring)
                if links_to_prev >= max(4, ring_len // 2):
                    front_pole_idx = vi
                else:
                    welded_verts.add(vi)

        rings.append(next_ring)
        visited.update(next_ring)
        if front_pole_idx is not None:
            break

    # If front_pole_idx wasn't found yet, check neighbors of the last ring (including through non-welded verts)
    if front_pole_idx is None and len(rings) >= 2:
        last_ring = rings[-1]
        cand_counts: Dict[int, int] = {}
        for vi in last_ring:
            v = bm.verts[vi]
            for e in v.link_edges:
                o = e.other_vert(v)
                if o.index not in visited:
                    cand_counts[o.index] = cand_counts.get(o.index, 0) + 1
        if cand_counts:
            best_cand, cnt = max(cand_counts.items(), key=lambda kv: kv[1])
            if cnt >= max(4, ring_len // 2):
                front_pole_idx = best_cand
                rings.append({best_cand})
                visited.add(best_cand)

    # Pure eyeball interior vertices: rings 0 .. -2 (excluding welded vertices) PLUS front_pole_idx
    pure_eye_verts: Set[int] = set()
    for r in rings:
        for vi in r:
            if vi not in welded_verts:
                pure_eye_verts.add(vi)
    if front_pole_idx is not None:
        pure_eye_verts.add(front_pole_idx)

    # Surgical face selection: ANY face that contains at least one pure_eye_vert AND whose ALL
    # vertices belong to (pure_eye_verts U welded_verts) is strictly an eyeball face!
    # Also detect degenerate "spike" triangles connecting a welded eyelid vert straight to the
    # eye socket back pole (long edge > 0.75 * rad going backward from welded vert).
    all_eye_touch = pure_eye_verts | welded_verts
    faces_to_delete: List[bmesh.types.BMFace] = []
    for f in bm.faces:
        f_vids = {v.index for v in f.verts}
        if f_vids.issubset(all_eye_touch) and (f_vids & pure_eye_verts):
            faces_to_delete.append(f)

    # Check if any welded eyelid vertex also got pulled/spiked toward the inner socket pole
    # (keep those socket faces intact if they close the socket, just relax the welded vertex!)
    del_count = len(faces_to_delete)
    if faces_to_delete:
        bmesh.ops.delete(bm, geom=faces_to_delete, context="FACES")

    # Clean up any isolated/loose vertices left over from pure_eye_verts
    bm.verts.ensure_lookup_table()
    loose_verts = [v for v in bm.verts if not v.link_faces]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")

    # Relax any welded eyelid vertices smoothly onto their surviving eyelid loop neighbors
    # (only vertices still present in bm whose position was near the weld!)
    bm.verts.ensure_lookup_table()
    relaxed = 0
    if welded_verts:
        # Re-identify welded eyelid verts by proximity since indices may have shifted after deletion
        mw_inv = mw.inverted()
        for old_vi in welded_verts:
            old_co = world_coords[old_vi]
            # Find surviving vertex closest to old_co within 0.001
            best_v = None
            best_d = 0.0015
            for v in bm.verts:
                d = (mw @ v.co - old_co).length
                if d < best_d:
                    best_d = d
                    best_v = v
            if best_v is None:
                continue
            # Average ONLY local eyelid neighbors (exclude deep back-socket pole whose distance > 0.65 * rad)
            nbr_cos = []
            for e in best_v.link_edges:
                o = e.other_vert(best_v)
                oc = mw @ o.co
                if (oc - old_co).length < 0.65 * rad:
                    nbr_cos.append(oc)
            if len(nbr_cos) >= 2:
                avg = sum(nbr_cos, Vector()) / len(nbr_cos)
                # Blend 55% toward local eyelid neighbors to remove any pinch/spike smoothly
                new_w = old_co.lerp(avg, 0.55)
                best_v.co = mw_inv @ new_w
                relaxed += 1

    return del_count, relaxed


def _deepen_eye_socket_backwall(
    bm: bmesh.types.BMesh,
    mw,
    eye_ctr: Vector,
    rad: float,
    forward_sign: float,
) -> int:
    """Ensure the inner eye socket cup behind the eyelids comfortably encloses the full 3D eyeball."""
    bm.verts.ensure_lookup_table()
    mw_inv = mw.inverted()
    moved = 0
    # Any socket vertex behind the eyeball equator (within lateral radius 1.15*r) that sits
    # INSIDE the full eyeball sphere gets smoothly pushed onto a 1.12*r spherical shell behind the eye!
    clearance_r = rad * 1.12
    for v in bm.verts:
        wc = mw @ v.co
        # Lateral distance in XZ
        dx = wc.x - eye_ctr.x
        dz = wc.z - eye_ctr.z
        lat = math.hypot(dx, dz)
        if lat > clearance_r:
            continue
        # Only touch vertices behind the eyeball front equator (i.e. inside the socket cup, NOT outer eyelids!)
        rel_fwd = (wc.y - eye_ctr.y) * forward_sign
        # Inner socket vertices sit behind (rel_fwd < 0.25 * rad) and inside the back-half of the eye!
        # Also make sure we don't touch the outer back of the skull (rel_fwd > -2.5 * rad)
        if not (-2.5 * rad < rel_fwd < 0.25 * rad):
            continue
        # Check distance to eyeball center
        dist = (wc - eye_ctr).length
        if dist < clearance_r:
            # Push backward along -forward_sign onto the clearance sphere behind the eyeball
            z_back = math.sqrt(max(clearance_r * clearance_r - lat * lat, 0.0))
            target_y = eye_ctr.y - forward_sign * z_back
            # Only move backward (away from face front)
            if (target_y - wc.y) * forward_sign < 0:
                new_wc = Vector((wc.x, target_y, wc.z))
                v.co = mw_inv @ new_wc
                moved += 1
    return moved


def _carve_sealed_eye_socket(
    bm: bmesh.types.BMesh,
    mw,
    eye_ctr: Vector,
    rad: float,
    forward_sign: float,
) -> int:
    """For completely watertight sealed AI meshes: open the eyelid aperture & extrude an inner socket."""
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    mw_inv = mw.inverted()
    nmat = world_normal_matrix(mw)

    # Select front-facing faces inside the almond-shaped eye opening (using WORLD-SPACE normals!)
    rx = rad * 0.90
    rz = rad * 0.48
    eye_faces = []
    for f in bm.faces:
        fc = mw @ f.calc_center_median()
        if (fc.y - eye_ctr.y) * forward_sign < 0.2 * rad:
            continue
        wn = (nmat @ f.normal).normalized()
        if wn.y * forward_sign < 0.35:
            continue
        nx = (fc.x - eye_ctr.x) / max(rx, 1e-5)
        nz = (fc.z - eye_ctr.z) / max(rz, 1e-5)
        if nx * nx + nz * nz <= 1.0:
            eye_faces.append(f)

    if not eye_faces:
        return 0

    bmesh.ops.delete(bm, geom=eye_faces, context="FACES")
    bm.edges.ensure_lookup_table()

    # Find newly opened boundary edges near this eye
    rim_edges = [
        e for e in bm.edges
        if e.is_boundary
        and ((mw @ (0.5 * (e.verts[0].co + e.verts[1].co))) - eye_ctr).length < rad * 1.65
    ]
    if not rim_edges:
        return len(eye_faces)

    # Extrude 2 rings backward to give eyelid thickness + deep socket, then close the back
    cur_edges = rim_edges
    for step, depth in ((1, 0.45 * rad), (2, 1.35 * rad)):
        ret = bmesh.ops.extrude_edge_only(bm, edges=cur_edges)
        new_verts = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMVert)]
        new_edges = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMEdge)]
        for v in new_verts:
            wc = mw @ v.co
            # Move inward along -forward_sign and slightly expand around eyeball center on step 2
            wc.y -= forward_sign * depth
            if step == 2:
                radial = Vector((wc.x - eye_ctr.x, 0.0, wc.z - eye_ctr.z))
                if radial.length > 1e-5:
                    radial.normalize()
                    wc.x = eye_ctr.x + radial.x * (rad * 1.12)
                    wc.z = eye_ctr.z + radial.z * (rad * 1.12)
            v.co = mw_inv @ wc
        cur_edges = [e for e in new_edges if e.is_boundary]

    if cur_edges:
        try:
            bmesh.ops.edgeloop_fill(bm, edges=cur_edges)
        except Exception:
            pass

    return len(eye_faces)


def _subdivide_eye_region(bm, mw, eye_ctr: Vector, rad: float, forward_sign: float,
                          reach: float = 2.0, passes: int = 1,
                          pass_reaches: Optional[Tuple[float, ...]] = None) -> int:
    """3.2.4 / 3.2.8: split every triangle of the eyelid region 1 -> 4 (neighbours fan-split).

    AI heads are coarse around the eyes: wrapping the lids onto the globe and blinking then
    shows large flat facets and spikes. New mid-edge vertices get interpolated UVs and
    averaged bone weights, so texture and skinning are unchanged. Plain BMesh primitives
    only (deterministic, no operator patterns / n-gons). `passes` repeats the split so the
    eyelid rim and collar reach the higher resolution needed for smooth folded lids.
    """
    total_made = 0
    reaches = list(pass_reaches) if pass_reaches else [float(reach)] * max(1, int(passes))
    for pass_reach in reaches:
        bm.verts.ensure_lookup_table()
        ctr_fwd = eye_ctr.y * forward_sign
        region = []
        for f in bm.faces:
            if len(f.verts) != 3:
                continue
            c = mw @ f.calc_center_median()
            if math.hypot(c.x - eye_ctr.x, c.z - eye_ctr.z) > pass_reach * rad:
                continue
            fwd = c.y * forward_sign
            if fwd <= ctr_fwd - 0.2 * rad or fwd > ctr_fwd + 2.2 * rad:
                continue
            region.append(f)
        if not region:
            break
        region_set = set(region)
        split_edges = {e for f in region for e in f.edges}
        uv_layer = bm.loops.layers.uv.active
        dl = bm.verts.layers.deform.active
        mids: Dict[bmesh.types.BMEdge, bmesh.types.BMVert] = {}
        for e in split_edges:
            a, b = e.verts
            m = bm.verts.new(0.5 * (a.co + b.co), a)
            if dl is not None:
                da, db, dm = a[dl], b[dl], m[dl]
                keys = set(da.keys()) | set(db.keys())
                for g in list(dm.keys()):
                    if g not in keys:
                        del dm[g]
                for g in keys:
                    dm[g] = 0.5 * (da.get(g, 0.0) + db.get(g, 0.0))
            mids[e] = m
        affected = set(region)
        for e in split_edges:
            for f in e.link_faces:
                affected.add(f)
        made = 0
        for f in list(affected):
            if not f.is_valid or len(f.verts) != 3:
                continue
            loops = list(f.loops)
            vs = [l.vert for l in loops]
            uvs = [l[uv_layer].uv.copy() for l in loops] if uv_layer is not None else [None] * 3
            eds = [l.edge for l in loops]  # loop i edge goes vs[i] -> vs[i+1]
            mid_v = [mids.get(e) for e in eds]
            mid_uv = [(0.5 * (uvs[i] + uvs[(i + 1) % 3]) if uv_layer is not None else None) for i in range(3)]
            if not any(mid_v):
                continue
            tris = []
            V = [(vs[i], uvs[i]) for i in range(3)]
            M = [((mid_v[i], mid_uv[i]) if mid_v[i] is not None else None) for i in range(3)]
            n_split = sum(1 for m_ in M if m_ is not None)
            if n_split == 3:
                tris = [(V[0], M[0], M[2]), (M[0], V[1], M[1]), (M[2], M[1], V[2]), (M[0], M[1], M[2])]
            elif n_split == 1:
                i = next(k for k in range(3) if M[k] is not None)   # edge V[i] -> V[i+1]
                a_, b_, c_ = V[i], V[(i + 1) % 3], V[(i + 2) % 3]
                tris = [(a_, M[i], c_), (M[i], b_, c_)]
            else:
                # two split edges share the corner V[j] (edges j-1 and j are split)
                j = next(k for k in range(3) if M[k] is not None and M[(k - 1) % 3] is not None)
                mp, mn = M[(j - 1) % 3], M[j]            # mid of V[j-1]V[j], mid of V[j]V[j+1]
                vj, vn, vp = V[j], V[(j + 1) % 3], V[(j - 1) % 3]
                tris = [(mp, vj, mn), (mp, mn, vn), (mp, vn, vp)]
            mi, sm = f.material_index, f.smooth
            new_faces = []
            for tri in tris:
                try:
                    nf = bm.faces.new([t[0] for t in tri])
                except ValueError:
                    continue
                nf.material_index = mi
                nf.smooth = sm
                if uv_layer is not None:
                    for lp, t in zip(nf.loops, tri):
                        lp[uv_layer].uv = t[1]
                new_faces.append(nf)
            if new_faces:
                bm.faces.remove(f)
                made += len(new_faces)
        for e in list(split_edges):
            if e.is_valid and not e.link_faces:
                bm.edges.remove(e)
        for v in list(mids.values()):
            if v.is_valid and not v.link_faces:
                bm.verts.remove(v)
        bm.verts.index_update(); bm.edges.index_update(); bm.faces.index_update()
        bm.normal_update()
    
        total_made += made
        if made == 0:
            break
    return total_made


def _bake_eye_paint_texture(
    bm: bmesh.types.BMesh,
    mw,
    eye_ctr: Vector,
    rad: float,
    forward_sign: float,
    contour_world: List[List[float]],
    tex_pack,
    size: int = 256,
) -> Optional[Dict[str, Any]]:
    """3.2.8: re-project the ORIGINAL painted eye artwork (sclera / iris / pupil / catchlight /
    painted lashes) from the source albedo atlas onto a front-planar texture for AI_Eye.

    Generic for any sealed painted realistic eye: the source triangles overlapping the
    measured aperture contour are rasterised in world (x, z) front projection and sampled
    with barycentric UV interpolation, so the generated 3D globe keeps the character's own
    hand-painted eye instead of a synthetic procedural iris. Pixels outside the contour are
    extended with a smooth sclera tone so wide-open poses never reveal smeared skin.
    """
    if tex_pack is None or not contour_world or len(contour_world) < 6 or rad <= 1e-6:
        return None
    from .face_projection import point_in_polygon
    import numpy as np

    src_px, src_w, src_h = tex_pack
    ec = np.array([float(eye_ctr.x), float(eye_ctr.y), float(eye_ctr.z)], dtype=np.float64)
    fs = float(forward_sign)
    R = float(rad)
    span = 1.06 * R
    x0, x1, z0, z1 = ec[0] - span, ec[0] + span, ec[2] - span, ec[2] + span
    W = H = max(64, int(size))
    xs = x0 + (np.arange(W, dtype=np.float64) + 0.5) / W * (x1 - x0)
    zs = z0 + (np.arange(H, dtype=np.float64) + 0.5) / H * (z1 - z0)
    XX, ZZ = np.meshgrid(xs, zs)
    poly = [(float(p[0]), float(p[2])) for p in contour_world]
    inside = point_in_polygon(XX.ravel(), ZZ.ravel(), poly).reshape((H, W))
    if not inside.any():
        return None
    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None:
        return None

    M3 = np.array([[float(mw[i][j]) for j in range(3)] for i in range(3)], dtype=np.float64)
    Mt = np.array([float(mw[i][3]) for i in range(3)], dtype=np.float64)
    vco_world: Dict[Any, np.ndarray] = {}

    def _wco(v):
        arr = vco_world.get(v)
        if arr is None:
            arr = M3 @ np.array([v.co.x, v.co.y, v.co.z], dtype=np.float64) + Mt
            vco_world[v] = arr
        return arr

    pad = 0.25 * R
    ctr_fwd = ec[1] * fs
    rgb = np.zeros((H, W, 3), dtype=np.float32)
    filled = np.zeros((H, W), dtype=bool)
    best = np.full((H, W), -1e18, dtype=np.float64)
    for f in bm.faces:
        loops = list(f.loops)
        if len(loops) < 3:
            continue
        cos = [_wco(l.vert) for l in loops]
        fc = sum(cos) / float(len(cos))
        if not (x0 - pad <= fc[0] <= x1 + pad and z0 - pad <= fc[2] <= z1 + pad):
            continue
        f_fwd = fc[1] * fs
        if f_fwd <= ctr_fwd - 0.35 * R or f_fwd > ctr_fwd + 2.5 * R:
            continue
        uvs = [np.array([l[uv_layer].uv.x, l[uv_layer].uv.y], dtype=np.float64) for l in loops]
        for ti in range(1, len(cos) - 1):
            a, b, c = cos[0], cos[ti], cos[ti + 1]
            ua, ub, uc = uvs[0], uvs[ti], uvs[ti + 1]
            dminx = min(a[0], b[0], c[0]); dmaxx = max(a[0], b[0], c[0])
            dminz = min(a[2], b[2], c[2]); dmaxz = max(a[2], b[2], c[2])
            i0 = max(0, int((dminx - x0) / (x1 - x0) * W))
            i1 = min(W, int((dmaxx - x0) / (x1 - x0) * W) + 2)
            j0 = max(0, int((dminz - z0) / (z1 - z0) * H))
            j1 = min(H, int((dmaxz - z0) / (z1 - z0) * H) + 2)
            if i1 <= i0 or j1 <= j0:
                continue
            sub = inside[j0:j1, i0:i1]
            if not sub.any():
                continue
            den = (b[2] - c[2]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[2] - c[2])
            if abs(den) < 1e-18:
                continue
            X = XX[j0:j1, i0:i1][sub]
            Z = ZZ[j0:j1, i0:i1][sub]
            l0 = ((b[2] - c[2]) * (X - c[0]) + (c[0] - b[0]) * (Z - c[2])) / den
            l1 = ((c[2] - a[2]) * (X - c[0]) + (a[0] - c[0]) * (Z - c[2])) / den
            l2 = 1.0 - l0 - l1
            ok = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6)
            if not ok.any():
                continue
            fyf = l0 * a[1] + l1 * b[1] + l2 * c[1]
            jj = np.where(sub)[0] + j0
            ii = np.where(sub)[1] + i0
            jj = jj[ok]; ii = ii[ok]; fyf = fyf[ok]
            better = fyf > best[jj, ii]
            if not better.any():
                continue
            jj = jj[better]; ii = ii[better]
            L0 = l0[ok][better]; L1 = l1[ok][better]; L2 = l2[ok][better]
            uv = L0[:, None] * ua + L1[:, None] * ub + L2[:, None] * uc
            sx = np.clip((uv[:, 0] % 1.0) * src_w - 0.5, 0.0, src_w - 1.0)
            sy = np.clip((uv[:, 1] % 1.0) * src_h - 0.5, 0.0, src_h - 1.0)
            ix0 = sx.astype(np.int32); iy0 = sy.astype(np.int32)
            ix1 = np.minimum(ix0 + 1, src_w - 1); iy1 = np.minimum(iy0 + 1, src_h - 1)
            tx = (sx - ix0)[:, None].astype(np.float32)
            ty = (sy - iy0)[:, None].astype(np.float32)
            c00 = src_px[iy0, ix0, :3]; c10 = src_px[iy0, ix1, :3]
            c01 = src_px[iy1, ix0, :3]; c11 = src_px[iy1, ix1, :3]
            col = (c00 * (1.0 - tx) + c10 * tx) * (1.0 - ty) + (c01 * (1.0 - tx) + c11 * tx) * ty
            rgb[jj, ii] = col
            filled[jj, ii] = True
            best[jj, ii] = fyf[better]

    n_fill0 = int(filled.sum())
    if n_fill0 < 24:
        return None

    base_cols = rgb[filled]
    lum = 0.299 * base_cols[:, 0] + 0.587 * base_cols[:, 1] + 0.114 * base_cols[:, 2]
    chroma = base_cols.max(axis=1) - base_cols.min(axis=1)
    pale = (lum > 0.45) & (lum < 0.96) & (chroma < 0.16)
    if int(pale.sum()) >= 12:
        sclera = np.median(base_cols[pale], axis=0)
    else:
        sclera = np.median(base_cols, axis=0)
    sclera = np.clip(sclera, 0.05, 0.98).astype(np.float32)

    # Extend the eye artwork outward: boundary pixels blend the nearby painted edge with the
    # sclera tone, then fade to pure sclera so wide-open poses stay clean.
    work_rgb = rgb.copy()
    work_filled = filled.copy()
    for layer in range(1, max(W, H) + 2):
        if work_filled.all():
            break
        f = work_filled.astype(np.float32)
        pr = np.pad(work_rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
        pf = np.pad(f, ((1, 1), (1, 1)), mode="constant")
        acc = np.zeros_like(work_rgb)
        cnt = np.zeros((H, W), dtype=np.float32)
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                if dy == 1 and dx == 1:
                    continue
                sh_r = pr[dy:dy + H, dx:dx + W]
                sh_f = pf[dy:dy + H, dx:dx + W]
                acc += sh_r * sh_f[:, :, None]
                cnt += sh_f
        new = (~work_filled) & (cnt > 0.0)
        if not new.any():
            break
        avg = acc[new] / cnt[new][:, None]
        near_w = max(0.0, 1.0 - layer / 10.0) ** 1.5
        col_new = sclera[None, :] * (1.0 - near_w) + avg * near_w
        rgb[new] = col_new
        work_rgb[new] = col_new
        work_filled |= new
    if not work_filled.all():
        rgb[~work_filled] = sclera

    rgba = np.ones((H, W, 4), dtype=np.float32)
    rgba[:, :, :3] = np.clip(rgb, 0.0, 1.0)
    return {
        "rgba": rgba, "x0": x0, "x1": x1, "z0": z0, "z1": z1, "size": W,
        "filled_pixels": n_fill0, "sclera_rgb": [float(v) for v in sclera],
    }


def _apply_eye_paint_material(
    eye_obj: bpy.types.Object,
    paint_tex: Dict[str, Any],
    side: str,
    eye_material: Optional[bpy.types.Material] = None,
) -> bool:
    """3.2.8: planar front-project the re-baked painted eye texture onto AI_Eye and assign a
    dedicated copy of the eye optics material sampling that image (keeps wet coat/specular)."""
    from .texture_generator import _create_blender_image
    me = eye_obj.data
    if me is None or len(me.loops) == 0:
        return False
    img = _create_blender_image(f"AI_EyePaint_{side}", paint_tex["rgba"], is_data=False, pack=True, fresh=True)
    img.colorspace_settings.name = "sRGB"
    uv_layer = me.uv_layers.get("UVMap") if len(me.uv_layers) else None
    if uv_layer is None:
        uv_layer = me.uv_layers[0] if len(me.uv_layers) else me.uv_layers.new(name="UVMap")
    x0, x1, z0, z1 = paint_tex["x0"], paint_tex["x1"], paint_tex["z0"], paint_tex["z1"]
    mw = eye_obj.matrix_world
    vco = [mw @ v.co for v in me.vertices]
    dx_inv = 1.0 / max(x1 - x0, 1e-9)
    dz_inv = 1.0 / max(z1 - z0, 1e-9)
    for li, loop in enumerate(me.loops):
        w = vco[loop.vertex_index]
        u = min(1.0, max(0.0, (w.x - x0) * dx_inv))
        v = min(1.0, max(0.0, (w.z - z0) * dz_inv))
        uv_layer.data[li].uv = (u, v)

    src_mat = me.materials[0] if (len(me.materials) and me.materials[0] is not None) else eye_material
    if src_mat is not None:
        mat = src_mat.copy()
        mat.name = f"AI_Eye_Mat_Optics_Painted_{side}"
    else:
        mat = bpy.data.materials.new(name=f"AI_Eye_Mat_Optics_Painted_{side}")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
        if out is None:
            out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(bsdf.outputs.get("BSDF"), out.inputs.get("Surface"))
    for inp_name in ("Base Color", "Roughness", "Normal"):
        inp = bsdf.inputs.get(inp_name)
        if inp is not None and inp.is_linked:
            for lk in list(inp.links):
                nt.links.remove(lk)
    try:
        bsdf.inputs["Roughness"].default_value = 0.16
    except Exception:
        pass
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.name = f"AI_EyePaintTex_{side}"
    tex.label = "Original painted eye projection"
    tex.image = img
    tex.interpolation = "Linear"
    tex.extension = "EXTEND"
    nt.links.new(tex.outputs.get("Color"), bsdf.inputs["Base Color"])
    mat["afp_eye_paint_projection"] = "front_planar_v1"
    me.materials.clear()
    me.materials.append(mat)
    me.update()
    return True


def _carve_painted_eye_aperture(
    bm: bmesh.types.BMesh,
    mw,
    eye_ctr: Vector,
    rad: float,
    forward_sign: float,
    contour_world: List[List[float]],
    tex_pack=None,
    paint_colors: Optional[List[List[float]]] = None,
    skin_rgb: Optional[List[float]] = None,
) -> Tuple[int, List[bmesh.types.BMVert], List[bmesh.types.BMVert]]:
    """3.2.0: open a sealed eye whose sclera/iris are only painted on the skin.

    The aperture follows the measured painted eyelid contour (front projection), so the
    painted lash line stays on the lids and no painted sclera/iris is left behind. The new
    rim is snapped onto the contour, then a two-ring inner sleeve (lid thickness + socket)
    is extruded around the eyeball and closed at the back.
    Returns (deleted_faces, rim_verts, sleeve_verts).
    """
    from .face_projection import closest_point_on_polyline, point_in_polygon
    import numpy as np

    _subdivide_eye_region(bm, mw, eye_ctr, rad, forward_sign, pass_reaches=(2.0, 1.32))
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    mw_inv = mw.inverted()
    nmat = world_normal_matrix(mw)
    poly = [(float(p[0]), float(p[2])) for p in contour_world]
    if len(poly) < 6:
        return 0, [], []
    xs = [p[0] for p in poly]
    zs = [p[1] for p in poly]
    pad = 0.25 * rad
    x_lo, x_hi, z_lo, z_hi = min(xs) - pad, max(xs) + pad, min(zs) - pad, max(zs) + pad
    ctr_fwd = eye_ctr.y * forward_sign
    rim_fwd = [float(p[1]) * forward_sign for p in contour_world]
    min_rim_fwd = min(rim_fwd)

    cand = []
    cents = []
    for f in bm.faces:
        c = mw @ f.calc_center_median()
        if not (x_lo <= c.x <= x_hi and z_lo <= c.z <= z_hi):
            continue
        fwd = c.y * forward_sign
        # Only the visible painted surface: in front of the eyeball centre and not far behind
        # the lid margins (the cavity, back of head or inner nose are never touched).
        if fwd <= ctr_fwd or fwd < min_rim_fwd - 0.45 * rad:
            continue
        # Inside the painted aperture every face in this depth band belongs to the painted
        # eye surface or to the small canthus fold pockets of AI meshes (any orientation).
        cand.append(f)
        cents.append((c.x, c.z))
    if not cand:
        return 0, [], []
    arr = np.array(cents, dtype=np.float64)
    inside = point_in_polygon(arr[:, 0], arr[:, 1], poly)
    eye_faces = [f for f, ok in zip(cand, inside) if ok]
    if not eye_faces:
        return 0, [], []
    bmesh.ops.delete(bm, geom=eye_faces, context="FACES")
    deleted = len(eye_faces)

    def _boundary_near():
        out = []
        for e in bm.edges:
            if not e.is_boundary:
                continue
            m = mw @ (0.5 * (e.verts[0].co + e.verts[1].co))
            if x_lo <= m.x <= x_hi and z_lo <= m.z <= z_hi and (m.y * forward_sign) > ctr_fwd:
                out.append(e)
        return out

    # 3.2.7c: remove every remaining face that overlaps the painted aperture interior:
    #  * "ears": thin boundary faces with >= 2 open edges sticking into the hole;
    #  * straddlers: faces with any vertex inside the contour (the centre-inside test keeps
    #    triangles whose centre is outside; once snapped/wrapped they sit on the globe in front
    #    of the iris as jagged skin teeth);
    #  * AI fold pockets (non-manifold / back-facing slivers in the lid band).
    # Deleting faces exposes new boundary faces, so iterate until the rim is clean.
    from .mouth_repair import _edge_face_pairs
    max_rim_fwd = max(rim_fwd)
    span = max(xs) - min(xs)
    fx_lo, fx_hi = min(xs) - 0.25 * span, max(xs) + 0.25 * span

    def lid_band(c) -> bool:
        f_ = c.y * forward_sign
        return (fx_lo <= c.x <= fx_hi and z_lo <= c.z <= z_hi and f_ > ctr_fwd
                and min_rim_fwd - 0.45 * rad <= f_ <= max_rim_fwd + 0.30 * rad)

    for _ in range(8):
        doomed: Set[bmesh.types.BMFace] = set()
        for f in bm.faces:
            if not f.is_valid:
                continue
            c = mw @ f.calc_center_median()
            if not (fx_lo <= c.x <= fx_hi and z_lo <= c.z <= z_hi):
                continue
            cf = c.y * forward_sign
            # Match the depth band that the lid-wrap pass later projects onto the globe
            # (verts down to ctr_fwd - 0.2*rad are wrapped forward), otherwise socket-side
            # triangles just behind the eye centre get pushed onto the sclera.
            if cf < ctr_fwd - 0.30 * rad:
                continue
            wv = [mw @ v.co for v in f.verts]
            arr_v = np.array([(w.x, w.z) for w in wv], dtype=np.float64)
            # Vertex-inside OR centre-inside: after the first pass, small triangles whose
            # three vertices sit just outside a curved contour can still have their centre
            # inside and their surface over the iris once wrapped onto the globe.
            if point_in_polygon(arr_v[:, 0], arr_v[:, 1], poly).any() or \
                    point_in_polygon(np.array([c.x]), np.array([c.z]), poly)[0]:
                doomed.add(f)
        for e in _boundary_near():
            f = e.link_faces[0]
            if sum(1 for fe in f.edges if fe.is_boundary) >= 2:
                c = mw @ f.calc_center_median()
                if point_in_polygon(np.array([c.x]), np.array([c.z]), poly)[0] or \
                        closest_point_on_polyline((c.x, c.z), poly)[2] < 0.12 * rad:
                    doomed.add(f)
        for e in bm.edges:
            if len(e.link_faces) <= 2:
                continue
            if not lid_band(mw @ (0.5 * (e.verts[0].co + e.verts[1].co))):
                continue
            pairs = _edge_face_pairs(e)
            keep = set(pairs[0]) if pairs else set()
            doomed |= set(e.link_faces) - keep
        for f in bm.faces:
            if not f.is_valid:
                continue
            c = mw @ f.calc_center_median()
            if not lid_band(c):
                continue
            if (nmat @ f.normal).normalized().y * forward_sign > -0.15:
                continue
            if closest_point_on_polyline((c.x, c.z), poly)[2] < 0.30 * rad:
                doomed.add(f)
        doomed = {f for f in doomed if f.is_valid}
        if not doomed:
            break
        bmesh.ops.delete(bm, geom=list(doomed), context="FACES")
        deleted += len(doomed)

    # 3.2.5: small holes left beside the aperture by the fold cleanup are closed with a
    # triangle fan (centre vertex, averaged UV); only the main eye opening stays open.
    def _boundary_groups():
        es = [e for e in bm.edges if e.is_boundary and lid_band(mw @ (0.5 * (e.verts[0].co + e.verts[1].co)))]
        adj_: Dict[bmesh.types.BMVert, List[bmesh.types.BMEdge]] = {}
        for e in es:
            for v in e.verts:
                adj_.setdefault(v, []).append(e)
        seen_: Set[bmesh.types.BMEdge] = set()
        groups_ = []
        for e in es:
            if e in seen_:
                continue
            grp, st = [], [e]
            seen_.add(e)
            while st:
                ce = st.pop()
                grp.append(ce)
                for v in ce.verts:
                    for ne in adj_.get(v, []):
                        if ne not in seen_:
                            seen_.add(ne)
                            st.append(ne)
            groups_.append(grp)
        return groups_

    uv_l = bm.loops.layers.uv.active
    groups = _boundary_groups()
    if len(groups) > 1:
        groups.sort(key=len, reverse=True)
        for grp in groups[1:]:
            if len(grp) > 24:
                continue
            vs = list({v for e in grp for v in e.verts})
            # simple closed loop only
            if any(sum(1 for e in grp if v in e.verts) != 2 for v in vs):
                continue
            ctr = sum((v.co for v in vs), Vector()) / len(vs)
            cv = bm.verts.new(ctr, vs[0])
            uv_acc = None
            if uv_l is not None:
                uvs_ = [lp[uv_l].uv for v in vs for lp in v.link_loops]
                if uvs_:
                    uv_acc = sum(uvs_, Vector((0.0, 0.0))) / len(uvs_)
            for e in grp:
                f0 = e.link_faces[0]
                a_, b_ = e.verts
                n_ = len(f0.verts)
                ia = list(f0.verts).index(a_)
                order = [b_, a_] if f0.verts[(ia + 1) % n_] == b_ else [a_, b_]
                try:
                    nf = bm.faces.new([order[0], order[1], cv], f0)
                except ValueError:
                    continue
                if uv_l is not None:
                    src_uv = {l.vert: l[uv_l].uv.copy() for l in f0.loops}
                    for lp in nf.loops:
                        if lp.vert in src_uv:
                            lp[uv_l].uv = src_uv[lp.vert]
                        elif uv_acc is not None:
                            lp[uv_l].uv = uv_acc
            deleted -= 0

    rim_edges = _boundary_near()
    if not rim_edges:
        return deleted, [], []
    # Keep the largest connected boundary loop (the aperture), ignore stray holes.
    adj: Dict[bmesh.types.BMVert, List[bmesh.types.BMEdge]] = {}
    for e in rim_edges:
        for v in e.verts:
            adj.setdefault(v, []).append(e)
    seen: Set[bmesh.types.BMEdge] = set()
    groups: List[List[bmesh.types.BMEdge]] = []
    for e in rim_edges:
        if e in seen:
            continue
        grp = []
        st = [e]
        seen.add(e)
        while st:
            ce = st.pop()
            grp.append(ce)
            for v in ce.verts:
                for ne in adj.get(v, []):
                    if ne not in seen:
                        seen.add(ne)
                        st.append(ne)
        groups.append(grp)
    rim_edges = max(groups, key=len)
    rim_verts = list({v for e in rim_edges for v in e.verts})

    # Snap the jagged triangle rim onto the measured painted contour (x/z only; the lid
    # surface depth is preserved). The first inner ring follows halfway to avoid flips.
    moved: Dict[bmesh.types.BMVert, Vector] = {}
    rim_set = set(rim_verts)
    for v in rim_verts:
        wc = mw @ v.co
        qx, qz, d = closest_point_on_polyline((wc.x, wc.z), poly)
        if d > 0.65 * rad:
            continue
        delta = Vector((qx - wc.x, 0.0, qz - wc.z))
        v.co = mw_inv @ (wc + delta)
        moved[v] = delta
    ring_delta: Dict[bmesh.types.BMVert, List[Vector]] = {}
    for v, dlt in moved.items():
        for e in v.link_edges:
            o = e.other_vert(v)
            if o not in rim_set:
                ring_delta.setdefault(o, []).append(dlt)
    for o, dls in ring_delta.items():
        avg = sum(dls, Vector()) / len(dls)
        wc = mw @ o.co
        nx, nz = wc.x + 0.5 * avg.x, wc.z + 0.5 * avg.z
        # The half-step follow must never drag lid skin inside the painted opening: once
        # wrapped onto the globe such neighbours show as jagged skin teeth over the sclera.
        if point_in_polygon(np.array([nx]), np.array([nz]), poly)[0]:
            continue
        o.co = mw_inv @ Vector((nx, wc.y, nz))

    # 3.2.7d: snapping rim vertices onto a curved contour can fold a thin rim triangle into
    # a chord lying across the aperture (all three vertices on the contour, centre inside the
    # polygon). Remove such fins and refresh the rim loop before wrapping the lids.
    rim_set = set(rim_verts)
    chord: List[bmesh.types.BMFace] = []
    for f in bm.faces:
        if not f.is_valid or not all(v in rim_set for v in f.verts):
            continue
        c = mw @ f.calc_center_median()
        if not (x_lo <= c.x <= x_hi and z_lo <= c.z <= z_hi):
            continue
        if (c.y * forward_sign) < ctr_fwd - 0.30 * rad:
            continue
        if point_in_polygon(np.array([c.x]), np.array([c.z]), poly)[0]:
            chord.append(f)
    if chord:
        bmesh.ops.delete(bm, geom=chord, context="FACES")
        deleted += len(chord)
        rim_edges = _boundary_near()
        adj_c: Dict[bmesh.types.BMVert, List[bmesh.types.BMEdge]] = {}
        for e in rim_edges:
            for v in e.verts:
                adj_c.setdefault(v, []).append(e)
        seen_c: Set[bmesh.types.BMEdge] = set()
        grp_c: List[List[bmesh.types.BMEdge]] = []
        for e in rim_edges:
            if e in seen_c:
                continue
            grp = []
            st = [e]
            seen_c.add(e)
            while st:
                ce = st.pop()
                grp.append(ce)
                for v in ce.verts:
                    for ne in adj_c.get(v, []):
                        if ne not in seen_c:
                            seen_c.add(ne)
                            st.append(ne)
            grp_c.append(grp)
        if grp_c:
            rim_edges = max(grp_c, key=len)
            rim_verts = list({v for e in rim_edges for v in e.verts})
            rim_set = set(rim_verts)

    # 3.2.4: wrap the (flat) AI eyelids onto the globe. Each margin vertex moves along the
    # view axis onto the globe surface (+2 %); beyond the silhouette it tucks just in front of
    # the equator. The surrounding lid skin follows with a smooth falloff, and any skin left
    # inside the globe is lifted out. No gap between lid and eyeball, no exposed corners.
    import numpy as np
    Rw = 1.02 * rad
    # Round mascot eyes: the globe is sized to stay inside the painted contour, so the
    # lids must NOT be dragged onto it (that produced forward "louver" flaps at the
    # canthi). Only slit-shaped realistic fissures get the lid wrap.
    tall_aperture = (max(zs) - min(zs)) >= 0.85 * max(max(xs) - min(xs), 1e-9)

    def target_fwd(x, z):
        d2 = (x - eye_ctr.x) ** 2 + (z - eye_ctr.z) ** 2
        if d2 < Rw * Rw:
            return ctr_fwd + math.sqrt(Rw * Rw - d2)
        return ctr_fwd + 0.10 * rad

    rim_dy_map: Dict[bmesh.types.BMVert, float] = {}
    for v in rim_verts:
        wc = mw @ v.co
        rim_dy_map[v] = (0.0 if tall_aperture
                         else target_fwd(wc.x, wc.z) - wc.y * forward_sign)
    # Smooth the margin displacement along the rim loop (no zig-zag between neighbours).
    rim_nb: Dict[bmesh.types.BMVert, List[bmesh.types.BMVert]] = {v: [] for v in rim_verts}
    for e in rim_edges:
        a_, b_ = e.verts
        if a_ in rim_nb and b_ in rim_nb:
            rim_nb[a_].append(b_)
            rim_nb[b_].append(a_)
    for _ in range(3):
        nxt = {}
        for v, dy in rim_dy_map.items():
            nb = rim_nb.get(v) or []
            nxt[v] = 0.5 * dy + 0.5 * (sum(rim_dy_map[w] for w in nb) / len(nb)) if nb else dy
        rim_dy_map = nxt
    rim_xz, rim_dy = [], []
    for v in rim_verts:
        wc = mw @ v.co
        f_ = wc.y * forward_sign
        dy = rim_dy_map[v]
        f_new = f_ + dy
        d2 = (wc.x - eye_ctr.x) ** 2 + (wc.z - eye_ctr.z) ** 2
        if not tall_aperture and d2 < Rw * Rw:
            f_new = max(f_new, ctr_fwd + math.sqrt(Rw * Rw - d2))
        rim_xz.append((wc.x, wc.z))
        rim_dy.append(f_new - f_)
        v.co = mw_inv @ Vector((wc.x, f_new * forward_sign, wc.z))
    rim_xz_a = np.array(rim_xz, dtype=np.float64)
    rim_dy_a = np.array(rim_dy, dtype=np.float64)
    D = 0.80 * rad
    sigma = 0.35 * rad
    wrapped: List[bmesh.types.BMVert] = []
    hi_band = max_rim_fwd + 0.60 * rad
    if not tall_aperture:
        for v in bm.verts:
            if v in rim_set or not v.link_faces:
                continue
            wc = mw @ v.co
            f_ = wc.y * forward_sign
            if not (x_lo - D <= wc.x <= x_hi + D and z_lo - D <= wc.z <= z_hi + D):
                continue
            if f_ <= ctr_fwd - 0.2 * rad or f_ > hi_band:
                continue
            d = np.hypot(rim_xz_a[:, 0] - wc.x, rim_xz_a[:, 1] - wc.z)
            dmin = float(d.min())
            if dmin >= D:
                continue
            wts = np.exp(-(d / sigma) ** 2)
            dy = float((rim_dy_a * wts).sum() / max(wts.sum(), 1e-12))
            t = dmin / D
            fall = 1.0 - t * t * (3.0 - 2.0 * t)
            f_new = f_ + fall * dy
            # never leave lid skin inside the globe
            d2 = (wc.x - eye_ctr.x) ** 2 + (wc.z - eye_ctr.z) ** 2
            if d2 < Rw * Rw:
                f_new = max(f_new, ctr_fwd + math.sqrt(Rw * Rw - d2))
            v.co = mw_inv @ Vector((wc.x, f_new * forward_sign, wc.z))
            wrapped.append(v)
    # Depth-only relaxation of the wrapped lid skin: removes creases, keeps x/z (texture).
    wrapped_set = set(wrapped)
    for _ in range(4):
        new_f = {}
        for v in wrapped:
            nb = [e.other_vert(v) for e in v.link_edges]
            if not nb:
                continue
            wc = mw @ v.co
            avg = sum(((mw @ o.co).y * forward_sign) for o in nb) / len(nb)
            f_ = 0.5 * (wc.y * forward_sign) + 0.5 * avg
            d2 = (wc.x - eye_ctr.x) ** 2 + (wc.z - eye_ctr.z) ** 2
            if d2 < Rw * Rw:
                f_ = max(f_, ctr_fwd + math.sqrt(Rw * Rw - d2))
            new_f[v] = (wc, f_)
        for v, (wc, f_) in new_f.items():
            v.co = mw_inv @ Vector((wc.x, f_ * forward_sign, wc.z))

    # Inner sleeve: ring 1 = eyelid margin thickness resting on the globe, ring 2 = socket
    # behind the equator, then a back cap. Extruded faces inherit the rim UVs (lid colour).
    # Tall mascot eyes use a globe-matched opening, so both rings are pulled onto / into
    # the sphere: the socket shows the ball instead of a wide skin collar.
    fwd_vec = Vector((0.0, forward_sign, 0.0))
    sleeve: List[bmesh.types.BMVert] = []
    cur_edges = rim_edges
    for step in (1, 2):
        ret = bmesh.ops.extrude_edge_only(bm, edges=cur_edges)
        new_verts = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMVert)]
        new_edges = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMEdge)]
        for g in ret["geom"]:
            if isinstance(g, bmesh.types.BMFace):
                g.smooth = True
        for v in new_verts:
            wc = mw @ v.co
            radial = Vector((wc.x - eye_ctr.x, 0.0, wc.z - eye_ctr.z))
            if radial.length < 1e-9:
                radial = Vector((1.0, 0.0, 0.0))
            radial.normalize()
            if tall_aperture:
                if step == 1:
                    q = eye_ctr + radial * (1.015 * rad) - fwd_vec * (0.02 * rad)
                else:
                    q = eye_ctr + radial * (0.90 * rad) - fwd_vec * (0.30 * rad)
            elif step == 1:
                dx = wc.x - eye_ctr.x
                if abs(dx) > 0.98 * rad:
                    # Canthus beyond the globe silhouette: a shallow web toward the eye
                    # (caruncle-like) closes the corner instead of exposing the globe's side.
                    q = wc - Vector((math.copysign(0.18 * rad, dx), 0.0, 0.0)) - fwd_vec * (0.06 * rad)
                    d = q - eye_ctr
                    if d.length < 1.03 * rad and d.length > 1e-9:
                        q = eye_ctr + d.normalized() * (1.03 * rad)
                else:
                    # 3.2.7b: tuck the lid-thickness collar slightly INSIDE the eyeball sphere
                    # (0.985 rad) instead of outside it (1.03 rad). Outside, the jagged rim
                    # collar showed as skin-coloured flaps in front of the sclera; inside,
                    # the opaque eyeball hides it and the lid rim meets the globe cleanly.
                    q = eye_ctr + (wc - eye_ctr) * (0.985 / 1.02)
            else:
                q = eye_ctr + radial * (1.10 * rad) - fwd_vec * (0.40 * rad)
            v.co = mw_inv @ q
            sleeve.append(v)
        cur_edges = [e for e in new_edges if e.is_boundary]
    if cur_edges:
        # Triangle fan to a centre point deep behind the globe: a non-planar n-gon cap
        # could triangulate forward and show through the canthi.
        ring_vs = list({v for e in cur_edges for v in e.verts})
        apex_v = bm.verts.new(mw_inv @ (eye_ctr - fwd_vec * (0.95 * rad)), ring_vs[0])
        sleeve.append(apex_v)
        for e in cur_edges:
            a_, b_ = e.verts
            lf = e.link_faces[0] if e.link_faces else None
            order = [a_, b_]
            if lf is not None:
                n = len(lf.verts)
                ia = list(lf.verts).index(a_)
                if lf.verts[(ia + 1) % n] == b_:
                    order = [b_, a_]
            try:
                nf = bm.faces.new([order[0], order[1], apex_v])
                if lf is not None:
                    nf.material_index = lf.material_index
                nf.smooth = True
            except ValueError:
                pass
    # Canthus fold pockets (and any partial back cap) leave boundary loops that reach
    # behind the globe centre; the lid rim itself never does. Close them with a fan so
    # the socket shows no black cavity beside the eyeball.
    bnd_es = [e for e in bm.edges if e.is_boundary]
    adj_b: Dict[bmesh.types.BMVert, List[bmesh.types.BMEdge]] = {}
    for e in bnd_es:
        for v in e.verts:
            adj_b.setdefault(v, []).append(e)
    seen_b: Set[bmesh.types.BMEdge] = set()
    for e0 in bnd_es:
        if e0 in seen_b:
            continue
        grp, st = [], [e0]
        seen_b.add(e0)
        while st:
            ce = st.pop()
            grp.append(ce)
            for v in ce.verts:
                for ne in adj_b.get(v, []):
                    if ne not in seen_b:
                        seen_b.add(ne)
                        st.append(ne)
        vs = [v for v in {v for e in grp for v in e.verts} if v.is_valid]
        if len(vs) < 3:
            continue
        ws = [mw @ v.co for v in vs]
        if not all(x_lo - 0.60 * rad <= w.x <= x_hi + 0.60 * rad and
                   z_lo - 0.60 * rad <= w.z <= z_hi + 0.60 * rad for w in ws):
            continue
        if not any(w.y * forward_sign < ctr_fwd - 0.25 * rad for w in ws):
            continue
        # Fan to a point BEHIND the deepest loop vertex: a centroid at average depth
        # would flatten into a skin sheet hanging in front of the eyeball.
        wx = sum(w.x for w in ws) / len(ws)
        wz = sum(w.z for w in ws) / len(ws)
        deep_fwd = min(w.y * forward_sign for w in ws) - 0.05 * rad
        ctr_b = mw_inv @ Vector((wx, deep_fwd * forward_sign, wz))
        cv = bm.verts.new(ctr_b, vs[0])
        sleeve.append(cv)
        for e in grp:
            if len(e.link_faces) != 1:
                continue
            a_, b_ = e.verts
            lf = e.link_faces[0]
            n = len(lf.verts)
            ia = list(lf.verts).index(a_)
            order = [b_, a_] if lf.verts[(ia + 1) % n] == b_ else [a_, b_]
            try:
                nf = bm.faces.new([order[0], order[1], cv])
                nf.material_index = lf.material_index
                nf.smooth = True
            except ValueError:
                pass
    if tex_pack is not None:
        # 3.2.7b: original skin faces close to the carved rim still sampling the painted
        # eye texture (pale sclera/caruncle wedges, tear-duct / corner paint) show as
        # pale shards / brown smears around the new 3D eye once the painted interior is
        # cut away. They are selected spatially around the contour (not only topologically
        # attached to the rim) and slid back onto local skin texels.
        poly_xz = [(float(p[0]), float(p[2])) for p in contour_world]

        def _near_contour(x, z, lim):
            best = 1e9
            n_ = len(poly_xz)
            for i_ in range(n_):
                ax_, az_ = poly_xz[i_]
                bx_, bz_ = poly_xz[(i_ + 1) % n_]
                dx_ = bx_ - ax_
                dz_ = bz_ - az_
                l2_ = dx_ * dx_ + dz_ * dz_
                t_ = 0.0 if l2_ < 1e-12 else max(0.0, min(1.0, ((x - ax_) * dx_ + (z - az_) * dz_) / l2_))
                d_ = math.hypot(x - (ax_ + t_ * dx_), z - (az_ + t_ * dz_))
                if d_ < best:
                    best = d_
            return best <= lim

        clean_faces: Set[bmesh.types.BMFace] = set()
        lim_ = 0.45 * rad
        x_span = max(xs) - min(xs)
        for f in bm.faces:
            if not f.is_valid:
                continue
            c = mw @ f.calc_center_median()
            cf = c.y * forward_sign
            if cf < min_rim_fwd - 0.35 * rad or cf > max_rim_fwd + 0.35 * rad:
                continue
            if abs(c.x - eye_ctr.x) > 0.5 * x_span + lim_ * 1.2:
                continue
            if _near_contour(c.x, c.z, lim_):
                clean_faces.add(f)
        med_pt = min(contour_world, key=lambda p: abs(float(p[0])))
        _clean_painted_rim_uvs(
            bm, mw, rim_verts, sleeve, tex_pack, paint_colors,
            skin_rgb=skin_rgb, clean_faces=clean_faces,
            medial_canthus=(float(med_pt[0]), float(med_pt[2])),
            rad=float(rad), depth_band=(min_rim_fwd, max_rim_fwd),
            forward_sign=float(forward_sign))
    return deleted, rim_verts, sleeve


def _clean_painted_rim_uvs(bm, mw, rim_verts, sleeve_verts, tex_pack,
                           paint_colors: Optional[List[List[float]]] = None,
                           skin_rgb: Optional[List[float]] = None,
                           clean_faces=None,
                           medial_canthus=None,
                           rad: float = 0.0,
                           depth_band=None,
                           forward_sign: float = -1.0) -> int:
    """Replace painted eye texels on the lid margin, near-rim skin and socket sleeve.

    3.2.7b: painted-eye texels are classified as pale sclera/caruncle paint (bright,
    low-chroma texels plus the measured iris/sclera colours) and dark lash/corner paint.
    - Rim and near-rim skin loops sampling pale paint are slid to the nearest skin texel
      (along their own face first, then a local atlas search) instead of being collapsed
      onto one far-away skin texel, which showed up as flat pale paper-like shards around
      carved realistic eyes.
    - Near the medial canthus, dark/brown corner paint (the painted tear-duct smudge) is
      re-skinned the same way; the painted lash line on the lids is preserved.
    - Sleeve faces touching the rim sample the repaired lid UV nearest to them so they
      keep the local skin gradient; the deeper socket and back cap keep one shadowed
      lid-margin colour. When the rim itself is painted (mascots painted in a single
      colour) the atlas skin fallback is used for the sleeve instead.
    """
    uv_layer = bm.loops.layers.uv.active
    if uv_layer is None or not rim_verts:
        return 0
    px, w_im, h_im = tex_pack
    import numpy as np

    paints = [tuple(float(c_) for c_ in c) for c in (paint_colors or []) if len(c) >= 3]

    sleeve_set = {v for v in sleeve_verts if v.is_valid}
    sleeve_faces = set()
    for v in sleeve_set:
        for f in v.link_faces:
            if f.is_valid:
                sleeve_faces.add(f)

    # Texel masks built in row strips (low memory on 4K atlases).
    pale_mask = np.zeros((h_im, w_im), dtype=bool)
    dark_mask = np.zeros((h_im, w_im), dtype=bool)
    for y0 in range(0, h_im, 512):
        sl = px[y0:y0 + 512, :, :3]
        r_ = sl[..., 0]
        g_ = sl[..., 1]
        b_ = sl[..., 2]
        lum_ = 0.299 * r_ + 0.587 * g_ + 0.114 * b_
        mx_ = np.maximum(np.maximum(r_, g_), b_)
        mn_ = np.minimum(np.minimum(r_, g_), b_)
        chr_ = mx_ - mn_
        m_ = (lum_ > 0.58) & (chr_ < 0.17) & ((r_ - b_) < 0.16)
        for c_ in paints:
            m_ |= ((r_ - c_[0]) ** 2 + (g_ - c_[1]) ** 2 + (b_ - c_[2]) ** 2) < 0.07
        pale_mask[y0:y0 + 512] = m_
        dark_mask[y0:y0 + 512] = (lum_ < 0.52) & (chr_ < 0.32)
    bad_mask = pale_mask | dark_mask

    def texel_xy(uv):
        ix = min(w_im - 1, max(0, int((uv.x % 1.0) * w_im)))
        iy = min(h_im - 1, max(0, int((uv.y % 1.0) * h_im)))
        return ix, iy

    def texel(uv):
        ix, iy = texel_xy(uv)
        return float(px[iy, ix, 0]), float(px[iy, ix, 1]), float(px[iy, ix, 2])

    def is_pale(uv):
        ix, iy = texel_xy(uv)
        return bool(pale_mask[iy, ix])

    def is_dark(uv):
        ix, iy = texel_xy(uv)
        return bool(dark_mask[iy, ix])

    def is_bad(uv):
        ix, iy = texel_xy(uv)
        return bool(bad_mask[iy, ix])

    sk_ref = None
    if skin_rgb is not None and len(skin_rgb) >= 3:
        sk_ref = tuple(float(skin_rgb[i]) for i in range(3))

    def rgb_dist(a, b):
        return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)

    def is_skin_rgb(c):
        r, g, b = c
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        ch = max(r, g, b) - min(r, g, b)
        if not (0.42 <= lum <= 0.93 and ch >= 0.10 and (r - b) >= 0.10):
            return False
        if sk_ref is not None and rgb_dist(c, sk_ref) > 0.42:
            return False
        return True

    def atlas_skin_uv(uv0, max_px: int = 200):
        """Nearest non-paint texel around uv0 in the atlas (wrapped), preferring skin."""
        ix0, iy0 = texel_xy(uv0)
        if not bad_mask[iy0, ix0]:
            return Vector(uv0)
        first_hit = None
        for rr in range(2, max_px + 1, 2):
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
                d2 = x_all * x_all + y_all * y_all
                idx = np.nonzero(ok)[0]
                order = idx[np.argsort(d2[idx])]
                for k in order[:24]:
                    xx = int(xw[k])
                    yy = int(yw[k])
                    nu = Vector(((xx + 0.5) / float(w_im), (yy + 0.5) / float(h_im)))
                    c = (float(px[yy, xx, 0]), float(px[yy, xx, 1]), float(px[yy, xx, 2]))
                    if is_skin_rgb(c):
                        return nu
                    if first_hit is None:
                        first_hit = nu
                if first_hit is not None and rr >= 64:
                    return first_hit
        return first_hit

    def boundary_toward(uv0, uv1):
        """First non-paint point marching from painted uv0 toward clean uv1."""
        lo, hi = 0.0, 1.0
        for _ in range(8):
            mid = 0.5 * (lo + hi)
            if is_bad(uv0 + (uv1 - uv0) * mid):
                lo = mid
            else:
                hi = mid
        return uv0 + (uv1 - uv0) * hi

    # Clean skin UV pool from the surrounding faces (borrowed to re-skin corrupted faces).
    skin_pool: List[Tuple[Vector, Vector, Tuple[float, float, float]]] = []
    v_good_uv: Dict[bmesh.types.BMVert, List[Tuple[Vector, Vector]]] = {}
    pool_faces = set(clean_faces or ())
    for v in rim_verts:
        if v.is_valid:
            for f in v.link_faces:
                if f.is_valid:
                    pool_faces.add(f)
    for f in pool_faces:
        if f in sleeve_faces:
            continue
        for lp in f.loops:
            uv = lp[uv_layer].uv
            if is_bad(uv):
                continue
            c = texel(uv)
            if is_skin_rgb(c):
                pos = mw @ lp.vert.co
                skin_pool.append((pos, uv.copy(), c))
                v_good_uv.setdefault(lp.vert, []).append((uv.copy(), pos))

    def pick_skin_uv(center):
        if not skin_pool:
            return None
        near = sorted(skin_pool, key=lambda t: (t[0] - center).length_squared)[:48]
        if sk_ref is not None:
            best = min(near, key=lambda t: rgb_dist(t[2], sk_ref))
        else:
            best = near[0]
        return best[1]

    def nearest_nonpale_uv(uv0, max_px: int = 64):
        """Nearest texel around uv0 that is not pale sclera/iris paint (lash or skin)."""
        ix0, iy0 = texel_xy(uv0)
        if not pale_mask[iy0, ix0]:
            return Vector(uv0)
        for rr in range(1, max_px + 1, 2):
            xs_lr = np.arange(-rr, rr + 1)
            ys_tb = np.arange(-rr + 1, rr)
            x_all = np.concatenate([xs_lr, xs_lr, np.full(len(ys_tb), -rr),
                                    np.full(len(ys_tb), rr)])
            y_all = np.concatenate([np.full(len(xs_lr), -rr),
                                    np.full(len(xs_lr), rr), ys_tb, ys_tb])
            xw = (ix0 + x_all) % w_im
            yw = (iy0 + y_all) % h_im
            ok = ~pale_mask[yw, xw]
            if ok.any():
                idx = np.nonzero(ok)[0]
                d2 = x_all * x_all + y_all * y_all
                k = idx[np.argmin(d2[idx])]
                xx = int(xw[k]); yy = int(yw[k])
                return Vector(((xx + 0.5) / float(w_im), (yy + 0.5) / float(h_im)))
        return None

    def repair_face(f, bad_loops):
        # 3.2.7f: preserve the model's painted lash / skin texture around the carved eye.
        # Only corners sampling pale sclera/iris paint are moved; each collapses onto the
        # average UV of the SAME face's remaining (lash/skin) corners, so the face keeps
        # sampling its own local texture region (no atlas jump, no flat pooled skin-tone
        # patch, no black/skin interleaving at the lash line). A face whose every corner is
        # pale paint slides to the nearest non-pale texel around its own UV.
        bad_set = set(bad_loops)
        good_loops = [lp for lp in f.loops
                      if lp not in bad_set and not is_pale(lp[uv_layer].uv)]
        if good_loops:
            g_uv = sum((lp[uv_layer].uv for lp in good_loops), Vector((0.0, 0.0))) / len(good_loops)
            for lp in bad_loops:
                lp[uv_layer].uv = g_uv.copy()
            return len(bad_loops)
        uv0 = sum((lp[uv_layer].uv for lp in bad_loops), Vector((0.0, 0.0))) / len(bad_loops)
        nu = nearest_nonpale_uv(uv0)
        if nu is None:
            return 0
        for lp in f.loops:
            lp[uv_layer].uv = nu.copy()
        return len(f.loops)

    fixed = 0
    checked_faces = set()
    for v in rim_verts:
        if not v.is_valid:
            continue
        for f in v.link_faces:
            if f in checked_faces or f in sleeve_faces or not f.is_valid:
                continue
            checked_faces.add(f)
            bad = [lp for lp in f.loops if is_pale(lp[uv_layer].uv)]
            if bad:
                fixed += repair_face(f, bad)

    if clean_faces:
        f_lo, f_hi = depth_band if depth_band else (None, None)
        for f in clean_faces:
            if not f.is_valid or f in sleeve_faces:
                continue
            c = mw @ f.calc_center_median()
            if f_lo is not None:
                cf = c.y * forward_sign
                if cf < f_lo - 0.35 * rad or cf > f_hi + 0.35 * rad:
                    continue
            in_medial = False
            if medial_canthus is not None and rad > 0.0:
                in_medial = (math.hypot(c.x - medial_canthus[0],
                                        c.z - medial_canthus[1]) <= 0.48 * rad)
            bad = [lp for lp in f.loops if is_pale(lp[uv_layer].uv)]
            if bad:
                fixed += repair_face(f, bad)

    rim_entries: List[Tuple[bmesh.types.BMVert, Vector, Vector, Tuple[float, float, float]]] = []
    for v in rim_verts:
        if not v.is_valid:
            continue
        for lp in v.link_loops:
            if lp.face in sleeve_faces:
                continue
            uv = lp[uv_layer].uv
            if is_bad(uv):
                continue
            c = texel(uv)
            if is_skin_rgb(c):
                rim_entries.append((v, mw @ v.co, uv.copy(), c))
                break
    if not rim_entries:
        # No skin-like rim loop (rim sits entirely on eye paint): fall back to any non-pale loop.
        for v in rim_verts:
            if not v.is_valid:
                continue
            for lp in v.link_loops:
                if lp.face in sleeve_faces:
                    continue
                uv = lp[uv_layer].uv
                if not is_pale(uv):
                    rim_entries.append((v, mw @ v.co, uv.copy(), texel(uv)))
                    break
    if not rim_entries:
        return fixed
    good = [(wc, uv, c) for _, wc, uv, c in rim_entries]

    # Whole-atlas skin fallback only when the rim itself is painted (mascots): a flat
    # sleeve colour taken from rim eye paint would keep the eye tint.
    use_atlas_skin = False
    if sk_ref is not None:
        cols = [c for _, _, c in good]
        if paints:
            near_paint = sum(1 for c in cols if min(rgb_dist(c, p_) for p_ in paints) < 0.16)
            if near_paint > 0.4 * len(cols):
                use_atlas_skin = True
        if not use_atlas_skin:
            dskin = sorted(rgb_dist(c, sk_ref) for c in cols)
            if dskin[len(dskin) // 2] > 0.30:
                use_atlas_skin = True
    if use_atlas_skin:
        target = np.array([min(1.0, sk_ref[i] * 1.03) for i in range(3)], dtype=np.float32)
        best_d2 = None
        best_xy = None
        for y0 in range(0, h_im, 512):
            sl = px[y0:y0 + 512, :, :3].astype(np.float32)
            d2 = ((sl - target[None, None, :]) ** 2).sum(axis=2)
            k = int(np.argmin(d2))
            dmin = float(d2.flat[k])
            if best_d2 is None or dmin < best_d2:
                yy, xx = divmod(k, w_im)
                best_d2 = dmin
                best_xy = (xx, y0 + yy)
        socket_uv = (Vector(((best_xy[0] + 0.5) / float(w_im),
                             (best_xy[1] + 0.5) / float(h_im)))
                     if best_xy is not None else good[0][1].copy())
    else:
        # The socket sleeve and its back cap use one shadowed lid-margin colour: stretched
        # rim texels would otherwise show as stripes in the canthi when the eye looks
        # sideways. Prefer a pinkish lid-margin / caruncle texel over dark lash paint.
        lums = []
        for _, uv, (r, g, b) in good:
            lums.append((0.299 * r + 0.587 * g + 0.114 * b, uv, r, g))
        lums.sort(key=lambda t: t[0])
        socket_uv = lums[int(0.30 * (len(lums) - 1))][1]
        pinks = [(r - g, uv) for lum, uv, r, g in lums if 0.30 <= lum <= 0.80]
        if pinks:
            socket_uv = max(pinks, key=lambda t: t[0])[1]

    for f in sleeve_faces:
        if not f.is_valid:
            continue
        # Every corner of a sleeve face uses the same UV (interpolating between distant
        # atlas positions would smear unrelated texture). Faces touching the rim sample
        # the repaired lid UV nearest to them, keeping the local skin/lash colour.
        chosen = None
        if not use_atlas_skin:
            c = mw @ f.calc_center_median()
            cand = [(wc, uv) for v, wc, uv, _ in rim_entries if v in f.verts]
            if cand:
                chosen = min(cand, key=lambda t: (t[0] - c).length_squared)[1]
        if chosen is None:
            chosen = socket_uv
        for lp in f.loops:
            lp[uv_layer].uv = chosen.copy()
            fixed += 1
    return fixed


def _carve_socket_behind_protruding_eye(
    bm: bmesh.types.BMesh,
    mw,
    eye_ctr: Vector,
    rad: float,
    forward_sign: float,
    face_cx: float = 0.0,
    face_head_w: float = 0.14,
    face_mouth_z: Optional[float] = None,
    tex_pack=None,
    skin_rgb: Optional[List[float]] = None,
) -> Tuple[int, List[bmesh.types.BMVert], List[List[bmesh.types.BMVert]], Optional[Dict[str, float]]]:
    """For separate protruding eyeball spheres sitting in a sealed/closed head cup (e.g. Nailong mascot):
    deletes ONLY the hidden head faces buried inside the eyeball sphere, extrudes a 3-ring tucked
    retractable eyelid curtain (invisible inside the rim in rest pose, gliding smoothly over the
    entire protruding eyeball during blink!), and closes a watertight recessed back socket."""
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    mw_inv = mw.inverted()

    inner_faces = [
        f for f in bm.faces
        if ((mw @ f.calc_center_median()) - eye_ctr).length < rad * 0.88
    ]
    if not inner_faces:
        inner_faces = [
            f for f in bm.faces
            if ((mw @ f.calc_center_median()) - eye_ctr).length < rad * 0.96
        ]
    if not inner_faces:
        return 0, [], [], None

    bmesh.ops.delete(bm, geom=inner_faces, context="FACES")
    bm.edges.ensure_lookup_table()
    bm.verts.ensure_lookup_table()

    rim_edges = [
        e for e in bm.edges
        if e.is_boundary
        and ((mw @ (0.5 * (e.verts[0].co + e.verts[1].co))) - eye_ctr).length < rad * 1.45
    ]
    if not rim_edges:
        return len(inner_faces), [], [], None

    rim_verts = list({v for e in rim_edges for v in e.verts})
    rcs = [mw @ v.co for v in rim_verts]
    aperture = {
        "x_min": round(min(c.x for c in rcs), 5),
        "x_max": round(max(c.x for c in rcs), 5),
        "z_min": round(min(c.z for c in rcs), 5),
        "z_max": round(max(c.z for c in rcs), 5),
        "y_front": round(max(rcs, key=lambda p: p.y * forward_sign).y, 5),
    }

    # Sample pure clean outer forehead/snout skin UV strictly along the face midline away from
    # eye-socket ambient occlusion (eliminates greenish-grey eye-edge streaks on closed cartoon eyelids!).
    uv_layer = bm.loops.layers.uv.active
    clean_skin_uv: Optional[Tuple[float, float]] = None
    if uv_layer is not None:
        nmat = world_normal_matrix(mw)
        z_lo_skin = (0.45 * face_mouth_z + 0.55 * eye_ctr.z) if face_mouth_z is not None else (eye_ctr.z - 0.75 * rad)
        z_hi_skin = eye_ctr.z + 0.85 * rad
        skin_uv_cands: List[Tuple[float, Tuple[float, float]]] = []
        for f in bm.faces:
            fc = mw @ f.calc_center_median()
            if abs(fc.x - face_cx) > max(0.012, 0.14 * face_head_w):
                continue
            if not (z_lo_skin <= fc.z <= z_hi_skin):
                continue
            if (fc - eye_ctr).length < rad * 1.35:
                continue
            wn = (nmat @ f.normal).normalized()
            if wn.y * forward_sign < 0.78:
                continue
            # Prefer pure bright forward-facing forehead/bridge faces
            for lp in f.loops:
                skin_uv_cands.append((abs(fc.x - face_cx), (float(lp[uv_layer].uv.x), float(lp[uv_layer].uv.y))))
        if skin_uv_cands:
            skin_uv_cands.sort(key=lambda t: t[0])
            clean_skin_uv = skin_uv_cands[0][1]
        else:
            rim_vset = set(rim_verts)
            outer_uvs: List[Tuple[float, float]] = []
            for rv in rim_verts:
                for e in rv.link_edges:
                    ov = e.other_vert(rv)
                    if ov not in rim_vset and ((mw @ ov.co) - eye_ctr).length > rad * 1.30:
                        for lp in ov.link_loops:
                            outer_uvs.append((float(lp[uv_layer].uv.x), float(lp[uv_layer].uv.y)))
            if outer_uvs:
                outer_uvs.sort()
                clean_skin_uv = outer_uvs[len(outer_uvs) // 2]

    # Validate the sampled skin UV: cartoon atlases often place unrelated dark/eye paint at
    # candidate UVs (e.g. Nailong's eye ring), which would turn the eyelid shell black.
    # When the texel deviates strongly from the measured skin colour, search the atlas for
    # the closest skin texel instead.
    if clean_skin_uv is not None and tex_pack is not None and skin_rgb is not None and len(skin_rgb) >= 3:
        import numpy as np
        px, w_im, h_im = tex_pack
        sr, sg, sb = float(skin_rgb[0]), float(skin_rgb[1]), float(skin_rgb[2])

        def _texel_at(u_t: float, v_t: float):
            ix_t = min(w_im - 1, max(0, int((u_t % 1.0) * w_im)))
            iy_t = min(h_im - 1, max(0, int((v_t % 1.0) * h_im)))
            return float(px[iy_t, ix_t, 0]), float(px[iy_t, ix_t, 1]), float(px[iy_t, ix_t, 2])

        r_t, g_t, b_t = _texel_at(clean_skin_uv[0], clean_skin_uv[1])
        if (r_t - sr) ** 2 + (g_t - sg) ** 2 + (b_t - sb) ** 2 > 0.20:
            target = np.array([min(1.0, sr * 1.03), min(1.0, sg * 1.03), min(1.0, sb * 1.03)],
                              dtype=np.float32)
            flat = px[..., :3].astype(np.float32).reshape(-1, 3)
            k = int(np.argmin(((flat - target[None, :]) ** 2).sum(axis=1)))
            iy_k, ix_k = divmod(k, w_im)
            clean_skin_uv = ((ix_k + 0.5) / float(w_im), (iy_k + 0.5) / float(h_im))

    # Extrude 1 clean recessed watertight socket back wall (blinking for protruding-sphere mascot
    # eyes is driven by Pixar-style rigid rotating spherical eyelid shells `AI_Eyelid_L/R` with
    # 0.000mm eyeball clipping at every intermediate blink weight t in [0.0, 1.0]!).
    cur_edges = rim_edges
    for r_scale, back_frac in ((1.02, 0.25), (1.06, 0.95)):
        ret = bmesh.ops.extrude_edge_only(bm, edges=cur_edges)
        new_verts = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMVert)]
        new_edges = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMEdge)]
        new_faces = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMFace)]
        for f in new_faces:
            f.smooth = True
            if uv_layer is not None and clean_skin_uv is not None:
                for lp in f.loops:
                    lp[uv_layer].uv = clean_skin_uv
        new_vset = set(new_verts)
        for v in new_verts:
            wc = mw @ v.co
            radial = Vector((wc.x - eye_ctr.x, 0.0, wc.z - eye_ctr.z))
            if radial.length > 1e-5:
                radial.normalize()
                wc.x = eye_ctr.x + radial.x * (rad * r_scale)
                wc.z = eye_ctr.z + radial.z * (rad * r_scale)
            wc.y = min(wc.y, eye_ctr.y - forward_sign * (rad * back_frac)) if forward_sign > 0 else max(wc.y, eye_ctr.y - forward_sign * (rad * back_frac))
            v.co = mw_inv @ wc
        cur_edges = [e for e in new_edges if e.verts[0] in new_vset and e.verts[1] in new_vset]

    if cur_edges:
        try:
            bmesh.ops.edgeloop_fill(bm, edges=cur_edges)
        except Exception:
            pass

    return len(inner_faces), rim_verts, clean_skin_uv, aperture


def _create_rotating_eyelid_shell_object(
    side: str,
    center: Vector,
    radius: float,
    gaze_dir: Optional[Vector],
    forward_sign: float,
    rim_world_pts: List[Vector],
    main_mesh: bpy.types.Object,
    clean_skin_uv: Optional[Tuple[float, float]],
    arm_obj: Optional[bpy.types.Object],
    head_bone: Optional[str],
    collection: Optional[bpy.types.Collection] = None,
) -> Tuple[bpy.types.Object, float, float]:
    """Build a Pixar-style rigid rotating thickened spherical eyelid shell (`AI_Eyelid_L/R`)
    mounted on a Head-bone-locked pivot Empty (`AI_Eyelid_Pivot_L/R`) at the exact eyeball center.

    Uses a **Great-Circle Hinge Sweep** around local `+X` (NOT constant latitude around Z!), so the
    leading eyelid edge (`phi = 0`) is a razor-straight horizontal great circle across EVERY blink
    weight `t in [0.0, 1.0]` (ZERO semi-circular polar-cap notch!) AND stays strictly outside the
    corneal bulge (`0.000mm` eyeball clipping!).
    """
    name = f"AI_Eyelid_{side}"
    pivot_name = f"AI_Eyelid_Pivot_{side}"
    for old_nm in (name, pivot_name):
        old = bpy.data.objects.get(old_nm)
        if old is not None:
            old_data = old.data
            bpy.data.objects.remove(old, do_unlink=True)
            if old_data and isinstance(old_data, bpy.types.Mesh) and old_data.users == 0:
                bpy.data.meshes.remove(old_data)

    # Local right-handed socket frame: local -Y = gaze_dir (front), local +Z = up, local +X = hinge axis!
    y_fwd = gaze_dir.normalized() if (gaze_dir is not None and gaze_dir.length > 1e-5) else Vector((0.0, forward_sign, 0.0))
    y_local = -y_fwd
    z_up = Vector((0.0, 0.0, 1.0)) - y_fwd * y_fwd.z
    if z_up.length < 1e-5:
        z_up = Vector((0.0, 1.0, 0.0))
    z_up.normalize()
    x_local = y_local.cross(z_up).normalized()
    z_local = x_local.cross(y_local).normalized()

    rot_3x3 = Matrix((
        (x_local.x, y_local.x, z_local.x),
        (x_local.y, y_local.y, z_local.y),
        (x_local.z, y_local.z, z_local.z),
    ))
    frame_mw = Matrix.Translation(center) @ rot_3x3.to_4x4()
    frame_inv = frame_mw.inverted()

    # Measure exact vertical opening angles of the carved eye socket rim in this local frame
    rim_lats: List[float] = []
    for wp in rim_world_pts:
        lp = frame_inv @ wp
        fwd_c = -lp.y
        if fwd_c > -0.25 * radius:
            rim_lats.append(math.atan2(lp.z, max(fwd_c, 1e-5)))
    rim_top_lat = max(rim_lats) if rim_lats else math.radians(64.0)
    rim_bot_lat = min(rim_lats) if rim_lats else math.radians(-64.0)

    # Open rest angle rotates leading great-circle edge UP by `open_top_rad` (tucked +14 deg inside skull);
    # Closed angle rotates it DOWN by `+close_bot_rad` (overlapping -12 deg past lower socket rim)!
    open_top_rad = max(math.radians(56.0), min(math.radians(82.0), rim_top_lat + math.radians(14.0)))
    close_bot_rad = max(math.radians(54.0), min(math.radians(80.0), abs(rim_bot_lat) + math.radians(12.0)))
    # Shell angular sweep `phi_span` guarantees trailing edge STILL overlaps top socket rim when closed!
    phi_span = max(math.radians(136.0), min(math.radians(172.0), open_top_rad + close_bot_rad + math.radians(14.0)))

    # Build smooth manifold thickened hemispherical shell using Great-Circle Hinge Sweep (u, phi):
    #   x = r * sin(u),  y = -r * cos(u) * cos(phi),  z = +r * cos(u) * sin(phi)
    # At leading edge (phi=0): z == 0 -> dead-straight horizontal Pixar eyelid rim with ZERO notch!
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    uv_name = main_mesh.data.uv_layers.active.name if main_mesh.data.uv_layers.active else "UVMap"
    uv_layer = bm.loops.layers.uv.new(uv_name)

    n_u = 32
    n_phi = 22
    u_max = math.radians(78.0)

    def _hinge_sphere_pt(u_ang: float, phi_ang: float, r_val: float) -> Vector:
        cu = math.cos(u_ang)
        return Vector((
            r_val * math.sin(u_ang),
            -r_val * cu * math.cos(phi_ang),
            r_val * cu * math.sin(phi_ang),
        ))

    outer_grid: List[List[bmesh.types.BMVert]] = []
    inner_grid: List[List[bmesh.types.BMVert]] = []
    for ji in range(n_phi + 1):
        v_t = ji / float(n_phi)
        phi = phi_span * v_t
        # Subtle soft bevel right at the leading lower eyelid edge (`ji == 0`) for plush cartoon silhouette
        edge_bevel = 0.007 if ji == 0 else 0.0
        row_o: List[bmesh.types.BMVert] = []
        row_i: List[bmesh.types.BMVert] = []
        for ii in range(n_u + 1):
            u_t = -1.0 + 2.0 * (ii / float(n_u))
            u_ang = u_max * u_t
            # Gently hug closer near ±78 deg hinge corners so corners stay tucked inside skull/cheek!
            u_taper = 1.0 - 0.55 * (abs(u_t) ** 2.6)
            r_out = radius * (1.020 + 0.022 * u_taper - edge_bevel)
            r_in = radius * (1.012 + 0.003 * u_taper)
            row_o.append(bm.verts.new(_hinge_sphere_pt(u_ang, phi, r_out)))
            row_i.append(bm.verts.new(_hinge_sphere_pt(u_ang, phi, r_in)))
        outer_grid.append(row_o)
        inner_grid.append(row_i)

    # Outer & inner dome surfaces
    for ji in range(n_phi):
        for ii in range(n_u):
            bm.faces.new([outer_grid[ji][ii], outer_grid[ji][ii + 1], outer_grid[ji + 1][ii + 1], outer_grid[ji + 1][ii]])
            bm.faces.new([inner_grid[ji][ii], inner_grid[ji + 1][ii], inner_grid[ji + 1][ii + 1], inner_grid[ji][ii + 1]])

    # Stitch all 4 perimeter rims cleanly so shell is 100% watertight manifold!
    for ii in range(n_u):
        bm.faces.new([outer_grid[0][ii], inner_grid[0][ii], inner_grid[0][ii + 1], outer_grid[0][ii + 1]])
        bm.faces.new([outer_grid[n_phi][ii], outer_grid[n_phi][ii + 1], inner_grid[n_phi][ii + 1], inner_grid[n_phi][ii]])
    for ji in range(n_phi):
        bm.faces.new([outer_grid[ji][0], outer_grid[ji + 1][0], inner_grid[ji + 1][0], inner_grid[ji][0]])
        bm.faces.new([outer_grid[ji][n_u], inner_grid[ji][n_u], inner_grid[ji + 1][n_u], outer_grid[ji + 1][n_u]])

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    uv_val = clean_skin_uv if clean_skin_uv is not None else (0.5, 0.5)
    for f in bm.faces:
        f.smooth = True
        for lp in f.loops:
            lp[uv_layer].uv = uv_val
    bm.to_mesh(me)
    bm.free()

    target_coll = collection or bpy.context.scene.collection

    # Create pivot Empty rigidly locked to body Head bone (or main_mesh) at exact eyeball center!
    pivot = bpy.data.objects.new(pivot_name, None)
    pivot.empty_display_size = max(0.005, radius * 0.35)
    target_coll.objects.link(pivot)
    pivot.matrix_world = frame_mw
    if arm_obj is not None and head_bone and head_bone in arm_obj.pose.bones:
        con = pivot.constraints.new(type="CHILD_OF")
        con.name = "AI_Head_Follow"
        con.target = arm_obj
        con.subtarget = head_bone
        bone_w = arm_obj.matrix_world @ arm_obj.pose.bones[head_bone].matrix
        con.inverse_matrix = bone_w.inverted()
    else:
        pivot.parent = main_mesh
        pivot.matrix_parent_inverse = main_mesh.matrix_world.inverted()
    pivot.hide_viewport = True
    pivot.hide_render = True

    obj = bpy.data.objects.new(name, me)
    target_coll.objects.link(obj)
    obj.parent = pivot
    obj.location = (0.0, 0.0, 0.0)
    obj.rotation_mode = "XYZ"
    obj.rotation_euler = Euler((-open_top_rad, 0.0, 0.0), "XYZ")  # Rest state: 100% open & tucked inside skull!
    if main_mesh.data.materials and main_mesh.data.materials[0] is not None:
        obj.data.materials.append(main_mesh.data.materials[0])

    return obj, open_top_rad, close_bot_rad


def _remove_messy_3d_eyelash_shells(
    bm: bmesh.types.BMesh,
    mw,
    eye_specs: Dict[str, Tuple[Vector, float]],
    forward_sign: float,
    cx: float,
) -> Dict[str, int]:
    """Surgically remove messy/asymmetric Tripo 3D eyelash shells sitting in front of intact upper
    eyelid skin (e.g. ipme.glb's 92-face L & R lash strips), while NEVER deleting eyelid border
    shells that lack intact skin backing (e.g. Pixar Boy's Shell 31/33)!"""
    removed: Dict[str, int] = {"L": 0, "R": 0}
    shells = partition_manifold_face_shells(bm)
    if len(shells) <= 1:
        return removed

    # Identify candidate small shells sitting tightly in front of L or R upper eyelids,
    # PLUS tiny stray 1..6-face eye-corner micro-scraps left from Tripo's eyeball mesh split!
    cand_shells: List[Tuple[str, List[bmesh.types.BMFace], Vector, float]] = []
    micro_scrap_faces: List[bmesh.types.BMFace] = []
    for fc in shells[1:]:
        if 1 <= len(fc) <= 6:
            vs = {v for f in fc for v in f.verts}
            pts = [mw @ v.co for v in vs]
            ctr = sum(pts, Vector()) / len(pts)
            for side in ("L", "R"):
                ec, er = eye_specs[side]
                if (ctr - ec).length < 1.42 * er and (ctr.y - ec.y) * forward_sign > 0.25 * er:
                    micro_scrap_faces.extend(fc)
                    break
            continue
        if not (12 <= len(fc) <= 220):
            continue
        vs = {v for f in fc for v in f.verts}
        pts = [mw @ v.co for v in vs]
        ctr = sum(pts, Vector()) / len(pts)
        x_span = max(p.x for p in pts) - min(p.x for p in pts)
        z_span = max(p.z for p in pts) - min(p.z for p in pts)
        for side in ("L", "R"):
            ec, er = eye_specs[side]
            side_sgn = +1.0 if side == "L" else -1.0
            if (
                (ctr.x - cx) * side_sgn > 0.002
                and abs(ctr.x - ec.x) < 1.40 * er
                and (ctr.y - ec.y) * forward_sign > 0.65 * er
                and (ec.z - 0.55 * er) <= ctr.z <= (ec.z + 0.75 * er)
                and x_span > 0.70 * er
                and z_span < 1.15 * er
            ):
                cand_shells.append((side, fc, ctr, x_span))
                break

    if not cand_shells:
        if micro_scrap_faces:
            bmesh.ops.delete(bm, geom=micro_scrap_faces, context="FACES")
            loose = [v for v in bm.verts if not v.link_faces]
            if loose:
                bmesh.ops.delete(bm, geom=loose, context="VERTS")
        return removed

    # Build BVH of remaining mesh (excluding ALL candidate shells) to verify intact upper eyelid skin backing!
    cand_f_ids = {f.index for _, fc, _, _ in cand_shells for f in fc}
    bm_back = bm.copy()
    bm_back.faces.ensure_lookup_table()
    bmesh.ops.delete(bm_back, geom=[bm_back.faces[i] for i in cand_f_ids], context="FACES")
    bmesh.ops.transform(bm_back, matrix=mw, verts=bm_back.verts)
    bm_back.normal_update()
    bvh_back = BVHTree.FromBMesh(bm_back)

    faces_to_del: List[bmesh.types.BMFace] = list(micro_scrap_faces)
    for side, fc, ctr, x_span in cand_shells:
        vs = {v for f in fc for v in f.verts}
        pts = [mw @ v.co for v in vs]
        z_probe = min(p.z for p in pts) + 0.72 * (max(p.z for p in pts) - min(p.z for p in pts))
        hits = 0
        for frac in (-0.25, 0.0, +0.25):
            px = ctr.x + frac * x_span
            orig = Vector((px, ctr.y + forward_sign * 0.06, z_probe))
            direc = Vector((0.0, -forward_sign, 0.0))
            loc, _, _, _ = bvh_back.ray_cast(orig, direc, 0.14)
            if loc is not None and abs((loc.y - ctr.y) * forward_sign) < 0.015:
                hits += 1
        if hits >= 2:
            faces_to_del.extend(fc)
            removed[side] += len(fc)

    bm_back.free()
    if faces_to_del:
        bmesh.ops.delete(bm, geom=faces_to_del, context="FACES")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
    return removed


def create_eyeball_object(
    name: str,
    center: Vector,
    radius: float,
    forward_sign: float,
    iris_diameter_ratio: float = 0.44,
    material: Optional[bpy.types.Material] = None,
    collection: Optional[bpy.types.Collection] = None,
    gaze_dir: Optional[Vector] = None,
) -> bpy.types.Object:
    """Create a smooth full 3D spherical eyeball with corneal bulge and distortion-free azimuthal UVs.

    Supports optional `gaze_dir` so stylized wrap-around Pixar/cartoon eyeballs center their iris
    squarely inside the eyelid opening while pivoting around their exact spherical center.
    """
    # Replace existing object with same name if regenerating
    old = bpy.data.objects.get(name)
    if old is not None:
        old_data = old.data
        bpy.data.objects.remove(old, do_unlink=True)
        if old_data and old_data.users == 0:
            bpy.data.meshes.remove(old_data)

    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()

    segs = 32
    rings = 24
    # Parameterize polar angle theta from 0 (front optical pole) to pi (back pole)
    # Use denser ring distribution near the iris/cornea front (theta in [0, 45 deg])!
    thetas: List[float] = []
    for r in range(1, rings):
        t = r / float(rings)
        # Non-linear concentration near front iris & limbus
        theta = math.pi * (t ** 1.25)
        thetas.append(theta)

    # Cornea angular half-aperture matches iris_diameter_ratio
    iris_half_angle = math.asin(max(0.15, min(0.75, iris_diameter_ratio)))
    cornea_angle = iris_half_angle * 1.12

    # Orthonormal optical frame: fwd_axis = gaze direction, right_axis (+X-like), up_axis (+Z-like)
    fwd_axis = gaze_dir.normalized() if (gaze_dir is not None and gaze_dir.length > 1e-6) else Vector((0.0, forward_sign, 0.0))
    world_up = Vector((0.0, 0.0, 1.0))
    right_axis = world_up.cross(fwd_axis)
    if right_axis.length < 1e-5:
        right_axis = Vector((1.0, 0.0, 0.0))
    else:
        right_axis.normalize()
        if right_axis.x < 0:
            right_axis = -right_axis
    up_axis = fwd_axis.cross(right_axis).normalized()
    if up_axis.z < 0:
        up_axis = -up_axis

    def make_pt(theta: float, phi: float) -> Vector:
        st = math.sin(theta)
        ct = math.cos(theta)
        # Subtle anatomically accurate corneal bulge at front dome
        bulge = 0.0
        if theta < cornea_angle:
            u = theta / cornea_angle
            bulge = radius * 0.045 * (0.5 * (1.0 + math.cos(math.pi * u)))
        return (
            center
            + right_axis * (radius * st * math.cos(phi))
            + up_axis * (radius * st * math.sin(phi))
            + fwd_axis * (radius * ct + bulge)
        )

    front_pole = bm.verts.new(make_pt(0.0, 0.0))
    back_pole = bm.verts.new(make_pt(math.pi, 0.0))

    ring_verts: List[List[bmesh.types.BMVert]] = []
    for theta in thetas:
        row = []
        for s in range(segs):
            phi = 2.0 * math.pi * (s / float(segs))
            row.append(bm.verts.new(make_pt(theta, phi)))
        ring_verts.append(row)

    # Build faces with outward normals regardless of forward_sign!
    def add_face(vs):
        try:
            f = bm.faces.new(vs)
            f.smooth = True
        except ValueError:
            pass

    # Front pole triangle fan
    r0 = ring_verts[0]
    for s in range(segs):
        sn = (s + 1) % segs
        if forward_sign < 0:
            add_face([front_pole, r0[s], r0[sn]])
        else:
            add_face([front_pole, r0[sn], r0[s]])

    # Quad rings
    for ri in range(len(ring_verts) - 1):
        ra = ring_verts[ri]
        rb = ring_verts[ri + 1]
        for s in range(segs):
            sn = (s + 1) % segs
            if forward_sign < 0:
                add_face([ra[s], rb[s], rb[sn], ra[sn]])
            else:
                add_face([ra[sn], rb[sn], rb[s], ra[s]])

    # Back pole fan
    rl = ring_verts[-1]
    for s in range(segs):
        sn = (s + 1) % segs
        if forward_sign < 0:
            add_face([back_pole, rl[sn], rl[s]])
        else:
            add_face([back_pole, rl[s], rl[sn]])

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    # Azimuthal equidistant UV projection centered at optical front pole -> (0.5, 0.5)
    # Front iris sits squarely in the center of the texture with zero polar distortion!
    uv_layer = bm.loops.layers.uv.new("UVMap")
    for f in bm.faces:
        for loop in f.loops:
            co = loop.vert.co - center
            r_len = max(co.length, 1e-6)
            c_fwd = co.dot(fwd_axis)
            c_right = co.dot(right_axis)
            c_up = co.dot(up_axis)
            cos_th = max(-1.0, min(1.0, c_fwd / r_len))
            theta = math.acos(cos_th)  # 0 at pupil center, pi at back pole
            rad_uv = (theta / math.pi) * 0.49
            lat_len = math.hypot(c_right, c_up)
            if lat_len > 1e-6:
                u = 0.5 + rad_uv * (c_right / lat_len)
                v = 0.5 + rad_uv * (c_up / lat_len)
            else:
                u, v = 0.5, 0.5
            loop[uv_layer].uv = (u, v)

    bm.to_mesh(me)
    bm.free()

    # Keep object at identity transform (0,0,0) matching main_mesh & body Armature so
    # armature deformation & Faceit bind never suffer parent-inverse offset drift!
    obj = bpy.data.objects.new(name, me)
    obj.location = (0.0, 0.0, 0.0)
    target_coll = collection or bpy.context.scene.collection
    target_coll.objects.link(obj)
    if material is not None:
        obj.data.materials.append(material)
    return obj


def _remove_separate_eye_island_component(
    bm: bmesh.types.BMesh,
    mw,
    eye_info: Dict[str, Any],
) -> int:
    """Safely delete ONLY the disconnected eyeball island component near back_rim_center,
    leaving main head eyelids 100% untouched."""
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    target_ctr = Vector(eye_info["back_rim_center"])
    rad = float(eye_info["radius"])

    # Partition bm into connected components
    visited: Set[int] = set()
    comps: List[List[bmesh.types.BMVert]] = []
    for v in bm.verts:
        if v.index in visited:
            continue
        st = [v]
        visited.add(v.index)
        comp = []
        while st:
            cur = st.pop()
            comp.append(cur)
            for e in cur.link_edges:
                o = e.other_vert(cur)
                if o.index not in visited:
                    visited.add(o.index)
                    st.append(o)
        comps.append(comp)

    comps.sort(key=len, reverse=True)
    best_comp = None
    best_d = 1e9
    for comp in comps[1:]:  # NEVER delete the main head component!
        if not (20 <= len(comp) <= 1500):
            continue
        cs = [mw @ v.co for v in comp]
        ctr = sum(cs, Vector()) / len(cs)
        d = (ctr - target_ctr).length
        if d < max(rad * 1.6, 0.025) and d < best_d:
            best_d = d
            best_comp = comp

    if best_comp is None:
        return 0
    f_del = {f for v in best_comp for f in v.link_faces}
    n_faces = len(f_del)
    bmesh.ops.delete(bm, geom=best_comp, context="VERTS")
    return n_faces


def _open_buried_eye_socket_cup(
    bm: bmesh.types.BMesh,
    mw,
    eye_ctr: Vector,
    rad: float,
    forward_sign: float,
) -> Tuple[int, List[bmesh.types.BMVert], List[bmesh.types.BMVert], Optional[Dict[str, float]]]:
    """Open a shallow/pinholed skin socket cup buried inside a `separate_eye_island` eyeball
    (e.g. realistic Tripo GLBs like `ipme.glb` where an almost-sealed pink cup sits at r=9..12mm
    with only 1-2 accidental quad pinholes!).

    1. Deletes ONLY buried front-socket faces sitting strictly inside `0.975 * rad`, plus dangling
       2-boundary-edge ear triangles, revealing the true clean almond eyelid boundary loop.
    2. Smoothly wraps any rim vertices sitting inside `rad + 0.7mm` radially outward around the
       eyeball sphere + 2 light passes of tangential loop smoothing for a razor-clean almond rim.
    3. Extrudes a 2-ring recessed inner orbital thickness sleeve (tarsal shelf + deep back wall)
       with 100% consistent manifold winding and preserved rim UVs so no hollow-head gap ever shows.

    Returns `(deleted_faces, rim_verts, inner_socket_verts, updated_aperture_dict)`.
    Returns `(0, [], [], None)` untouched on models that ALREADY have a clean open eyelid loop!
    """
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    buried_faces = [
        f for f in bm.faces
        if ((mw @ f.calc_center_median()).y - eye_ctr.y) * forward_sign > 0.10 * rad
        and ((mw @ f.calc_center_median()) - eye_ctr).length < 0.975 * rad
    ]
    if len(buried_faces) < 6:
        return 0, [], [], None

    deleted = len(buried_faces)
    bmesh.ops.delete(bm, geom=buried_faces, context="FACES")
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")

    # Strip any dangling 1-triangle ear-spikes along the newly opened almond eyelid margin
    for _ in range(4):
        bm.faces.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        ears: List[bmesh.types.BMFace] = []
        for f in bm.faces:
            fc = mw @ f.calc_center_median()
            rel = fc - eye_ctr
            if (rel.y * forward_sign) <= 0.08 * rad or rel.length > 1.20 * rad:
                continue
            n_bdry_e = sum(1 for e in f.edges if e.is_boundary)
            if n_bdry_e >= 2 or (all(v.is_boundary for v in f.verts) and rel.length < 1.08 * rad):
                ears.append(f)
        if not ears:
            break
        deleted += len(ears)
        bmesh.ops.delete(bm, geom=ears, context="FACES")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")

    # Locate the single largest closed boundary loop around eye_ctr
    bm.edges.ensure_lookup_table()
    cand_edges = [
        e for e in bm.edges
        if e.is_boundary
        and ((mw @ (0.5 * (e.verts[0].co + e.verts[1].co))) - eye_ctr).length < 1.90 * rad
        and ((mw @ (0.5 * (e.verts[0].co + e.verts[1].co))).y - eye_ctr.y) * forward_sign > 0.05 * rad
    ]
    if len(cand_edges) < 8:
        return deleted, [], [], None

    cand_set = set(cand_edges)
    seen_e: Set[bmesh.types.BMEdge] = set()
    best_loop_edges: List[bmesh.types.BMEdge] = []
    for e in cand_edges:
        if e in seen_e:
            continue
        st = [e]
        seen_e.add(e)
        comp_e: List[bmesh.types.BMEdge] = []
        while st:
            ce = st.pop()
            comp_e.append(ce)
            for v in ce.verts:
                for ne in v.link_edges:
                    if ne in cand_set and ne not in seen_e:
                        seen_e.add(ne)
                        st.append(ne)
        if len(comp_e) > len(best_loop_edges):
            best_loop_edges = comp_e

    if len(best_loop_edges) < 8:
        return deleted, [], [], None

    rim_vset = {v for e in best_loop_edges for v in e.verts}
    # Walk ordered cycle of rim vertices for smooth tangential fairing
    rim_adj: Dict[bmesh.types.BMVert, List[bmesh.types.BMVert]] = {}
    for e in best_loop_edges:
        a, b = e.verts[0], e.verts[1]
        rim_adj.setdefault(a, []).append(b)
        rim_adj.setdefault(b, []).append(a)

    start_v = next(iter(rim_vset))
    ordered_rim: List[bmesh.types.BMVert] = [start_v]
    vis_r = {start_v}
    cur_r = start_v
    while True:
        nxts = [nb for nb in rim_adj.get(cur_r, []) if nb not in vis_r]
        if not nxts:
            break
        cur_r = nxts[0]
        vis_r.add(cur_r)
        ordered_rim.append(cur_r)
    for v in rim_vset:
        if v not in vis_r:
            ordered_rim.append(v)

    mw_inv = mw.inverted()
    rim_safe_r = rad + max(0.00075, 0.052 * rad)
    nbr_safe_r = rad + max(0.00050, 0.036 * rad)

    # 1. Push any rim vertices still inside the eyeball sphere radially outward onto rim_safe_r
    for v in ordered_rim:
        pw = mw @ v.co
        rel = pw - eye_ctr
        d = rel.length
        if 1e-6 < d < rim_safe_r:
            v.co = mw_inv @ (eye_ctr + rel * (rim_safe_r / d))

    # 2. Gentle 1-ring exterior clearance so skin directly behind the rim never dips inward
    ext_nbrs: Set[bmesh.types.BMVert] = set()
    for v in ordered_rim:
        for e in v.link_edges:
            o = e.other_vert(v)
            if o not in rim_vset:
                ext_nbrs.add(o)
    for v in ext_nbrs:
        pw = mw @ v.co
        rel = pw - eye_ctr
        d = rel.length
        if (rel.y * forward_sign) > 0.12 * rad and 1e-6 < d < nbr_safe_r:
            v.co = mw_inv @ (eye_ctr + rel * (nbr_safe_r / d))

    # 3. Two light tangential fairing passes along the closed almond rim (keeping corners anchored
    #    and clamping strictly outside rim_safe_r so the silhouette is silky smooth from close-up!)
    if len(ordered_rim) >= 8:
        c_in_v = min(ordered_rim, key=lambda v: (mw @ v.co).x)
        c_out_v = max(ordered_rim, key=lambda v: (mw @ v.co).x)
        for _ in range(2):
            upd: Dict[bmesh.types.BMVert, Vector] = {}
            n_r = len(ordered_rim)
            for idx_r, v in enumerate(ordered_rim):
                if v == c_in_v or v == c_out_v:
                    continue
                nbs = rim_adj.get(v, [])
                if len(nbs) != 2:
                    continue
                pw = mw @ v.co
                avg = 0.5 * ((mw @ nbs[0].co) + (mw @ nbs[1].co))
                sm = pw.lerp(avg, 0.28)
                rel = sm - eye_ctr
                if 1e-6 < rel.length < rim_safe_r:
                    sm = eye_ctr + rel * (rim_safe_r / rel.length)
                upd[v] = sm
            for v, npos in upd.items():
                v.co = mw_inv @ npos

    # Compute updated true almond eyelid_aperture from the cleaned exterior rim!
    rim_pts_w = [mw @ v.co for v in ordered_rim]
    rim_fwds = sorted(p.y * forward_sign for p in rim_pts_w)
    y_front_90 = rim_fwds[min(len(rim_fwds) - 1, int(0.88 * len(rim_fwds)))] * forward_sign
    updated_ap = {
        "x_min": round(min(p.x for p in rim_pts_w), 5),
        "x_max": round(max(p.x for p in rim_pts_w), 5),
        "z_min": round(min(p.z for p in rim_pts_w), 5),
        "z_max": round(max(p.z for p in rim_pts_w), 5),
        "y_front": round(float(y_front_90), 5),
    }

    # Snapshot each rim vertex's clean exterior UV & adjacent exterior face winding BEFORE extruding
    uv_layer = bm.loops.layers.uv.active
    rim_uv: Dict[bmesh.types.BMVert, Tuple[float, float]] = {}
    if uv_layer is not None:
        for v in ordered_rim:
            if v.link_loops:
                uv = v.link_loops[0][uv_layer].uv
                rim_uv[v] = (float(uv.x), float(uv.y))

    ext_face_by_edge: Dict[bmesh.types.BMEdge, bmesh.types.BMFace] = {}
    for e in best_loop_edges:
        if e.link_faces:
            ext_face_by_edge[e] = e.link_faces[0]

    def _match_winding(new_face: bmesh.types.BMFace, shared_edge: bmesh.types.BMEdge, ref_face: bmesh.types.BMFace) -> None:
        v0, v1 = shared_edge.verts[0], shared_edge.verts[1]
        d_ref = next((+1 if (lp.vert == v0 and lp.link_loop_next.vert == v1) else -1 for lp in ref_face.loops if lp.edge == shared_edge), 0)
        d_new = next((+1 if (lp.vert == v0 and lp.link_loop_next.vert == v1) else -1 for lp in new_face.loops if lp.edge == shared_edge), 0)
        if d_ref != 0 and d_new == d_ref:
            new_face.normal_flip()

    # 4. Extrude Ring 1 (anatomical eyelid thickness / tarsal shelf: -2.0mm deep, wrapping outside AI_Eye)
    res1 = bmesh.ops.extrude_edge_only(bm, edges=best_loop_edges)
    r1_verts = [g for g in res1["geom"] if isinstance(g, bmesh.types.BMVert)]
    r1_vset = set(r1_verts)
    r1_faces = [g for g in res1["geom"] if isinstance(g, bmesh.types.BMFace)]
    r1_edges = [g for g in res1["geom"] if isinstance(g, bmesh.types.BMEdge) and all(v in r1_vset for v in g.verts)]

    r1_parent: Dict[bmesh.types.BMVert, bmesh.types.BMVert] = {}
    r1_uv: Dict[bmesh.types.BMVert, Tuple[float, float]] = {}
    r1_safe_r = rad + max(0.0010, 0.068 * rad)
    for v1 in r1_verts:
        src = next((e.other_vert(v1) for e in v1.link_edges if e.other_vert(v1) in rim_vset), None)
        if src is not None:
            r1_parent[v1] = src
            if src in rim_uv:
                r1_uv[v1] = rim_uv[src]
        pw = mw @ v1.co
        p_tuck = Vector((pw.x, pw.y - forward_sign * min(0.0022, 0.16 * rad), pw.z))
        rel = p_tuck - eye_ctr
        if 1e-6 < rel.length < r1_safe_r:
            p_tuck = eye_ctr + rel * (r1_safe_r / rel.length)
        v1.co = mw_inv @ p_tuck

    r1_face_by_edge: Dict[bmesh.types.BMEdge, bmesh.types.BMFace] = {}
    for f in r1_faces:
        f.smooth = True
        for e in f.edges:
            if e in ext_face_by_edge:
                _match_winding(f, e, ext_face_by_edge[e])
            if e in r1_edges:
                r1_face_by_edge[e] = f
        if uv_layer is not None:
            for lp in f.loops:
                uv_val = rim_uv.get(lp.vert) or r1_uv.get(lp.vert)
                if uv_val is not None:
                    lp[uv_layer].uv = uv_val

    # 5. Extrude Ring 2 (deep orbital back-sleeve expanded smoothly outside eyeball equator so even
    #    quad chord midpoints stay 100% outside AI_Eye -> 0 eyeball clipping & 0 hollow-head gaps!)
    res2 = bmesh.ops.extrude_edge_only(bm, edges=r1_edges)
    r2_verts = [g for g in res2["geom"] if isinstance(g, bmesh.types.BMVert)]
    r2_faces = [g for g in res2["geom"] if isinstance(g, bmesh.types.BMFace)]
    r2_uv: Dict[bmesh.types.BMVert, Tuple[float, float]] = {}
    r2_rad = rad * 1.16
    r2_y = eye_ctr.y - forward_sign * 0.14 * rad
    for v2 in r2_verts:
        p1 = next((e.other_vert(v2) for e in v2.link_edges if e.other_vert(v2) in r1_vset), None)
        if p1 is not None and p1 in r1_uv:
            r2_uv[v2] = r1_uv[p1]
        pw = mw @ v2.co
        dx = pw.x - eye_ctr.x
        dz = pw.z - eye_ctr.z
        lat = math.hypot(dx, dz)
        if lat > 1e-5:
            scale = max(1.0, r2_rad / lat)
            nx = eye_ctr.x + dx * scale
            nz = eye_ctr.z + dz * scale
        else:
            nx, nz = pw.x, pw.z
        v2.co = mw_inv @ Vector((nx, r2_y, nz))

    for f in r2_faces:
        f.smooth = True
        for e in f.edges:
            if e in r1_face_by_edge:
                _match_winding(f, e, r1_face_by_edge[e])
        if uv_layer is not None:
            for lp in f.loops:
                uv_val = r1_uv.get(lp.vert) or r2_uv.get(lp.vert)
                if uv_val is not None:
                    lp[uv_layer].uv = uv_val

    return deleted, ordered_rim, (r1_verts + r2_verts), updated_ap


def repair_eyes_and_generate_eyeballs(
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
    plan: Dict[str, Any],
    eye_material: Optional[bpy.types.Material] = None,
) -> Dict[str, Any]:
    """Repair eye/eyelid topology on main_mesh and generate clean AI_Eye_L & AI_Eye_R objects."""
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    # Clean up any stale procedural eyelids / eyelashes from earlier runs
    for old_nm in (
        "AI_Eyelid_L", "AI_Eyelid_R", "AI_Eyelid_Pivot_L", "AI_Eyelid_Pivot_R",
        "AI_Eyelash_L", "AI_Eyelash_R",
    ):
        old_o = bpy.data.objects.get(old_nm)
        if old_o is not None:
            old_d = old_o.data
            bpy.data.objects.remove(old_o, do_unlink=True)
            if old_d and isinstance(old_d, bpy.types.Mesh) and old_d.users == 0:
                bpy.data.meshes.remove(old_d)

    mw = main_mesh.matrix_world.copy()
    forward_sign = float(analysis["forward_sign"])
    cx_head = float(analysis.get("head_bounds", {}).get("center_x", 0.0))
    anat = plan["anatomy"]
    from .tongue_shape import choose_lash_policy
    lash_policy=choose_lash_policy(plan.get("eyelash_mode","AUTO"),
        plan.get("feature_descriptions",{}).get("general",""))
    # 3.2.0: painted realistic eyes keep their painted lash line on the lids; replacing it
    # with procedural ribbons (or deleting nearby bang strands as "lash shells") is opt-in.
    if (plan.get("eyelash_mode","AUTO")=="AUTO" and
            all(analysis["eyes"][s_]["mode"]=="painted_sealed" for s_ in ("L","R"))):
        lash_policy="preserve_source"
    analysis["eyelash_policy"]=lash_policy
    preserve_lashes=lash_policy=="preserve_source"
    main_mesh["afp_eyelash_policy"]=lash_policy
    eye_radius_scale = float(anat.get("eye_radius_scale", 1.0))
    iris_ratio = float(anat.get("iris_diameter_ratio", 0.50))

    bm = bmesh.new()
    bm.from_mesh(main_mesh.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    stats: Dict[str, Any] = {
        "deleted_faces": 0,
        "relaxed_verts": 0,
        "socket_verts_deepened": 0,
        "removed_3d_lash_faces": 0,
    }
    eye_specs: Dict[str, Tuple[Vector, float]] = {}
    carved_rim_verts: Dict[str, List[bmesh.types.BMVert]] = {}
    carved_rim_world: Dict[str, List[Vector]] = {}
    carved_skin_uv: Dict[str, Optional[Tuple[float, float]]] = {}
    opened_rim_verts: Dict[str, List[bmesh.types.BMVert]] = {}
    inner_socket_verts: Dict[str, List[bmesh.types.BMVert]] = {}
    painted_eye_tex: Dict[str, Dict[str, Any]] = {}

    for side in ("L", "R"):
        einfo = analysis["eyes"][side]
        einfo["has_rotating_eyelid_shell"] = False
        einfo["removed_3d_lash_count"] = 0
        mode = einfo["mode"]
        ctr = Vector(einfo["center"])
        has_open_lid = bool(einfo.get("has_open_eyelid_loop", bool(einfo.get("eyelid_aperture"))))
        has_recessed_lid = bool(einfo.get("has_recessed_eyelid_socket", False))
        # For LSQ-fitted open/recessed-socket eyeballs, give a tiny 2.5% blink-chord clearance;
        # for protruding closed-socket mascot spheres (e.g. Nailong), keep full 1.0x snug fit!
        if mode == "separate_eye_island":
            rad = float(einfo["radius"]) * (0.975 if (has_open_lid or has_recessed_lid) else 1.0)
        else:
            rad = float(einfo["radius"]) * eye_radius_scale

        if "hemisphere" in mode:
            df, rv = _remove_tripo_eyeball_hemisphere(bm, mw, einfo, forward_sign)
            stats["deleted_faces"] += df
            stats["relaxed_verts"] += rv
            stats["socket_verts_deepened"] += _deepen_eye_socket_backwall(bm, mw, ctr, rad, forward_sign)
        elif mode == "separate_eye_island":
            # Surgically delete the old separate eyeball island/sphere
            df = _remove_separate_eye_island_component(bm, mw, einfo)
            stats["deleted_faces"] += df
            # If the main head behind this eyeball is a protruding mascot without sculpted eyelids
            # (e.g. Nailong), carve ONLY the hidden socket cup behind the protruding sphere; rigid
            # rotating spherical eyelid shells (`AI_Eyelid_L/R`) will handle 0->100% blinking!
            # Conversely, sculpted recessed closed sockets (e.g. Rocket Raccoon) are opened cleanly
            # below by `_open_buried_eye_socket_cup` so their real sculpted eyelids blink naturally!
            if not has_open_lid and not has_recessed_lid:
                hb = analysis.get("head_bounds", {})
                if "_albedo" not in stats:
                    stats["_albedo"] = _load_main_albedo_pixels(main_mesh)
                cdf, rim_vs, skin_uv, carved_ap = _carve_socket_behind_protruding_eye(
                    bm,
                    mw,
                    ctr,
                    rad,
                    forward_sign,
                    face_cx=float(hb.get("center_x", 0.0)),
                    face_head_w=float(hb.get("head_width", 0.14)),
                    face_mouth_z=float(analysis.get("mouth", {}).get("mouth_z", ctr.z - rad)),
                    tex_pack=stats.get("_albedo"),
                    skin_rgb=analysis.get("appearance", {}).get("skin_srgb"),
                )
                stats["deleted_faces"] += cdf
                if rim_vs:
                    carved_rim_verts[side] = rim_vs
                    carved_rim_world[side] = [mw @ v.co for v in rim_vs]
                carved_skin_uv[side] = skin_uv
                if carved_ap:
                    einfo["eyelid_aperture"] = carved_ap
        elif mode == "painted_sealed" and einfo.get("painted_aperture"):
            rad = float(einfo["radius"])
            if analysis.get("style_class") == "realistic":
                # Realistic sealed eye: cut along the painted lid contour, no ellipse guess.
                if "_albedo" not in stats:
                    stats["_albedo"] = _load_main_albedo_pixels(main_mesh)
                paint = []
                ap_info = einfo["painted_aperture"]
                ir_rgb = (ap_info.get("iris") or {}).get("rgb")
                if ir_rgb:
                    paint.append(list(ir_rgb))
                if ap_info.get("sclera_rgb"):
                    paint.append(list(ap_info["sclera_rgb"]))
                try:
                    bake_tex = _bake_eye_paint_texture(
                        bm, mw, ctr, rad, forward_sign,
                        ap_info.get("cut_contour") or ap_info["contour"],
                        stats.get("_albedo"),
                    )
                    if bake_tex is not None:
                        painted_eye_tex[side] = bake_tex
                except Exception as exc:
                    print("[面灵] painted eye texture projection skipped:", exc)
                df, rim_p, sleeve_p = _carve_painted_eye_aperture(
                    bm, mw, ctr, rad, forward_sign,
                    ap_info.get("cut_contour") or ap_info["contour"],
                    tex_pack=stats["_albedo"], paint_colors=paint,
                    skin_rgb=analysis.get("appearance", {}).get("skin_srgb"))
                stats["deleted_faces"] += df
                if rim_p:
                    opened_rim_verts[side] = rim_p
                    einfo["has_open_eyelid_loop"] = True
                if sleeve_p:
                    inner_socket_verts[side] = sleeve_p
                stats.setdefault("painted_apertures", []).append(side)
            else:
                # Stylized painted-only eyes (no eye geometry, texture-drawn iris on sealed
                # skin): preserve the model's original painted eyes untouched. Carving a socket
                # destroys the painted design and needs a globe that rarely matches the drawn
                # aperture (mascots like 奶蛙). The eyeball part is kept for ARKit rig
                # completeness, shrunk & recessed so it can never show through the face.
                einfo["painted_preserved"] = True
                stats.setdefault("painted_preserved", []).append(side)
        else:
            df = _carve_sealed_eye_socket(bm, mw, ctr, rad, forward_sign)
            stats["deleted_faces"] += df

        eye_specs[side] = (ctr, rad)

    # Surgically remove messy/asymmetric 3D Tripo eyelash shells ONLY when intact eyelid skin
    # exists right behind them (e.g. ipme.glb's 92-face L/R lash ledges -> replaced cleanly by
    # sleek symmetric procedural `AI_Eyelash_L/R` ribbons that never sink into the eyelid on blink!).
    removed_lashes = ({"L":0,"R":0} if preserve_lashes else
        _remove_messy_3d_eyelash_shells(bm, mw, eye_specs, forward_sign, cx_head))
    stats.pop("_albedo", None)
    stats["eyelash_policy"]=lash_policy
    for side in ("L", "R"):
        cnt = int(removed_lashes.get(side, 0))
        analysis["eyes"][side]["removed_3d_lash_count"] = cnt
        stats["removed_3d_lash_faces"] += cnt

    # Symmetrize L/R eyeball radius & Z BEFORE opening buried recessed eye-socket cups.
    # Only average Y when both sockets sit at nearly the same depth (<= 1.8mm apart); on slightly
    # asymmetric Tripo sculptures (e.g. Rocket Raccoon where R socket is 3mm further forward than L),
    # preserving each eye's own measured Y ensures BOTH buried socket cups open 100% cleanly!
    ctr_l_pre, rad_l_pre = eye_specs["L"]
    ctr_r_pre, rad_r_pre = eye_specs["R"]
    avg_rad_pre = 0.5 * (rad_l_pre + rad_r_pre)
    avg_z_pre = 0.5 * (ctr_l_pre.z + ctr_r_pre.z)
    if abs(ctr_l_pre.y - ctr_r_pre.y) <= 0.0018:
        avg_y_pre = 0.5 * (ctr_l_pre.y + ctr_r_pre.y)
        eye_specs["L"] = (Vector((ctr_l_pre.x, avg_y_pre, avg_z_pre)), avg_rad_pre)
        eye_specs["R"] = (Vector((ctr_r_pre.x, avg_y_pre, avg_z_pre)), avg_rad_pre)
    else:
        eye_specs["L"] = (Vector((ctr_l_pre.x, ctr_l_pre.y, avg_z_pre)), avg_rad_pre)
        eye_specs["R"] = (Vector((ctr_r_pre.x, ctr_r_pre.y, avg_z_pre)), avg_rad_pre)

    # Open shallow/pinholed/sealed recessed skin socket cups buried inside `separate_eye_island`
    # eyeballs (e.g. `ipme.glb` & sculpted-socket characters like Rocket Raccoon), revealing a clean
    # smooth almond eyelid rim + 2-ring inner orbital thickness sleeve! Models with already-open
    # eyelid loops (e.g. Pixar Boy) return 0.
    for side in ("L", "R"):
        einfo = analysis["eyes"][side]
        if einfo["mode"] == "separate_eye_island" and (
            einfo.get("has_open_eyelid_loop") or einfo.get("has_recessed_eyelid_socket")
        ):
            ec_s, er_s = eye_specs[side]
            cdf, rim_o, sock_o, upd_ap = _open_buried_eye_socket_cup(bm, mw, ec_s, er_s, forward_sign)
            if cdf > 0:
                stats["deleted_faces"] += cdf
                einfo["has_open_eyelid_loop"] = True
                if rim_o:
                    opened_rim_verts[side] = rim_o
                if sock_o:
                    inner_socket_verts[side] = sock_o
                if upd_ap:
                    einfo["eyelid_aperture"] = upd_ap

    # Clean any stray loose verts & ensure any newly extruded socket verts receive Head bone weight
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")

    arm_obj, head_bone, _ = find_body_armature(main_mesh)
    if arm_obj and head_bone:
        head_vg = main_mesh.vertex_groups.get(head_bone)
        if head_vg is not None:
            dvert_layer = bm.verts.layers.deform.verify()
            h_idx = head_vg.index
            for v in bm.verts:
                dvert = v[dvert_layer]
                if len(dvert) == 0:
                    dvert[h_idx] = 1.0

    # Clean baked white-sclera UV bleed on open eyelid margins (common on Tripo split-eye GLBs like
    # cartoon characters where white eyeball pixels leak onto outer eyelid corners!). Strictly skips
    # white-skinned characters so only genuine sclera bleed onto warmer/darker skin is cleaned.
    has_any_open = any(analysis["eyes"][s].get("has_open_eyelid_loop") for s in ("L", "R"))
    uv_layer_clean = bm.loops.layers.uv.active
    if not preserve_lashes and has_any_open and uv_layer_clean is not None:
        tex_pack = _load_main_albedo_pixels(main_mesh)
        skin_srgb = analysis.get("appearance", {}).get("skin_srgb", [0.75, 0.58, 0.50])
        sr, sg, sb = float(skin_srgb[0]), float(skin_srgb[1]), float(skin_srgb[2])
        s_lum = 0.299 * sr + 0.587 * sg + 0.114 * sb
        s_chroma = max(sr, sg, sb) - min(sr, sg, sb)
        if tex_pack is not None and (s_lum < 0.80 or s_chroma > 0.14):
            px, w_im, h_im = tex_pack
            for side in ("L", "R"):
                ec, er = eye_specs[side]
                skin_uvs: List[Tuple[float, float]] = []
                for v in bm.verts:
                    p = mw @ v.co
                    d = (p - ec).length
                    if 1.25 * er <= d <= 1.75 * er and (p.y - ec.y) * forward_sign > 0.20 * er and v.link_loops:
                        uv = v.link_loops[0][uv_layer_clean].uv
                        ix = min(w_im - 1, max(0, int((uv.x % 1.0) * w_im)))
                        iy = min(h_im - 1, max(0, int((uv.y % 1.0) * h_im)))
                        r, g, b_c = float(px[iy, ix, 0]), float(px[iy, ix, 1]), float(px[iy, ix, 2])
                        if math.sqrt((r - sr) ** 2 + (g - sg) ** 2 + (b_c - sb) ** 2) < 0.14:
                            skin_uvs.append((float(uv.x), float(uv.y)))
                if skin_uvs:
                    skin_uvs.sort()
                    clean_lid_uv = skin_uvs[len(skin_uvs) // 2]
                    for v in bm.verts:
                        p = mw @ v.co
                        if (p - ec).length <= 1.36 * er and (p.y - ec.y) * forward_sign > 0.18 * er:
                            for lp in v.link_loops:
                                uv = lp[uv_layer_clean].uv
                                ix = min(w_im - 1, max(0, int((uv.x % 1.0) * w_im)))
                                iy = min(h_im - 1, max(0, int((uv.y % 1.0) * h_im)))
                                r, g, b_c = float(px[iy, ix, 0]), float(px[iy, ix, 1]), float(px[iy, ix, 2])
                                lum = 0.299 * r + 0.587 * g + 0.114 * b_c
                                chroma = max(r, g, b_c) - min(r, g, b_c)
                                if lum > 0.78 and chroma < 0.11:
                                    lp[uv_layer_clean].uv = clean_lid_uv

    # 3.2.8: drop zero-area sliver faces left around the dense lid rim / canthus folds.
    # These degenerate triangles are invisible but make Faceit's bone-heat auto weighting
    # fail ("failed to find solution for one or more bones") on the subdivided eyelid mesh.
    if eye_specs:
        area_tol = 1e-7 * min(float(er) * float(er) for _ec, er in eye_specs.values())
        deg_faces = []
        for f in bm.faces:
            if not f.is_valid or len(f.verts) < 3:
                deg_faces.append(f)
                continue
            c = mw @ f.calc_center_median()
            if any(math.hypot(c.x - float(ec.x), c.z - float(ec.z)) <= 3.2 * float(er)
                   for ec, er in eye_specs.values()):
                if f.calc_area() < area_tol:
                    deg_faces.append(f)
        if deg_faces:
            bmesh.ops.delete(bm, geom=deg_faces, context="FACES")
            for e in [e for e in bm.edges if e.is_valid and not e.link_faces]:
                bm.edges.remove(e)
            for v in [v for v in bm.verts if v.is_valid and not v.link_faces]:
                bm.verts.remove(v)
            stats["removed_degenerate_faces"] = len(deg_faces)

    bm.verts.index_update()
    rim_indices: Dict[str, List[int]] = {}
    for side in ("L", "R"):
        src_rim = carved_rim_verts.get(side) or opened_rim_verts.get(side)
        if src_rim:
            rim_indices[side] = [v.index for v in src_rim if v.is_valid]
    inner_sock_indices: Dict[str, List[int]] = {
        side: [v.index for v in vs if v.is_valid]
        for side, vs in inner_socket_verts.items()
    }

    bm.normal_update()
    bm.to_mesh(main_mesh.data)
    bm.free()
    clear_stale_custom_normals(main_mesh)
    main_mesh.data.update()

    # Record carved/opened eyelid rim & inner socket sleeve indices into temporary helper vertex groups
    for side in ("L", "R"):
        vg_name = f"ai_eyelid_rim_{side}"
        old_vg = main_mesh.vertex_groups.get(vg_name)
        if old_vg is not None:
            main_mesh.vertex_groups.remove(old_vg)
        idxs = rim_indices.get(side)
        if idxs:
            rvg = main_mesh.vertex_groups.new(name=vg_name)
            rvg.add(idxs, 1.0, "REPLACE")

        sv_name = f"ai_inner_socket_{side}"
        old_sv = main_mesh.vertex_groups.get(sv_name)
        if old_sv is not None:
            main_mesh.vertex_groups.remove(old_sv)
        s_idxs = inner_sock_indices.get(side)
        if s_idxs:
            svg = main_mesh.vertex_groups.new(name=sv_name)
            svg.add(s_idxs, 1.0, "REPLACE")

        for hi in range(1, 5):
            h_name = f"ai_eyelid_hood_{side}_{hi}"
            old_h = main_mesh.vertex_groups.get(h_name)
            if old_h is not None:
                main_mesh.vertex_groups.remove(old_h)

    # Enforce clean left/right eyeball symmetry in Z & radius; preserve per-side Y only when the
    # source Tripo sculpture itself has >1.8mm L/R socket depth asymmetry (e.g. Rocket Raccoon) so
    # neither eyeball gets sunken behind or pushed through its own sculpted eyelid rim!
    ctr_l, rad_l = eye_specs["L"]
    ctr_r, rad_r = eye_specs["R"]
    avg_rad = 0.5 * (rad_l + rad_r)
    avg_z = 0.5 * (ctr_l.z + ctr_r.z)
    use_per_side_y = abs(ctr_l.y - ctr_r.y) > 0.0018
    y_l = ctr_l.y if use_per_side_y else 0.5 * (ctr_l.y + ctr_r.y)
    y_r = ctr_r.y if use_per_side_y else 0.5 * (ctr_l.y + ctr_r.y)

    # For recessed realistic/anime open-eyelid sockets (e.g. ipme.glb), verify the eyeball front pole
    # does NOT protrude forward past the inner eyelid rim (which forces thin eyelids to pop inside-out
    # on blink!). Gently tuck behind ap_y_front if overhanging by > 0.4mm.
    if use_per_side_y:
        for side_t, cur_y_ref in (("L", "L"), ("R", "R")):
            ap_s = analysis["eyes"][side_t].get("eyelid_aperture")
            if analysis["eyes"][side_t].get("has_open_eyelid_loop") and ap_s and analysis["eyes"][side_t].get("mode") != "painted_sealed":
                cy_v = y_l if side_t == "L" else y_r
                front_pole_fwd = (cy_v + forward_sign * (avg_rad * 1.03)) * forward_sign
                overhang = front_pole_fwd - (float(ap_s["y_front"]) * forward_sign)
                if overhang > 0.0004:
                    tuck = min(overhang + 0.0005, 0.24 * avg_rad)
                    if side_t == "L":
                        y_l -= forward_sign * tuck
                    else:
                        y_r -= forward_sign * tuck
    else:
        open_aps = [
            analysis["eyes"][s].get("eyelid_aperture")
            for s in ("L", "R")
            if analysis["eyes"][s].get("has_open_eyelid_loop") and analysis["eyes"][s].get("eyelid_aperture")
            and analysis["eyes"][s].get("mode") != "painted_sealed"
        ]
        if open_aps:
            ap_y_front = sum(float(ap["y_front"]) for ap in open_aps) / len(open_aps)
            front_pole_fwd = (y_l + forward_sign * (avg_rad * 1.03)) * forward_sign
            overhang = front_pole_fwd - (ap_y_front * forward_sign)
            if overhang > 0.0004:
                tuck = min(overhang + 0.0005, 0.24 * avg_rad)
                y_l -= forward_sign * tuck
                y_r -= forward_sign * tuck

    ctr_l_clean = Vector((ctr_l.x, y_l, avg_z))
    ctr_r_clean = Vector((ctr_r.x, y_r, avg_z))

    target_coll = main_mesh.users_collection[0] if main_mesh.users_collection else bpy.context.scene.collection

    # Compute optional optical gaze direction for wrap-around stylized Pixar eyeballs whose
    # eyelid opening sits laterally offset from the LSQ sphere center (prevents cross-eyed gaze!).
    def _compute_gaze_dir(side_key: str, eye_ctr: Vector) -> Optional[Vector]:
        ap = analysis["eyes"][side_key].get("eyelid_aperture")
        if not ap:
            return None
        ap_x = 0.5 * (float(ap["x_min"]) + float(ap["x_max"]))
        ap_z = 0.5 * (float(ap["z_min"]) + float(ap["z_max"]))
        dx = ap_x - eye_ctr.x
        if abs(dx) < 0.10 * avg_rad:
            return None
        # Blend 78% toward aperture center (matches Pixar/anime natural forward camera gaze!)
        target_x = eye_ctr.x + 0.78 * dx
        target_z = eye_ctr.z + 0.55 * (ap_z - eye_ctr.z)
        target_y = eye_ctr.y + forward_sign * math.sqrt(max(avg_rad * avg_rad - (target_x - eye_ctr.x) ** 2 - (target_z - eye_ctr.z) ** 2, 0.25 * avg_rad * avg_rad))
        return (Vector((target_x, target_y, target_z)) - eye_ctr).normalized()

    gaze_l = _compute_gaze_dir("L", ctr_l_clean)
    gaze_r = _compute_gaze_dir("R", ctr_r_clean)

    # Preserved painted-only eyes keep their original painted iris on the sealed skin. Their
    # placeholder eyeball parts are shrunk and pushed back so they can never pierce the face.
    preserved_sides = set(stats.get("painted_preserved", []))
    eye_ctr_final = {"L": ctr_l_clean, "R": ctr_r_clean}
    eye_rad_final = {"L": avg_rad, "R": avg_rad}
    for side_p in preserved_sides:
        eye_rad_final[side_p] = 0.42 * avg_rad
        eye_ctr_final[side_p] = (
            eye_ctr_final[side_p]
            - Vector((0.0, forward_sign, 0.0)) * (0.62 * avg_rad)
        )

    eye_l_obj = create_eyeball_object(
        name="AI_Eye_L",
        center=eye_ctr_final["L"],
        radius=eye_rad_final["L"],
        forward_sign=forward_sign,
        iris_diameter_ratio=iris_ratio,
        material=eye_material,
        collection=target_coll,
        gaze_dir=gaze_l,
    )
    eye_r_obj = create_eyeball_object(
        name="AI_Eye_R",
        center=eye_ctr_final["R"],
        radius=eye_rad_final["R"],
        forward_sign=forward_sign,
        iris_diameter_ratio=iris_ratio,
        material=eye_material,
        collection=target_coll,
        gaze_dir=gaze_r,
    )

    _set_mianling_vgroup(eye_l_obj, "mianling_left_eyeball")
    _set_mianling_vgroup(eye_r_obj, "mianling_right_eyeball")
    _add_body_head_rigging(eye_l_obj, main_mesh, arm_obj, head_bone)
    _add_body_head_rigging(eye_r_obj, main_mesh, arm_obj, head_bone)
    for side_tex, e_obj in (("L", eye_l_obj), ("R", eye_r_obj)):
        if side_tex in painted_eye_tex:
            try:
                if _apply_eye_paint_material(e_obj, painted_eye_tex[side_tex], side_tex, eye_material=eye_material):
                    analysis["eyes"][side_tex]["painted_texture_projected"] = True
                    stats.setdefault("painted_texture_sides", []).append(side_tex)
            except Exception as exc:
                print("[面灵] painted eye material skipped:", exc)

    # For protruding-sphere closed-socket mascot eyes (e.g. Nailong), create Pixar-style rigid
    # rotating spherical eyelid shells (`AI_Eyelid_L/R`) centered at exact eyeball centers!
    # Measure exact max eyeball radius INCLUDING corneal bulge so clipping is strictly 0.000mm!
    eyelid_objs: Dict[str, bpy.types.Object] = {}
    for side, ctr_clean, gaze_side, e_obj_s in (
        ("L", ctr_l_clean, gaze_l, eye_l_obj),
        ("R", ctr_r_clean, gaze_r, eye_r_obj),
    ):
        if side in carved_rim_world and len(carved_rim_world[side]) >= 4:
            rim_pts = carved_rim_world[side]
            # 3.2.9: the carved rim is a ring centered on the eyeball, so (rim_ctr - eye_ctr)
            # is near-zero noise (it pointed sideways/backward on the frog and rotated the
            # eyelid shell over the open eye!). The hinge frame must use the face forward axis.
            sock_axis = Vector((0.0, float(forward_sign), 0.0))
            if gaze_side is not None and hinge_axis_should_use_gaze(gaze_side.y, forward_sign):
                sock_axis = gaze_side
            max_eye_r = max((v.co - ctr_clean).length for v in e_obj_s.data.vertices) if len(e_obj_s.data.vertices) else avg_rad
            el_obj, open_top_rad, close_bot_rad = _create_rotating_eyelid_shell_object(
                side=side,
                center=ctr_clean,
                radius=max_eye_r,
                gaze_dir=sock_axis,
                forward_sign=forward_sign,
                rim_world_pts=rim_pts,
                main_mesh=main_mesh,
                clean_skin_uv=carved_skin_uv.get(side),
                arm_obj=arm_obj,
                head_bone=head_bone,
                collection=target_coll,
            )
            eyelid_objs[side] = el_obj
            analysis["eyes"][side]["has_rotating_eyelid_shell"] = True
            analysis["eyes"][side]["eyelid_open_angle_rad"] = round(float(open_top_rad), 5)
            analysis["eyes"][side]["eyelid_close_angle_rad"] = round(float(close_bot_rad), 5)

    return {
        "eye_L": eye_l_obj,
        "eye_R": eye_r_obj,
        "eyelid_L": eyelid_objs.get("L"),
        "eyelid_R": eyelid_objs.get("R"),
        "center_L": list(ctr_l_clean),
        "center_R": list(ctr_r_clean),
        "radius": avg_rad,
        "stats": stats,
    }
