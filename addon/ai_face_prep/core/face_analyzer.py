"""3D Facial Topology, Landmark, and Skin Color Analyzer (v1.1).

Universally handles:
- Tripo AI / Meshy / Rodin FBX & GLB/glTF character models (including split-vertex GLBs
  and rotated parent-inverse transform hierarchies).
- Realistic adult humans, stylized/Pixar/cartoon big-headed characters, and heavy/spiky hair.
- Detached eyeball hemispheres/dishes, welded eyeballs, open eyelid loops, and watertight sealed faces.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Set, Tuple

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from .generic_face_rules import pick_lr_bone_pair


def _v3(vec: Vector) -> List[float]:
    return [round(float(vec.x), 5), round(float(vec.y), 5), round(float(vec.z), 5)]


def _fit_sphere_lsq(points: List[Vector]) -> Tuple[Vector, float]:
    """Exact algebraic least-squares 3D sphere fit (handles both realistic spheres and shallow Pixar eye dishes!)."""
    P = np.array([[p.x, p.y, p.z] for p in points], dtype=np.float64)
    A = np.hstack([2.0 * P, np.ones((len(P), 1), dtype=np.float64)])
    b = np.sum(P * P, axis=1)
    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    ctr = Vector((float(sol[0]), float(sol[1]), float(sol[2])))
    rad = float(math.sqrt(max(float(sol[3]) + ctr.length_squared, 1e-9)))
    return ctr, rad


def world_normal_matrix(mw: Matrix) -> Matrix:
    """3x3 matrix for transforming mesh-local normals into world space (handles non-uniform scale & rotation)."""
    m3 = mw.to_3x3()
    try:
        return m3.inverted().transposed()
    except ValueError:
        return m3


def clear_stale_custom_normals(mesh_obj: bpy.types.Object) -> bool:
    """Clear imported custom split normals after BMesh topology surgery.

    When BMesh creates new faces (oral cavity, eye sockets, retractable hoods), `bm.to_mesh()`
    leaves newly allocated `custom_normal` corner entries zero/corrupted. In Blender 4.2-5.0
    EEVEE Next, zero or inverted custom normals trigger grazing Fresnel=1.0 (chrome HDRI
    reflections inside the mouth) and freeze rest-pose normals on deformed blink shape keys.
    Clearing stale custom normals restores clean automatic smooth shading across all faces.
    """
    me = mesh_obj.data
    if me is None or not getattr(me, "has_custom_normals", False):
        return False

    # Try direct Blender 4.2+ attribute removal first (no mode/selection change needed)
    cn_attr = me.attributes.get("custom_normal")
    if cn_attr is not None:
        try:
            me.attributes.remove(cn_attr)
            if not getattr(me, "has_custom_normals", False):
                me.update()
                return True
        except Exception:
            pass

    # Safe operator fallback (works reliably on Blender 3.6 - 5.0+) while preserving active/selection state
    vl = bpy.context.view_layer
    prev_active = vl.objects.active
    prev_selected = [o for o in bpy.context.selected_objects]
    prev_mode = bpy.context.mode
    try:
        if prev_mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for o in prev_selected:
            o.select_set(False)
        mesh_obj.select_set(True)
        vl.objects.active = mesh_obj
        bpy.ops.mesh.customdata_custom_splitnormals_clear()
        me.update()
        return True
    except Exception:
        try:
            me.use_auto_smooth = False
        except Exception:
            pass
        return False
    finally:
        try:
            mesh_obj.select_set(False)
            for o in prev_selected:
                if o.name in bpy.data.objects:
                    o.select_set(True)
            if prev_active and prev_active.name in bpy.data.objects:
                vl.objects.active = prev_active
        except Exception:
            pass


def auto_weld_split_vertices_if_needed(
    mesh_obj: bpy.types.Object,
    weld_dist: float = 0.00015,
) -> Dict[str, Any]:
    """Detect and safely weld GLB/glTF per-triangle split vertices while preserving UVs & weights.

    Many AI 3D exporters (.glb/.gltf) export every triangle or quad as a disconnected island
    with split vertices (boundary edges > 45% of edges). Blender's `bmesh.ops.remove_doubles`
    merges spatially coincident vertices while preserving per-loop UVs and vertex group weights!
    """
    me = mesh_obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()

    n_verts_before = len(bm.verts)
    n_edges_before = len(bm.edges)
    if n_verts_before == 0 or n_edges_before == 0:
        bm.free()
        return {"welded": False, "verts_before": n_verts_before, "verts_after": n_verts_before}

    n_boundary = sum(1 for e in bm.edges if e.is_boundary)
    boundary_ratio = n_boundary / float(n_edges_before)

    # Compute weld tolerance proportional to character height (0.015% of height, clamped)
    mw = mesh_obj.matrix_world
    zs = [(mw @ v.co).z for v in bm.verts]
    char_h = max(max(zs) - min(zs), 1e-3)
    scale_est = max(mw.to_scale().length / math.sqrt(3.0), 1e-4)
    local_dist = max(1e-5, min(0.0005, (char_h * 0.00015) / scale_est))

    # 3.2.0: glTF importers split every UV seam into separate vertices. Realistic AI models
    # (Meshy/Rodin/Hunyuan) have many small UV islands, so only ~30% of edges are open and the
    # old 35% trigger missed them, leaving the face as >1000 UV-island "components" (fake eye
    # islands, fake tongue fragments). Measure coincident vertices directly instead.
    from .face_projection import coincident_vertex_ratio
    coords_local = np.array([tuple(v.co) for v in bm.verts], dtype=np.float64)
    coincident_ratio = coincident_vertex_ratio(coords_local, local_dist)

    # Trigger auto-weld when mesh is heavily unwelded (e.g. GLB split tris/quads or UV-seam splits)
    if boundary_ratio > 0.35 or (coincident_ratio > 0.02 and boundary_ratio > 0.02):
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=local_dist)
        bm.normal_update()
        n_verts_after = len(bm.verts)
        if n_verts_after < n_verts_before:
            bm.to_mesh(me)
            me.update()
            bm.free()
            return {
                "welded": True,
                "verts_before": n_verts_before,
                "verts_after": n_verts_after,
                "boundary_ratio_before": round(boundary_ratio, 3),
                "coincident_ratio_before": round(coincident_ratio, 3),
            }

    bm.free()
    return {"welded": False, "verts_before": n_verts_before, "verts_after": n_verts_before}


def find_body_armature(mesh_obj: bpy.types.Object) -> Tuple[Optional[bpy.types.Object], Optional[str], Optional[str]]:
    """Return (armature_obj, head_bone_name, neck_bone_name) if mesh is rigged."""
    arm = None
    for mod in mesh_obj.modifiers:
        if mod.type == "ARMATURE" and mod.object and mod.object.type == "ARMATURE":
            arm = mod.object
            break
    if arm is None and mesh_obj.parent and mesh_obj.parent.type == "ARMATURE":
        arm = mesh_obj.parent
    if arm is None:
        return None, None, None

    head_bone = None
    neck_bone = None
    candidates_head = []
    candidates_neck = []
    for bone in arm.data.bones:
        low = bone.name.lower()
        if "head" in low and "top" not in low and "end" not in low:
            candidates_head.append(bone.name)
        elif "neck" in low and "end" not in low:
            candidates_neck.append(bone.name)

    if candidates_head:
        candidates_head.sort(key=lambda n: (0 if n.lower().endswith("head") else 1, len(n)))
        head_bone = candidates_head[0]
    if candidates_neck:
        candidates_neck.sort(key=lambda n: (0 if n.lower().endswith("neck") else 1, len(n)))
        neck_bone = candidates_neck[0]
    return arm, head_bone, neck_bone


def _detect_armature_lr_and_front(arm_obj: Optional[bpy.types.Object]) -> Tuple[Optional[Vector], Optional[Vector]]:
    """Extract authoritative world-space (left_vec, front_vec) from an Armature's L/R limb/eye bones
    and optional Foot->Toe / Head->Eye vectors. Immune to snouts, tails, capes, or dense back hair!"""
    if arm_obj is None or not arm_obj.data or len(arm_obj.data.bones) == 0:
        return None, None
    amw = arm_obj.matrix_world
    bones = arm_obj.data.bones
    bone_map = {b.name.lower(): b for b in bones}

    # Exact prefix / keyword L-R pairs covering Mixamo, Rigify, Reallusion/CC4, Tripo, Auto-Rig Pro, UE Mannequin!
    pair_keywords = (
        ("leftarm", "rightarm"),
        ("leftshoulder", "rightshoulder"),
        ("leftupleg", "rightupleg"),
        ("leftfoot", "rightfoot"),
        ("l_upperarm", "r_upperarm"),
        ("l_clavicle", "r_clavicle"),
        ("l_thigh", "r_thigh"),
        ("l_foot", "r_foot"),
        ("l_eye", "r_eye"),
        ("upperarm_l", "upperarm_r"),
        ("arm_l", "arm_r"),
        ("arm.l", "arm.r"),
        ("thigh_l", "thigh_r"),
        ("thigh.l", "thigh.r"),
        ("eye_l", "eye_r"),
        ("eye.l", "eye.r"),
    )
    left_pos = None
    right_pos = None
    for lk, rk in pair_keywords:
        bl = next((b for nm, b in bone_map.items() if nm == lk or nm.endswith(":" + lk) or nm.startswith(lk) or (len(lk) >= 5 and lk in nm)), None)
        br = next((b for nm, b in bone_map.items() if nm == rk or nm.endswith(":" + rk) or nm.startswith(rk) or (len(rk) >= 5 and rk in nm)), None)
        if bl is not None and br is not None and bl != br:
            lp = amw @ bl.head_local
            rp = amw @ br.head_local
            if math.hypot(lp.x - rp.x, lp.y - rp.y) > 0.01:
                left_pos = lp
                right_pos = rp
                break

    # 3.2.9: generalized L/R pairing for rigs whose bones use ".l/.r"/"_l/_r"/"Left/Right"
    # anywhere in the name without a fixed keyword (e.g. penguin "shoulder.l"/"shoulder.r",
    # "hand.l"/"hand.r", Blender-style "arm.L"). Pair every mirrored base and use the pair
    # with the widest horizontal separation (limbs/hands) to derive Left x Up = Front!
    if left_pos is None or right_pos is None:
        _pair = pick_lr_bone_pair(
            (b.name, (amw @ b.head_local).x, (amw @ b.head_local).y) for b in bones
        )
        if _pair is not None and _pair[2] > 0.01:
            left_pos = Vector((_pair[0][1], _pair[0][2], 0.0))
            right_pos = Vector((_pair[1][1], _pair[1][2], 0.0))

    if left_pos is not None and right_pos is not None:
        left_vec = Vector((left_pos.x - right_pos.x, left_pos.y - right_pos.y, 0.0))
        if left_vec.length > 1e-4:
            # Right-hand rule on upright (+Z) character: Left x Up = Front!
            front_vec = left_vec.cross(Vector((0.0, 0.0, 1.0)))
            if front_vec.length > 1e-4:
                return left_vec.normalized(), front_vec.normalized()

    # Secondary fallback: Foot -> ToeBase forward direction
    for fk, tk in (("leftfoot", "lefttoebase"), ("l_foot", "l_toebase"), ("foot_l", "toe_l"), ("foot.l", "toe.l")):
        bf = next((b for nm, b in bone_map.items() if fk in nm), None)
        bt = next((b for nm, b in bone_map.items() if tk in nm), None)
        if bf is not None and bt is not None:
            fv = (amw @ bt.head_local) - (amw @ bf.head_local)
            fv.z = 0.0
            if fv.length > 0.01:
                return None, fv.normalized()

    return None, None


def auto_align_sideways_character_if_needed(mesh_obj: bpy.types.Object) -> Dict[str, Any]:
    """Detect characters exported sideways (+X or -X, common in some FBX/Tripo exports like Nailong)
    and rotate their top-level root around world Z by +/-90 deg to face Blender/Faceit standard -Y.

    Leaves characters already facing -Y or +Y untouched so all existing rigs & +Y workflows remain intact.
    """
    arm_obj, _, _ = find_body_armature(mesh_obj)
    rot_z = 0.0
    orig_axis = None

    # Method A: Authoritative Armature Left/Right limb bone axis check
    left_vec, front_vec = _detect_armature_lr_and_front(arm_obj)
    if left_vec is not None and front_vec is not None:
        if abs(left_vec.y) > 1.45 * abs(left_vec.x):
            # Character Left-Right axis runs along world Y => facing +X or -X!
            if front_vec.x > 0.0:
                orig_axis = "+X"
                rot_z = -0.5 * math.pi  # +X -> -Y
            else:
                orig_axis = "-X"
                rot_z = +0.5 * math.pi  # -X -> -Y

    # Method B: Unrigged full-body fallback (Y span >> X span)
    if abs(rot_z) < 1e-6 and arm_obj is None and len(mesh_obj.data.vertices) >= 50:
        mw = mesh_obj.matrix_world
        pts = [mw @ v.co for v in mesh_obj.data.vertices]
        xs = [p.x for p in pts]
        ys = [p.y for p in pts]
        zs = [p.z for p in pts]
        x_sp = max(xs) - min(xs)
        y_sp = max(ys) - min(ys)
        z_sp = max(zs) - min(zs)
        if y_sp > 1.45 * max(x_sp, 1e-4) and z_sp > 0.55 * y_sp:
            z_top = max(zs)
            head_xs = [p.x for p in pts if p.z >= z_top - 0.25 * z_sp]
            if len(head_xs) >= 20:
                xq05 = float(np.percentile(head_xs, 5))
                xq95 = float(np.percentile(head_xs, 95))
                x_mid = 0.5 * (xq05 + xq95)
                n_pos = sum(1 for x in head_xs if x > x_mid)
                n_neg = len(head_xs) - n_pos
                if n_pos >= n_neg:
                    orig_axis = "+X"
                    rot_z = -0.5 * math.pi
                else:
                    orig_axis = "-X"
                    rot_z = +0.5 * math.pi

    if abs(rot_z) > 1e-6:
        root = arm_obj if arm_obj is not None else mesh_obj
        while root.parent is not None:
            root = root.parent
        root.matrix_world = Matrix.Rotation(rot_z, 4, "Z") @ root.matrix_world
        bpy.context.view_layer.update()
        return {
            "aligned": True,
            "original_axis": orig_axis,
            "yaw_deg": round(math.degrees(rot_z), 1),
            "rotated_object": root.name,
        }

    return {"aligned": False, "original_axis": None, "yaw_deg": 0.0, "rotated_object": None}


def _find_connected_components(bm: bmesh.types.BMesh) -> List[Set[int]]:
    visited: Set[int] = set()
    comps: List[Set[int]] = []
    for v in bm.verts:
        if v.index in visited:
            continue
        stack = [v]
        visited.add(v.index)
        comp: Set[int] = set()
        while stack:
            cur = stack.pop()
            comp.add(cur.index)
            for e in cur.link_edges:
                o = e.other_vert(cur)
                if o.index not in visited:
                    visited.add(o.index)
                    stack.append(o)
        comps.append(comp)
    comps.sort(key=len, reverse=True)
    return comps


def _find_boundary_loops(bm: bmesh.types.BMesh) -> List[Set[int]]:
    visited_e: Set[int] = set()
    loops: List[Set[int]] = []
    for e in bm.edges:
        if not e.is_boundary or e.index in visited_e:
            continue
        stack = [e]
        visited_e.add(e.index)
        verts: Set[int] = set()
        while stack:
            ce = stack.pop()
            for v in ce.verts:
                verts.add(v.index)
                for ne in v.link_edges:
                    if ne.is_boundary and ne.index not in visited_e:
                        visited_e.add(ne.index)
                        stack.append(ne)
        loops.append(verts)
    return loops


def _sample_face_skin_rgb(
    mesh_obj: bpy.types.Object,
    bm: bmesh.types.BMesh,
    world_coords: List[Vector],
    nmat: Matrix,
    center_x: float,
    mouth_z: float,
    eye_z: float,
    face_h: float,
    head_w: float,
    forward_sign: float,
) -> Tuple[List[float], str]:
    """Sample median cheek/nose-bridge skin color strictly in the hair-free cheek zone."""
    default_rgb = [0.78, 0.60, 0.52]

    mat = mesh_obj.active_material
    if mat is None and mesh_obj.data.materials:
        mat = mesh_obj.data.materials[0]
    if mat is None or not mat.node_tree:
        return default_rgb, "#c79985"

    img = None
    bsdf = None
    for node in mat.node_tree.nodes:
        if node.type == "BSDF_PRINCIPLED":
            bsdf = node
            break
    if bsdf is not None:
        base_in = bsdf.inputs[0]
        if base_in.is_linked:
            src = base_in.links[0].from_node
            if src.type == "TEX_IMAGE" and src.image:
                img = src.image
    if img is None:
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image:
                nm = (node.image.name + " " + node.image.filepath).lower()
                if not any(k in nm for k in ("normal", "rough", "metal", "bump", "ao")):
                    img = node.image
                    break

    uv_layer = bm.loops.layers.uv.active
    if img is None or uv_layer is None:
        if bsdf is not None:
            col = list(bsdf.inputs[0].default_value)[:3]
            return _linear_to_srgb_and_hex(col)
        return default_rgb, "#c79985"

    w, h = img.size[0], img.size[1]
    if w <= 0 or h <= 0:
        return default_rgb, "#c79985"

    # Strictly sample hair-free CHEEK band: vertically between mouth_z and just below eyes!
    z_lo = mouth_z + 0.02 * face_h
    z_hi = eye_z - 0.10 * face_h
    if z_hi <= z_lo:
        z_lo = mouth_z - 0.04 * face_h
        z_hi = eye_z - 0.04 * face_h

    uv_samples: List[Tuple[float, float]] = []
    for f in bm.faces:
        c = sum((world_coords[v.index] for v in f.verts), Vector()) / len(f.verts)
        if not (z_lo <= c.z <= z_hi):
            continue
        dx = abs(c.x - center_x)
        # Cheeks & nose bridge (stay inside face width, well away from side hair/ears)
        if dx > 0.34 * head_w:
            continue
        # World-space forward normal check!
        wn = (nmat @ f.normal).normalized()
        if wn.y * forward_sign < 0.62:
            continue
        for loop in f.loops:
            uv = loop[uv_layer].uv
            uv_samples.append((float(uv.x) % 1.0, float(uv.y) % 1.0))

    if not uv_samples:
        return default_rgb, "#c79985"

    try:
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        px = px.reshape((h, w, 4))
        uvs = np.asarray(uv_samples, dtype=np.float32)
        xs = np.clip((uvs[:, 0] * (w - 1)).astype(np.int32), 0, w - 1)
        ys = np.clip((uvs[:, 1] * (h - 1)).astype(np.int32), 0, h - 1)
        cols = px[ys, xs, :3]
        lum = cols.mean(axis=1)
        # Reject dark shadows / stray hair tips
        valid = cols[lum > 0.14]
        if len(valid) < 10:
            valid = cols
        med = np.median(valid, axis=0)
        srgb = [round(float(np.clip(c, 0.0, 1.0)), 4) for c in med]
        hex_col = "#{:02x}{:02x}{:02x}".format(
            int(srgb[0] * 255), int(srgb[1] * 255), int(srgb[2] * 255)
        )
        return srgb, hex_col
    except Exception:
        return default_rgb, "#c79985"


def _linear_to_srgb_and_hex(lin: List[float]) -> Tuple[List[float], str]:
    def c2s(c: float) -> float:
        c = max(0.0, min(1.0, float(c)))
        return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055

    srgb = [round(c2s(v), 4) for v in lin[:3]]
    hx = "#{:02x}{:02x}{:02x}".format(
        int(srgb[0] * 255), int(srgb[1] * 255), int(srgb[2] * 255)
    )
    return srgb, hx


def _sample_eye_iris_rgb(
    mesh_obj: bpy.types.Object,
    bm: bmesh.types.BMesh,
    world_coords: List[Vector],
    eye_islands: Dict[str, Dict[str, Any]],
    forward_sign: float,
    stylized: bool = False,
) -> Tuple[Optional[List[float]], Optional[str], Optional[float],
           Optional[List[float]], Optional[float]]:
    """Sample authentic iris colour, pupil fraction and iris/sclera paint of island eyes.

    Returns (iris_srgb, iris_hex, pupil_ratio, sclera_srgb, iris_diameter_ratio)."""
    if not eye_islands:
        return None, None, None, None, None

    mat = mesh_obj.active_material
    if mat is None and mesh_obj.data.materials:
        mat = mesh_obj.data.materials[0]
    if mat is None or not mat.node_tree:
        return None, None, None, None, None

    img = None
    for node in mat.node_tree.nodes:
        if node.type == "BSDF_PRINCIPLED" and node.inputs[0].is_linked:
            src = node.inputs[0].links[0].from_node
            if src.type == "TEX_IMAGE" and src.image:
                img = src.image
                break
    if img is None:
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image:
                nm = (node.image.name + " " + node.image.filepath).lower()
                if not any(k in nm for k in ("normal", "rough", "metal", "bump", "ao")):
                    img = node.image
                    break
    uv_layer = bm.loops.layers.uv.active
    if img is None or uv_layer is None or img.size[0] <= 0 or img.size[1] <= 0:
        return None, None, None, None, None

    # Collect UV loops on the front hemisphere of detected eye islands
    eye_vids: Set[int] = set()
    for isl in eye_islands.values():
        ctr = isl["center"]
        for vi in isl["verts"]:
            if (world_coords[vi].y - ctr.y) * forward_sign > -0.10 * isl["radius"]:
                eye_vids.add(vi)
    if len(eye_vids) < 10:
        return None, None, None, None, None

    isl_faces = [f for f in bm.faces if all(v.index in eye_vids for v in f.verts)]
    uv_samples: List[Tuple[float, float]] = []
    for f in isl_faces:
        for loop in f.loops:
            uv = loop[uv_layer].uv
            uv_samples.append((float(uv.x) % 1.0, float(uv.y) % 1.0))
    if len(uv_samples) < 12:
        return None, None, None, None, None

    try:
        w, h = img.size[0], img.size[1]
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        px = px.reshape((h, w, 4))
        uvs = np.asarray(uv_samples, dtype=np.float32)
        xs = np.clip((uvs[:, 0] * (w - 1)).astype(np.int32), 0, w - 1)
        ys = np.clip((uvs[:, 1] * (h - 1)).astype(np.int32), 0, h - 1)
        cols = px[ys, xs, :3]
        lum = cols.mean(axis=1)
        sat = cols.max(axis=1) - cols.min(axis=1)
        # Filter out pitch-black pupil (lum < 0.08) and bright neutral-white sclera (lum > 0.78 & sat < 0.12)
        pupil_mask = lum < 0.11
        iris_mask = (lum >= 0.08) & ~((lum > 0.78) & (sat < 0.12))
        iris_cols = cols[iris_mask]
        if len(iris_cols) < 6:
            return None, None, None, None, None
        # Prefer colorful/mid-tone iris pixels over near-white border fade
        rich_mask = (iris_cols.max(axis=1) - iris_cols.min(axis=1)) > 0.06
        if rich_mask.sum() >= 6:
            iris_cols = iris_cols[rich_mask]
        med = np.median(iris_cols, axis=0)
        srgb = [round(float(np.clip(c, 0.0, 1.0)), 4) for c in med]
        hex_col = "#{:02x}{:02x}{:02x}".format(
            int(srgb[0] * 255), int(srgb[1] * 255), int(srgb[2] * 255)
        )
        # Estimate pupil-to-iris ratio when a large dark pupil is visible (e.g. Nailong!)
        n_pupil = int(pupil_mask.sum())
        n_iris = int(iris_mask.sum())
        pupil_hint = None
        if n_pupil >= 3 and (n_pupil + n_iris) >= 10:
            area_frac = n_pupil / float(n_pupil + n_iris)
            pupil_hint = round(max(0.28, min(0.56, math.sqrt(max(0.08, area_frac)))), 3)

        sclera_srgb = None
        iris_hint = None
        if stylized and len(isl_faces) >= 8:
            # Rasterize ONLY the eyeball islands from the front and measure the paint
            # exactly as it appears on the original model: pupil share of the iris disc,
            # how much of the visible eyeball the iris covers, and the outer ring colour
            # (mascot "sclera" is pale iris paint, not white).
            from . import face_projection as fp
            coords_np = np.array([[c.x, c.y, c.z] for c in world_coords], dtype=np.float64)
            tris = np.array([[v.index for v in f.verts] for f in isl_faces], dtype=np.int64)
            tuvs = np.array([[[loop[uv_layer].uv.x % 1.0, loop[uv_layer].uv.y % 1.0]
                              for loop in f.loops] for f in isl_faces], dtype=np.float64)
            sel = np.unique(tris)
            pts = coords_np[sel]
            x0_f, x1_f = float(pts[:, 0].min()), float(pts[:, 0].max())
            z0_f, z1_f = float(pts[:, 2].min()), float(pts[:, 2].max())
            if x1_f > x0_f and z1_f > z0_f:
                ras = fp.rasterize_front(
                    coords_np, tris, tuvs, px[..., :3], forward_sign,
                    (x0_f, x1_f, z0_f, z1_f),
                    pixel_size=max((x1_f - x0_f) / 170.0, 1e-5), max_pixels=240)
                fim = fp.FrontImage(ras)
                rgbf = fim.rgb
                fin = np.isfinite(rgbf).all(-1) if rgbf is not None else None
                if fin is not None and int(fin.sum()) >= 60:
                    cc = rgbf[fin].astype(np.float64)
                    ll = fp.luminance(cc)
                    ss = cc.max(1) - cc.min(1)
                    n_vis = len(cc)
                    pup = ll < 0.15
                    pale = (~pup) & (ss <= 0.10) & (ll > 0.42)
                    disc = ~pale
                    if int(pup.sum()) >= max(8, int(0.02 * n_vis)) and int(disc.sum()) > 0:
                        frac = float(pup.sum()) / float(disc.sum())
                        pupil_hint = round(max(0.24, min(0.60, math.sqrt(frac) * 1.06)), 3)
                        iris_hint = round(max(0.30, min(0.72,
                                              math.sqrt(float(disc.sum()) / float(n_vis)))), 3)
                        if int(pale.sum()) >= max(8, int(0.03 * n_vis)):
                            sclera_srgb = np.median(cc[pale], axis=0)
                        else:
                            base = np.median(cc[pup | (ss > 0.06)], axis=0)
                            sclera_srgb = np.clip(base * 1.12 + 0.02, 0.0, 1.0)
        sclera_out = None
        if sclera_srgb is not None:
            sclera_out = [round(float(np.clip(c, 0.0, 1.0)), 4) for c in sclera_srgb]
        return srgb, hex_col, pupil_hint, sclera_out, iris_hint
    except Exception:
        return None, None, None, None, None


def _detect_symmetric_eye_islands(
    comps: List[Set[int]],
    bm: bmesh.types.BMesh,
    world_coords: List[Vector],
    center_x: float,
    z_head_lo: float,
    z_top: float,
    head_w: float,
    head_d: float,
    y_mid_h: float,
    forward_sign: float,
) -> Dict[str, Dict[str, Any]]:
    """Detect symmetric L/R separate eyeball islands (supports both realistic small eyes
    and large Pixar/cartoon hemisphere eye-dishes like ip角色男.glb's 133-vert eyes!)."""
    raw_h = max(z_top - z_head_lo, 1e-4)
    cands: List[Dict[str, Any]] = []
    for comp in comps[1:]:
        if not (12 <= len(comp) <= 1500):
            continue
        cs = [world_coords[vi] for vi in comp]
        ctr = sum(cs, Vector()) / len(cs)
        if not (z_head_lo + 0.18 * raw_h <= ctr.z <= z_top - 0.15 * raw_h):
            continue
        # Must sit on the front half of the head!
        if (ctr.y - y_mid_h) * forward_sign <= 0.0:
            continue
        dx = ctr.x - center_x
        if abs(dx) < 0.05 * head_w or abs(dx) > 0.44 * head_w:
            continue
        x_sp = max(c.x for c in cs) - min(c.x for c in cs)
        z_sp = max(c.z for c in cs) - min(c.z for c in cs)
        y_sp = max(c.y for c in cs) - min(c.y for c in cs)
        # Eyeballs are roughly circular in front projection (aspect 0.55..1.75),
        # unlike thin horizontal eyebrows (whose x_sp / z_sp > 2.1) or flat whiskers!
        aspect = x_sp / max(z_sp, 1e-6)
        if not (0.55 <= aspect <= 1.75):
            continue
        rad = 0.25 * (x_sp + z_sp)
        if not (0.03 * head_w <= rad <= 0.34 * head_w):
            continue
        # 3.2.0: reject flat hair strands, lash cards and leftover UV patches. A genuine
        # eyeball island is a dome/sphere: it has real depth and fits a sphere closely.
        if y_sp < 0.18 * rad:
            continue
        try:
            s_ctr, s_rad = _fit_sphere_lsq(cs)
            resid = math.sqrt(sum(((c - s_ctr).length - s_rad) ** 2 for c in cs) / len(cs))
        except Exception:
            continue
        if not (0.45 * rad <= s_rad <= 2.6 * rad) or resid > 0.16 * s_rad:
            continue
        # Check front pole & back boundary loop
        front_pt = max(cs, key=lambda p: p.y * forward_sign)
        b_verts = [vi for vi in comp if bm.verts[vi].is_boundary]
        cands.append({
            "side": "L" if dx > 0 else "R",
            "verts": sorted(comp),
            "center": ctr,
            "front_pt": front_pt,
            "radius": rad,
            "x_sp": x_sp,
            "z_sp": z_sp,
            "y_sp": y_sp,
            "boundary_count": len(b_verts),
            "abs_dx": abs(dx),
        })

    # Prefer symmetric L/R pair with matching size, Z, and |dx|!
    lefts = [c for c in cands if c["side"] == "L"]
    rights = [c for c in cands if c["side"] == "R"]
    best_pair = None
    best_score = 1e9
    for l in lefts:
        for r in rights:
            dz = abs(l["center"].z - r["center"].z) / raw_h
            ddx = abs(l["abs_dx"] - r["abs_dx"]) / head_w
            dr = abs(l["radius"] - r["radius"]) / max(l["radius"], r["radius"], 1e-5)
            dv = abs(len(l["verts"]) - len(r["verts"])) / max(len(l["verts"]), len(r["verts"]), 1)
            if dz < 0.08 and ddx < 0.12 and dr < 0.25:
                score = dz * 3.0 + ddx * 2.0 + dr * 2.0 + dv
                if score < best_score:
                    best_score = score
                    best_pair = (l, r)

    result: Dict[str, Dict[str, Any]] = {}
    if best_pair is not None:
        result["L"], result["R"] = best_pair
    else:
        # Single detached eyeball (e.g. Thanos where Left eye is detached and Right eye is welded!)
        for side_list, s in ((lefts, "L"), (rights, "R")):
            if side_list:
                # Pick most spherical / highest boundary loop count
                result[s] = max(side_list, key=lambda c: (1 if c["boundary_count"] >= 8 else 0, len(c["verts"])))
    return result


def _detect_symmetric_eyelid_openings(
    boundary_loops: List[Set[int]],
    main_head_comp: Set[int],
    world_coords: List[Vector],
    center_x: float,
    z_head_lo: float,
    z_top: float,
    head_w: float,
    y_mid_h: float,
    forward_sign: float,
) -> Dict[str, Dict[str, Any]]:
    """Detect symmetric open eyelid aperture loops on main_head_comp (like Boy's 48-vert or ipme's 10-vert loops!)."""
    raw_h = max(z_top - z_head_lo, 1e-4)
    cands = []
    for lv in boundary_loops:
        if not (8 <= len(lv) <= 120):
            continue
        if not (lv & main_head_comp):
            continue
        cs = [world_coords[vi] for vi in lv]
        ctr = sum(cs, Vector()) / len(cs)
        if not (z_head_lo + 0.18 * raw_h <= ctr.z <= z_top - 0.18 * raw_h):
            continue
        if (ctr.y - y_mid_h) * forward_sign <= 0.0:
            continue
        dx = ctr.x - center_x
        if not (0.06 * head_w < abs(dx) < 0.42 * head_w):
            continue
        x_sp = max(c.x for c in cs) - min(c.x for c in cs)
        z_sp = max(c.z for c in cs) - min(c.z for c in cs)
        aspect = x_sp / max(z_sp, 1e-6)
        # Eyelid openings are oval (width/height between 0.7 and 2.8)
        if not (0.7 <= aspect <= 2.8):
            continue
        if not (0.045 * head_w <= x_sp <= 0.36 * head_w):
            continue
        cands.append({
            "side": "L" if dx > 0 else "R",
            "verts": sorted(lv),
            "center": ctr,
            "x_min": min(c.x for c in cs),
            "x_max": max(c.x for c in cs),
            "y_front": max(cs, key=lambda p: p.y * forward_sign).y,
            "z_min": min(c.z for c in cs),
            "z_max": max(c.z for c in cs),
            "x_sp": x_sp,
            "z_sp": z_sp,
            "abs_dx": abs(dx),
        })

    lefts = [c for c in cands if c["side"] == "L"]
    rights = [c for c in cands if c["side"] == "R"]
    best_pair = None
    best_score = 1e9
    for l in lefts:
        for r in rights:
            dz = abs(l["center"].z - r["center"].z) / raw_h
            ddx = abs(l["abs_dx"] - r["abs_dx"]) / head_w
            dxw = abs(l["x_sp"] - r["x_sp"]) / max(l["x_sp"], r["x_sp"], 1e-5)
            if dz < 0.06 and ddx < 0.10 and dxw < 0.25:
                # Prefer loops closer to eye aperture (higher aspect ratio & lower than eyebrows)
                score = dz * 3.0 + ddx * 2.0 + dxw * 2.0
                if score < best_score:
                    best_score = score
                    best_pair = (l, r)

    if best_pair is not None:
        return {"L": best_pair[0], "R": best_pair[1]}
    return {}


def _detect_painted_mouth_seam(
    mesh_obj: bpy.types.Object,
    bm: bmesh.types.BMesh,
    mw: Matrix,
    center_x: float,
    head_w: float,
    head_h: float,
    head_d: float,
    eye_sep: float,
    lip_z_lo: float,
    lip_z_hi: float,
    front_lip_max_fwd: float,
    forward_sign: float,
) -> Optional[Dict[str, Any]]:
    """Detect the exact painted dark lip-parting curve on a sealed textured face via double-sided
    vertical luminance valley raycasting (requires brighter upper lip above AND brighter lower lip
    below, automatically rejecting nostril shadows, chin shadows, beards, and uniform skin!)."""
    tex_pack = _load_main_albedo_pixels(mesh_obj)
    uv_layer = bm.loops.layers.uv.active
    if tex_pack is None or uv_layer is None or len(bm.faces) < 10:
        return None

    arr, tw, th = tex_pack
    bm.faces.ensure_lookup_table()
    bvh = BVHTree.FromBMesh(bm)
    mw_inv = mw.inverted()
    dir_l = (mw_inv.to_3x3() @ Vector((0.0, -forward_sign, 0.0))).normalized()
    ray_origin_y = (front_lip_max_fwd + max(0.08, 0.5 * head_d)) * forward_sign

    def _ray_sample_lum(x_w: float, z_w: float) -> Optional[Tuple[float, float]]:
        orig_l = mw_inv @ Vector((x_w, ray_origin_y, z_w))
        loc_l, _norm_l, fidx, _dist = bvh.ray_cast(orig_l, dir_l)
        if loc_l is None:
            return None
        pw = mw @ loc_l
        pf = pw.y * forward_sign
        if pf < front_lip_max_fwd - 0.18 * head_d:
            return None
        f = bm.faces[fidx]
        v_cos = [v.co for v in f.verts]
        v_uvs = [lp[uv_layer].uv for lp in f.loops]
        uv_hit = v_uvs[0]
        for ti in range(1, len(v_cos) - 1):
            a, b, c = v_cos[0], v_cos[ti], v_cos[ti + 1]
            v0, v1, v2 = b - a, c - a, loc_l - a
            d00, d01, d11 = v0.dot(v0), v0.dot(v1), v1.dot(v1)
            d20, d21 = v2.dot(v0), v2.dot(v1)
            denom = d00 * d11 - d01 * d01
            if abs(denom) > 1e-12:
                vb = (d11 * d20 - d01 * d21) / denom
                vc = (d00 * d21 - d01 * d20) / denom
                va = 1.0 - vb - vc
                if va >= -0.05 and vb >= -0.05 and vc >= -0.05:
                    uv_hit = v_uvs[0] * va + v_uvs[ti] * vb + v_uvs[ti + 1] * vc
                    break
        px = int(max(0, min(tw - 1, round((uv_hit.x % 1.0) * (tw - 1)))))
        py = int(max(0, min(th - 1, round((uv_hit.y % 1.0) * (th - 1)))))
        rgb = arr[py, px]
        lum = 0.299 * float(rgb[0]) + 0.587 * float(rgb[1]) + 0.114 * float(rgb[2])
        return lum, pf

    scan_hw = min(0.28 * head_w, max(0.022, 0.68 * eye_sep))
    n_cols = 27
    xs = [center_x - scan_hw + (2.0 * scan_hw) * (i / float(n_cols - 1)) for i in range(n_cols)]

    z_span = max(lip_z_hi - lip_z_lo, 0.008)
    z_step = max(0.0004, min(0.0008, z_span / 24.0))
    n_z = max(14, min(42, int(round(z_span / z_step)) + 1))
    zs = [lip_z_lo + z_span * (k / float(n_z - 1)) for k in range(n_z)]

    band_lo = max(0.0020, 0.013 * head_h)
    band_hi = max(0.0055, 0.036 * head_h)

    col_best: List[Optional[Tuple[float, float, float]]] = []  # (x, best_z, min_side_drop)
    for x_w in xs:
        samples: List[Tuple[float, float]] = []
        for z_w in zs:
            res = _ray_sample_lum(x_w, z_w)
            if res is not None:
                samples.append((z_w, res[0]))
        if len(samples) < 6:
            col_best.append(None)
            continue
        best_score = -1e9
        best_rec = None
        for z_w, lum in samples:
            above = [l2 for z2, l2 in samples if band_lo <= (z2 - z_w) <= band_hi]
            below = [l2 for z2, l2 in samples if band_lo <= (z_w - z2) <= band_hi]
            if not above or not below:
                continue
            drop_above = (sum(above) / len(above)) - lum
            drop_below = (sum(below) / len(below)) - lum
            min_drop = min(drop_above, drop_below)
            score = min_drop + 0.15 * max(drop_above, drop_below) - 0.05 * lum
            if score > best_score:
                best_score = score
                best_rec = (x_w, z_w, min_drop)
        col_best.append(best_rec)

    mid_idx = n_cols // 2
    central_hits = [
        rec for rec in col_best
        if rec is not None and abs(rec[0] - center_x) <= max(0.006, 0.22 * eye_sep) and rec[2] >= 0.065
    ]
    if len(central_hits) < 3:
        return None

    center_z = float(np.median([r[1] for r in central_hits]))
    z_mad = float(np.median([abs(r[1] - center_z) for r in central_hits]))
    if z_mad > max(0.0030, 0.022 * head_h):
        return None
    peak_drop = float(np.median([r[2] for r in central_hits]))
    corner_thresh = max(0.045, 0.24 * peak_drop)
    z_jump_max = max(0.0035, 0.024 * head_h)

    # Trace contiguous dark lip seam outward from center toward right (-X) and left (+X) corners
    def _trace(step: int) -> List[Tuple[float, float]]:
        pts: List[Tuple[float, float]] = []
        ref_z = center_z
        gap = 0
        idx = mid_idx + step
        while 0 <= idx < n_cols:
            rec = col_best[idx]
            if rec is not None and rec[2] >= corner_thresh and abs(rec[1] - ref_z) <= z_jump_max:
                pts.append((rec[0], rec[1]))
                ref_z = 0.65 * ref_z + 0.35 * rec[1]
                gap = 0
            else:
                gap += 1
                if gap > 1:
                    break
            idx += step
        return pts

    right_pts = list(reversed(_trace(-1)))
    left_pts = _trace(+1)
    mid_rec = col_best[mid_idx]
    mid_pt = [(mid_rec[0], mid_rec[1])] if (mid_rec is not None and abs(mid_rec[1] - center_z) <= z_jump_max) else [(center_x, center_z)]
    curve = right_pts + mid_pt + left_pts
    if len(curve) < 5:
        return None

    # Slight corner taper (+1.2mm past last strong column) to reach full painted commissure crease
    # without over-slicing into pale cheek skin!
    col_step = (2.0 * scan_hw) / float(n_cols - 1)
    corner_ext = min(0.0014, 0.55 * col_step)
    x_r = curve[0][0] - corner_ext
    x_l = curve[-1][0] + corner_ext
    seam_w = x_l - x_r
    if not (0.45 * eye_sep <= seam_w <= 1.38 * eye_sep):
        return None

    # 2 passes of light Z-smoothing along the painted curve to remove 0.5mm raycast quantization steps
    sm_curve = [(x_r, curve[0][1])] + list(curve) + [(x_l, curve[-1][1])]
    for _ in range(2):
        nxt = [sm_curve[0]]
        for k in range(1, len(sm_curve) - 1):
            nxt.append((sm_curve[k][0], 0.25 * sm_curve[k - 1][1] + 0.50 * sm_curve[k][1] + 0.25 * sm_curve[k + 1][1]))
        nxt.append(sm_curve[-1])
        sm_curve = nxt

    return {
        "center_z": round(center_z, 5),
        "x_min": round(x_r, 5),
        "x_max": round(x_l, 5),
        "curve": [[round(px, 5), round(pz, 5)] for px, pz in sm_curve],
        "peak_drop": round(peak_drop, 4),
    }


def _detect_painted_features(
    mesh_obj: bpy.types.Object,
    bm: bmesh.types.BMesh,
    world_coords: List[Vector],
    main_head_comp: Set[int],
    center_x: float,
    z_head_lo: float,
    z_top: float,
    head_w: float,
    forward_sign: float,
) -> Dict[str, Any]:
    """3.2.0: rasterize the skin shell from the front with its albedo and find painted eyes.

    Returns {} when the model has no usable albedo/UVs. The FrontImage is kept in the
    returned dict (key "image") for the later mouth and depth queries; it is not stored
    in the JSON report.
    """
    from . import face_projection as fp
    tex_pack = _load_main_albedo_pixels(mesh_obj)
    uv_layer = bm.loops.layers.uv.active
    if tex_pack is None or uv_layer is None or not main_head_comp:
        return {}
    arr, tw, th = tex_pack
    tris: List[Tuple[int, int, int]] = []
    tuvs: List[List[Tuple[float, float]]] = []
    for f in bm.faces:
        vs = f.verts
        if world_coords[vs[0].index].z < z_head_lo - 0.02 * (z_top - z_head_lo):
            continue
        if not all(v.index in main_head_comp for v in vs):
            continue
        loops = f.loops
        for k in range(1, len(vs) - 1):
            tris.append((vs[0].index, vs[k].index, vs[k + 1].index))
            tuvs.append([tuple(loops[0][uv_layer].uv), tuple(loops[k][uv_layer].uv), tuple(loops[k + 1][uv_layer].uv)])
    if len(tris) < 50:
        return {}
    coords = np.array([tuple(c) for c in world_coords], dtype=np.float64)
    H = max(z_top - z_head_lo, 1e-4)
    win = (center_x - 0.75 * head_w, center_x + 0.75 * head_w, z_head_lo, z_top)
    eye_search = (center_x - 0.5 * head_w, center_x + 0.5 * head_w,
                  z_head_lo + 0.28 * H, z_top - 0.10 * H)
    skin_region = (center_x - 0.25 * head_w, center_x + 0.25 * head_w,
                   z_head_lo + 0.22 * H, z_head_lo + 0.58 * H)

    def _layer(exclude=None):
        ras = fp.rasterize_front(coords, np.array(tris), np.array(tuvs), arr, forward_sign, win,
                                 pixel_size=max(head_w / 420.0, 1e-5), max_pixels=720,
                                 exclude_tris=exclude)
        img = fp.FrontImage(ras)
        skin = fp.estimate_skin_rgb(img, skin_region)
        eyes = fp.detect_painted_eyes(img, skin, center_x, eye_search) if skin is not None else {}
        return {"image": img, "skin": skin, "eyes": eyes}

    # Layer 1 is the nearest surface. Accessories (caps, helmets) and bangs occlude the
    # face in a straight-ahead projection, and closed shells hide it behind several
    # surfaces (outer + inner wall). Peel the winning triangles layer by layer; pick the
    # layer that shows painted eyes, else the brightest face-like skin layer.
    layers: List[Dict[str, Any]] = []
    exclude: Set[int] = set()
    base_valid = None
    base_lum = 0.5
    chosen = None
    chosen_no = 0
    best_conf = 0.0
    for idx in range(1, 7):
        lay = _layer(exclude=exclude if exclude else None)
        img = lay["image"]
        if lay["skin"] is None:
            lum_lay = 0.0
        else:
            try:
                lum_lay = float(fp.luminance(np.asarray(lay["skin"])[None])[0])
            except Exception:
                lum_lay = 0.0
        valid = img.tri >= 0
        if idx == 1:
            base_valid = valid
            base_lum = lum_lay
        cov = (float((valid & base_valid).sum()) / max(1, int(base_valid.sum()))
               if base_valid is not None else 1.0)
        lay["_lum"] = lum_lay
        lay["_cov"] = cov
        layers.append(lay)
        conf = float((lay["eyes"] or {}).get("confidence", 0.0))
        # A hair/underside layer can produce spurious eye-like blobs; require the layer
        # to be plausibly face-lit relative to the first pass.
        if conf > best_conf + 1e-9 and lum_lay >= 0.45 * max(base_lum, 1e-6):
            best_conf = conf
            chosen = lay
            chosen_no = idx
        if conf >= 0.45:
            break
        hit = img.tri[img.tri >= 0]
        won = np.unique(img.tri_map[hit]).tolist() if img.tri_map is not None else np.unique(hit).tolist()
        if not won:
            break
        exclude = exclude | set(won)
    if not layers:
        return {}
    if chosen is None:
        chosen = layers[0]
        chosen_no = 1
        for idx, lay in enumerate(layers[1:], start=2):
            if lay["_cov"] > 0.25 and lay["_lum"] > max(1.18 * base_lum, 1e-6) and lay["_lum"] > chosen["_lum"]:
                chosen = lay
                chosen_no = idx
    chosen["layer"] = chosen_no
    return chosen


def _painted_eye_entry(painted: Dict[str, Any], side: str, center_x: float, head_w: float,
                       forward_sign: float) -> Optional[Dict[str, Any]]:
    """Build an eyes_info entry for a sealed eye painted on the skin (realistic AI models)."""
    from . import face_projection as fp
    ap = (painted.get("eyes") or {}).get(side)
    img = painted.get("image")
    if not ap or img is None:
        return None
    width = float(ap["width"])
    if width <= 0:
        return None
    lat = 1.0 if side == "L" else -1.0
    iris = ap.get("iris") or {}
    # Anatomical globe: palpebral fissure ~2.4x the globe radius (24 mm globe / 30 mm fissure).
    # 3.2.4: the globe must FILL the painted fissure (real eyelids wrap the globe so sclera
    # reaches both canthi). Globe diameter ~0.96 x fissure width; the eye repair then wraps
    # the flat AI eyelids back onto the globe instead of exposing the corners.
    height = float(ap.get("height", 0.0))
    ap_cx = 0.5 * (float(ap["x_min"]) + float(ap["x_max"]))
    ap_cz = 0.5 * (float(ap["z_min"]) + float(ap["z_max"]))
    cz = float(iris.get("center_z", ap_cz)) if iris else ap_cz
    cz = 0.6 * cz + 0.4 * ap_cz
    cx = ap_cx
    tall = height >= 0.85 * width
    if tall:
        # Round mascot eyes are painted on a strongly curved skull; a globe that reaches
        # the canthi pokes through the temples and the lid wrap tears. Keep the whole
        # globe silhouette inside the painted contour so it can never pierce the skin.
        min_lat = min(math.hypot(float(x) - cx, float(z) - cz) for x, z in ap["contour"])
        r = 0.96 * min_lat
    else:
        r = max(0.48 * width, 0.60 * height)
    r = max(0.040 * head_w, min(0.16 * head_w, r))
    contour3 = []
    for x, z in ap["contour"]:
        d = img.depth_at(x, z, 1)
        if d is None:
            continue
        contour3.append([x, d * forward_sign, z])
    if len(contour3) < 8:
        return None
    poly = [(p[0], p[2]) for p in contour3]
    r0, r1 = img.clip_rows(float(ap["z_min"]), float(ap["z_max"]))
    c0, c1 = img.clip_cols(float(ap["x_min"]), float(ap["x_max"]))
    gx, gz = np.meshgrid(img.x(np.arange(c0, c1)), img.z(np.arange(r0, r1)))
    inside = fp.point_in_polygon(gx, gz, poly)
    dsub = img.depth[r0:r1, c0:c1]
    dvals = dsub[inside & np.isfinite(dsub)]
    interior_front = float(np.percentile(dvals, 90)) if dvals.size else None
    rim_front = float(np.median([p[1] * forward_sign for p in contour3]))
    # Cornea apex at the painted eye surface (never more than ~0.35 r in front of the lid
    # margins): the lids are wrapped onto this globe afterwards.
    apex = interior_front if interior_front is not None else rim_front + 0.25 * r
    # A painted eye is a dome on the skin. Realistic slit eyes keep the cornea just behind
    # the margin plane (the lids wrap onto the globe); tall mascot eyes use a globe-matched
    # circular opening and may fill the original painted dome exactly.
    if not tall:
        apex = min(apex, rim_front + 0.35 * r)
    c_fwd = apex - 0.98 * r
    ctr = np.array([cx, c_fwd * forward_sign, cz])
    fit = {"apex_fwd": apex, "rim_front": rim_front}
    fwds = [p[1] * forward_sign for p in contour3]
    iris_d = float(iris.get("diameter", 0.0)) if iris else 0.0
    iris_top = 0.73 if tall else 0.62
    iris_ratio = max(0.30, min(iris_top, 0.5 * iris_d / r)) if iris_d > 0 else 0.48
    # Tall mascot openings: a sphere cannot fill the painted oval (it would reach the
    # temples), and cutting the whole oval leaves a wide exposed socket collar. Cut a
    # circular opening matched to the globe instead; the remaining paint reads as the
    # painted eyelid/eye rim of the original design.
    cut_contour = None
    if tall:
        pts = []
        for k in range(28):
            ang = 2.0 * math.pi * k / 28.0
            x = cx + 1.02 * r * math.cos(ang)
            z = cz + 1.02 * r * math.sin(ang)
            d = img.depth_at(x, z, 1)
            if d is None:
                continue
            pts.append([round(x, 5), round(d * forward_sign, 5), round(z, 5)])
        if len(pts) >= 12:
            cut_contour = pts
    return {
        "mode": "painted_sealed",
        "welded_to_main": True,
        "has_open_eyelid_loop": False,
        "has_recessed_eyelid_socket": False,
        "center": _v3(Vector((float(ctr[0]), float(ctr[1]), float(ctr[2])))),
        "back_rim_center": _v3(Vector((float(ctr[0]), float(ctr[1]), float(ctr[2])))),
        "radius": round(float(r), 5),
        "suggested_iris_ratio": round(float(iris_ratio), 4),
        "back_loop_count": 0,
        "eyelid_aperture": {
            "x_min": round(float(ap["x_min"]), 5),
            "x_max": round(float(ap["x_max"]), 5),
            "z_min": round(float(ap["z_min"]), 5),
            "z_max": round(float(ap["z_max"]), 5),
            "y_front": round(max(fwds) * forward_sign, 5),
        },
        "painted_aperture": {
            "contour": [[round(p[0], 5), round(p[1], 5), round(p[2], 5)] for p in contour3],
            "medial_canthus": [round(v, 5) for v in ap["medial_canthus"]],
            "lateral_canthus": [round(v, 5) for v in ap["lateral_canthus"]],
            "width": round(width, 5),
            "height": round(float(ap["height"]), 5),
            "interior_front": round(interior_front * forward_sign, 5) if interior_front is not None else None,
            "iris": iris or None,
            "sclera_rgb": ap.get("sclera_rgb"),
            "tall": bool(tall),
            "cut_contour": cut_contour,
            "fit": {k: round(float(v), 5) for k, v in fit.items()},
        },
    }


def analyze_face_mesh(
    mesh_obj: bpy.types.Object,
    auto_weld: bool = True,
    auto_align_sideways: bool = True,
) -> Dict[str, Any]:
    """Perform comprehensive geometric, topological, and color analysis of a character head."""
    if mesh_obj is None or mesh_obj.type != "MESH":
        raise ValueError("请先选择一个人物网格物体 (MESH)。")

    align_info = {"aligned": False, "original_axis": None, "yaw_deg": 0.0, "rotated_object": None}
    if auto_align_sideways:
        align_info = auto_align_sideways_character_if_needed(mesh_obj)

    weld_info = {"welded": False, "verts_before": len(mesh_obj.data.vertices), "verts_after": len(mesh_obj.data.vertices)}
    if auto_weld:
        weld_info = auto_weld_split_vertices_if_needed(mesh_obj)

    me = mesh_obj.data
    mw = mesh_obj.matrix_world.copy()
    nmat = world_normal_matrix(mw)

    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    try:
        world_coords = [mw @ v.co for v in bm.verts]
        world_normals = [(nmat @ v.normal).normalized() for v in bm.verts]
        n_verts = len(world_coords)
        if n_verts == 0:
            raise ValueError("网格没有任何顶点。")

        zs_all = [c.z for c in world_coords]
        z_min_all, z_max_all = min(zs_all), max(zs_all)
        total_height = max(z_max_all - z_min_all, 1e-4)

        arm_obj, head_bone_name, neck_bone_name = find_body_armature(mesh_obj)

        # ---- 1. DETERMINE HEAD REGION (handles realistic 1:7 AND cartoon 1:3 heads!) ----
        if arm_obj and head_bone_name:
            hb = arm_obj.data.bones[head_bone_name]
            head_bone_head = arm_obj.matrix_world @ hb.head_local
            center_x = float(head_bone_head.x)
            if neck_bone_name:
                nb = arm_obj.data.bones[neck_bone_name]
                z_neck = float((arm_obj.matrix_world @ nb.head_local).z)
            else:
                z_neck = float(head_bone_head.z) - 0.05 * total_height

            head_vg = mesh_obj.vertex_groups.get(head_bone_name)
            head_weighted_z = []
            head_weighted_x = []
            if head_vg is not None:
                vg_idx = head_vg.index
                for v in me.vertices:
                    for g in v.groups:
                        if g.group == vg_idx and g.weight > 0.55:
                            wc = world_coords[v.index]
                            head_weighted_z.append(wc.z)
                            head_weighted_x.append(wc.x)
                            break
            if len(head_weighted_z) > 40:
                z_top = max(head_weighted_z)
                z_head_lo = min(z_neck, min(head_weighted_z))
                center_x = float(np.median(head_weighted_x))
                head_w_est = max(head_weighted_x) - min(head_weighted_x)
            else:
                z_top = z_max_all
                z_head_lo = min(z_neck, z_top - 0.22 * total_height)
                head_w_est = 0.16 * total_height
        else:
            z_top = z_max_all
            xs_all = [c.x for c in world_coords]
            width_all = max(xs_all) - min(xs_all)
            if total_height < 2.2 * max(width_all, 1e-4):
                z_head_lo = z_min_all
            else:
                z_head_lo = z_top - 0.25 * total_height
            center_x = float(np.median([c.x for c in world_coords if c.z >= z_head_lo]))
            head_w_est = width_all

        prelim_verts = [v for v in bm.verts if world_coords[v.index].z >= z_head_lo]
        z_upper_head = z_head_lo + 0.35 * (z_top - z_head_lo)
        upper_xs = [world_coords[v.index].x for v in prelim_verts if world_coords[v.index].z >= z_upper_head]
        if upper_xs:
            # 3rd..97th percentile avoids spiky hair tips skewing face width
            x_lo_q = float(np.percentile(upper_xs, 3))
            x_hi_q = float(np.percentile(upper_xs, 97))
            head_w = max(x_hi_q - x_lo_q, 1e-4)
            center_x = 0.5 * (x_lo_q + x_hi_q)
        else:
            head_w = max(head_w_est, 1e-4)

        lat_margin = 0.68 * head_w
        head_verts = [v for v in prelim_verts if abs(world_coords[v.index].x - center_x) <= lat_margin]
        head_ys = [world_coords[v.index].y for v in head_verts]
        y_min_h, y_max_h = min(head_ys), max(head_ys)
        y_mid_h = 0.5 * (y_min_h + y_max_h)
        head_d = max(y_max_h - y_min_h, 1e-4)

        # ---- 2. DETECT FORWARD DIRECTION (-Y vs +Y) ----
        # Tier 1: Authoritative Armature orientation (L/R limb/eye right-hand rule or Foot->Toe vector).
        # Completely immune to protruding animal snouts, tails, back fur cards, or dense spiky hair!
        _, arm_front_vec = _detect_armature_lr_and_front(arm_obj)
        if arm_front_vec is not None and abs(arm_front_vec.y) > 0.50:
            forward_sign = 1.0 if arm_front_vec.y > 0.0 else -1.0
        else:
            # Tier 2: Unrigged mesh — check strong centerline snout/nose protrusion first, then
            # compare front-vs-back vertex density & head bone lean!
            y_q05 = float(np.percentile(head_ys, 5))
            y_q95 = float(np.percentile(head_ys, 95))
            y_med = float(np.median(head_ys))
            y_bulk_mid = 0.5 * (y_q05 + y_q95)
            n_neg = sum(1 for y in head_ys if y < y_bulk_mid)
            n_pos = len(head_ys) - n_neg
            ctr_ys = [
                world_coords[v.index].y for v in head_verts
                if abs(world_coords[v.index].x - center_x) < 0.10 * head_w
                and world_coords[v.index].z < (z_head_lo + 0.72 * (z_top - z_head_lo))
            ]
            nose_protrusion_neg = (y_q05 - min(ctr_ys)) if ctr_ys else 0.0
            nose_protrusion_pos = (max(ctr_ys) - y_q95) if ctr_ys else 0.0
            snout_reach_neg = (y_med - min(ctr_ys)) if ctr_ys else 0.0
            snout_reach_pos = (max(ctr_ys) - y_med) if ctr_ys else 0.0

            if abs(snout_reach_pos - snout_reach_neg) > 0.16 * head_d:
                forward_sign = 1.0 if snout_reach_pos > snout_reach_neg else -1.0
            elif abs(n_neg - n_pos) >= max(12, int(0.06 * len(head_ys))):
                forward_sign = -1.0 if n_neg >= n_pos else 1.0
            elif abs(nose_protrusion_pos - nose_protrusion_neg) > 0.04 * head_d:
                forward_sign = 1.0 if nose_protrusion_pos > nose_protrusion_neg else -1.0
            elif arm_obj and head_bone_name:
                hb = arm_obj.data.bones[head_bone_name]
                dy_bone = (arm_obj.matrix_world @ hb.tail_local).y - (arm_obj.matrix_world @ hb.head_local).y
                forward_sign = -1.0 if dy_bone <= 0 else 1.0
            else:
                forward_sign = -1.0

        def fwd_coord(c: Vector) -> float:
            return c.y * forward_sign

        # ---- 3. CONNECTED COMPONENTS & BOUNDARY LOOPS ----
        comps = _find_connected_components(bm)
        boundary_loops = _find_boundary_loops(bm)

        # Find the component that actually owns the face/head (may be Comp 0 on Thanos OR head-only Comp 0 on Boy!)
        # Caps/helmets are separate shells that can hold MORE verts in the head band than the
        # face itself (奶龙's cap: 5252 vs face 2068), hijacking projection and mouth scans.
        # The face component must reach into the lower half of the head; floating headwear does not.
        head_vert_indices = {v.index for v in head_verts}
        raw_head_h = max(z_top - z_head_lo, 1e-4)
        face_zmin_limit = z_head_lo + 0.25 * raw_head_h
        _comp_rows = [(len(c & head_vert_indices), c) for c in comps if c]
        _face_rows = [
            (n_c, c) for n_c, c in _comp_rows
            if min(world_coords[i].z for i in c) <= face_zmin_limit
        ]
        _pool = _face_rows if _face_rows else _comp_rows
        main_head_comp = max(_pool, key=lambda t: t[0])[1] if _pool else set()

        # ---- 3B. TEXTURE-GUIDED FRONT PROJECTION (3.2.0, realistic sealed faces) ----
        painted: Dict[str, Any] = {}
        try:
            painted = _detect_painted_features(
                mesh_obj, bm, world_coords, main_head_comp, center_x, z_head_lo, z_top, head_w, forward_sign)
        except Exception as exc:  # never block the legacy geometric route
            painted = {"error": str(exc)}

        # ---- 4. HAIR-IMMUNE EYE DETECTION FIRST! ----
        # (Finding eyes FIRST gives us exact face scale & blocks spiky hair from fooling nose/mouth!)
        eye_band_z_lo = z_head_lo + 0.22 * raw_head_h
        eye_band_z_hi = z_top - 0.14 * raw_head_h

        # 4A: Detect circular back-rim boundary loops (Tripo Thanos 12-vert OR Boy 18-vert!)
        eye_back_loops: Dict[str, Dict[str, Any]] = {}
        for loop_verts in boundary_loops:
            if not (8 <= len(loop_verts) <= 32):
                continue
            cs = [world_coords[vi] for vi in loop_verts]
            ctr = sum(cs, Vector()) / len(cs)
            if not (eye_band_z_lo <= ctr.z <= eye_band_z_hi):
                continue
            if (ctr.y - y_mid_h) * forward_sign <= 0.0:
                continue
            dx_from_mid = ctr.x - center_x
            if abs(dx_from_mid) < 0.05 * head_w or abs(dx_from_mid) > 0.42 * head_w:
                continue
            x_span = max(c.x for c in cs) - min(c.x for c in cs)
            y_span = max(c.y for c in cs) - min(c.y for c in cs)
            z_span = max(c.z for c in cs) - min(c.z for c in cs)
            rad = 0.25 * (x_span + z_span)
            if rad < 0.03 * head_w or rad > 0.34 * head_w:
                continue
            # Planar or gently tilted circular back rim check (aspect ~ 1, y_span < 0.75 * rad)
            if y_span < 0.75 * rad and 0.62 <= (x_span / max(z_span, 1e-6)) <= 1.60:
                side = "L" if dx_from_mid > 0 else "R"
                in_main = any(vi in main_head_comp for vi in loop_verts)
                # Keep best (most planar/symmetric) loop per side
                prev = eye_back_loops.get(side)
                if prev is None or (y_span / max(rad, 1e-5)) < (prev["y_span"] / max(prev["radius"], 1e-5)):
                    eye_back_loops[side] = {
                        "side": side,
                        "loop_verts": sorted(loop_verts),
                        "back_center": ctr,
                        "radius": rad,
                        "y_span": y_span,
                        "welded_to_main": in_main,
                    }

        # 4B: Detect symmetric separate eyeball islands (like ip角色男.glb's two 133-vert eyes!)
        eye_islands = _detect_symmetric_eye_islands(
            comps, bm, world_coords, center_x, z_head_lo, z_top, head_w, head_d, y_mid_h, forward_sign
        )
        # 4C: Detect symmetric open eyelid aperture loops on main_head_comp (like ip角色男.glb's 48-vert loops!)
        eyelid_openings = _detect_symmetric_eyelid_openings(
            boundary_loops, main_head_comp, world_coords, center_x, z_head_lo, z_top, head_w, y_mid_h, forward_sign
        )

        # Build unified eye_info per side (L, R)
        dual_large_islands = (
            "L" in eye_islands
            and "R" in eye_islands
            and len(eye_islands["L"]["verts"]) >= 12
            and len(eye_islands["R"]["verts"]) >= 12
        )
        eyes_info: Dict[str, Any] = {}
        painted_eye_entries: Dict[str, Dict[str, Any]] = {}
        p_eyes = painted.get("eyes") or {}
        had_eye_islands = bool(eye_islands)
        stylized_painted = bool(p_eyes) and p_eyes.get("source") == "stylized_blob"
        if p_eyes and float(p_eyes.get("confidence", 0.0)) >= 0.35 and not stylized_painted:
            # Geometric eye candidates must coincide with the painted eyes; boundary loops of
            # hair cards / bang strands elsewhere in the eye band are not eye structures.
            def _near_painted(side_k: str, ctr_v: Vector) -> bool:
                ap_k = p_eyes.get(side_k) or {}
                if not ap_k:
                    return False
                w_k = float(ap_k["width"])
                return (float(ap_k["x_min"]) - 0.25 * w_k <= ctr_v.x <= float(ap_k["x_max"]) + 0.25 * w_k
                        and float(ap_k["z_min"]) - 0.35 * w_k <= ctr_v.z <= float(ap_k["z_max"]) + 0.35 * w_k)
            eyelid_openings = {k: v for k, v in eyelid_openings.items() if _near_painted(k, v["center"])}
            eye_back_loops = {k: v for k, v in eye_back_loops.items() if _near_painted(k, v["back_center"])}
            eye_islands = {k: v for k, v in eye_islands.items() if _near_painted(k, v["center"])}
        real_eye_geometry = bool(eyelid_openings) or bool(eye_back_loops)
        if (p_eyes and float(p_eyes.get("confidence", 0.0)) >= 0.35
                and (stylized_painted or not real_eye_geometry)
                and not (stylized_painted and had_eye_islands)):
            for side_p in ("L", "R"):
                ent = _painted_eye_entry(painted, side_p, center_x, head_w, forward_sign)
                if ent is not None:
                    painted_eye_entries[side_p] = ent
            if len(painted_eye_entries) != 2:
                painted_eye_entries = {}
            else:
                eL, eR = painted_eye_entries["L"], painted_eye_entries["R"]
                r_avg = round(0.5 * (eL["radius"] + eR["radius"]), 5)
                z_avg = 0.5 * (eL["center"][2] + eR["center"][2])
                y_avg = 0.5 * (eL["center"][1] + eR["center"][1])
                for e_ in (eL, eR):
                    e_["radius"] = r_avg
                    e_["center"][2] = round(z_avg, 5)
                    if abs(eL["center"][1] - eR["center"][1]) <= 0.0018:
                        e_["center"][1] = round(y_avg, 5)
                    e_["back_rim_center"] = list(e_["center"])
                    iris_d = float((e_["painted_aperture"].get("iris") or {}).get("diameter", 0.0))
                    if iris_d > 0:
                        e_["suggested_iris_ratio"] = round(max(0.30, min(0.62, 0.5 * iris_d / r_avg)), 4)
        for side, sgn in (("L", 1.0), ("R", -1.0)):
            opening = eyelid_openings.get(side)
            island = eye_islands.get(side)
            bloop = eye_back_loops.get(side)
            if side in painted_eye_entries:
                eyes_info[side] = painted_eye_entries[side]
                continue

            if island is not None and (opening is not None or dual_large_islands):
                # Separate eyeball island/sphere (Boy's 133-vert, ipme's 81-vert, Nailong's 305-vert,
                # OR low-poly sculpted-socket 19-vert eyeballs like Rocket Raccoon!).
                island_pts = [world_coords[vi] for vi in island["verts"]]
                lsq_ctr, lsq_rad = _fit_sphere_lsq(island_pts)
                if opening is not None:
                    op_hw = 0.5 * opening["x_sp"]
                    op_hh = 0.5 * opening["z_sp"]
                    if 0.65 * max(op_hw, op_hh) <= lsq_rad <= 3.5 * max(op_hw, op_hh):
                        fit_r = lsq_rad * 0.985
                        sphere_ctr = lsq_ctr
                    else:
                        op_ctr_x = 0.5 * (opening["x_min"] + opening["x_max"])
                        op_ctr_z = 0.5 * (opening["z_min"] + opening["z_max"])
                        fit_r = max(op_hw * 1.25, op_hh * 1.35)
                        sphere_ctr = Vector((op_ctr_x, island["front_pt"].y - forward_sign * fit_r, op_ctr_z))
                    suggested_iris = max(0.24, min(0.58, 0.78 * (op_hh / max(fit_r, 1e-5))))
                    info_entry: Dict[str, Any] = {
                        "mode": "separate_eye_island",
                        "welded_to_main": False,
                        "has_open_eyelid_loop": True,
                        "has_recessed_eyelid_socket": True,
                        "center": _v3(sphere_ctr),
                        "back_rim_center": _v3(island["center"]),
                        "radius": round(float(fit_r), 5),
                        "suggested_iris_ratio": round(float(suggested_iris), 4),
                        "back_loop_count": island["boundary_count"],
                        "island_vert_count": len(island["verts"]),
                        "eyelid_aperture": {
                            "x_min": round(opening["x_min"], 5),
                            "x_max": round(opening["x_max"], 5),
                            "z_min": round(opening["z_min"], 5),
                            "z_max": round(opening["z_max"], 5),
                            "y_front": round(opening["y_front"], 5),
                        },
                    }

                    # Protruding globe eyes that merely poke through the painted opening (mascots
                    # like Nailong) have no forward-wrapping eyelid skin: a skin blink crumples
                    # into flaps. Rigid rotating eyelid shells are the robust treatment when the
                    # eyeball's front pole reaches the aperture's front plane AND the opening is
                    # at least as tall as the globe radius (fully exposed mascot ball, e.g.
                    # Nailong). Slim lid-covered anime eyes (ipme: opening ~0.8 r tall) keep
                    # their sculpted skin blink.
                    pole_fwd = island["front_pt"].y * forward_sign
                    ap_fwd = float(opening["y_front"]) * forward_sign
                    ap_h = float(opening["z_max"]) - float(opening["z_min"])
                    if pole_fwd >= ap_fwd - 0.02 * fit_r and ap_h >= 1.0 * fit_r:
                        info_entry["has_open_eyelid_loop"] = False
                        info_entry["has_recessed_eyelid_socket"] = False
                        info_entry.pop("eyelid_aperture", None)
                else:
                    # Distinguish between:
                    # (a) Sculpted recessed eyelid sockets with a sealed backing behind the eyeball
                    #     (e.g. Rocket Raccoon / stylized animal / closed-socket game rigs where surrounding
                    #      eyelid skin wraps FORWARD past the eyeball front half), vs
                    # (b) Protruding bald mascot sphere eyes (e.g. Nailong) sticking out in front of face!
                    max_safe_r = max(0.005, abs(lsq_ctr.x - center_x) * 0.94)
                    if 0.45 * island["radius"] <= lsq_rad <= 1.65 * island["radius"]:
                        fit_r = min(max_safe_r, lsq_rad * 0.99)
                        sphere_ctr = lsq_ctr
                    else:
                        fit_r = min(max_safe_r, island["radius"])
                        sphere_ctr = Vector((island["center"].x, island["front_pt"].y - forward_sign * fit_r, island["center"].z))

                    # Check whether main_head_comp has BOTH sculpted upper & lower eyelid rims wrapping
                    # forward around the eyeball front pole (e.g. Rocket Raccoon, where eyelids sit
                    # flush with or in front of the eyeball front dome), vs protruding bald mascot
                    # spheres (e.g. Nailong, where the eyeball dome sticks far in front of surrounding face!).
                    front_pole_fwd = island["front_pt"].y * forward_sign
                    up_lid_fwds: List[float] = []
                    lo_lid_fwds: List[float] = []
                    for vi_m in main_head_comp:
                        pm = world_coords[vi_m]
                        if abs(pm.x - sphere_ctr.x) > 0.95 * fit_r or abs(pm.y - sphere_ctr.y) > 2.2 * fit_r:
                            continue
                        dz_m = pm.z - sphere_ctr.z
                        pf_m = pm.y * forward_sign
                        if 0.30 * fit_r <= dz_m <= 1.45 * fit_r:
                            up_lid_fwds.append(pf_m)
                        elif -1.45 * fit_r <= dz_m <= -0.30 * fit_r:
                            lo_lid_fwds.append(pf_m)
                    up_lid_fwds.sort()
                    lo_lid_fwds.sort()
                    up_q85 = up_lid_fwds[int(0.85 * (len(up_lid_fwds) - 1))] if len(up_lid_fwds) >= 3 else (front_pole_fwd - fit_r)
                    lo_q85 = lo_lid_fwds[int(0.85 * (len(lo_lid_fwds) - 1))] if len(lo_lid_fwds) >= 3 else (front_pole_fwd - fit_r)
                    has_recessed_lid = (
                        up_q85 >= (front_pole_fwd - 0.12 * fit_r)
                        and lo_q85 >= (front_pole_fwd - 0.18 * fit_r)
                    )

                    if has_recessed_lid:
                        # Low-poly flat/shallow eye dishes (<40 verts, e.g. 19-vert game/animal eyes)
                        # are ill-conditioned for 3D LSQ (drifting X/radius unevenly L vs R); anchor
                        # directly on the geometric island center & radius for exact L/R symmetry!
                        if len(island["verts"]) < 40 or lsq_rad > 1.25 * island["radius"]:
                            fit_r = min(max_safe_r, island["radius"] * 1.04)
                            sphere_ctr = Vector((island["center"].x, island["front_pt"].y - forward_sign * fit_r, island["center"].z))
                        suggested_iris = 0.48
                    else:
                        # Protruding mascot spheres show a large colorful iris across most of their front dome
                        suggested_iris = 0.62 if (fit_r / max(head_w, 1e-4)) > 0.13 else 0.50

                    info_entry = {
                        "mode": "separate_eye_island",
                        "welded_to_main": False,
                        "has_open_eyelid_loop": False,
                        "has_recessed_eyelid_socket": bool(has_recessed_lid),
                        "center": _v3(sphere_ctr),
                        "back_rim_center": _v3(island["center"]),
                        "radius": round(float(fit_r), 5),
                        "suggested_iris_ratio": round(float(suggested_iris), 4),
                        "back_loop_count": island["boundary_count"],
                        "island_vert_count": len(island["verts"]),
                    }
                eyes_info[side] = info_entry
            elif bloop is not None:
                # Tripo hemisphere (detached OR welded to eyelid like Thanos!)
                ctr = bloop["back_center"]
                rad = bloop["radius"]
                pole_candidates = [
                    v for v in bm.verts
                    if len(v.link_edges) >= 8
                    and abs(world_coords[v.index].x - ctr.x) < 0.55 * rad
                    and abs(world_coords[v.index].z - ctr.z) < 0.55 * rad
                    and (world_coords[v.index].y - ctr.y) * forward_sign > 0.40 * rad
                ]
                if pole_candidates:
                    pole_v = max(pole_candidates, key=lambda v: fwd_coord(world_coords[v.index]))
                    pole_co = world_coords[pole_v.index]
                    hemi_depth = abs(pole_co.y - ctr.y)
                    fit_r = max(rad, 0.85 * hemi_depth)
                    sphere_ctr = Vector((pole_co.x, pole_co.y - forward_sign * fit_r, pole_co.z))
                else:
                    fit_r = rad
                    sphere_ctr = ctr.copy()
                eyes_info[side] = {
                    "mode": "tripo_hemisphere_welded" if bloop["welded_to_main"] else "tripo_hemisphere_detached",
                    "welded_to_main": bloop["welded_to_main"],
                    "center": _v3(sphere_ctr),
                    "back_rim_center": _v3(ctr),
                    "radius": round(float(fit_r), 5),
                    "back_loop_count": len(bloop["loop_verts"]),
                }
            elif island is not None:
                front_y = island["front_pt"].y
                max_safe_r = max(0.004, abs(island["center"].x - center_x) * 0.86)
                fit_r = min(max_safe_r, island["radius"])
                sphere_ctr = Vector((island["center"].x, front_y - forward_sign * fit_r, island["center"].z))
                eyes_info[side] = {
                    "mode": "separate_eye_island",
                    "welded_to_main": False,
                    "center": _v3(sphere_ctr),
                    "back_rim_center": _v3(island["center"]),
                    "radius": round(float(fit_r), 5),
                    "back_loop_count": island["boundary_count"],
                    "island_vert_count": len(island["verts"]),
                }
            else:
                # Watertight sealed face (no separate eye geometry at all)
                # Estimate eye position conservatively in lower-mid head (safe even with tall hair)
                est_x = center_x + sgn * 0.175 * head_w
                est_z = z_head_lo + 0.48 * raw_head_h
                orb_pts = [
                    world_coords[v.index]
                    for v in head_verts
                    if abs(world_coords[v.index].x - est_x) < 0.11 * head_w
                    and abs(world_coords[v.index].z - est_z) < 0.08 * raw_head_h
                    and fwd_coord(world_coords[v.index]) > (y_mid_h * forward_sign)
                ]
                fit_r = 0.085 * head_w
                if orb_pts:
                    deepest = min(orb_pts, key=fwd_coord)
                    sphere_ctr = Vector((est_x, deepest.y - forward_sign * (0.78 * fit_r), deepest.z))
                else:
                    sphere_ctr = Vector((est_x, y_mid_h + forward_sign * 0.25 * head_d, est_z))
                eyes_info[side] = {
                    "mode": "sealed_mesh",
                    "welded_to_main": True,
                    "center": _v3(sphere_ctr),
                    "back_rim_center": _v3(sphere_ctr),
                    "radius": round(float(fit_r), 5),
                    "back_loop_count": 0,
                }

        eye_l_ctr = Vector(eyes_info["L"]["center"])
        eye_r_ctr = Vector(eyes_info["R"]["center"])
        eye_z = 0.5 * (eye_l_ctr.z + eye_r_ctr.z)
        eye_sep = abs(eye_l_ctr.x - eye_r_ctr.x)
        avg_eye_r = 0.5 * (float(eyes_info["L"]["radius"]) + float(eyes_info["R"]["radius"]))
        if eye_sep > 0.10 * head_w:
            center_x = 0.5 * (eye_l_ctr.x + eye_r_ctr.x)

        # ---- 4.5 OPPOSING-NORMAL HORIZONTAL MOUTH CLEFT PRE-SCAN (HANDLES BOTH HUMANS & NO-NOSE MASCOTS!) ----
        # Unlike a nose underside (which has downward normals above a forward-facing philtrum),
        # a true horizontal mouth cleft has sharp opposing normals: upper lip underside (wn.z < -0.55)
        # sitting directly above lower lip top (wn.z > +0.55) along the front midline below the eyes!
        cleft_z_found: Optional[float] = None
        cleft_half_w_found: Optional[float] = None
        cleft_vert_count = 0
        cleft_mid_cands = [
            v for v in head_verts
            if v.index in main_head_comp
            and abs(world_coords[v.index].x - center_x) < 0.08 * head_w
            and (z_head_lo + 0.04 * raw_head_h) <= world_coords[v.index].z <= (eye_z - max(0.008, 0.20 * avg_eye_r))
            and fwd_coord(world_coords[v.index]) > (y_mid_h * forward_sign + 0.05 * head_d)
        ]
        if cleft_mid_cands:
            cleft_front_max = max(fwd_coord(world_coords[v.index]) for v in cleft_mid_cands)
            cleft_front_verts = [
                v for v in cleft_mid_cands
                if fwd_coord(world_coords[v.index]) >= cleft_front_max - 0.18 * head_d
            ]
            up_lip_vs = [v for v in cleft_front_verts if world_normals[v.index].z < -0.55]
            lo_lip_vs = [v for v in cleft_front_verts if world_normals[v.index].z > 0.55]
            best_cleft_score = -1.0
            for vu in up_lip_vs:
                pu = world_coords[vu.index]
                for vl in lo_lip_vs:
                    pl = world_coords[vl.index]
                    dz = pu.z - pl.z
                    if not (0.0002 <= dz <= 0.065 * raw_head_h):
                        continue
                    if abs(pu.y - pl.y) > 0.10 * head_d:
                        continue
                    z_cand = 0.5 * (pu.z + pl.z)
                    # Measure horizontal continuity of sharp vertical-normal lip cleft across left/right
                    band_vs = [
                        world_coords[v.index] for v in head_verts
                        if v.index in main_head_comp
                        and abs(world_coords[v.index].z - z_cand) <= max(0.004, 0.025 * raw_head_h)
                        and abs(world_coords[v.index].x - center_x) <= 0.36 * head_w
                        and fwd_coord(world_coords[v.index]) >= cleft_front_max - 0.22 * head_d
                        and abs(world_normals[v.index].z) > 0.52
                        and (world_normals[v.index].y * forward_sign) > -0.35
                    ]
                    if len(band_vs) < 4:
                        continue
                    bx_min = min(p.x for p in band_vs)
                    bx_max = max(p.x for p in band_vs)
                    b_hw = 0.5 * (bx_max - bx_min)
                    if b_hw < 0.12 * max(eye_sep, 0.02):
                        continue
                    # Score favors strong opposing normals + clean wide horizontal cleft near midline
                    score = (-world_normals[vu.index].z + world_normals[vl.index].z) * 2.0 + min(len(band_vs), 40) * 0.25
                    if score > best_cleft_score:
                        best_cleft_score = score
                        cleft_z_found = z_cand
                        cleft_half_w_found = b_hw
                        cleft_vert_count = len(band_vs)

        # ---- 5. HAIR-IMMUNE CHIN & NOSE TIP DETECTION (STRICTLY BELOW EYES!) ----
        centerline_below_eyes = [
            world_coords[v.index]
            for v in head_verts
            if abs(world_coords[v.index].x - center_x) < 0.07 * head_w
            and z_head_lo <= world_coords[v.index].z <= (eye_z - 0.04 * head_w)
            and fwd_coord(world_coords[v.index]) > (y_mid_h * forward_sign + 0.05 * head_d)
        ]

        # Nose tip is strictly the sharpest forward protrusion BELOW the eyes and ABOVE the lower third!
        z_nose_lo_est = z_head_lo + 0.35 * (eye_z - z_head_lo)
        z_nose_hi_est = eye_z - 0.08 * (eye_z - z_head_lo)
        nose_band = [c for c in centerline_below_eyes if z_nose_lo_est <= c.z <= z_nose_hi_est]
        if nose_band:
            nose_tip = max(nose_band, key=fwd_coord)
        elif centerline_below_eyes:
            nose_tip = max(centerline_below_eyes, key=fwd_coord)
        else:
            nose_tip = Vector((center_x, y_min_h if forward_sign < 0 else y_max_h, eye_z - 0.18 * head_w))

        # Chin tip is the lowest front-protruding point strictly BELOW nose_tip before curving into neck!
        below_nose = [c for c in centerline_below_eyes if c.z < nose_tip.z - 0.25 * (eye_z - nose_tip.z)]
        chin_cands = [c for c in below_nose if fwd_coord(c) >= fwd_coord(nose_tip) - 0.24 * head_d]
        if chin_cands:
            z_chin = min(c.z for c in chin_cands)
            chin_tip = max(
                [c for c in chin_cands if c.z <= z_chin + 0.15 * max(nose_tip.z - z_chin, 1e-4)],
                key=fwd_coord,
            )
        else:
            z_chin = max(z_head_lo, eye_z - 0.65 * head_w)
            chin_tip = Vector((center_x, nose_tip.y - forward_sign * 0.08 * head_d, z_chin))

        # Chubby-neck / no-chin mascot safeguard (e.g. Nailong dragon whose neck blends smoothly into belly!):
        # If opposing-normal mouth cleft was found AND z_chin slid abnormally far down into the torso,
        # anchor z_chin anatomically below the mouth cleft matching true skull crown height!
        if cleft_z_found is not None:
            eye_to_mouth = max(eye_z - cleft_z_found, 0.015)
            crown_above_eye = max(z_top - eye_z, 0.025)
            if (eye_z - z_chin) > max(2.65 * eye_to_mouth, 1.48 * crown_above_eye):
                z_chin = max(z_chin, cleft_z_found - 0.95 * eye_to_mouth)
                chin_near = [c for c in centerline_below_eyes if abs(c.z - z_chin) < 0.012]
                if chin_near:
                    chin_tip = max(chin_near, key=fwd_coord)
                else:
                    chin_tip = Vector((center_x, nose_tip.y - forward_sign * 0.04 * head_d, z_chin))

        # TRUE HAIR-IMMUNE FACE HEIGHT & SKULL DEPTH (ignoring tall/spiky front bangs & back hair!)
        eye_to_chin = max(eye_z - z_chin, 0.04)
        face_h = eye_to_chin / 0.52
        z_face_top = min(z_top, z_chin + face_h)
        # Keep `head_height` as hair-immune `face_h` so ALL facial proportions & Faceit landmarks stay accurate!
        head_h = face_h
        face_band_ys = [
            world_coords[v.index].y
            for v in head_verts
            if z_chin <= world_coords[v.index].z <= (eye_z + 0.12 * head_h)
            and abs(world_coords[v.index].x - center_x) <= 0.48 * head_w
        ]
        if len(face_band_ys) >= 20:
            y_min_f = float(np.percentile(face_band_ys, 1))
            y_max_f = float(np.percentile(face_band_ys, 99))
            face_d = max(y_max_f - y_min_f, 0.55 * head_h)
            head_d = min(head_d, max(face_d, 0.65 * head_h))

        # No-nose / snout mascot check (e.g. Nailong): if detected "nose_tip" actually sits ON or below
        # the upper lip right above the opposing mouth cleft, synthesize a smooth virtual nose bridge
        # halfway between mouth cleft & eyes so Faceit midface landmarks stay cleanly ordered!
        has_prominent_nose = True
        if cleft_z_found is not None and nose_tip.z <= cleft_z_found + 0.075 * head_h:
            has_prominent_nose = False
            z_mid_snout = 0.44 * cleft_z_found + 0.56 * eye_z
            snout_pts = [c for c in centerline_below_eyes if abs(c.z - z_mid_snout) < 0.012]
            if snout_pts:
                nose_tip = max(snout_pts, key=fwd_coord)
            else:
                nose_tip = Vector((center_x, nose_tip.y, z_mid_snout))

        # ---- 6. HAIR-IMMUNE MOUTH, LIPS, TEETH & TONGUE ANALYSIS (STRICTLY BELOW NOSE!) ----
        # Keep mouth search strictly below nose underside (>= 0.10 * head_h below nose_tip)
        # so prominent cartoon noses are never mistaken for the upper lip!
        mouth_z_lo = z_chin + 0.08 * head_h
        mouth_z_hi = nose_tip.z - 0.095 * head_h
        if mouth_z_hi <= mouth_z_lo + 0.02 * head_h:
            mouth_z_lo = z_chin + 0.12 * max(nose_tip.z - z_chin, 0.02)
            mouth_z_hi = nose_tip.z - 0.22 * max(nose_tip.z - z_chin, 0.02)
        mouth_front_y_ref = fwd_coord(nose_tip) - 0.12 * head_d

        # Interior mouth cavity vertices using WORLD-SPACE normals!
        # Require strictly INWARD-facing vertical normals (palate roof points DOWN above mid_z;
        # mouth floor points UP below mid_z) so outward-pointing chin underside on sealed heads is never mistaken!
        mouth_z_mid_est = 0.5 * (mouth_z_lo + mouth_z_hi)
        cavity_verts = [
            v for v in head_verts
            if mouth_z_lo <= world_coords[v.index].z <= mouth_z_hi
            and abs(world_coords[v.index].x - center_x) < 0.28 * head_w
            and (mouth_front_y_ref - 0.52 * head_d) < fwd_coord(world_coords[v.index]) < (mouth_front_y_ref - 0.04 * head_d)
            and (
                (world_coords[v.index].z >= mouth_z_mid_est and world_normals[v.index].z < -0.50)
                or (world_coords[v.index].z <= mouth_z_mid_est and world_normals[v.index].z > 0.50)
            )
        ]
        has_oral_cavity = len(cavity_verts) >= 10

        # Detached tongue/lower-mouth islands strictly inside mouth box (like Thanos 54-vert or Boy Comp 19 39-vert!)
        tongue_island_verts: List[int] = []
        for comp in comps[1:]:
            if not (15 <= len(comp) <= 600):
                continue
            cs = [world_coords[vi] for vi in comp]
            ctr = sum(cs, Vector()) / len(cs)
            if (
                mouth_z_lo <= ctr.z <= mouth_z_hi
                and abs(ctr.x - center_x) < 0.16 * head_w
                and fwd_coord(ctr) < mouth_front_y_ref + 0.06 * head_d
            ):
                # 3.2.0: a real tongue/teeth fragment is hidden behind the lips. Pieces lying
                # on the visible skin surface (beard cards, leftover UV patches) are not removed.
                p_img = painted.get("image")
                if p_img is not None:
                    d_front = p_img.depth_at(ctr.x, ctr.z, 2)
                    if d_front is not None and fwd_coord(ctr) > d_front - 0.03 * head_d:
                        continue
                tongue_island_verts.extend(sorted(comp))

        # Interior mouth boundary loops (broken teeth curtain OR open-back mouth trough!)
        mouth_boundary_loops = []
        tongue_set = set(tongue_island_verts)
        for loop_verts in boundary_loops:
            if len(loop_verts) < 10:
                continue
            if tongue_set and loop_verts.issubset(tongue_set):
                continue
            cs = [world_coords[vi] for vi in loop_verts]
            ctr = sum(cs, Vector()) / len(cs)
            if (
                mouth_z_lo <= ctr.z <= mouth_z_hi
                and abs(ctr.x - center_x) < 0.18 * head_w
                and fwd_coord(ctr) > (mouth_front_y_ref - 0.40 * head_d)
            ):
                mouth_boundary_loops.append(sorted(loop_verts))

        mouth_nm_edges = [
            e for e in bm.edges
            if len(e.link_faces) > 2
            and all(
                mouth_z_lo <= world_coords[v.index].z <= mouth_z_hi
                and abs(world_coords[v.index].x - center_x) < 0.28 * head_w
                for v in e.verts
            )
        ]

        # Snout-safe oral cavity verification: on long-snouted animals (e.g. Rocket Raccoon, foxes,
        # wolves), the EXTERIOR under-snout lip crease tapers far behind the nose tip and can trigger
        # `cavity_verts` even though the mouth is completely sealed with 0 loops & 0 non-manifold edges!
        # When no open mouth loops / T-junctions / detached tongue exist, require BOTH genuine vertical
        # hollow cavity height (`>= 0.06 * head_h`) AND real front-skin occlusion (raycast toward +fwd
        # hits exterior lip/muzzle skin strictly in front of the interior palate/floor vertices!).
        if has_oral_cavity and not mouth_boundary_loops and not mouth_nm_edges and not tongue_island_verts:
            cav_zs = [world_coords[v.index].z for v in cavity_verts]
            cav_z_span = (max(cav_zs) - min(cav_zs)) if cav_zs else 0.0
            if cav_z_span < 0.06 * head_h:
                has_oral_cavity = False
                cavity_verts = []
            else:
                bm_ray = bmesh.new()
                bm_ray.from_mesh(me)
                bmesh.ops.transform(bm_ray, matrix=mw, verts=bm_ray.verts)
                bvh_cav = BVHTree.FromBMesh(bm_ray)
                bm_ray.free()
                fwd_dir = Vector((0.0, forward_sign, 0.0))
                occ_cnt = 0
                for v in cavity_verts:
                    p = world_coords[v.index]
                    hit_l, _, _, _ = bvh_cav.ray_cast(p + fwd_dir * 0.0035, fwd_dir, 0.38 * head_d)
                    if hit_l is not None:
                        occ_cnt += 1
                if occ_cnt < 6:
                    has_oral_cavity = False
                    cavity_verts = []

        # Locate exact lip slit line strictly below nose underside & strictly ABOVE labiomental chin fold!
        # Detect protruding animal snouts (e.g. Rocket Raccoon, foxes, wolves where the nose sticks
        # out >20% of head_d IN FRONT OF THE EYEBALL FRONT POLE — immune to large deep-centered cartoon
        # eyes like Pixar Boy where nose_tip is only ~7% ahead of the eyeball front pole!).
        eye_front_pole_fwd = 0.5 * (fwd_coord(eye_l_ctr) + fwd_coord(eye_r_ctr)) + avg_eye_r
        is_snouted = (fwd_coord(nose_tip) - eye_front_pole_fwd) > 0.20 * head_d
        if has_prominent_nose and not is_snouted:
            # On human faces, the mouth crease sits in the upper ~50-72% of [z_chin .. nose_tip.z],
            # strictly ABOVE the labiomental fold under the lower lip (~38-46%!).
            lip_z_lo = max(z_chin + 0.16 * head_h, z_chin + 0.50 * max(nose_tip.z - z_chin, 0.015))
            lip_z_hi = nose_tip.z - 0.10 * head_h
        elif is_snouted:
            lip_z_lo = z_chin + 0.28 * max(nose_tip.z - z_chin, 0.015)
            lip_z_hi = nose_tip.z - 0.12 * max(nose_tip.z - z_chin, 0.015)
        else:
            lip_z_lo = z_chin + 0.14 * head_h
            lip_z_hi = nose_tip.z - 0.04 * head_h
        if lip_z_hi <= lip_z_lo + 0.012 * head_h:
            lip_z_lo = z_chin + 0.44 * max(nose_tip.z - z_chin, 0.02)
            lip_z_hi = nose_tip.z - 0.28 * max(nose_tip.z - z_chin, 0.02)

        # Reject opposing-normal pre-scan candidates that actually landed on a human labiomental chin fold!
        cleft_above_chin_fold = (
            cleft_z_found is not None
            and (not has_prominent_nose or cleft_z_found >= lip_z_lo)
        )

        lip_strip = [
            v for v in head_verts
            if abs(world_coords[v.index].x - center_x) < 0.06 * head_w
            and lip_z_lo <= world_coords[v.index].z <= lip_z_hi
            and fwd_coord(world_coords[v.index]) > (mouth_front_y_ref - 0.08 * head_d)
        ]
        if cleft_above_chin_fold and (not has_prominent_nose or (not has_oral_cavity and cleft_vert_count >= 12)):
            mouth_z = float(cleft_z_found)
            outer_lip_pts = [
                world_coords[v.index] for v in head_verts
                if v.index in main_head_comp
                and abs(world_coords[v.index].x - center_x) < 0.08 * head_w
                and abs(world_coords[v.index].z - mouth_z) < 0.045 * head_h
                and fwd_coord(world_coords[v.index]) > (y_mid_h * forward_sign)
            ]
            lip_outer_y = max(outer_lip_pts, key=fwd_coord).y if outer_lip_pts else nose_tip.y
        elif lip_strip:
            # Find the front-most outer lip vertices & the recessed lip crease valley between them!
            front_lip_max_fwd = max(fwd_coord(world_coords[v.index]) for v in lip_strip)
            # Only consider front lip surface vertices (within 0.05 * head_d of outer lip peak, not deep throat!)
            front_lip_verts = [
                v for v in lip_strip
                if fwd_coord(world_coords[v.index]) >= front_lip_max_fwd - 0.055 * head_d
            ]
            fold_verts = [v for v in front_lip_verts if abs(world_normals[v.index].z) > 0.45]
            if fold_verts:
                # Score crease vertices by strong vertical normal fold AND slight inward recession from outer lip peak
                fold_sorted = sorted(
                    fold_verts,
                    key=lambda v: -(
                        abs(world_normals[v.index].z) * 1.5
                        + min(0.04, max(0.0, front_lip_max_fwd - fwd_coord(world_coords[v.index]))) * 40.0
                    ),
                )[:6]
                mouth_z = float(np.median([world_coords[v.index].z for v in fold_sorted]))
            else:
                mouth_z = 0.5 * (lip_z_lo + lip_z_hi)
            # Outer lip front Y measured tightly around mouth_z (NEVER reaching up to the nose!)
            outer_lip_pts = [
                world_coords[v.index] for v in front_lip_verts
                if abs(world_coords[v.index].z - mouth_z) < 0.04 * head_h
            ]
            lip_outer_y = max(outer_lip_pts, key=fwd_coord).y if outer_lip_pts else (
                max(lip_strip, key=lambda v: fwd_coord(world_coords[v.index]))
            )
            if isinstance(lip_outer_y, bmesh.types.BMVert):
                lip_outer_y = world_coords[lip_outer_y.index].y
        else:
            mouth_z = float(cleft_z_found) if cleft_z_found is not None else 0.5 * (z_chin + nose_tip.z)
            lip_outer_y = nose_tip.y - forward_sign * 0.06 * head_d

        # Texture + geometry fusion for sealed mouths: detect the EXACT painted dark lip-parting
        # crease (sandwiched between brighter upper & lower lips!) so sealed lips never get cut on
        # top of the upper lip or sliced past painted corners into pale cheek skin!
        painted_seam: Optional[Dict[str, Any]] = None
        if not has_oral_cavity and not mouth_boundary_loops and not (cleft_above_chin_fold and not has_prominent_nose):
            scan_front_fwd = max(
                (fwd_coord(world_coords[v.index]) for v in lip_strip),
                default=(lip_outer_y * forward_sign),
            )
            ps_cand = _detect_painted_mouth_seam(
                mesh_obj=mesh_obj,
                bm=bm,
                mw=mw,
                center_x=center_x,
                head_w=head_w,
                head_h=head_h,
                head_d=head_d,
                eye_sep=eye_sep,
                lip_z_lo=lip_z_lo,
                lip_z_hi=lip_z_hi,
                front_lip_max_fwd=scan_front_fwd,
                forward_sign=forward_sign,
            )
            if ps_cand is not None:
                painted_seam = ps_cand
                mouth_z = float(ps_cand["center_z"])
                outer_lip_pts = [
                    world_coords[v.index] for v in head_verts
                    if v.index in main_head_comp
                    and abs(world_coords[v.index].x - center_x) < 0.08 * head_w
                    and abs(world_coords[v.index].z - mouth_z) < 0.045 * head_h
                    and fwd_coord(world_coords[v.index]) > (y_mid_h * forward_sign)
                ]
                if outer_lip_pts:
                    lip_outer_y = max(outer_lip_pts, key=fwd_coord).y

        # 3.2.0: texture-guided lip line for sealed realistic mouths (image projection, both
        # lips and the parting line are measured from the painted vermilion).
        painted_mouth: Dict[str, Any] = {}
        p_img = painted.get("image")
        if p_img is not None and painted.get("skin") is not None and not mouth_boundary_loops:
            try:
                from . import face_projection as fp
                sep_ref = max(eye_sep, 0.25 * head_w)
                painted_mouth = fp.detect_painted_mouth(
                    p_img, painted["skin"], center_x,
                    (center_x - 0.75 * sep_ref, center_x + 0.75 * sep_ref,
                     max(z_chin + 0.04 * head_h, eye_z - 1.55 * sep_ref),
                     min(nose_tip.z - 0.01 * head_h, eye_z - 0.20 * sep_ref)))
            except Exception:
                painted_mouth = {}
        if painted_mouth and float(painted_mouth.get("confidence", 0.0)) >= 0.40:
            curve = painted_mouth["curve"]
            seam_w = curve[-1][0] - curve[0][0]
            ext = 0.06 * seam_w  # painted vermilion fades slightly before the commissure
            painted_seam = {
                "center_z": round(float(painted_mouth["center_z"]), 5),
                "x_min": round(float(curve[0][0] - ext), 5),
                "x_max": round(float(curve[-1][0] + ext), 5),
                "curve": [[round(curve[0][0] - ext, 5), round(curve[0][1], 5)]]
                         + [[round(px_, 5), round(pz_, 5)] for px_, pz_ in curve]
                         + [[round(curve[-1][0] + ext, 5), round(curve[-1][1], 5)]],
                "peak_drop": 0.0,
                "source": "front_projection",
            }
            sealed_geometry = not mouth_nm_edges and not tongue_island_verts
            if sealed_geometry:
                # Truly sealed lips: the painted parting line is the only evidence of the mouth.
                has_oral_cavity = False
                cavity_verts = []
                mouth_z = float(painted_mouth["center_z"])
                if painted_mouth.get("lip_front_depth") is not None:
                    lip_outer_y = float(painted_mouth["lip_front_depth"]) * forward_sign
                cleft_above_chin_fold = False
            elif abs(float(painted_mouth["center_z"]) - mouth_z) > 0.03 * head_h:
                # Closed lips fused in front of a real cavity bag (e.g. Meshy realistic heads):
                # keep the cavity route, but never trust a geometric crease far from the lips.
                mouth_z = float(painted_mouth["center_z"])

        # Measure mouth corners strictly from genuine vertical lip-fold normals (never random cheek valence!)
        corner_candidates_l = []
        corner_candidates_r = []
        for v in head_verts:
            if v.index not in main_head_comp:
                continue
            c = world_coords[v.index]
            if abs(c.z - mouth_z) < 0.032 * head_h and fwd_coord(c) > (lip_outer_y * forward_sign - 0.14 * head_d):
                dx = c.x - center_x
                if 0.08 * head_w < abs(dx) < 0.28 * head_w:
                    if abs(world_normals[v.index].z) > 0.45 and (world_normals[v.index].y * forward_sign) > -0.25:
                        if dx > 0:
                            corner_candidates_l.append(c)
                        else:
                            corner_candidates_r.append(c)

        mouth_corner_l = max(corner_candidates_l, key=lambda c: c.x) if corner_candidates_l else Vector(
            (center_x + 0.46 * eye_sep, lip_outer_y - forward_sign * 0.07 * head_d, mouth_z)
        )
        mouth_corner_r = min(corner_candidates_r, key=lambda c: c.x) if corner_candidates_r else Vector(
            (center_x - 0.46 * eye_sep, lip_outer_y - forward_sign * 0.07 * head_d, mouth_z)
        )

        # Keep mouth width anatomically sane relative to eye separation
        # (tighter anatomical cap [0.38..0.56 * eye_sep] on sealed mouths unless a strong cleft confirms width!)
        half_w_l = abs(mouth_corner_l.x - center_x)
        half_w_r = abs(mouth_corner_r.x - center_x)
        if not has_oral_cavity and not mouth_boundary_loops:
            if painted_seam is not None:
                mouth_corner_r.x = float(painted_seam["x_min"])
                mouth_corner_l.x = float(painted_seam["x_max"])
            elif cleft_half_w_found is not None and cleft_vert_count >= 10 and (0.32 * eye_sep <= cleft_half_w_found <= 0.64 * eye_sep):
                mouth_half_w = float(cleft_half_w_found)
                mouth_corner_l.x = center_x + mouth_half_w
                mouth_corner_r.x = center_x - mouth_half_w
            else:
                mouth_half_w = max(0.38 * eye_sep, min(0.56 * eye_sep, 0.5 * (half_w_l + half_w_r)))
                mouth_corner_l.x = center_x + mouth_half_w
                mouth_corner_r.x = center_x - mouth_half_w
        else:
            mouth_half_w = max(0.36 * eye_sep, min(0.82 * eye_sep, 0.5 * (half_w_l + half_w_r)))
            if half_w_l < 0.32 * eye_sep or half_w_l > 0.90 * eye_sep:
                mouth_corner_l.x = center_x + mouth_half_w
            if half_w_r < 0.32 * eye_sep or half_w_r > 0.90 * eye_sep:
                mouth_corner_r.x = center_x - mouth_half_w

        if painted_seam is not None and painted_seam.get("source") == "front_projection" and not mouth_boundary_loops:
            if 0.20 * eye_sep <= 0.5 * (painted_seam["x_max"] - painted_seam["x_min"]) <= 0.90 * eye_sep:
                mouth_corner_r.x = float(painted_seam["x_min"])
                mouth_corner_l.x = float(painted_seam["x_max"])

        # Also check existing mouth boundary loop width (very accurate on Boy & Thanos!)
        if mouth_boundary_loops:
            all_mb_xs = [world_coords[vi].x for lp in mouth_boundary_loops for vi in lp]
            if all_mb_xs:
                mb_hw = 0.5 * (max(all_mb_xs) - min(all_mb_xs))
                if 0.25 * eye_sep <= mb_hw <= 0.85 * eye_sep:
                    mouth_corner_l.x = center_x + mb_hw
                    mouth_corner_r.x = center_x - mb_hw

        # Snap mouth_corner_l / mouth_corner_r Y & Z onto the frontmost outer lip surface strictly near mouth_z
        # (never jumping upward onto cheekbones or nasolabial folds!)
        def _snap_outer_corner(target_x: float, fallback_pt: Vector) -> Vector:
            cands = [
                world_coords[v.index]
                for v in head_verts
                if v.index in main_head_comp
                and abs(world_coords[v.index].x - target_x) < max(0.004, 0.04 * head_w)
                and (mouth_z - 0.032 * head_h) <= world_coords[v.index].z <= (mouth_z + 0.035 * head_h)
                and fwd_coord(world_coords[v.index]) > (lip_outer_y * forward_sign - 0.20 * head_d)
            ]
            if not cands:
                return fallback_pt
            front_c = max(cands, key=fwd_coord)
            return Vector((target_x, front_c.y, front_c.z))

        mouth_corner_l = _snap_outer_corner(mouth_corner_l.x, mouth_corner_l)
        mouth_corner_r = _snap_outer_corner(mouth_corner_r.x, mouth_corner_r)

        # Check lip vertical separation using WORLD-SPACE normals!
        upper_lip_crease = [
            world_coords[v.index].z for v in lip_strip
            if world_normals[v.index].z < -0.50 and abs(world_coords[v.index].z - mouth_z) < 0.035 * head_h
        ]
        lower_lip_crease = [
            world_coords[v.index].z for v in lip_strip
            if world_normals[v.index].z > 0.50 and abs(world_coords[v.index].z - mouth_z) < 0.035 * head_h
        ]
        if upper_lip_crease and lower_lip_crease:
            lip_gap = min(upper_lip_crease) - max(lower_lip_crease)
        else:
            lip_gap = 0.0

        # Cavity bounds
        if has_oral_cavity or mouth_boundary_loops or tongue_island_verts:
            has_oral_cavity = True
            cav_pts = [world_coords[v.index] for v in cavity_verts]
            for lp in mouth_boundary_loops:
                cav_pts.extend(world_coords[vi] for vi in lp)
            cav_back_y = min(cav_pts, key=fwd_coord).y if cav_pts else (lip_outer_y - forward_sign * 0.32 * head_d)
            cav_z_min = min(c.z for c in cav_pts) if cav_pts else (mouth_z - 0.10 * head_h)
            cav_z_max = max(c.z for c in cav_pts) if cav_pts else (mouth_z + 0.10 * head_h)
            cavity_depth = max(0.22 * head_d, min(0.45 * head_d, abs(lip_outer_y - cav_back_y)))
        else:
            cav_back_y = lip_outer_y - forward_sign * 0.34 * head_d
            cav_z_min = mouth_z - 0.11 * head_h
            cav_z_max = mouth_z + 0.10 * head_h
            cavity_depth = 0.34 * head_d

        if has_oral_cavity and (mouth_boundary_loops or mouth_nm_edges or lip_gap < 0.008 * head_h or tongue_island_verts):
            mouth_mode = "tripo_cavity_fused_teeth"
        elif has_oral_cavity:
            mouth_mode = "open_cavity_needs_assets"
        else:
            mouth_mode = "sealed_mesh"

        # ---- 7. SAMPLE HAIR-FREE CHEEK SKIN COLOR & ORIGINAL IRIS COLOR ----
        skin_srgb, skin_hex = _sample_face_skin_rgb(
            mesh_obj, bm, world_coords, nmat, center_x, mouth_z, eye_z, head_h, head_w, forward_sign
        )
        stylized_proportion = (avg_eye_r / max(head_h, 1e-4)) > 0.095
        (iris_srgb, iris_hex, sampled_pupil_ratio,
         island_sclera, island_iris_ratio) = _sample_eye_iris_rgb(
            mesh_obj, bm, world_coords, eye_islands, forward_sign,
            stylized=stylized_proportion
        )
        painted_eye_mode = all(eyes_info[s_]["mode"] == "painted_sealed" for s_ in ("L", "R"))
        if painted.get("skin") is not None:
            sk = [round(float(np.clip(c_, 0.0, 1.0)), 4) for c_ in painted["skin"]]
            skin_srgb, skin_hex = sk, "#{:02x}{:02x}{:02x}".format(*[int(c_ * 255) for c_ in sk])
        # Reference from the original paint under the front projection: the whole coloured
        # eye disc (iris + coloured sclera), its pupil fraction and the sclera paint colour.
        ref_irises: List[Dict[str, Any]] = []
        ref_sclera: List[Any] = []
        if p_eyes and float(p_eyes.get("confidence", 0.0)) >= 0.50:
            for s_ in ("L", "R"):
                ent = p_eyes.get(s_) or {}
                if ent.get("iris"):
                    ref_irises.append(ent["iris"])
                sc = ent.get("sclera_rgb")
                if isinstance(sc, (list, tuple)) and len(sc) >= 3:
                    ref_sclera.append(sc)
        if painted_eye_mode and ref_irises:
            rgb_i = np.median(np.array([i_["rgb"] for i_ in ref_irises]), axis=0)
            lum_i = float(0.299 * rgb_i[0] + 0.587 * rgb_i[1] + 0.114 * rgb_i[2])
            if lum_i < 0.11:
                # Very dark painted irises are mostly pupil + lash shadow; keep the hue but lift
                # the value so the generated iris shows natural radial detail.
                rgb_i = np.clip(rgb_i * (0.11 / max(lum_i, 1e-4)), 0.0, 1.0)
            iris_srgb = [round(float(c_), 4) for c_ in rgb_i]
            iris_hex = "#{:02x}{:02x}{:02x}".format(*[int(c_ * 255) for c_ in iris_srgb])
            pf = float(np.median([i_["pupil_area_fraction"] for i_ in ref_irises]))
            # A pupil indistinguishable from the iris paint gives no reliable size.
            sampled_pupil_ratio = round(max(0.24, min(0.54, math.sqrt(pf))), 3) if pf < 0.75 else None
        elif stylized_proportion and had_eye_islands:
            # Island eyes: the original eyeball texture is the reference. Keep its iris
            # colour and the raster-measured pupil/iris sizes; the eye paint on the face
            # (socket shading) is NOT the eye and must not tint it.
            if island_iris_ratio:
                for s_ in ("L", "R"):
                    eyes_info[s_]["suggested_iris_ratio"] = float(island_iris_ratio)
        elif stylized_proportion and ref_irises:
            # Painted stylized eyes whose paint could not be adopted: blend the projected
            # paint with the sampled island texture as a last-resort reference.
            rgb_p = np.median(np.array([i_["rgb"] for i_ in ref_irises]), axis=0)
            lum_p = float(0.299 * rgb_p[0] + 0.587 * rgb_p[1] + 0.114 * rgb_p[2])
            if lum_p < 0.10:
                rgb_p = np.clip(rgb_p * (0.10 / max(lum_p, 1e-4)), 0.0, 1.0)
            rgb_i = (0.65 * np.asarray(rgb_p, dtype=np.float64)
                     + 0.35 * np.asarray(iris_srgb, dtype=np.float64)) if iris_srgb is not None else rgb_p
            iris_srgb = [round(float(np.clip(c_, 0.0, 1.0)), 4) for c_ in rgb_i]
            iris_hex = "#{:02x}{:02x}{:02x}".format(*[int(c_ * 255) for c_ in iris_srgb])
            pf = float(np.median([i_["pupil_area_fraction"] for i_ in ref_irises]))
            sampled_pupil_ratio = round(max(0.24, min(0.54, math.sqrt(pf))), 3) if pf < 0.75 else None

        # ---- 8. DETECT STYLIZED/CARTOON PROPORTION RATIO ----
        # Large eyes (eye_radius / face_h > 0.095) indicate stylized/Pixar/anime/mascot proportions!
        is_stylized = stylized_proportion
        style_class = "stylized" if is_stylized else ("realistic" if painted_eye_mode else "unknown")

        appearance_dict: Dict[str, Any] = {
            "skin_srgb": skin_srgb,
            "skin_hex": skin_hex,
        }
        if iris_srgb is not None and iris_hex is not None:
            appearance_dict["sampled_iris_srgb"] = iris_srgb
            appearance_dict["sampled_iris_hex"] = iris_hex
        if sampled_pupil_ratio is not None:
            appearance_dict["sampled_pupil_ratio"] = sampled_pupil_ratio
        sclera_src = None
        if painted_eye_mode and ref_sclera:
            sclera_src = np.median(np.array(ref_sclera, dtype=np.float64), axis=0)
        elif stylized_proportion and island_sclera:
            sclera_src = np.asarray(island_sclera, dtype=np.float64)
        if sclera_src is not None:
            appearance_dict["sampled_sclera_srgb"] = [
                round(float(np.clip(c_, 0.0, 1.0)), 4) for c_ in sclera_src]
        if stylized_proportion and had_eye_islands and island_iris_ratio:
            appearance_dict["sampled_iris_ratio"] = float(island_iris_ratio)

        report: Dict[str, Any] = {
            "mesh_name": mesh_obj.name,
            "auto_aligned": align_info,
            "auto_welded": weld_info,
            "total_verts": n_verts,
            "total_faces": len(bm.faces),
            "connected_components": len(comps),
            "main_component_verts": len(main_head_comp),
            "body_armature": arm_obj.name if arm_obj else None,
            "head_bone": head_bone_name,
            "neck_bone": neck_bone_name,
            "forward_axis": "-Y" if forward_sign < 0 else "+Y",
            "forward_sign": forward_sign,
            "is_stylized_proportions": is_stylized,
            "style_class": style_class,
            "painted_features": {
                "available": bool(painted.get("image") is not None),
                "eyes_confidence": float((painted.get("eyes") or {}).get("confidence", 0.0)),
                "eyes_used": bool(painted_eye_mode),
                "mouth_confidence": float(painted_mouth.get("confidence", 0.0)) if painted_mouth else 0.0,
                "mouth_used": bool(painted_seam is not None and painted_seam.get("source") == "front_projection"),
                "error": painted.get("error"),
            },
            "has_prominent_nose": has_prominent_nose,
            "head_bounds": {
                "center_x": round(center_x, 5),
                "z_chin": round(z_chin, 5),
                "z_top": round(z_face_top, 5),
                "z_hair_top": round(z_top, 5),
                "z_head_lo": round(z_head_lo, 5),
                "head_height": round(head_h, 5),
                "head_width": round(head_w, 5),
                "head_depth": round(head_d, 5),
                "y_min": round(y_min_h, 5),
                "y_max": round(y_max_h, 5),
            },
            "landmarks_summary": {
                "chin_tip": _v3(chin_tip),
                "nose_tip": _v3(nose_tip),
                "eye_center_L": eyes_info["L"]["center"],
                "eye_center_R": eyes_info["R"]["center"],
                "eye_separation": round(eye_sep, 5),
                "mouth_center": [round(center_x, 5), round(lip_outer_y, 5), round(mouth_z, 5)],
                "mouth_corner_L": _v3(mouth_corner_l),
                "mouth_corner_R": _v3(mouth_corner_r),
                "mouth_width": round(float(mouth_corner_l.x - mouth_corner_r.x), 5),
            },
            "eyes": eyes_info,
            "mouth": {
                "mode": mouth_mode,
                "has_oral_cavity": has_oral_cavity,
                "cavity_depth": round(float(cavity_depth), 5),
                "cavity_back_y": round(float(cav_back_y), 5),
                "cavity_z_range": [round(float(cav_z_min), 5), round(float(cav_z_max), 5)],
                "lip_outer_y": round(float(lip_outer_y), 5),
                "mouth_z": round(float(mouth_z), 5),
                "lip_gap": round(float(lip_gap), 5),
                "lips_touching_or_fused": bool(lip_gap < 0.008 * head_h),
                "broken_teeth_loops_count": len(mouth_boundary_loops),
                "broken_teeth_verts_count": sum(len(l) for l in mouth_boundary_loops),
                "non_manifold_mouth_edges": len(mouth_nm_edges),
                "detached_tongue_island_verts": len(tongue_island_verts),
                "painted_seam_curve": painted_seam["curve"] if painted_seam is not None else [],
            },
            "appearance": appearance_dict,
            "asset_names": [],
            "issues_detected": [],
        }
        _asset_names: List[str] = []

        def _add_asset_name(nm: Optional[str]) -> None:
            if nm and nm not in _asset_names and len(_asset_names) < 32:
                _asset_names.append(str(nm))

        _add_asset_name(mesh_obj.name)
        _add_asset_name(mesh_obj.data.name if mesh_obj.data else None)
        for _m in (mesh_obj.data.materials if mesh_obj.data else []):
            if _m is None:
                continue
            _add_asset_name(_m.name)
            if getattr(_m, "node_tree", None):
                for _n in _m.node_tree.nodes:
                    if _n.type == "TEX_IMAGE" and getattr(_n, "image", None):
                        _add_asset_name(_n.image.name)
        if arm_obj is not None:
            _add_asset_name(arm_obj.name)
        report["asset_names"] = _asset_names

        issues = report["issues_detected"]
        if align_info.get("aligned"):
            issues.append(
                f"检测到角色朝向侧向 ({align_info['original_axis']})，已自动绕 Z 轴旋转 {align_info['yaw_deg']:+.0f}° 对齐至 Blender/Faceit 标准正面 (-Y)"
            )
        if weld_info.get("welded"):
            issues.append(
                f"检测到 GLB/glTF 碎面拆分顶点，已自动焊接合并 ({weld_info['verts_before']}→{weld_info['verts_after']}顶点，完整保留UV与骨骼权重)"
            )
        if any(eyes_info[s]["welded_to_main"] for s in ("L", "R")):
            welded_sides = [s for s in ("L", "R") if eyes_info[s]["welded_to_main"]]
            issues.append(f"眼皮与眼球存在粘连/封闭 ({','.join(welded_sides)}侧)，需分离并重建独立完整眼球与眼眶")
        if any(eyes_info[s]["mode"] in ("tripo_hemisphere_detached", "tripo_hemisphere_welded", "separate_eye_island") for s in ("L", "R")):
            issues.append("原始眼球为开放半球/薄片结构，替换为完整3D球形眼球以确保转动不穿帮")
        if mouth_mode == "tripo_cavity_fused_teeth":
            issues.append("口腔内存在开放/粘连内腔片或非流形边，需清理并重建闭合口腔及独立3D上下齿与舌头")
        elif mouth_mode == "sealed_mesh":
            issues.append("嘴部为封闭连续表面，缺少唇缝与口腔内腔，需切开唇缝并构建口腔、牙齿与舌头")
        if report["mouth"]["lips_touching_or_fused"]:
            issues.append(f"上下嘴唇间距过小 ({lip_gap*1000:.2f}mm)，Faceit 自动权重容易发生上下唇粘连串权")
        if report["connected_components"] > 1:
            issues.append(f"网格包含 {report['connected_components']} 个拓扑岛，Faceit mianling_main 将严格分配给头部主连通岛")

        return report
    finally:
        bm.free()


def partition_manifold_face_shells(bm: bmesh.types.BMesh) -> List[List[bmesh.types.BMFace]]:
    """Partition BMesh faces into edge-connected manifold shells (crossing ONLY 2-face edges).

    Unlike vertex-connected component floods, manifold edge-connected flooding never bridges across
    single-vertex non-manifold pinch welds (such as Tripo/GLB 3D eyelash strips or 3D eyebrow caps
    that accidentally touch a head corner after remove_doubles!). Sorted largest shell first.
    """
    bm.faces.ensure_lookup_table()
    visited: Set[int] = set()
    shells: List[List[bmesh.types.BMFace]] = []
    for f in bm.faces:
        if f.index in visited:
            continue
        comp: List[bmesh.types.BMFace] = []
        stack = [f]
        visited.add(f.index)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for e in cur.edges:
                if len(e.link_faces) == 2:
                    for nb in e.link_faces:
                        if nb.index not in visited:
                            visited.add(nb.index)
                            stack.append(nb)
        shells.append(comp)
    shells.sort(key=len, reverse=True)
    return shells


def _load_main_albedo_pixels(mesh_obj: bpy.types.Object) -> Optional[Tuple[np.ndarray, int, int]]:
    """Load the character's primary albedo texture (slot 0) into a float32 (H, W, 4) NumPy array."""
    if not mesh_obj.data.materials:
        return None
    mat0 = mesh_obj.data.materials[0]
    if mat0 is None or not mat0.use_nodes or mat0.node_tree is None:
        return None
    img = None
    bsdf = next((n for n in mat0.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        bc_in = bsdf.inputs.get("Base Color")
        if bc_in and bc_in.is_linked:
            src = bc_in.links[0].from_node
            if src.type == "TEX_IMAGE" and src.image is not None:
                img = src.image
    if img is None:
        img = next((n.image for n in mat0.node_tree.nodes if n.type == "TEX_IMAGE" and n.image is not None), None)
    if img is None or img.size[0] <= 0 or img.size[1] <= 0:
        return None
    try:
        w_im, h_im = int(img.size[0]), int(img.size[1])
        px = np.empty(w_im * h_im * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        return px.reshape((h_im, w_im, 4)), w_im, h_im
    except Exception:
        return None


def detect_hair_and_brow_masks(
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
) -> Dict[str, Any]:
    """Universally segment eyebrows (3D brow shells OR painted texture brows) and hair/bangs
    on the post-repair mesh so:
    1. Eyebrows NEVER stretch or deform during eyeBlink / eyeLook expressions.
    2. Sculpted 3D brow caps move cohesively during browUp / browDown expressions.
    3. Hair bangs overhanging the forehead NEVER wiggle with eye or eyebrow bones!
    """
    mw = main_mesh.matrix_world.copy()
    forward_sign = float(analysis["forward_sign"])
    hb = analysis["head_bounds"]
    cx = float(hb["center_x"])
    head_h = float(hb["head_height"])
    head_d = float(hb["head_depth"])
    skin_srgb = analysis.get("appearance", {}).get("skin_srgb", [0.75, 0.58, 0.50])
    skin_r, skin_g, skin_b = float(skin_srgb[0]), float(skin_srgb[1]), float(skin_srgb[2])
    skin_lum = 0.299 * skin_r + 0.587 * skin_g + 0.114 * skin_b

    tex_pack = _load_main_albedo_pixels(main_mesh)

    bm = bmesh.new()
    bm.from_mesh(main_mesh.data)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    uv_l = bm.loops.layers.uv.active
    wcoords = [mw @ v.co for v in bm.verts]

    # Sample per-vertex albedo RGB & luminance cleanly via UV (None if untextured)
    v_rgb: Optional[List[Tuple[float, float, float]]] = None
    v_lum: Optional[List[float]] = None
    v_cdist: Optional[List[float]] = None
    if tex_pack is not None and uv_l is not None:
        px, w_im, h_im = tex_pack
        v_rgb = [(skin_r, skin_g, skin_b)] * len(bm.verts)
        v_lum = [skin_lum] * len(bm.verts)
        v_cdist = [0.0] * len(bm.verts)
        for v in bm.verts:
            if not v.link_loops:
                continue
            uv = v.link_loops[0][uv_l].uv
            ix = min(w_im - 1, max(0, int((uv.x % 1.0) * w_im)))
            iy = min(h_im - 1, max(0, int((uv.y % 1.0) * h_im)))
            r, g, b_c = float(px[iy, ix, 0]), float(px[iy, ix, 1]), float(px[iy, ix, 2])
            v_rgb[v.index] = (r, g, b_c)
            v_lum[v.index] = 0.299 * r + 0.587 * g + 0.114 * b_c
            v_cdist[v.index] = math.sqrt((r - skin_r) ** 2 + (g - skin_g) ** 2 + (b_c - skin_b) ** 2)

    shells = partition_manifold_face_shells(bm)
    main_shell_fs = set(shells[0]) if shells else set()
    main_shell_vids = {v.index for f in main_shell_fs for v in f.verts} if main_shell_fs else {v.index for v in bm.verts}

    # Build BVH of main shell ONLY so we can verify intact forehead skin behind candidate 3D brow caps!
    bvh_main = None
    if len(shells) > 1 and shells[0]:
        bm_m = bmesh.new()
        bm_m.from_mesh(main_mesh.data)
        bm_m.faces.ensure_lookup_table()
        non_main_fids = {f.index for sc in shells[1:] for f in sc}
        bmesh.ops.delete(bm_m, geom=[bm_m.faces[i] for i in non_main_fids], context="FACES")
        bmesh.ops.transform(bm_m, matrix=mw, verts=bm_m.verts)
        bvh_main = BVHTree.FromBMesh(bm_m)
        bm_m.free()

    # Resolve live eye centers & radii
    eye_specs: Dict[str, Tuple[Vector, float]] = {}
    for side, ename in (("L", "AI_Eye_L"), ("R", "AI_Eye_R")):
        eo = bpy.data.objects.get(ename)
        if eo is not None and len(eo.data.vertices) > 0:
            emw = eo.matrix_world
            ecs = [emw @ v.co for v in eo.data.vertices]
            ec = Vector((
                0.5 * (min(p.x for p in ecs) + max(p.x for p in ecs)),
                0.5 * (min(p.y for p in ecs) + max(p.y for p in ecs)),
                0.5 * (min(p.z for p in ecs) + max(p.z for p in ecs)),
            ))
            er = max((p - ec).length for p in ecs)
            eye_specs[side] = (ec, er)
        else:
            ei = analysis["eyes"][side]
            eye_specs[side] = (Vector(ei["center"]), float(ei["radius"]))

    avg_eye_z = 0.5 * (eye_specs["L"][0].z + eye_specs["R"][0].z)
    avg_eye_r = 0.5 * (eye_specs["L"][1] + eye_specs["R"][1])

    # Estimate front forehead skin Y coordinate (pure skin-colored vertices above eyes)
    fh_skin_fwds: List[float] = []
    for v in bm.verts:
        p = wcoords[v.index]
        if abs(p.x - cx) < 0.30 * float(hb["head_width"]) and (avg_eye_z + 0.35 * avg_eye_r) <= p.z <= (avg_eye_z + 2.4 * avg_eye_r):
            if v_cdist is None or v_cdist[v.index] < 0.18:
                fh_skin_fwds.append(p.y * forward_sign)
    if fh_skin_fwds:
        fh_skin_fwds.sort()
        forehead_y_fwd = fh_skin_fwds[int(0.75 * (len(fh_skin_fwds) - 1))]
    else:
        forehead_y_fwd = (0.5 * (eye_specs["L"][0].y + eye_specs["R"][0].y) + forward_sign * avg_eye_r) * forward_sign

    brow_info: Dict[str, Dict[str, Any]] = {}
    brow_shell_vids: Dict[str, Set[int]] = {"L": set(), "R": set()}
    all_brow_shell_vids: Set[int] = set()
    brow_shell_indices: Set[int] = set()

    # 1. Detect 3D eyebrow shells (e.g. Pixar Boy Shell 18 & 20) sitting cleanly over intact forehead skin!
    for side in ("L", "R"):
        ec, er = eye_specs[side]
        side_sgn = +1.0 if side == "L" else -1.0
        found_shell_vs: Set[int] = set()
        for si, fc in enumerate(shells[1:], start=1):
            if not (18 <= len(fc) <= 260):
                continue
            fset = set(fc)
            nm_e = sum(1 for f in fc for e in f.edges if any(nf not in fset for nf in e.link_faces))
            if nm_e > 6:
                continue
            vs = {v.index for f in fc for v in f.verts}
            pts = [wcoords[vi] for vi in vs]
            ctr = sum(pts, Vector()) / len(pts)
            x_span = max(p.x for p in pts) - min(p.x for p in pts)
            z_span = max(p.z for p in pts) - min(p.z for p in pts)
            if (
                (ctr.x - cx) * side_sgn > 0.004
                and abs(ctr.x - ec.x) < 1.55 * er
                and (ec.z + 0.45 * er) <= ctr.z <= (ec.z + 2.10 * er)
                and (ctr.y - ec.y) * forward_sign > 0.35 * er
                and x_span > 0.65 * er
                and z_span < 1.10 * er
            ):
                # Confirm intact forehead skin backing behind this 3D brow cap
                has_backing = False
                if bvh_main is not None:
                    ray_orig = Vector((ctr.x, ctr.y + forward_sign * 0.05, ctr.z))
                    ray_dir = Vector((0.0, -forward_sign, 0.0))
                    loc, _, _, _ = bvh_main.ray_cast(ray_orig, ray_dir, 0.12)
                    if loc is not None and abs((loc.y - ctr.y) * forward_sign) < 0.025:
                        has_backing = True
                if has_backing:
                    found_shell_vs.update(vs)
                    brow_shell_indices.add(si)
        if found_shell_vs:
            brow_shell_vids[side] = found_shell_vs
            all_brow_shell_vids.update(found_shell_vs)
            b_zs = [wcoords[vi].z for vi in found_shell_vs]
            brow_info[side] = {
                "detected": True,
                "is_3d_shell": True,
                "z_min": min(b_zs),
                "z_max": max(b_zs),
            }
            continue

        # 2. Per-column arched painted-eyebrow detection on bare forehead skin above eye (e.g. ipme.glb!).
        #    Scanning 7 horizontal columns from inner brow head to downward-curving outer brow tail
        #    makes detection immune to hair bangs overhanging one column AND tracks the curved tail!
        ap = analysis["eyes"][side].get("eyelid_aperture")
        upper_lid_z = float(ap["z_max"]) if ap else (ec.z + 0.45 * er)
        scan_z_start = min(upper_lid_z, ec.z + 0.50 * er) + max(0.0022, 0.20 * er)
        scan_z_end = ec.z + 2.35 * er
        col_floors: List[Tuple[float, float]] = []
        col_dark_vids: Set[int] = set()
        if v_lum is not None and v_cdist is not None:
            n_cols = 7
            sx_start = -0.95 * er
            sx_end = +1.95 * er
            col_w = (sx_end - sx_start) / n_cols
            bin_h = max(0.0014, 0.08 * er)
            for ci in range(n_cols):
                sx0 = sx_start + ci * col_w
                sx1 = sx0 + col_w
                bins: Dict[int, List[Tuple[int, float, float, float, float]]] = {}
                for v in bm.verts:
                    if v.index not in main_shell_vids:
                        continue
                    p = wcoords[v.index]
                    if not (scan_z_start <= p.z <= scan_z_end):
                        continue
                    sx = (p.x - ec.x) * side_sgn
                    if not (sx0 <= sx < sx1) or (p.x - cx) * side_sgn <= 0.002:
                        continue
                    # Strictly exclude overhanging front hair bangs (>5.5mm ahead of forehead), while
                    # allowing curved outer temple eyebrow tails back to 20% head_d behind center forehead!
                    pf = p.y * forward_sign
                    if pf > forehead_y_fwd + max(0.0055, 0.028 * head_d):
                        continue
                    if pf < forehead_y_fwd - max(0.032, 0.20 * head_d):
                        continue
                    bi = int((p.z - scan_z_start) / bin_h)
                    bins.setdefault(bi, []).append((v.index, p.x, p.z, v_lum[v.index], v_cdist[v.index]))

                saw_skin = False
                col_z_min = None
                col_xs: List[float] = []
                col_vs_hit: List[int] = []
                for bi in sorted(bins.keys()):
                    vals = bins[bi]
                    # Check if ANY pure skin vertex exists in this bin (immune to partial lash/hair shadow!)
                    if not saw_skin:
                        if any(x[3] >= 0.78 * skin_lum and x[4] <= 0.22 for x in vals):
                            saw_skin = True
                        continue
                    dark_in_bin = [x for x in vals if (x[3] < 0.79 * skin_lum or (x[3] < 0.85 * skin_lum and x[4] > 0.19))]
                    if dark_in_bin:
                        z_lo_b = min(x[2] for x in dark_in_bin)
                        if col_z_min is None:
                            col_z_min = z_lo_b
                        for x in dark_in_bin:
                            if x[2] <= col_z_min + max(0.014, 1.05 * er):
                                col_vs_hit.append(x[0])
                                col_xs.append(x[1])
                    elif col_z_min is not None and len(col_vs_hit) >= 1:
                        break

                if col_z_min is not None and col_vs_hit:
                    col_floors.append((sum(col_xs) / len(col_xs), col_z_min))
                    col_dark_vids.update(col_vs_hit)

        if len(col_floors) >= 2 and col_dark_vids:
            col_floors.sort(key=lambda t: t[0])
            b_zs = [wcoords[vi].z for vi in col_dark_vids]
            # Expand 1 lower border skin hop strictly inside main_shell_vids so UV-interpolated
            # transition triangles right below the painted brow NEVER stretch during blink!
            brow_guard_vids = set(col_dark_vids)
            for vi in col_dark_vids:
                for e in bm.verts[vi].link_edges:
                    o = e.other_vert(bm.verts[vi]).index
                    if o not in main_shell_vids:
                        continue
                    po = wcoords[o]
                    if po.z >= scan_z_start + 0.0012 and (po.y * forward_sign) <= forehead_y_fwd + max(0.0055, 0.028 * head_d):
                        brow_guard_vids.add(o)
            brow_info[side] = {
                "detected": True,
                "is_3d_shell": False,
                "z_min": min(b_zs),
                "z_max": min(max(b_zs), min(b_zs) + max(0.018, 1.25 * er)),
                "floor_pts": col_floors,
                "painted_vids": brow_guard_vids,
            }
        else:
            brow_info[side] = {
                "detected": False,
                "is_3d_shell": False,
                "z_min": ec.z + 1.05 * er,
                "z_max": ec.z + 1.65 * er,
                "floor_pts": [],
                "painted_vids": set(),
            }

    # Synchronize & symmetrically complete L <-> R painted eyebrows cleanly: if hair bangs partially
    # obscure one eyebrow (e.g. outer Left brow tail on ipme.glb), complete BOTH sides across the full
    # symmetric painted-brow band strictly on main_shell_vids so neither brow tail gets eaten by hair_vids!
    has_painted_l = brow_info["L"]["detected"] and not brow_info["L"]["is_3d_shell"]
    has_painted_r = brow_info["R"]["detected"] and not brow_info["R"]["is_3d_shell"]
    if has_painted_l or has_painted_r:
        if has_painted_l and has_painted_r:
            z_lo_sync = min(brow_info["L"]["z_min"], brow_info["R"]["z_min"])
            z_hi_sync = max(brow_info["L"]["z_max"], brow_info["R"]["z_max"])
            if abs(brow_info["L"]["z_min"] - brow_info["R"]["z_min"]) < 0.010:
                brow_info["L"]["z_min"] = z_lo_sync
                brow_info["R"]["z_min"] = z_lo_sync
            brow_info["L"]["z_max"] = z_hi_sync
            brow_info["R"]["z_max"] = z_hi_sync
        else:
            src_s = "L" if has_painted_l else "R"
            dst_s = "R" if src_s == "L" else "L"
            src_floors = brow_info[src_s].get("floor_pts", [])
            mir_floors = sorted([(2.0 * cx - fx, fz) for fx, fz in src_floors], key=lambda t: t[0])
            brow_info[dst_s] = {
                "detected": True,
                "is_3d_shell": False,
                "z_min": brow_info[src_s]["z_min"],
                "z_max": brow_info[src_s]["z_max"],
                "floor_pts": mir_floors,
                "painted_vids": set(),
            }
            z_lo_sync = float(brow_info[src_s]["z_min"])
            z_hi_sync = float(brow_info[src_s]["z_max"])

        # Complete full symmetric painted-brow vertex masks on BOTH sides strictly on main_shell_vids!
        if v_lum is not None:
            for side_c in ("L", "R"):
                ec_d, er_d = eye_specs[side_c]
                dst_sgn = +1.0 if side_c == "L" else -1.0
                z0_m = float(brow_info[side_c]["z_min"]) - 0.0015
                z1_m = float(brow_info[side_c]["z_max"]) + 0.0020
                cur_pb = set(brow_info[side_c].get("painted_vids", set()))
                added_pb: Set[int] = set()
                for vi in main_shell_vids:
                    p = wcoords[vi]
                    sx = (p.x - ec_d.x) * dst_sgn
                    if (
                        (p.x - cx) * dst_sgn > 0.002
                        and -0.95 * er_d <= sx <= 2.10 * er_d
                        and z0_m <= p.z <= z1_m
                        and (p.y * forward_sign) <= forehead_y_fwd + max(0.0055, 0.028 * head_d)
                        and (p.y * forward_sign) >= forehead_y_fwd - max(0.032, 0.20 * head_d)
                        and v_lum[vi] < 0.84 * skin_lum
                    ):
                        added_pb.add(vi)
                cur_pb.update(added_pb)
                extra_g: Set[int] = set()
                for vi in added_pb:
                    for e in bm.verts[vi].link_edges:
                        o = e.other_vert(bm.verts[vi]).index
                        if o not in main_shell_vids:
                            continue
                        po = wcoords[o]
                        if po.z >= z0_m - 0.0020 and (po.y * forward_sign) <= forehead_y_fwd + max(0.0055, 0.028 * head_d):
                            extra_g.add(o)
                cur_pb.update(extra_g)
                brow_info[side_c]["painted_vids"] = cur_pb
                if cur_pb:
                    brow_info[side_c]["z_max"] = max(
                        float(brow_info[side_c]["z_max"]),
                        min(max(wcoords[vi].z for vi in cur_pb), z0_m + max(0.022, 1.45 * er_d)),
                    )

    # Collect per-side painted brow sets & dark painted-eyelash vertex mask near each eye opening
    painted_brow_vids: Dict[str, Set[int]] = {
        s: set(brow_info[s].pop("painted_vids", set())) for s in ("L", "R")
    }
    brow_floor_pts: Dict[str, List[Tuple[float, float]]] = {
        s: list(brow_info[s].pop("floor_pts", [])) for s in ("L", "R")
    }
    dark_lash_vids: Dict[str, Set[int]] = {"L": set(), "R": set()}
    if v_lum is not None:
        for side in ("L", "R"):
            ec, er = eye_specs[side]
            side_sgn = +1.0 if side == "L" else -1.0
            bz_cap = float(brow_info[side]["z_min"]) - 0.0020
            for v in bm.verts:
                vi = v.index
                if vi in all_brow_shell_vids or vi in painted_brow_vids[side]:
                    continue
                p = wcoords[vi]
                if (
                    (p.x - cx) * side_sgn > 0.002
                    and abs(p.x - ec.x) < 1.38 * er
                    and (ec.z - 0.35 * er) <= p.z <= min(ec.z + 0.90 * er, bz_cap)
                    and (p.y - ec.y) * forward_sign > 0.20 * er
                    and v_lum[vi] < 0.72 * skin_lum
                ):
                    dark_lash_vids[side].add(vi)

    # 3. Universal Hair & Front-Overhanging Bangs Mask (`hair_vids`)!
    hair_vids: Set[int] = set()
    brow_z_min_global = min(brow_info["L"]["z_min"], brow_info["R"]["z_min"])
    brow_z_max_global = max(brow_info["L"]["z_max"], brow_info["R"]["z_max"])
    has_any_brows = brow_info["L"]["detected"] or brow_info["R"]["detected"]
    all_painted_brow_vids = painted_brow_vids["L"] | painted_brow_vids["R"]

    # 3a. Detached non-main hair shells strictly above eyes (excluding 3D brow caps & eye/lash islands!)
    for si, fc in enumerate(shells[1:], start=1):
        if si in brow_shell_indices or len(fc) < 3:
            continue
        vs = {v.index for f in fc for v in f.verts}
        pts = [wcoords[vi] for vi in vs]
        ctr = sum(pts, Vector()) / len(pts)
        # Must sit above the eyebrow/upper-eye zone (hair bangs/strands/cap)
        if ctr.z > max(avg_eye_z + 0.75 * avg_eye_r, brow_z_min_global):
            hair_vids.update(vs)

    # 3b. Texture-guided welded hair & front-overhanging bangs (e.g. Boy's & ipme's spiky bangs!)
    if v_cdist is not None and v_lum is not None:
        bang_protrude_thresh = max(0.0060, 0.030 * head_d)
        high_hair_z = (brow_z_max_global + max(0.004, 0.022 * head_h)) if has_any_brows else (avg_eye_z + 1.85 * avg_eye_r)
        eye_x_span = max(abs(eye_specs["L"][0].x - cx) + 2.10 * eye_specs["L"][1], abs(eye_specs["R"][0].x - cx) + 2.10 * eye_specs["R"][1])
        for v in bm.verts:
            vi = v.index
            if vi in all_brow_shell_vids or vi in all_painted_brow_vids:
                continue
            p = wcoords[vi]
            if p.z < avg_eye_z + 0.35 * avg_eye_r:
                continue
            cd = v_cdist[vi]
            # Must visually differ from facial skin color (leaves bald heads like Thanos & Nailong 100% untouched!)
            if cd < 0.22:
                continue
            pf = p.y * forward_sign
            # Case i: Front-overhanging bangs sticking strictly in front of the forehead skin!
            if p.z >= brow_z_min_global - 0.002 and pf > forehead_y_fwd + bang_protrude_thresh:
                hair_vids.add(vi)
                continue
            # Never grab flat forehead/outer-brow skin vertices on main_shell_vids below high_hair_z!
            if (
                vi in main_shell_vids
                and p.z < high_hair_z
                and abs(p.x - cx) <= eye_x_span
                and pf >= forehead_y_fwd - max(0.032, 0.20 * head_d)
            ):
                continue
            # Case ii: High scalp/hairline strictly above the top of the eyebrows!
            if p.z >= high_hair_z and cd > 0.24:
                hair_vids.add(vi)
                continue
            # Case iii: Side/back hair mass behind eye plane!
            if p.z >= avg_eye_z + 0.20 * avg_eye_r and (p.y - eye_specs["L"][0].y) * forward_sign < -0.10 * head_d and cd > 0.24:
                hair_vids.add(vi)

        # Expand 1 topological hop strictly into adjacent dark non-skin bang/hair underside vertices
        if hair_vids:
            extra_hair: Set[int] = set()
            for vi in hair_vids:
                for e in bm.verts[vi].link_edges:
                    o = e.other_vert(bm.verts[vi]).index
                    if o in hair_vids or o in all_brow_shell_vids or o in all_painted_brow_vids:
                        continue
                    po = wcoords[o]
                    if po.z >= brow_z_min_global and v_cdist[o] > 0.24:
                        # Only grab underside of bangs (not skin or painted eyebrows sitting flat on forehead!)
                        if po.z >= high_hair_z or (po.y * forward_sign) > forehead_y_fwd + 0.0040:
                            extra_hair.add(o)
            hair_vids.update(extra_hair)

    # Sample dark lash/hair RGB for procedural eyelashes (when needed)
    lash_samples: List[Tuple[float, float, float]] = []
    if v_rgb is not None and v_lum is not None:
        for vi in (all_brow_shell_vids or all_painted_brow_vids or hair_vids):
            if v_lum[vi] < 0.40 * skin_lum:
                lash_samples.append(v_rgb[vi])
    if lash_samples:
        lash_samples.sort(key=lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2])
        mid = lash_samples[len(lash_samples) // 3]
        lash_rgb = [round(mid[0] * 0.72, 4), round(mid[1] * 0.72, 4), round(mid[2] * 0.72, 4)]
    else:
        lash_rgb = [0.055, 0.040, 0.036]

    bm.free()
    return {
        "brows": brow_info,
        "brow_shell_vids": brow_shell_vids,
        "all_brow_shell_vids": all_brow_shell_vids,
        "painted_brow_vids": painted_brow_vids,
        "brow_floor_pts": brow_floor_pts,
        "dark_lash_vids": dark_lash_vids,
        "hair_vids": hair_vids,
        "forehead_y_fwd": forehead_y_fwd,
        "lash_rgb": lash_rgb,
    }
