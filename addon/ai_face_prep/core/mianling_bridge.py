# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
"""One-Click Faceit Setup, Auto-Landmark Fitting, Rigging, Binding, ARKit Baking & Demo Animation.

Bridges AI Face Prep's repaired character meshes directly into Faceit v2.3+:
1. Registers main body/head mesh + AI_Eye_L/R + AI_Upper/Lower_Teeth + AI_Tongue with Faceit.
2. Assigns `mianling_main` strictly to the single main connected component (0 Faceit warnings).
3. Loads Faceit's asymmetric 72-point landmark template and fits every vertex to the character's
   exact measured facial anatomy via piecewise anatomical warping + BVH surface projection.
4. Sets exact Eye, Teeth, and Jaw pivots.
5. Runs Faceit Generate Rig -> Smart Bind -> Load ARKit 52 Expressions -> Bake ARKit Shape Keys.
6. Generates a multi-expression test animation (blinks, eye gazes, scowl, jaw open roar showing
   3D teeth & oral cavity, tongue out, smirk + subtle body head rotation) compatible with Blender 5.0.
"""

from __future__ import annotations

import importlib
import json
import math
import numpy as np

from .jaw_geometry import rotate_jaw, lip_gap
from .smile_guard import FoldMetric, cap_chin_delta, damp_new_folds
from .tongue_corridor import LinearTongueCorridor, solve_multi_jaw_to_dz
from typing import Any, Dict, List, Optional, Set, Tuple

import bmesh
import bpy
from mathutils import Euler, Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

from .eye_repair import _add_body_head_rigging
from .face_analyzer import detect_hair_and_brow_masks, find_body_armature, world_normal_matrix
from .texture_generator import clean_painted_eyelid_texture_uvs, synthesize_eyelash_material, eyelid_atlas_source


# ---- Faceit 72-vertex asymmetric landmark semantic groups ----
# Verified against Faceit v2.3.73 resources/FaceitLandmarks.blend ('mianling_landmarks_asymmetric')
_EYE_LANDMARKS_L = {29, 30, 32, 34, 37, 41, 44, 45}  # lower lid (29,30,34), inner(32), outer(41), upper(37,44,45)
_EYE_LANDMARKS_R = {28, 31, 33, 35, 38, 42, 43, 46}
_MOUTH_LANDMARKS = {6, 7, 8, 9, 10, 11, 12, 13}
_OUTER_CONTOUR_L = {19, 25, 49, 59, 69}
_OUTER_CONTOUR_R = {20, 24, 50, 60, 68}


# Internal engine compatibility contract. The legacy operator IDs and scene
# identifiers remain stable for existing .blend files and repair algorithms.
_FACE_REQUIRED_OPS = (
    "generate_rig", "smart_bind", "append_action_to_mianling_rig",
    "generate_shapekeys", "face_object_warning_check",
)


def ensure_mianling_available() -> Tuple[bool, str]:
    """Verify that this addon's own engine owns the compatible interface."""
    from .. import mianling
    if not mianling.is_registered():
        return False, "面灵内置动画引擎未注册，请重新启用本插件。"
    scene = bpy.context.scene
    if scene is None or not hasattr(scene, "mianling_face_objects"):
        return False, "面灵场景属性未就绪。"
    try:
        for name in _FACE_REQUIRED_OPS:
            getattr(bpy.ops.mianling, name).get_rna_type()
    except Exception:
        return False, "面灵操作接口不完整，请重启 Blender。"
    return True, "面灵内置动画引擎已就绪"


def _import_mianling_submodule(subpath: str):
    """Always import from the internal package belonging to this addon."""
    from .. import mianling
    ok, message = ensure_mianling_available()
    if not ok:
        raise ImportError(message)
    return importlib.import_module(f"{mianling.__name__}.{subpath}")


def assign_single_island_mianling_main(main_mesh: bpy.types.Object, head_z_ref: float, nose_tip_hint: Optional[Vector] = None) -> int:
    """Assign `mianling_main` strictly to the single connected component containing the head.

    Prevents Faceit's MAIN_GROUP multi-island warning when a character FBX/GLB contains
    separate clothing, shoes, floating eyebrows, or armor islands.
    """
    bm = bmesh.new()
    bm.from_mesh(main_mesh.data)
    bm.verts.ensure_lookup_table()
    mw = main_mesh.matrix_world

    visited: Set[int] = set()
    comps: List[List[int]] = []
    for v in bm.verts:
        if v.index in visited:
            continue
        stack = [v]
        visited.add(v.index)
        comp = []
        while stack:
            cur = stack.pop()
            comp.append(cur.index)
            for e in cur.link_edges:
                o = e.other_vert(cur)
                if o.index not in visited:
                    visited.add(o.index)
                    stack.append(o)
        comps.append(comp)

    # Choose the substantial component (>200 verts) closest to the nose_tip / containing head verts!
    best_comp: List[int] = []
    if nose_tip_hint is not None:
        best_score = -1e9
        for comp in comps:
            if len(comp) < 200:
                continue
            near_cnt = sum(1 for vi in comp if ((mw @ bm.verts[vi].co) - nose_tip_hint).length < 0.08)
            score = near_cnt * 100.0 + len(comp) * 0.01
            if score > best_score:
                best_score = score
                best_comp = comp
    if not best_comp and comps:
        best_comp = max(comps, key=len)
    bm.free()

    vg = main_mesh.vertex_groups.get("mianling_main")
    if vg is not None:
        main_mesh.vertex_groups.remove(vg)
    vg = main_mesh.vertex_groups.new(name="mianling_main")
    if best_comp:
        vg.add(best_comp, 1.0, "REPLACE")
    return len(best_comp)


def _put_body_armature_in_rest(arm_obj: Optional[bpy.types.Object]) -> None:
    if arm_obj is None:
        return
    arm_obj.data.pose_position = "POSE"
    for pb in arm_obj.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)


def register_objects_in_faceit(
    context: bpy.types.Context,
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
    extra_parts: Optional[List[bpy.types.Object]] = None,
) -> List[bpy.types.Object]:
    """Register main mesh + generated eyes/teeth/tongue in Faceit Setup and verify 0 warnings."""
    scene = context.scene
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    arm_obj, head_bone, _ = find_body_armature(main_mesh)
    _put_body_armature_in_rest(arm_obj)

    if arm_obj is not None:
        if hasattr(scene, "mianling_body_armature"):
            scene.mianling_body_armature = arm_obj
        if head_bone and hasattr(scene, "mianling_body_armature_head_bone"):
            scene.mianling_body_armature_head_bone = head_bone

    # Assign strict single-island mianling_main (component owning the head/nose!)
    nose_hint = Vector(analysis["landmarks_summary"]["nose_tip"])
    assign_single_island_mianling_main(main_mesh, float(analysis["head_bounds"]["z_top"]), nose_tip_hint=nose_hint)

    # Gather facial part objects. The no-tooth mode retains gum-only meshes
    # under the original dental names so the native jaw weighting works.
    if main_mesh.get("afp_no_tongue") and bpy.data.objects.get("AI_Tongue") is not None:
        raise RuntimeError("无舌头模式检测到意外 AI_Tongue；停止绑定，避免混入旧部件。")
    if main_mesh.get("afp_toothless"):
        for name in ("AI_Upper_Teeth", "AI_Lower_Teeth"):
            gum = bpy.data.objects.get(name)
            if gum is None or gum.type != "MESH" or not gum.get("afp_gum_only"):
                raise RuntimeError("无牙模式牙龈部件缺失或含有非预期牙列："+name)
    parts: List[bpy.types.Object] = [main_mesh]
    if extra_parts is None:
        for nm in ("AI_Eye_L", "AI_Eye_R", "AI_Upper_Teeth", "AI_Lower_Teeth", "AI_Tongue"):
            o = bpy.data.objects.get(nm)
            if o is not None and o.type == "MESH":
                parts.append(o)
    else:
        for o in extra_parts:
            if o is not None and o.type == "MESH" and o not in parts:
                parts.append(o)

    # Clear & populate scene.mianling_face_objects cleanly
    scene.mianling_face_objects.clear()
    for obj in parts:
        item = scene.mianling_face_objects.add()
        item.name = obj.name
        item.obj_pointer = obj

    # Run Faceit warning check
    try:
        bpy.ops.mianling.face_object_warning_check("EXEC_DEFAULT", item_name="ALL")
    except Exception:
        pass

    return parts


def _build_main_head_bvh(main_mesh: bpy.types.Object) -> Tuple[BVHTree, bmesh.types.BMesh]:
    """Build a world-space BVHTree of ONLY the mianling_main single connected island."""
    bm = bmesh.new()
    bm.from_mesh(main_mesh.data)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    vg = main_mesh.vertex_groups.get("mianling_main")
    if vg is not None:
        dvert_layer = bm.verts.layers.deform.active
        if dvert_layer is not None:
            h_idx = vg.index
            del_vs = [v for v in bm.verts if h_idx not in v[dvert_layer]]
            if del_vs and len(del_vs) < len(bm.verts):
                bmesh.ops.delete(bm, geom=del_vs, context="VERTS")

    mw = main_mesh.matrix_world
    for v in bm.verts:
        v.co = mw @ v.co
    bm.normal_update()
    bvh = BVHTree.FromBMesh(bm)
    return bvh, bm


def _measure_face_half_width_at_z(
    bm_world: bmesh.types.BMesh,
    cx: float,
    z: float,
    band: float,
    front_y: float,
    forward_sign: float,
    head_d: float,
    side_sign: float,
) -> float:
    """Measure lateral width of the front half of the head at height z (excluding ears)."""
    pts = [
        v.co
        for v in bm_world.verts
        if abs(v.co.z - z) < band
        and (v.co.x - cx) * side_sign > 0
        # Front face cheek/jaw/temple region (in front of ears!)
        and (v.co.y * forward_sign) > (front_y * forward_sign - 0.58 * head_d)
    ]
    if not pts:
        return 0.04
    xs = sorted(abs(p.x - cx) for p in pts)
    # 95th percentile captures true cheekbone/temple contour while avoiding ear tips
    idx = min(len(xs) - 1, int(0.95 * len(xs)))
    return xs[idx]


def auto_fit_mianling_landmarks(
    context: bpy.types.Context,
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
) -> bpy.types.Object:
    """Spawn Faceit's 72-point asymmetric landmarks and snap every vertex accurately onto the head."""
    scene = context.scene
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    fdata = _import_mianling_submodule("core.mianling_data")
    futils = _import_mianling_submodule("core.mianling_utils")
    pivot_mod = _import_mianling_submodule("rigging.pivot_manager")

    mianling_coll = futils.get_mianling_collection()

    # Remove any old mianling_landmarks object
    old_lm = bpy.data.objects.get("mianling_landmarks")
    if old_lm is not None:
        bpy.data.objects.remove(old_lm, do_unlink=True)

    # Always use asymmetric 72-vert landmarks so characters with slight X offset (e.g. +0.0012m)
    # get millimeter-exact left & right eye/lip alignment without shifting the user's rigged character!
    scene.mianling_asymmetric = True

    lm_filepath = fdata.get_landmarks_file()
    lm_obj = fdata.append_template_object(lm_filepath, "facial_landmarks_asymmetric", "MESH")
    mianling_coll.objects.link(lm_obj)
    lm_obj.name = "mianling_landmarks"
    lm_obj.rotation_euler = (0.0, 0.0, 0.0)
    lm_obj.scale = (1.0, 1.0, 1.0)

    # Gather exact character measurements (prefer live generated AI_Eye_L/R centers if present!)
    hb = analysis["head_bounds"]
    lm_sum = analysis["landmarks_summary"]
    forward_sign = float(analysis["forward_sign"])
    cx = float(hb["center_x"])
    z_chin = float(hb["z_chin"])
    z_top = float(hb["z_top"])
    head_h = float(hb["head_height"])
    head_d = float(hb["head_depth"])

    eye_l_obj = bpy.data.objects.get("AI_Eye_L")
    eye_r_obj = bpy.data.objects.get("AI_Eye_R")
    if eye_l_obj and eye_r_obj and len(eye_l_obj.data.vertices) > 0 and len(eye_r_obj.data.vertices) > 0:
        bpy.context.view_layer.update()
        el_ws = [eye_l_obj.matrix_world @ v.co for v in eye_l_obj.data.vertices]
        er_ws = [eye_r_obj.matrix_world @ v.co for v in eye_r_obj.data.vertices]
        eye_l = Vector((
            0.5 * (min(c.x for c in el_ws) + max(c.x for c in el_ws)),
            0.5 * (min(c.y for c in el_ws) + max(c.y for c in el_ws)),
            0.5 * (min(c.z for c in el_ws) + max(c.z for c in el_ws)),
        ))
        eye_r = Vector((
            0.5 * (min(c.x for c in er_ws) + max(c.x for c in er_ws)),
            0.5 * (min(c.y for c in er_ws) + max(c.y for c in er_ws)),
            0.5 * (min(c.z for c in er_ws) + max(c.z for c in er_ws)),
        ))
        eye_r_rad = 0.25 * (
            (max(c.x for c in el_ws) - min(c.x for c in el_ws))
            + (max(c.x for c in er_ws) - min(c.x for c in er_ws))
        )
        cx = 0.5 * (eye_l.x + eye_r.x)
    else:
        eye_l = Vector(lm_sum["eye_center_L"])
        eye_r = Vector(lm_sum["eye_center_R"])
        eye_r_rad = float(analysis["eyes"]["L"]["radius"])

    eye_z = 0.5 * (eye_l.z + eye_r.z)
    mouth_z = float(analysis["mouth"]["mouth_z"])
    lip_y = float(analysis["mouth"]["lip_outer_y"])

    # CRITICAL: Place mianling_landmarks origin right at the chin center so MianLingRig
    # inherits the head origin and computes accurate uniform expression scale factors!
    lm_origin = Vector((cx, lip_y, z_chin))
    lm_obj.location = lm_origin
    mouth_half_w = max(0.012, 0.5 * float(lm_sum["mouth_width"]))
    nose_tip = Vector(lm_sum["nose_tip"])
    z_nose = float(nose_tip.z)
    z_forehead = z_top - 0.13 * head_h

    # Ensure strictly monotonic vertical anchors for piecewise linear Z warp
    z_mouth_c = max(z_chin + 0.16 * head_h, min(z_nose - 0.10 * head_h, mouth_z))
    z_nose_c = max(z_mouth_c + 0.10 * head_h, min(eye_z - 0.08 * head_h, z_nose))
    z_eye_c = max(z_nose_c + 0.08 * head_h, min(z_forehead - 0.15 * head_h, eye_z))

    # Piecewise vertical anchor mapping: canonical_z -> world_z
    z_anchors = [
        (-0.0792, z_chin - 0.045 * head_h),
        (0.0003, z_chin + 0.015 * head_h),
        (0.4053, z_mouth_c),
        (0.7240, z_nose_c),
        (1.0260, z_eye_c),
        (1.5004, z_forehead),
        (1.5767, min(z_top - 0.06 * head_h, z_forehead + 0.045 * head_h)),
    ]

    def map_z(zc: float) -> float:
        if zc <= z_anchors[0][0]:
            k0, v0 = z_anchors[0]
            k1, v1 = z_anchors[1]
            return v0 + (zc - k0) * (v1 - v0) / max(k1 - k0, 1e-6)
        for i in range(len(z_anchors) - 1):
            k0, v0 = z_anchors[i]
            k1, v1 = z_anchors[i + 1]
            if k0 <= zc <= k1:
                t = (zc - k0) / max(k1 - k0, 1e-6)
                return v0 * (1.0 - t) + v1 * t
        k0, v0 = z_anchors[-2]
        k1, v1 = z_anchors[-1]
        return v1 + (zc - k1) * (v1 - v0) / max(k1 - k0, 1e-6)

    bvh, bm_world = _build_main_head_bvh(main_mesh)
    try:
        # Measure actual face width at key heights (jaw, mouth, cheek, eye/temple)
        w_jaw_l = _measure_face_half_width_at_z(bm_world, cx, z_chin + 0.22 * head_h, 0.06 * head_h, lip_y, forward_sign, head_d, +1.0)
        w_jaw_r = _measure_face_half_width_at_z(bm_world, cx, z_chin + 0.22 * head_h, 0.06 * head_h, lip_y, forward_sign, head_d, -1.0)
        w_temple_l = _measure_face_half_width_at_z(bm_world, cx, z_eye_c + 0.05 * head_h, 0.07 * head_h, lip_y, forward_sign, head_d, +1.0)
        w_temple_r = _measure_face_half_width_at_z(bm_world, cx, z_eye_c + 0.05 * head_h, 0.07 * head_h, lip_y, forward_sign, head_d, -1.0)

        # Raycast origin in front of the entire face
        ray_front_y = nose_tip.y + forward_sign * (0.45 * head_d)
        ray_dir = Vector((0.0, -forward_sign, 0.0))

        # Canonical eye center & half-span in FaceitLandmarks template:
        # inner corner x=0.1967, outer corner x=0.5335 -> center x=0.3651, half_w=0.1684; z center=1.026, half_h=0.095
        can_eye_cx = 0.3651
        can_eye_cz = 1.0260
        can_eye_hw = 0.1684
        can_eye_hh = 0.0950

        # Canonical mouth half-width = 0.2600, canonical upper/lower lip vertical offset = +/- 0.067
        can_mouth_hw = 0.2600

        # Compute exact world positions for all 72 vertices
        for idx, v in enumerate(lm_obj.data.vertices):
            xc, _, zc = v.co.x, v.co.y, v.co.z
            side_sgn = 1.0 if xc > 1e-4 else (-1.0 if xc < -1e-4 else 0.0)

            if idx in _EYE_LANDMARKS_L or idx in _EYE_LANDMARKS_R:
                # Map eyelid ring tightly onto the ACTUAL eyelid margins hugging the eyeball front
                # (NOT onto an overhanging brow ridge!). If open eyelid_aperture was measured directly
                # (e.g. Pixar/cartoon big eyes), fit exact aperture bounds!
                side_k = "L" if idx in _EYE_LANDMARKS_L else "R"
                ec = eye_l if side_k == "L" else eye_r
                dx_norm = (abs(xc) - can_eye_cx) / can_eye_hw
                dz_norm = (zc - can_eye_cz) / can_eye_hh
                ap = analysis["eyes"][side_k].get("eyelid_aperture")
                if ap:
                    ap_cx = 0.5 * (ap["x_min"] + ap["x_max"])
                    ap_cz = 0.5 * (ap["z_min"] + ap["z_max"])
                    ap_hw = 0.5 * (ap["x_max"] - ap["x_min"])
                    ap_hh = 0.5 * (ap["z_max"] - ap["z_min"])
                    tx = ap_cx + (dx_norm * ap_hw * 0.98) * (1.0 if side_k == "L" else -1.0)
                    tz = ap_cz + dz_norm * (ap_hh * 0.96)
                    ty = ec.y + forward_sign * (eye_r_rad * max(0.55, 0.98 - 0.28 * (dx_norm * dx_norm)))
                else:
                    tx = ec.x + (dx_norm * eye_r_rad * 0.96) * (1.0 if side_k == "L" else -1.0)
                    # Tight upper lid margin (+0.24*r) & lower lid margin (-0.30*r) stay strictly below brow ridge!
                    vert_scale = 0.24 if dz_norm >= 0.0 else 0.30
                    tz = ec.z + dz_norm * (eye_r_rad * vert_scale)
                    ty = ec.y + forward_sign * (eye_r_rad * max(0.60, 0.98 - 0.25 * (dx_norm * dx_norm)))
                cp_loc, _, _, _ = bvh.find_nearest(Vector((tx, ty, tz)))
                # Accept nearest mesh point only if it didn't jump forward onto overhanging brow ridge!
                if cp_loc is not None and abs(cp_loc.y - ty) < eye_r_rad * 0.45 and abs(cp_loc.z - tz) < eye_r_rad * 0.40:
                    wpos = cp_loc
                else:
                    wpos = Vector((tx, ty, tz))
                v.co = wpos - lm_origin
                continue
            elif idx in _MOUTH_LANDMARKS:
                # Map mouth corners & upper/lower lip rolls tightly around actual mouth
                tx = cx + (xc / can_mouth_hw) * mouth_half_w
                dz_m = (zc - 0.4053) / 0.067
                # Keep upper/lower lip landmarks firmly on their respective vermilion rolls (~0.045 * head_h)
                tz = z_mouth_c + dz_m * (0.044 * head_h)
            else:
                tz = map_z(zc)
                # Blend lateral scale smoothly between inner-face scale (eye_sep) and outer face contour width
                face_hw = w_temple_l if side_sgn >= 0 else w_temple_r
                jaw_hw = w_jaw_l if side_sgn >= 0 else w_jaw_r
                z_frac = max(0.0, min(1.0, (tz - z_chin) / max(head_h, 1e-5)))
                local_hw = jaw_hw * (1.0 - z_frac) + face_hw * z_frac

                if abs(xc) < 1e-4:
                    tx = cx
                elif idx in _OUTER_CONTOUR_L or idx in _OUTER_CONTOUR_R:
                    tx = cx + side_sgn * (abs(xc) / 0.7163) * (local_hw * 0.96)
                else:
                    # Inner face landmarks (nose wings, brows, cheeks, chin side, forehead)
                    inner_scale = (abs(eye_l.x - cx) if side_sgn > 0 else abs(eye_r.x - cx)) / can_eye_cx
                    outer_scale = (local_hw * 0.94) / 0.7163
                    blend = min(1.0, max(0.0, (abs(xc) - 0.25) / 0.42))
                    sc = inner_scale * (1.0 - blend) + outer_scale * blend
                    tx = cx + xc * sc

            # Project (tx, tz) onto the front face mesh via BVH raycast!
            ray_orig = Vector((tx, ray_front_y, tz))
            hit_loc, _, _, _ = bvh.ray_cast(ray_orig, ray_dir, head_d * 1.6)
            if hit_loc is not None:
                # For eyelid landmarks, make sure raycast landed on the eyelid surface (not deep back of socket!)
                if idx in _EYE_LANDMARKS_L or idx in _EYE_LANDMARKS_R:
                    ec = eye_l if idx in _EYE_LANDMARKS_L else eye_r
                    if (hit_loc.y - ec.y) * forward_sign < 0.20 * eye_r_rad:
                        hit_loc = Vector((tx, ec.y + forward_sign * (0.85 * eye_r_rad), tz))
                wpos = hit_loc
            else:
                # Near jaw/temple silhouette edge: use closest point on main face mesh!
                approx_y = lip_y - forward_sign * (0.28 * head_d if abs(xc) > 0.55 else 0.08 * head_d)
                cp_loc, _, _, _ = bvh.find_nearest(Vector((tx, approx_y, tz)))
                wpos = cp_loc if cp_loc is not None else Vector((tx, approx_y, tz))

            v.co = wpos - lm_origin

        lm_obj.data.update()
    finally:
        bm_world.free()

    # Set Faceit landmark state = 4 (projected & ready for Generate Rig!)
    lm_obj["state"] = 4

    # Set exact eye pivots from generated eyeballs
    scene.mianling_eye_pivot_placement = "AUTO"
    scene.mianling_eye_pivot_point_L = eye_l
    scene.mianling_eye_pivot_point_R = eye_r
    try:
        pivot_mod.PivotManager.symmetric = False
        pivot_mod.PivotManager.initialize_pivots(context)
        # Ensure exact eyeball centers remain authoritative
        scene.mianling_eye_pivot_point_L = eye_l
        scene.mianling_eye_pivot_point_R = eye_r
        pivot_mod.PivotManager.save_pivots(context)
    except Exception:
        pass

    return lm_obj


def _ensure_tongue_bone_weights(
    mianling_rig: bpy.types.Object,
    parts: List[bpy.types.Object],
    forward_sign: float,
) -> None:
    """Guarantee smooth normalized DEF-tongue / DEF-tongue.001 / DEF-tongue.002 weights
    on any registered tongue object (in case Blender weight_from_bones returned 0 weights)."""
    tongue_bone_names = ["DEF-tongue", "DEF-tongue.001", "DEF-tongue.002"]
    present_bones = [bn for bn in tongue_bone_names if bn in mianling_rig.data.bones]
    if not present_bones:
        return

    for obj in parts:
        if obj.vertex_groups.get("mianling_tongue") is None:
            continue
        # Check if Faceit already produced valid nonzero tongue weights
        has_weights = False
        for bn in present_bones:
            vg = obj.vertex_groups.get(bn)
            if vg is None:
                continue
            for v in obj.data.vertices:
                for g in v.groups:
                    if g.group == vg.index and g.weight > 0.05:
                        has_weights = True
                        break
                if has_weights:
                    break
            if has_weights:
                break
        if has_weights:
            continue

        # Compute smooth analytical skinning along the tongue's tip->root axis!
        # In MianLingRig: DEF-tongue is front tip, DEF-tongue.001 is mid blade, DEF-tongue.002 is back root.
        mw = obj.matrix_world
        ys = [(mw @ v.co).y * forward_sign for v in obj.data.vertices]
        if not ys:
            continue
        y_back, y_tip = min(ys), max(ys)
        span = max(y_tip - y_back, 1e-5)

        vgs = {}
        for bn in present_bones:
            vgs[bn] = obj.vertex_groups.get(bn) or obj.vertex_groups.new(name=bn)

        # Smooth Gaussian centers along normalized t in [0=root, 1=tip]:
        # DEF-tongue.002 at t=0.12 (root), DEF-tongue.001 at t=0.52 (mid), DEF-tongue at t=0.90 (tip)
        centers = {"DEF-tongue.002": 0.12, "DEF-tongue.001": 0.52, "DEF-tongue": 0.90}
        sigma = 0.30
        for v in obj.data.vertices:
            t = ((mw @ v.co).y * forward_sign - y_back) / span
            raw_w = {bn: math.exp(-(((t - centers[bn]) / sigma) ** 2)) for bn in present_bones}
            w_sum = sum(raw_w.values()) or 1.0
            for bn, val in raw_w.items():
                vgs[bn].add([v.index], val / w_sum, "REPLACE")


def _sanitize_face_bone_weights(
    mianling_rig: bpy.types.Object,
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
) -> Dict[str, Any]:
    """3.2.7: restrict MianLingRig face-bone weights to their anatomical support region.

    Faceit Smart Bind heat weights can leak badly on dense realistic heads (e.g. Meshy): forehead /
    temple / brow bones picked up the back of the skull, cheeks and mouth, so browDown / noseSneer /
    eye keys dragged those regions and tore the face while the mouth was open. Every face-bone
    family is multiplied by a smooth anatomical mask derived from the analyzed landmarks; weights
    outside the mask are removed and the remaining deform bones take over after armature
    normalization (Blender's armature modifier normalizes per vertex).
    """
    mw = main_mesh.matrix_world.copy()
    hb = analysis["head_bounds"]
    lm = analysis.get("landmarks_summary") or {}
    mi = analysis.get("mouth") or {}
    cx = float(hb["center_x"]); hh = float(hb["head_height"]); hw = float(hb["head_width"])
    fs = float(analysis.get("forward_sign", -1.0))
    ymid = 0.5 * (float(hb["y_min"]) + float(hb["y_max"]))
    eyes = analysis.get("eyes") or {}
    eye_c: Dict[str, Vector] = {}
    eye_r: Dict[str, float] = {}
    for side in ("L", "R"):
        ei = eyes.get(side) or {}
        c = ei.get("center") or lm.get("eye_center_" + side)
        if c is None:
            continue
        eye_c[side] = Vector(tuple(float(x) for x in c[:3]))
        eye_r[side] = max(1e-4, float(ei.get("radius") or 0.06 * hh))
    if not eye_c:
        return {"applied": False}
    ez = sum(c.z for c in eye_c.values()) / len(eye_c)
    er = sum(eye_r.values()) / len(eye_r)
    eye_sep = float(lm.get("eye_separation") or (2.0 * sum(abs(c.x - cx) for c in eye_c.values()) / len(eye_c)))
    fe = sum((c.y - ymid) * fs for c in eye_c.values()) / len(eye_c)
    mz = float(mi.get("mouth_z") or (float(hb["z_chin"]) + 0.25 * hh))
    eg = max(ez - mz, 1e-4)

    def rise(a: float, b: float, x: float) -> float:
        t = max(0.0, min(1.0, (x - a) / max(b - a, 1e-9)))
        return t * t * (3.0 - 2.0 * t)

    def fall(a: float, b: float, x: float) -> float:
        return 1.0 - rise(a, b, x)

    def family(name: str) -> str:
        core = name.lower().replace("def-", "").replace("def_", "")
        if core.startswith(("mch", "org", "wgt")):
            return ""
        if "lid" in core or "eye" in core or "lash" in core:
            return "lid"
        if "brow" in core or "forehead" in core or "forhead" in core or "temple" in core:
            return "brow"
        if "nose" in core:
            return "nose"
        if "cheek" in core:
            return "cheek"
        return ""

    bones = set(b.name for b in mianling_rig.data.bones)
    vgs = {g.index: g for g in main_mesh.vertex_groups if g.name in bones and family(g.name)}
    if not vgs:
        return {"applied": False}
    fam_of = {gi: family(g.name) for gi, g in vgs.items()}
    ops: List[Tuple[int, int, float, bool]] = []
    for v in main_mesh.data.vertices:
        if not v.groups:
            continue
        p = mw @ v.co
        rel = (p.y - ymid) * fs - fe
        dx = abs(p.x - cx)
        dz = p.z
        for g in v.groups:
            fam = fam_of.get(g.group)
            if fam is None or g.weight <= 1e-6:
                continue
            if fam == "brow":
                m = rise(ez - 1.35 * er, ez - 0.85 * er, dz) * rise(-1.25 * er, -0.35 * er, rel) * fall(0.50 * hw, 0.62 * hw, dx)
            elif fam == "lid":
                m = 0.0
                for side, c in eye_c.items():
                    r = eye_r[side]
                    d = (p - c).length
                    m = max(m, fall(1.7 * r, 2.6 * r, d))
                m *= rise(-1.0 * er, -0.2 * er, rel)
            elif fam == "nose":
                m = (fall(0.38 * eye_sep, 0.52 * eye_sep, dx)
                     * rise(mz - 0.55 * eg, mz - 0.15 * eg, dz)
                     * fall(ez + 0.10 * eg, ez + 0.35 * eg, dz)
                     * rise(-1.0 * er, -0.2 * er, rel))
            else:  # cheek
                m = (fall(0.54 * hw, 0.66 * hw, dx)
                     * rise(mz - 0.60 * eg, mz - 0.20 * eg, dz)
                     * fall(ez + 0.10 * eg, ez + 0.35 * eg, dz)
                     * rise(-1.2 * er, -0.3 * er, rel))
            if m >= 0.995:
                continue
            if m <= 0.02:
                ops.append((g.group, v.index, 0.0, True))
            else:
                ops.append((g.group, v.index, g.weight * m, False))
    for gi, vi, w, remove in ops:
        vg = vgs[gi]
        if remove:
            vg.remove([vi])
        else:
            vg.add([vi], w, "REPLACE")
    print("[面灵] face bone weight hygiene: adjusted %d group weights" % len(ops), flush=True)
    return {"applied": True, "adjusted": len(ops)}


def _apply_temporary_lip_bind_parting(main_mesh: bpy.types.Object) -> Optional[List[Vector]]:
    """Temporarily open lips using `ai_lip_bind_offset` attribute right before Faceit Smart Bind
    so Bone Heat Weighting separates upper & lower lips with 0% cross-bleed, returning saved neutral
    coordinates to restore immediately after bind (keeping resting Basis mouth 100% closed!)."""
    attr = main_mesh.data.attributes.get("ai_lip_bind_offset")
    if attr is None or len(attr.data) != len(main_mesh.data.vertices):
        return None
    verts = main_mesh.data.vertices
    saved: List[Vector] = []
    any_nonzero = False
    for i, v in enumerate(verts):
        saved.append(v.co.copy())
        off = attr.data[i].vector
        if off.length_squared > 1e-12:
            v.co = v.co + off
            any_nonzero = True
    if not any_nonzero:
        return None
    main_mesh.data.update()
    return saved


def _restore_neutral_lip_coords(main_mesh: bpy.types.Object, saved_coords: Optional[List[Vector]]) -> None:
    if not saved_coords or len(saved_coords) != len(main_mesh.data.vertices):
        return
    for i, v in enumerate(main_mesh.data.vertices):
        v.co = saved_coords[i]
    main_mesh.data.update()


def _add_shapekey_simple_driver(
    target_id_owner,
    data_path: str,
    main_mesh: bpy.types.Object,
    src_sk_name: str,
    expr: str,
    index: int = -1,
    extra_vars: Optional[Dict[str, str]] = None,
) -> None:
    """Attach a sandbox-safe Blender Simple-Expression Driver reading main_mesh's ARKit shape key `v`.
    Evaluates cleanly even when Blender's 'Auto Run Python Scripts' security setting is disabled.
    `extra_vars` maps driver variable names to extra main_mesh ARKit shape keys (missing keys skipped)."""
    try:
        if index >= 0:
            target_id_owner.driver_remove(data_path, index)
        else:
            target_id_owner.driver_remove(data_path)
    except Exception:
        pass
    fcurve = (
        target_id_owner.driver_add(data_path, index)
        if index >= 0
        else target_id_owner.driver_add(data_path)
    )
    drv = fcurve.driver
    drv.type = "SCRIPTED"
    drv.use_self = False
    var = drv.variables.new()
    var.name = "v"
    var.type = "SINGLE_PROP"
    tgt = var.targets[0]
    tgt.id_type = "KEY"
    tgt.id = main_mesh.data.shape_keys
    tgt.data_path = f'key_blocks["{src_sk_name}"].value'
    for var_name, sk_name in (extra_vars or {}).items():
        if sk_name not in main_mesh.data.shape_keys.key_blocks:
            continue
        ev = drv.variables.new()
        ev.name = var_name
        ev.type = "SINGLE_PROP"
        et = ev.targets[0]
        et.id_type = "KEY"
        et.id = main_mesh.data.shape_keys
        et.data_path = f'key_blocks["{sk_name}"].value'
    drv.expression = expr


def _create_procedural_eyelash_ribbon(
    side: str,
    sk_name: str,
    main_mesh: bpy.types.Object,
    e_ctr: Vector,
    e_rad: float,
    forward_sign: float,
    side_sgn: float,
    upper_rim: List[int],
    basis_w: List[Vector],
    blink_w: List[Vector],
    delta_mid: Dict[int, Vector],
    lash_rgb: Tuple[float, float, float],
    is_cartoon: bool = False,
) -> Optional[bpy.types.Object]:
    """Generate a sleek, symmetric, curved procedural 3D upper eyelash ribbon (`AI_Eyelash_L/R`)
    anchored directly along the refined upper eyelid rim.

    - In `Basis` (open): lashes curl smoothly forward & slightly upward (+20 deg).
    - In `eyeBlink` (closed): root sits strictly +0.35mm OUTSIDE the closed eyelid skin and lash
      blades rotate smoothly downward & outward (-32 deg) — ZERO sinking or crushing into the eyelid!
    - Synchronized `ai_blink_arc` driver keeps lashes strictly outside the skin at every t in [0, 1]!
    """
    if len(upper_rim) < 4:
        return None

    name = f"AI_Eyelash_{side}"
    old = bpy.data.objects.get(name)
    if old is not None:
        old_d = old.data
        bpy.data.objects.remove(old, do_unlink=True)
        if old_d and old_d.users == 0:
            bpy.data.meshes.remove(old_d)

    # Sort upper_rim cleanly from inner corner -> outer corner along horizontal axis, trimming any
    # stray wing outlier vertex outside the anatomical eyeball aperture so L/R lashes stay symmetric!
    trim_rim = [
        vi for vi in upper_rim
        if abs(basis_w[vi].x - e_ctr.x) <= 1.04 * e_rad
        and (basis_w[vi] - e_ctr).length <= 1.32 * e_rad
    ]
    if len(trim_rim) >= 4:
        ordered = sorted(trim_rim, key=lambda vi: (basis_w[vi].x - e_ctr.x) * side_sgn)
    else:
        ordered = sorted(upper_rim, key=lambda vi: (basis_w[vi].x - e_ctr.x) * side_sgn)
    # Trim any isolated single-vertex corner spike jumping > 0.30*e_rad past its neighbor
    while len(ordered) > 5 and ((basis_w[ordered[-1]].x - basis_w[ordered[-2]].x) * side_sgn) > 0.30 * e_rad:
        ordered.pop()
    while len(ordered) > 5 and ((basis_w[ordered[1]].x - basis_w[ordered[0]].x) * side_sgn) > 0.30 * e_rad:
        ordered.pop(0)
    # Build smooth 16-point resampled open, closed, and mid-blink root curves (using bin averages to avoid jitter!)
    n_seg = 16
    x_vals = [(basis_w[vi].x - e_ctr.x) * side_sgn for vi in ordered]
    x_lo, x_hi = min(x_vals), max(x_vals)
    x_span = max(x_hi - x_lo, 1e-5)

    def _sample_curve(pt_fn) -> List[Vector]:
        pts_raw: List[Vector] = []
        for k in range(n_seg + 1):
            u = k / float(n_seg)
            # Slightly inset very extreme ends by 4% so lash corners taper cleanly
            u_eff = 0.04 + 0.92 * u
            target_sx = x_lo + u_eff * x_span
            # Smooth Gaussian kernel sample along ordered upper_rim
            sig = max(0.0018, 0.10 * x_span)
            inv_2s2 = 1.0 / (2.0 * sig * sig)
            w_sum = 0.0
            acc = Vector((0.0, 0.0, 0.0))
            for vi, sx in zip(ordered, x_vals):
                w = math.exp(-((sx - target_sx) ** 2) * inv_2s2)
                acc += pt_fn(vi) * w
                w_sum += w
            pts_raw.append(acc / max(w_sum, 1e-6))
        # 2 gentle smoothing passes along the curve (pinning endpoints)
        for _ in range(2):
            nxt = [pts_raw[0]]
            for k in range(1, len(pts_raw) - 1):
                nxt.append(pts_raw[k].lerp(0.5 * (pts_raw[k - 1] + pts_raw[k + 1]), 0.45))
            nxt.append(pts_raw[-1])
            pts_raw = nxt
        return pts_raw

    open_roots = _sample_curve(lambda vi: basis_w[vi])
    closed_roots = _sample_curve(lambda vi: blink_w[vi])
    mid_roots = _sample_curve(
        lambda vi: basis_w[vi].lerp(blink_w[vi], 0.5) + delta_mid.get(vi, Vector((0.0, 0.0, 0.0)))
    )

    # Ensure root curves sit cleanly flush on the open eyelid rim and strictly OUTSIDE the closed/mid
    # eyelid skin & front eyeball surface!
    safe_root_r = e_rad + max(0.0020, 0.088 * e_rad)
    for roots, fwd_pad in ((open_roots, -0.00025), (closed_roots, 0.00035), (mid_roots, 0.00055)):
        for k in range(len(roots)):
            p = roots[k].copy()
            p.y += forward_sign * fwd_pad
            rel = p - e_ctr
            if (rel.y * forward_sign) > 0.12 * e_rad and 1e-6 < rel.length < safe_root_r:
                xz_sq = rel.x * rel.x + rel.z * rel.z
                if xz_sq < safe_root_r * safe_root_r * 0.92:
                    req_fwd = math.sqrt(max(safe_root_r * safe_root_r - xz_sq, 0.0))
                    p = Vector((p.x, e_ctr.y + forward_sign * req_fwd, p.z))
                else:
                    p = e_ctr + rel * (safe_root_r / rel.length)
            roots[k] = p

    # Build a sleek, gently thickened curved 3D eyelash ribbon (top & bottom surfaces stitched manifold!)
    # Cross-section stations along lash blade from root (s=0) to curled tip (s=1)
    s_steps = (0.0, 0.35, 0.72, 1.0)
    n_s = len(s_steps)
    if is_cartoon:
        lash_len_max = max(0.0018, min(0.0034, 0.145 * e_rad))
        thick_root = max(0.00052, 0.028 * e_rad)
    else:
        lash_len_max = max(0.0014, min(0.0024, 0.14 * e_rad))
        thick_root = max(0.00038, 0.025 * e_rad)

    def _build_ribbon_positions(roots: List[Vector], pitch_deg: float, curl_deg: float) -> List[Vector]:
        """Return ordered vertex list (top grid followed by bottom grid) for a given lash pitch & curl."""
        top_pts: List[Vector] = []
        bot_pts: List[Vector] = []
        for k, root in enumerate(roots):
            u = k / float(n_seg)
            # Natural lash length envelope: slightly longer toward outer-mid third, delicate at inner corner!
            env = math.sin(math.pi * max(0.06, min(0.94, u))) ** 0.55
            outer_boost = 0.80 + 0.38 * u
            l_len = lash_len_max * env * outer_boost
            # Outward radial direction in XY (flares gently outward toward outer corner!)
            out_rad = Vector((root.x - e_ctr.x, root.y - e_ctr.y, 0.0))
            if out_rad.length < 1e-5:
                out_rad = Vector((0.0, forward_sign, 0.0))
            out_rad.normalize()
            # Blend 70% pure forward + 30% radial flare so lashes fan cleanly outward
            fwd_dir = (Vector((0.0, forward_sign, 0.0)) * 0.70 + out_rad * 0.30).normalized()
            up_dir = Vector((0.0, 0.0, 1.0))

            for si, s in enumerate(s_steps):
                ang = math.radians(pitch_deg + curl_deg * (s ** 1.35))
                # Integrate curved offset cleanly along blade
                dist = l_len * s
                # Subtle upward/downward arch curvature
                mid_ang = math.radians(pitch_deg + 0.5 * curl_deg * (s ** 1.35))
                pos_c = root + (fwd_dir * math.cos(mid_ang) + up_dir * math.sin(mid_ang)) * dist
                # Thickness tapers smoothly from plush root to crisp feathered tip
                half_th = 0.5 * thick_root * (1.0 - 0.75 * s) * max(0.35, env)
                n_thick = (-fwd_dir * math.sin(ang) + up_dir * math.cos(ang)).normalized()
                top_pts.append(pos_c + n_thick * half_th)
                bot_pts.append(pos_c - n_thick * half_th)
        return top_pts + bot_pts

    pos_open = _build_ribbon_positions(open_roots, pitch_deg=+8.0, curl_deg=+12.0)
    pos_closed = _build_ribbon_positions(closed_roots, pitch_deg=-24.0, curl_deg=-10.0)
    pos_mid = _build_ribbon_positions(mid_roots, pitch_deg=-8.0, curl_deg=+0.0)

    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    n_half = (n_seg + 1) * n_s
    bm_verts = [bm.verts.new(p) for p in pos_open]

    def _tid(k: int, si: int) -> int:
        return k * n_s + si

    def _bid(k: int, si: int) -> int:
        return n_half + k * n_s + si

    # Top & bottom faces
    for k in range(n_seg):
        for si in range(n_s - 1):
            bm.faces.new([bm_verts[_tid(k, si)], bm_verts[_tid(k + 1, si)], bm_verts[_tid(k + 1, si + 1)], bm_verts[_tid(k, si + 1)]])
            bm.faces.new([bm_verts[_bid(k, si)], bm_verts[_bid(k, si + 1)], bm_verts[_bid(k + 1, si + 1)], bm_verts[_bid(k + 1, si)]])
    # Stitch root, tip, inner, and outer edges so ribbon is 100% solid watertight manifold!
    for k in range(n_seg):
        bm.faces.new([bm_verts[_tid(k, 0)], bm_verts[_bid(k, 0)], bm_verts[_bid(k + 1, 0)], bm_verts[_tid(k + 1, 0)]])
        bm.faces.new([bm_verts[_tid(k, n_s - 1)], bm_verts[_tid(k + 1, n_s - 1)], bm_verts[_bid(k + 1, n_s - 1)], bm_verts[_bid(k, n_s - 1)]])
    for si in range(n_s - 1):
        bm.faces.new([bm_verts[_tid(0, si)], bm_verts[_tid(0, si + 1)], bm_verts[_bid(0, si + 1)], bm_verts[_bid(0, si)]])
        bm.faces.new([bm_verts[_tid(n_seg, si)], bm_verts[_bid(n_seg, si)], bm_verts[_bid(n_seg, si + 1)], bm_verts[_tid(n_seg, si + 1)]])

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(me)
    bm.free()

    obj = bpy.data.objects.new(name, me)
    obj.location = (0.0, 0.0, 0.0)
    target_coll = main_mesh.users_collection[0] if main_mesh.users_collection else bpy.context.scene.collection
    target_coll.objects.link(obj)
    obj.data.materials.append(synthesize_eyelash_material(lash_rgb))

    # Attach body Head bone rigging matching main_mesh & AI_Eye_L/R
    arm_obj, head_bone, _ = find_body_armature(main_mesh)
    _add_body_head_rigging(obj, main_mesh, arm_obj, head_bone)

    # Create Basis + eyeBlink + ai_blink_arc shape keys driven directly by main_mesh!
    kb_b = obj.shape_key_add(name="Basis", from_mix=False)
    kb_bl = obj.shape_key_add(name=sk_name, from_mix=False)
    kb_arc = obj.shape_key_add(name=f"ai_blink_arc_{side}", from_mix=False)
    for i in range(len(pos_open)):
        kb_b.data[i].co = pos_open[i]
        kb_bl.data[i].co = pos_closed[i]
        lin_mid = pos_open[i].lerp(pos_closed[i], 0.5)
        kb_arc.data[i].co = pos_open[i] + (pos_mid[i] - lin_mid)

    _add_shapekey_simple_driver(
        obj.data.shape_keys,
        f'key_blocks["{sk_name}"].value',
        main_mesh,
        sk_name,
        "max(0.0, min(1.0, v))",
    )
    _add_shapekey_simple_driver(
        obj.data.shape_keys,
        f'key_blocks["ai_blink_arc_{side}"].value',
        main_mesh,
        sk_name,
        "4.0 * max(0.0, min(1.0, v)) * (1.0 - max(0.0, min(1.0, v)))",
    )

    # Track ALL secondary upper-eyelid ARKit expressions (eye gaze, squint, wide, browDown/Up,
    # cheekSquint, noseSneer) in 100% lockstep via sandbox-safe Simple-Expression Drivers so 3D
    # lashes NEVER detach or float during frowning, squinting, or gazing!
    side_word = "Left" if side == "L" else "Right"
    mw_main = main_mesh.matrix_world

    def _sync_secondary_expressions() -> None:
        m_kbs = main_mesh.data.shape_keys.key_blocks
        l_kbs = obj.data.shape_keys.key_blocks
        for base_nm, p_deg, c_deg in (
            (f"eyeWide{side_word}", +15.0, +16.0),
            (f"eyeLookUp{side_word}", +13.0, +15.0),
            (f"eyeLookDown{side_word}", -4.0, +4.0),
            (f"eyeSquint{side_word}", -2.0, +6.0),
            (f"browDown{side_word}", -3.0, +5.0),
            ("browInnerUp", +10.0, +13.0),
            (f"browOuterUp{side_word}", +10.0, +13.0),
            (f"cheekSquint{side_word}", -1.0, +6.0),
            (f"noseSneer{side_word}", +2.0, +8.0),
        ):
            ekb = m_kbs.get(base_nm)
            if ekb is None:
                continue
            ek_roots = _sample_curve(lambda vi, _kb=ekb: mw_main @ _kb.data[vi].co)
            for k in range(len(ek_roots)):
                ek_roots[k] = ek_roots[k] + Vector((0.0, forward_sign * -0.00020, 0.0))
            if max((ek_roots[k] - open_roots[k]).length for k in range(len(open_roots))) < 0.00025:
                continue
            pos_ek = _build_ribbon_positions(ek_roots, pitch_deg=p_deg, curl_deg=c_deg)
            kb_ek = l_kbs.get(base_nm) or obj.shape_key_add(name=base_nm, from_mix=False)
            for i in range(len(pos_open)):
                kb_ek.data[i].co = pos_ek[i]
            _add_shapekey_simple_driver(
                obj.data.shape_keys,
                f'key_blocks["{base_nm}"].value',
                main_mesh,
                base_nm,
                "max(0.0, min(1.0, v))",
            )

    _sync_secondary_expressions()
    obj["_ai_sync_secondary"] = True  # marker only; return sync callback for post-brow-calibration refresh
    return obj, _sync_secondary_expressions


def _refine_eyelid_blink_shapekeys(
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
    masks: Optional[Dict[str, Any]] = None,
) -> None:
    """Universal spherical-wrap & lash-to-lash seal refinement for baked eyeBlinkLeft / eyeBlinkRight.

    Solves two classic linear-rigging issues on large/curved Pixar, anime, and stylized eyes:
    1. Upper eyelid chord cutting INSIDE the spherical eyeball during blink (white eyeball poking out).
    2. Upper eyelid stopping 2–4mm short of the lower eyelid at inner/outer margins.
    Works generally across all eye sizes without distorting eyebrows or cheeks.
    """
    sk = main_mesh.data.shape_keys
    if sk is None or "Basis" not in sk.key_blocks:
        return

    basis = sk.key_blocks["Basis"]
    mw = main_mesh.matrix_world.copy()
    mw_inv = mw.inverted()
    forward_sign = float(analysis["forward_sign"])
    cx = float(analysis["head_bounds"]["center_x"])

    bm = bmesh.new()
    bm.from_mesh(main_mesh.data)
    bm.normal_update()
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()

    nmat = world_normal_matrix(mw)
    basis_n: List[Vector] = [
        (nmat @ v.normal).normalized() if v.normal.length > 1e-6 else Vector((0.0, forward_sign, 0.0))
        for v in bm.verts
    ]

    # Restrict boundary-loop detection strictly to `mianling_main` vertices so floating 3D eyebrows
    # or hair strands near the eyes can NEVER be mistaken for eyelid rim vertices!
    main_vg = main_mesh.vertex_groups.get("mianling_main")
    main_vids: Optional[Set[int]] = None
    if main_vg is not None:
        h_idx = main_vg.index
        main_vids = {
            v.index for v in main_mesh.data.vertices
            if any(g.group == h_idx and g.weight > 0.5 for g in v.groups)
        }

    # Build vertex adjacency & collect all boundary vertices on mianling_main (immune to non-manifold lashes!)
    adj: List[List[int]] = [[] for _ in range(len(bm.verts))]
    for e in bm.edges:
        a, b = e.verts[0].index, e.verts[1].index
        adj[a].append(b)
        adj[b].append(a)

    all_bdry_verts: Set[int] = set()
    for e in bm.edges:
        if e.is_boundary or len(e.link_faces) > 2:
            a, b = e.verts[0].index, e.verts[1].index
            if main_vids is None or (a in main_vids and b in main_vids):
                all_bdry_verts.add(a)
                all_bdry_verts.add(b)

    bm.free()

    basis_w = [mw @ basis.data[i].co for i in range(len(basis.data))]
    masks = masks or detect_hair_and_brow_masks(main_mesh, analysis)
    hair_vids: Set[int] = masks.get("hair_vids", set())
    brow_shell_vids_map: Dict[str, Set[int]] = masks.get("brow_shell_vids", {"L": set(), "R": set()})
    all_brow_shell_vids: Set[int] = masks.get("all_brow_shell_vids", set())
    painted_brow_vids_map: Dict[str, Set[int]] = masks.get("painted_brow_vids", {"L": set(), "R": set()})
    all_painted_brow_vids: Set[int] = painted_brow_vids_map.get("L", set()) | painted_brow_vids_map.get("R", set())
    brow_floor_pts_map: Dict[str, List[Tuple[float, float]]] = masks.get("brow_floor_pts", {"L": [], "R": []})
    dark_lash_vids_map: Dict[str, Set[int]] = masks.get("dark_lash_vids", {"L": set(), "R": set()})
    brows_info: Dict[str, Dict[str, Any]] = masks.get("brows", {})
    lash_rgb_list = masks.get("lash_rgb", [0.055, 0.040, 0.036])
    lash_rgb: Tuple[float, float, float] = (
        float(lash_rgb_list[0]),
        float(lash_rgb_list[1]),
        float(lash_rgb_list[2]),
    )
    protected_freeze: Set[int] = all_brow_shell_vids | all_painted_brow_vids | hair_vids
    uv_clean_upper_vids: Set[int] = set()
    uv_clean_lower_vids: Set[int] = set()
    uv_clean_skin_vids: Set[int] = set()
    uv_clean_eye_specs: List[Tuple[Vector, float]] = []
    lash_sync_callbacks: List[Any] = []
    preserve_source_lashes=(main_mesh.get("afp_eyelash_policy")=="preserve_source" or
                            analysis.get("eyelash_policy")=="preserve_source")

    for side, sk_name, eye_obj_name in (
        ("L", "eyeBlinkLeft", "AI_Eye_L"),
        ("R", "eyeBlinkRight", "AI_Eye_R"),
    ):
        blink_kb = sk.key_blocks.get(sk_name)
        eye_obj = bpy.data.objects.get(eye_obj_name)
        if blink_kb is None or eye_obj is None or len(eye_obj.data.vertices) == 0:
            continue

        # Live exact eyeball sphere center & max radius (including corneal bulge!)
        emw = eye_obj.matrix_world
        ecs = [emw @ v.co for v in eye_obj.data.vertices]
        e_ctr = Vector((
            0.5 * (min(c.x for c in ecs) + max(c.x for c in ecs)),
            0.5 * (min(c.y for c in ecs) + max(c.y for c in ecs)),
            0.5 * (min(c.z for c in ecs) + max(c.z for c in ecs)),
        ))
        e_rad = max((c - e_ctr).length for c in ecs)
        side_sgn = 1.0 if side == "L" else -1.0

        # ---- PIXAR-STYLE GREAT-CIRCLE RIGID ROTATING SPHERICAL EYELID SHELL DRIVER ----
        el_obj = bpy.data.objects.get(f"AI_Eyelid_{side}")
        if analysis["eyes"][side].get("has_rotating_eyelid_shell") and el_obj is not None:
            open_top_rad = float(analysis["eyes"][side].get("eyelid_open_angle_rad", math.radians(78.0)))
            close_bot_rad = float(analysis["eyes"][side].get("eyelid_close_angle_rad", math.radians(76.0)))
            total_sweep = open_top_rad + close_bot_rad
            el_obj.rotation_mode = "XYZ"
            el_obj.rotation_euler = Euler((-open_top_rad, 0.0, 0.0), "XYZ")
            # Sandbox-safe Simple Expression: dead-straight horizontal great circle sweeps cleanly from
            # `-open_top_rad` (t=0, hidden inside skull) through `0` (t~0.5, razor-straight mid-blink!)
            # to `+close_bot_rad` (t=1, tightly closed)! Works even with Auto-Run Python Scripts OFF!
            # Also follow eyeSquint (partial close, 62%) and eyeWide (opens back up, -35%)
            # so smiling / squinting / wide-eyed combos move the lid shell together with the
            # eyelashes instead of leaving the eyes static. Pure blink (v=1) stays fully closed.
            side_word = "Left" if side == "L" else "Right"
            kbs_main = main_mesh.data.shape_keys.key_blocks
            squint_key = f"eyeSquint{side_word}"
            wide_key = f"eyeWide{side_word}"
            extra_vars: Dict[str, str] = {}
            lid_term = "v"
            if squint_key in kbs_main and wide_key in kbs_main:
                extra_vars = {"s": squint_key, "w": wide_key}
                lid_term = "max(v, 0.62 * s - 0.35 * w)"
            elif squint_key in kbs_main:
                extra_vars = {"s": squint_key}
                lid_term = "max(v, 0.62 * s)"
            _add_shapekey_simple_driver(
                el_obj,
                "rotation_euler",
                main_mesh,
                sk_name,
                f"{-open_top_rad:.5f} + {total_sweep:.5f} * max(0.0, min(1.0, {lid_term}))",
                index=0,
                extra_vars=extra_vars,
            )
            # Keep the carved circular eye socket on main_mesh completely clean & clipping-free
            # while the rigid spherical shell rotates smoothly over the eyeball from t=0.0 -> 1.0!
            for vi in range(len(basis_w)):
                if (basis_w[vi] - e_ctr).length < 1.95 * e_rad:
                    blink_kb.data[vi].co = basis.data[vi].co
            continue

        # Painted-only eyes keep their original painted iris/lids on the sealed skin, so a baked
        # skin blink has no correct geometry to move and only tears the painted eye corners.
        # Keep that whole region rigid (painted eyes stay clean through every blink weight).
        if analysis["eyes"][side].get("painted_preserved"):
            ap_c = Vector(analysis["eyes"][side]["center"])
            ap_r = float(analysis["eyes"][side]["radius"])
            for vi in range(len(basis_w)):
                p0 = basis_w[vi]
                if (p0 - ap_c).length <= 2.6 * ap_r and (p0.y - ap_c.y) * forward_sign > -0.6 * ap_r:
                    blink_kb.data[vi].co = basis.data[vi].co
            continue

        rim_vg = main_mesh.vertex_groups.get(f"ai_eyelid_rim_{side}")
        inner_sock_vg = main_mesh.vertex_groups.get(f"ai_inner_socket_{side}")
        inner_sock_vids: Set[int] = set()
        if inner_sock_vg is not None:
            is_idx = inner_sock_vg.index
            inner_sock_vids = {
                v.index for v in main_mesh.data.vertices
                if any(g.group == is_idx and g.weight > 0.5 for g in v.groups)
            }

        # Gather ALL front-of-eye eyelid rim vertices on mianling_main:
        # 1. Prefer recorded watertight eyelid rim vertex group, OR
        # 2. Fall back to open boundary / eyelash rim edges inside the eyelid aperture band.
        best_loop: List[int] = []
        if rim_vg is not None:
            r_idx = rim_vg.index
            best_loop = [
                v.index for v in main_mesh.data.vertices
                if any(g.group == r_idx and g.weight > 0.5 for g in v.groups)
            ]
        if len(best_loop) < 6:
            ap = analysis["eyes"][side].get("eyelid_aperture")
            if ap:
                z_lo_eye = float(ap["z_min"]) - 0.004
                z_hi_eye = float(ap["z_max"]) + 0.004
            else:
                z_lo_eye = e_ctr.z - 0.65 * e_rad
                z_hi_eye = e_ctr.z + 0.55 * e_rad
            best_loop = [
                vi for vi in all_bdry_verts
                if (basis_w[vi].x - cx) * side_sgn > 0.002
                and z_lo_eye <= basis_w[vi].z <= z_hi_eye
                and math.hypot(basis_w[vi].x - e_ctr.x, basis_w[vi].z - e_ctr.z) < 1.38 * e_rad
                and (basis_w[vi].y - e_ctr.y) * forward_sign > -0.10 * e_rad
            ]

        blink_w = [mw @ blink_kb.data[i].co for i in range(len(blink_kb.data))]
        safe_r = e_rad + max(0.0012, 0.042 * e_rad)
        upper_safe_r = safe_r + max(0.0008, 0.028 * e_rad)

        upper_rim: List[int] = []
        lower_rim: List[int] = []
        upper_rings: List[Set[int]] = []
        lower_rings: List[Set[int]] = []
        touched_verts: Set[int] = set()
        _interp_lower_z_fn = None

        # Pre-blink arched brow & hair freeze: eliminate Faceit raw Bone-Heat eyebrow stretch and hair bleed
        # BEFORE eyelid rim refinement so bare upper-lid skin absorbs 100% of blink travel!
        # Uses per-column arched eyebrow floor (`brow_floor_pts`) so downward-curving outer brow tails
        # stay 0.000mm frozen too!
        b_info = brows_info.get(side, {})
        brow_z_min = float(b_info.get("z_min", e_ctr.z + 1.15 * e_rad))
        brow_margin = max(0.0022, 0.15 * e_rad) if (b_info.get("detected") and not b_info.get("is_3d_shell")) else max(0.0012, 0.07 * e_rad)
        brow_cut_z = brow_z_min - brow_margin
        brow_fade_band = max(0.0032, 0.24 * e_rad)
        floor_pts = brow_floor_pts_map.get(side, [])

        def _brow_cut_z_at(x_val: float) -> float:
            if not floor_pts:
                return brow_cut_z
            if x_val <= floor_pts[0][0]:
                z_fl = floor_pts[0][1]
            elif x_val >= floor_pts[-1][0]:
                z_fl = floor_pts[-1][1]
            else:
                z_fl = brow_z_min
                for j in range(len(floor_pts) - 1):
                    x0, z0 = floor_pts[j]
                    x1, z1 = floor_pts[j + 1]
                    if x0 <= x_val <= x1:
                        t_f = (x_val - x0) / max(x1 - x0, 1e-6)
                        z_fl = z0 * (1.0 - t_f) + z1 * t_f
                        break
            return min(brow_cut_z, z_fl - brow_margin)

        for vi in range(len(basis_w)):
            p0 = basis_w[vi]
            if (blink_w[vi] - p0).length_squared <= 1e-12:
                continue
            if vi in protected_freeze:
                if (p0 - e_ctr).length < 4.5 * e_rad:
                    blink_w[vi] = p0.copy()
                    touched_verts.add(vi)
                continue
            if (p0.x - cx) * side_sgn > -0.004 and (p0 - e_ctr).length < 3.2 * e_rad:
                loc_cut = _brow_cut_z_at(p0.x)
                if p0.z >= loc_cut:
                    blink_w[vi] = p0.copy()
                    touched_verts.add(vi)
                elif p0.z > loc_cut - brow_fade_band:
                    keep = max(0.0, min(1.0, (loc_cut - p0.z) / brow_fade_band)) ** 1.6
                    blink_w[vi] = p0.lerp(blink_w[vi], keep)
                    touched_verts.add(vi)

        # Detect watertight lower-eyelid meshes (e.g. realistic/anime GLBs like ipme.glb where the
        # lower eyelid loops seamlessly into a closed orbital floor with NO boundary edges, leaving
        # only a short upper-lash boundary slot above eye center!). Require BOTH sparse loop (<16)
        # AND missing lower half so large open-eyelid cartoon eyes (e.g. Pixar boy) stay untouched!
        needs_watertight_rim = (
            rim_vg is None
            and len(best_loop) < 16
            and (
                not best_loop
                or min(basis_w[vi].z for vi in best_loop) > e_ctr.z - 0.30 * e_rad
            )
        )
        wt_upper_rim: List[int] = []
        wt_lower_rim: List[int] = []
        if needs_watertight_rim:
            cand_pool = main_vids if main_vids is not None else range(len(basis_w))
            raw_wt_upper: List[int] = []
            for vi in cand_pool:
                if vi in protected_freeze:
                    continue
                p0 = basis_w[vi]
                if (p0.x - cx) * side_sgn <= 0.002:
                    continue
                if abs(p0.x - e_ctr.x) > 1.30 * e_rad:
                    continue
                fwd_rel = (p0.y - e_ctr.y) * forward_sign
                if fwd_rel < 0.62 * e_rad:
                    continue
                vn = basis_n[vi]
                if (e_ctr.z - 0.94 * e_rad) <= p0.z <= (e_ctr.z - 0.18 * e_rad):
                    if vn.z >= 0.32 and (vn.y * forward_sign) >= 0.30:
                        wt_lower_rim.append(vi)
                elif (e_ctr.z + 0.04 * e_rad) <= p0.z <= (e_ctr.z + 0.45 * e_rad) and abs(p0.x - e_ctr.x) <= 1.05 * e_rad:
                    # Keep ONLY the true lower almond margin of the upper eyelid (strictly excluding
                    # double-eyelid fold creases sitting 5-8mm higher above the outer eye corner!)
                    if fwd_rel <= 1.32 * e_rad and vn.z <= -0.32 and (vn.y * forward_sign) >= 0.25:
                        raw_wt_upper.append(vi)
            for vi in best_loop:
                p0 = basis_w[vi]
                if (
                    vi not in protected_freeze
                    and (e_ctr.z + 0.04 * e_rad) <= p0.z <= (e_ctr.z + 0.42 * e_rad)
                    and abs(p0.x - e_ctr.x) <= 1.05 * e_rad
                    and vi not in raw_wt_upper
                ):
                    raw_wt_upper.append(vi)
            # Filter raw_wt_upper by horizontal X columns: keep ONLY the lowest continuous eyelid margin
            # band (<= +2.0mm above each column's lowest rim vertex), purging any upper crease stray verts!
            if raw_wt_upper:
                ux_lo = min(basis_w[vi].x for vi in raw_wt_upper)
                ux_hi = max(basis_w[vi].x for vi in raw_wt_upper)
                ux_span = max(ux_hi - ux_lo, 1e-5)
                n_ubins = 8
                ubin_min_z: Dict[int, float] = {}
                for vi in raw_wt_upper:
                    bi = min(n_ubins - 1, max(0, int(((basis_w[vi].x - ux_lo) / ux_span) * n_ubins)))
                    pz = basis_w[vi].z
                    if bi not in ubin_min_z or pz < ubin_min_z[bi]:
                        ubin_min_z[bi] = pz
                z_band_tol = max(0.0018, 0.14 * e_rad)
                for vi in raw_wt_upper:
                    bi = min(n_ubins - 1, max(0, int(((basis_w[vi].x - ux_lo) / ux_span) * n_ubins)))
                    if basis_w[vi].z <= ubin_min_z[bi] + z_band_tol:
                        wt_upper_rim.append(vi)
            if len(wt_lower_rim) >= 4 and len(wt_upper_rim) >= 4:
                best_loop = list(set(wt_upper_rim) | set(wt_lower_rim))

        if len(best_loop) >= 6:
            # Split eyelid boundary vertices cleanly into upper vs lower lid chains:
            # Prefer exact topological boundary-cycle walking between inner & outer corners (handles
            # upward-slanted realistic/anime almond eyes cleanly!), falling back to corner chord!
            # Pick real anatomical inner & outer corners (excluding high flaring upper-eyelash wingtips
            # above 72% of eyelid height that may extend 1-2mm laterally past the true outer canthus!).
            z_loop_lo = min(basis_w[vi].z for vi in best_loop)
            z_loop_hi = max(basis_w[vi].z for vi in best_loop)
            z_corner_cap = z_loop_lo + 0.72 * max(z_loop_hi - z_loop_lo, 1e-5)
            corner_pool = [vi for vi in best_loop if basis_w[vi].z <= z_corner_cap]
            if len(corner_pool) < 2:
                corner_pool = best_loop
            c_in = min(corner_pool, key=lambda vi: abs(basis_w[vi].x - cx))
            c_out = max(corner_pool, key=lambda vi: abs(basis_w[vi].x - cx))
            p_in = basis_w[c_in]
            p_out = basis_w[c_out]
            x_in = p_in.x
            x_out = p_out.x
            x_span = max(abs(x_out - x_in), 1e-5)

            def _corner_chord_z(x_val: float) -> float:
                u = max(0.0, min(1.0, (x_val - x_in) / (x_out - x_in) if abs(x_out - x_in) > 1e-6 else 0.5))
                return p_in.z * (1.0 - u) + p_out.z * u

            upper_rim: List[int] = []
            lower_rim: List[int] = []
            if needs_watertight_rim and len(wt_lower_rim) >= 4 and len(wt_upper_rim) >= 4:
                upper_rim = [vi for vi in wt_upper_rim if vi != c_in and vi != c_out]
                lower_rim = [vi for vi in wt_lower_rim if vi != c_in and vi != c_out]
            else:
                loop_set = set(best_loop)
                loop_adj = {vi: [nb for nb in adj[vi] if nb in loop_set] for vi in best_loop}
                # Try walking two disjoint chains from c_in to c_out along the boundary loop
                start_nbs = [nb for nb in loop_adj.get(c_in, []) if nb != c_out]
                chains: List[List[int]] = []
                if len(start_nbs) == 2:
                    for snb in start_nbs:
                        ch = []
                        prev_v, cur_v = c_in, snb
                        seen_c = {c_in, snb}
                        reached = False
                        for _ in range(len(best_loop) + 2):
                            if cur_v == c_out:
                                reached = True
                                break
                            ch.append(cur_v)
                            nxts = [nb for nb in loop_adj.get(cur_v, []) if nb != prev_v and (nb == c_out or nb not in seen_c)]
                            if not nxts:
                                break
                            prev_v, cur_v = cur_v, nxts[0]
                            seen_c.add(cur_v)
                        if reached and ch:
                            chains.append(ch)
                if len(chains) == 2 and (len(chains[0]) + len(chains[1]) + 2 >= len(best_loop) - 2):
                    avg_z0 = sum(basis_w[vi].z for vi in chains[0]) / len(chains[0])
                    avg_z1 = sum(basis_w[vi].z for vi in chains[1]) / len(chains[1])
                    if avg_z0 >= avg_z1:
                        upper_rim, lower_rim = chains[0], chains[1]
                    else:
                        upper_rim, lower_rim = chains[1], chains[0]
                else:
                    for vi in best_loop:
                        if vi == c_in or vi == c_out:
                            continue
                        if basis_w[vi].z > _corner_chord_z(basis_w[vi].x) + 1e-4:
                            upper_rim.append(vi)
                        else:
                            lower_rim.append(vi)

            if upper_rim and lower_rim:
                upper_z_max = max(basis_w[vi].z for vi in upper_rim)
                lower_z_min = min(basis_w[vi].z for vi in lower_rim)
                open_h = max(upper_z_max - lower_z_min, 0.004)
                # Stop eyelid expansion strictly below detected painted/3D eyebrows!
                brow_ceiling_z = max(
                    upper_z_max + 0.0015,
                    min(upper_z_max + 0.55 * open_h, brow_cut_z - 0.0004),
                )
                cheek_floor_z = lower_z_min - 0.35 * open_h

                corners_set = {c_in, c_out}

                def _expand_lid(seed_list: List[int], forbid: Set[int], n_rings: int, z_lo: float, z_hi: float) -> List[Set[int]]:
                    rings = [set(seed_list)]
                    seen = set(seed_list) | forbid | corners_set
                    for _ in range(n_rings):
                        nxt: Set[int] = set()
                        for vi in rings[-1]:
                            for nb in adj[vi]:
                                if nb in seen:
                                    continue
                                p0 = basis_w[nb]
                                if z_lo <= p0.z <= z_hi and (p0.y - e_ctr.y) * forward_sign > 0.05 * e_rad:
                                    nxt.add(nb)
                        seen.update(nxt)
                        rings.append(nxt)
                    return rings

                upper_rings = _expand_lid(upper_rim, set(lower_rim) | protected_freeze | inner_sock_vids, 5, lower_z_min - 0.1 * open_h, brow_ceiling_z)
                lower_rings = _expand_lid(lower_rim, set(upper_rim) | protected_freeze | inner_sock_vids, 2, cheek_floor_z, upper_z_max + 0.1 * open_h)

                # 1. Subtle natural lower-lid upward blink lift (+12% of eye opening height, max 3mm)
                #    so closed eye seam sits softly in the lower-third crease & tucks white waterline!
                lo_lift_max = min(0.0030, 0.12 * open_h)
                lo_ring_w = (1.0, 0.55, 0.22)
                for r_idx, rset in enumerate(lower_rings):
                    rw = lo_ring_w[r_idx]
                    for vi in rset:
                        u = max(0.0, min(1.0, abs(basis_w[vi].x - x_in) / x_span))
                        bell = math.sin(math.pi * u) ** 0.70
                        dz_lo = lo_lift_max * rw * bell
                        blink_w[vi].z += dz_lo
                        touched_verts.add(vi)

                # Build clean monotonic lower-envelope Z(x) curve across horizontal bins from lifted
                # lower_rim + corners. Using bin minimums eliminates high inner-eyelash/crease vertices
                # that otherwise hold the outer upper eyelid 5-6mm above the true lower lid!
                x_lo_b = min(x_in, x_out)
                x_hi_b = max(x_in, x_out)
                n_lo_bins = 10
                bin_min_z: List[Optional[float]] = [None] * n_lo_bins
                bin_x_ctr = [x_lo_b + (b_i + 0.5) * (x_hi_b - x_lo_b) / n_lo_bins for b_i in range(n_lo_bins)]
                for vi in lower_rim:
                    bx = basis_w[vi].x
                    bz = blink_w[vi].z
                    bi = min(n_lo_bins - 1, max(0, int(((bx - x_lo_b) / max(x_hi_b - x_lo_b, 1e-5)) * n_lo_bins)))
                    if bin_min_z[bi] is None or bz < bin_min_z[bi]:
                        bin_min_z[bi] = bz

                lo_pts: List[Tuple[float, float]] = [(x_lo_b, blink_w[c_in if x_in <= x_out else c_out].z)]
                for bi in range(n_lo_bins):
                    if bin_min_z[bi] is not None:
                        lo_pts.append((bin_x_ctr[bi], bin_min_z[bi]))
                lo_pts.append((x_hi_b, blink_w[c_out if x_in <= x_out else c_in].z))
                lo_pts.sort(key=lambda t: t[0])
                # Smooth interior lower-envelope Z samples (2 passes) so closed lash seam is glass-smooth!
                if len(lo_pts) >= 4:
                    for _ in range(2):
                        sm_lo = [lo_pts[0]]
                        for j in range(1, len(lo_pts) - 1):
                            sm_z = 0.25 * lo_pts[j - 1][1] + 0.50 * lo_pts[j][1] + 0.25 * lo_pts[j + 1][1]
                            sm_lo.append((lo_pts[j][0], sm_z))
                        sm_lo.append(lo_pts[-1])
                        lo_pts = sm_lo

                def _interp_lower_z(x_val: float) -> float:
                    if x_val <= lo_pts[0][0]:
                        return lo_pts[0][1]
                    if x_val >= lo_pts[-1][0]:
                        return lo_pts[-1][1]
                    for j in range(len(lo_pts) - 1):
                        x0, z0 = lo_pts[j]
                        x1, z1 = lo_pts[j + 1]
                        if x0 <= x_val <= x1:
                            t = (x_val - x0) / max(x1 - x0, 1e-6)
                            return z0 * (1.0 - t) + z1 * t
                    return lo_pts[-1][1]

                _interp_lower_z_fn = _interp_lower_z

                # 2. Seal upper_rim cleanly lash-to-lash OVER lower_rim (1.8-2.0mm snug overlap hides any
                #    lower-lid white waterline and eliminates ALL inner/outer corner gaps!)
                rim_extra_dz: List[Tuple[float, float]] = []
                seal_overlap = min(0.0020, 0.085 * open_h)
                for vi in upper_rim:
                    u = max(0.0, min(1.0, abs(basis_w[vi].x - x_in) / x_span))
                    bell = math.sin(math.pi * u) ** 0.16
                    target_z = _interp_lower_z(blink_w[vi].x) - seal_overlap * bell
                    extra_dz = min(0.0, target_z - blink_w[vi].z)
                    if extra_dz < -1e-5:
                        blink_w[vi].z += extra_dz
                        touched_verts.add(vi)
                    rim_extra_dz.append((basis_w[vi].x, extra_dz))

                rim_extra_dz.sort(key=lambda t: t[0])

                def _interp_extra_dz(x_val: float) -> float:
                    if not rim_extra_dz:
                        return 0.0
                    if x_val <= rim_extra_dz[0][0]:
                        return rim_extra_dz[0][1]
                    if x_val >= rim_extra_dz[-1][0]:
                        return rim_extra_dz[-1][1]
                    for j in range(len(rim_extra_dz) - 1):
                        x0, d0 = rim_extra_dz[j]
                        x1, d1 = rim_extra_dz[j + 1]
                        if x0 <= x_val <= x1:
                            t = (x_val - x0) / max(x1 - x0, 1e-6)
                            return d0 * (1.0 - t) + d1 * t
                    return rim_extra_dz[-1][1]

                # Propagate closure smoothly across upper eyelid skin rings 1..5
                # (Painted lash smears are cleaned in UV space and replaced with non-deforming 3D lashes,
                # so bare upper eyelid skin smoothly covers the eyeball dome with uniform stretch!)
                up_ring_w = (1.0, 0.92, 0.74, 0.52, 0.32, 0.14)
                for r_idx in range(1, len(upper_rings)):
                    rw = up_ring_w[r_idx]
                    for vi in upper_rings[r_idx]:
                        edz = _interp_extra_dz(basis_w[vi].x) * rw
                        if edz < -1e-5:
                            blink_w[vi].z += edz
                            touched_verts.add(vi)
                        if r_idx in (1, 2) and abs(basis_w[vi].z - upper_z_max) <= max(0.0035, 0.25 * open_h):
                            lash_cap_z = _interp_lower_z(blink_w[vi].x) + (0.0014 if r_idx == 1 else 0.0028)
                            if blink_w[vi].z > lash_cap_z:
                                blink_w[vi].z = blink_w[vi].z * 0.25 + lash_cap_z * 0.75
                                touched_verts.add(vi)

        # 3. UNIVERSAL SPHERICAL ANTI-POKE PROJECTION:
        #    Keep exact closed Z coordinate while pushing Y/X smoothly outward onto the eyeball clearance sphere
        #    so ZERO eyelid vertex ever sinks inside the eyeball AND the lash seam stays 100% sealed!
        upper_rim_set = upper_rings[0] if upper_rings else set()
        upper_all_set: Set[int] = set().union(*upper_rings) if upper_rings else set()
        lower_all_set: Set[int] = set().union(*lower_rings) if lower_rings else set()
        check_set = upper_all_set | lower_all_set

        for vi in range(len(blink_w)):
            if vi in check_set:
                continue
            if (blink_w[vi] - basis_w[vi]).length_squared > (0.0004 ** 2):
                if (basis_w[vi] - e_ctr).length < 1.60 * e_rad:
                    check_set.add(vi)

        for vi in check_set:
            if vi in inner_sock_vids:
                continue
            # Never pop recessed inner-socket vertices that already sit hidden behind/inside the
            # eyeball at rest (t=0) out through the front iris!
            if vi not in upper_all_set and (basis_w[vi] - e_ctr).length < e_rad - 0.0005:
                continue
            p1 = blink_w[vi]
            rel = p1 - e_ctr
            if (rel.y * forward_sign) <= 0.12 * e_rad:
                continue
            req_r = upper_safe_r if (vi in upper_rim_set or vi in upper_all_set) else safe_r
            dist = rel.length
            if 1e-6 < dist < req_r:
                # Preserve exact sealed Z if within sphere height; push purely forward along forward_sign!
                xz_sq = rel.x * rel.x + rel.z * rel.z
                if xz_sq < req_r * req_r * 0.92:
                    req_fwd = math.sqrt(max(req_r * req_r - xz_sq, 0.0))
                    blink_w[vi] = Vector((p1.x, e_ctr.y + forward_sign * req_fwd, p1.z))
                else:
                    blink_w[vi] = e_ctr + rel * (req_r / dist)
                touched_verts.add(vi)

        # 4. Four smooth sphere-constrained Laplacian passes on bare upper eyelid skin rings
        #    (when painted lashes are upgraded to clean skin UV + 3D procedural eyelashes, ALL upper
        #    eyelid skin rings 1..5 smooth freely for a glass-smooth Pixar eyelid dome!)
        removed_3d_lash_cnt = int(analysis["eyes"][side].get("removed_3d_lash_count", 0))
        dark_lash_side = dark_lash_vids_map.get(side, set())
        # Trigger painted-eyelash UV cleanup + 3D lash upgrade ONLY on genuine open-eyelid painted
        # eyelash stripes (requires detected eyebrows, open eyelid loop, no already-removed 3D lashes,
        # AND dark lash pigment directly on BOTH Ring 0 and Ring 1 — strictly skips bald/AO-shadowed
        # heads like Thanos and already-3D-lashed faces like ipme!).
        has_painted_lash_band = (
            not preserve_source_lashes
            and removed_3d_lash_cnt == 0
            and bool(analysis["eyes"][side].get("has_open_eyelid_loop"))
            and bool(brows_info.get(side, {}).get("detected"))
            and len(upper_rings) >= 4
            and len(upper_rings[0] & dark_lash_side) >= 3
            and len(upper_rings[1] & dark_lash_side) >= 3
        )
        if has_painted_lash_band:
            ring_vids=set().union(*upper_rings[:2])
            slots={p.material_index for p in main_mesh.data.polygons
                   if all(vi in ring_vids for vi in p.vertices)}
            has_painted_lash_band=(len(slots)==1 and
                eyelid_atlas_source(main_mesh,next(iter(slots))) is not None)
        if len(upper_rings) >= 3:
            ring1_set = upper_rings[1]
            smooth_set = {
                vi for vi in set().union(*upper_rings[1:6])
                if vi not in protected_freeze
                and basis_w[vi].z < _brow_cut_z_at(basis_w[vi].x)
            }
            for _ in range(4):
                new_pos: Dict[int, Vector] = {}
                for vi in smooth_set:
                    nbs = [nb for nb in adj[vi] if nb not in protected_freeze and nb not in inner_sock_vids]
                    if len(nbs) < 2:
                        continue
                    avg = sum((blink_w[nb] for nb in nbs), Vector()) / len(nbs)
                    blend_w = 0.28 if vi in ring1_set else 0.45
                    p_sm = blink_w[vi].lerp(avg, blend_w)
                    rel = p_sm - e_ctr
                    if (rel.y * forward_sign) > 0.12 * e_rad and 1e-6 < rel.length < upper_safe_r:
                        xz_sq = rel.x * rel.x + rel.z * rel.z
                        if xz_sq < upper_safe_r * upper_safe_r * 0.92:
                            req_fwd = math.sqrt(max(upper_safe_r * upper_safe_r - xz_sq, 0.0))
                            p_sm = Vector((p_sm.x, e_ctr.y + forward_sign * req_fwd, p_sm.z))
                        else:
                            p_sm = e_ctr + rel * (upper_safe_r / rel.length)
                    new_pos[vi] = p_sm
                for vi, p_sm in new_pos.items():
                    blink_w[vi] = p_sm
                    touched_verts.add(vi)

        # 5. Smooth Gaussian transfer for any residual detached/attached 3D eyelash fragments that were
        #    NOT replaced by procedural curved eyelashes (strictly excluding protected brow/hair verts!).
        if removed_3d_lash_cnt == 0 and not has_painted_lash_band and upper_rings and lower_rings:
            ref_up_verts = list(upper_rings[0] | (upper_rings[1] if len(upper_rings) > 1 else set()))
            if ref_up_verts:
                lid_z_lo = min(basis_w[vi].z for vi in lower_rings[0]) - 0.004
                lid_z_hi = min(max(basis_w[vi].z for vi in upper_rings[0]) + 0.0025, brow_cut_z - 0.0005)
                sigma = max(0.004, 0.48 * e_rad)
                inv_2sig2 = 1.0 / (2.0 * sigma * sigma)
                core_lid_set = upper_rings[0] | (upper_rings[1] if len(upper_rings) > 1 else set()) | lower_all_set
                moved_lid_set = upper_all_set | lower_all_set
                lash_candidates: Set[int] = set()
                attached_seeds: Set[int] = set()
                for vi in range(len(basis_w)):
                    if vi in protected_freeze:
                        continue
                    p0 = basis_w[vi]
                    if (p0.x - cx) * side_sgn <= 0.002:
                        continue
                    if not (lid_z_lo <= p0.z <= lid_z_hi):
                        continue
                    if (p0 - e_ctr).length > 1.65 * e_rad:
                        continue
                    is_detached = (main_vids is not None and vi not in main_vids)
                    if is_detached and vi not in moved_lid_set:
                        lash_candidates.add(vi)
                        continue
                    # Attached protruding 3D lash strip: must lie strictly lateral to inner eye corner
                    # (never on the nose bridge!) and protrude forward past the eyeball front pole!
                    in_eye_x = ((p0.x - x_in) * side_sgn >= 0.0) and ((p0.x - x_out) * side_sgn <= 0.005)
                    is_attached_lash = (
                        not is_detached
                        and vi not in core_lid_set
                        and in_eye_x
                        and p0.z >= e_ctr.z - 0.15 * e_rad
                        and (p0.y - e_ctr.y) * forward_sign > 1.10 * e_rad
                        and (blink_w[vi] - p0).length < 0.0028
                    )
                    if is_attached_lash:
                        lash_candidates.add(vi)
                        attached_seeds.add(vi)
                # Expand 2 hops along unmoved/under-driven outer-corner wingtips of attached lash strips
                frontier = set(attached_seeds)
                for _ in range(2):
                    nxt_f: Set[int] = set()
                    for vi in frontier:
                        for nb in adj[vi]:
                            if nb in lash_candidates or nb in core_lid_set or nb in protected_freeze:
                                continue
                            pn = basis_w[nb]
                            if (
                                (pn.x - x_in) * side_sgn >= 0.0
                                and (pn.x - x_out) * side_sgn <= 0.005
                                and lid_z_lo <= pn.z <= lid_z_hi
                                and pn.z >= e_ctr.z - 0.22 * e_rad
                                and (pn.y - e_ctr.y) * forward_sign > 0.72 * e_rad
                                and (pn - e_ctr).length <= 1.68 * e_rad
                                and (blink_w[nb] - pn).length < 0.0028
                            ):
                                lash_candidates.add(nb)
                                nxt_f.add(nb)
                    frontier = nxt_f

                for vi in lash_candidates:
                    p0 = basis_w[vi]
                    min_d = min((p0 - basis_w[rv]).length for rv in ref_up_verts)
                    if min_d < 1.05 * e_rad:
                        w_sum = 0.0
                        disp = Vector((0.0, 0.0, 0.0))
                        for rv in ref_up_verts:
                            d2 = (p0 - basis_w[rv]).length_squared
                            w = math.exp(-d2 * inv_2sig2)
                            disp += (blink_w[rv] - basis_w[rv]) * w
                            w_sum += w
                        p_new = p0 + disp / max(w_sum, 1e-6)
                        if _interp_lower_z_fn is not None:
                            z_floor = _interp_lower_z_fn(p_new.x) - 0.0022
                            if p_new.z < z_floor:
                                p_new.z = z_floor
                        rel = p_new - e_ctr
                        if (rel.y * forward_sign) > 0.12 * e_rad and 1e-6 < rel.length < upper_safe_r + 0.0005:
                            p_new = e_ctr + rel * ((upper_safe_r + 0.0005) / rel.length)
                        blink_w[vi] = p_new
                        touched_verts.add(vi)

        # Carry tarsal-shelf Ring 1 inner-socket vertices cleanly behind their parent rim vertex
        # during blink while locking deep Ring 2 back-socket vertices behind the eyeball equator!
        tarsal_parent_map: Dict[int, List[int]] = {}
        if inner_sock_vids:
            rim_all_set = set(upper_rim) | set(lower_rim)
            for vi in inner_sock_vids:
                parents = [nb for nb in adj[vi] if nb in rim_all_set]
                if parents:
                    tarsal_parent_map[vi] = parents
                    avg_d = sum((blink_w[p] - basis_w[p] for p in parents), Vector()) / len(parents)
                    p_new = basis_w[vi] + avg_d * 0.88
                    rel = p_new - e_ctr
                    if (rel.y * forward_sign) > 0.10 * e_rad and 1e-6 < rel.length < safe_r:
                        p_new = e_ctr + rel * (safe_r / rel.length)
                    blink_w[vi] = p_new
                    touched_verts.add(vi)
                else:
                    # Deep back-socket Ring 2 stays anchored behind the eyeball
                    blink_w[vi] = basis_w[vi].copy()
                    touched_verts.add(vi)

        # Write refined full-blink positions back into the baked ARKit shape key
        for vi in touched_verts:
            blink_kb.data[vi].co = mw_inv @ blink_w[vi]

        # 6. UNIVERSAL QUADRATIC-BEZIER MID-BLINK ARC CORRECTIVE (`ai_blink_arc_{side}`):
        #    Linear shape keys cut a chord inside curved eyeballs around t=0.25..0.75.
        #    Adding `4 * v * (1 - v) * D_mid` strictly on FRONT-OF-EYEBALL skin (`r0 >= e_rad - 0.4mm`)
        #    guarantees 0.000mm eyeball clipping across t in [0.25..1.0] WITHOUT ever popping recessed
        #    inner-socket orbital lining vertices out through the iris!
        delta_mid: Dict[int, Vector] = {}
        max_arc_len = 0.28 * e_rad
        arc_check_set = (check_set | touched_verts) - protected_freeze - inner_sock_vids
        for vi in arc_check_set:
            p0 = basis_w[vi]
            if p0.z >= _brow_cut_z_at(p0.x):
                continue
            r0 = (p0 - e_ctr).length
            # Critical watertight-orbit guard: NEVER pop recessed back-socket vertices hidden behind
            # the eyeball in Basis (`r0 < e_rad - 0.4mm`) out in front of the iris!
            if r0 < e_rad - 0.0004:
                continue
            p1 = blink_w[vi]
            if (p1 - p0).length_squared < (0.0004 ** 2):
                continue
            if vi not in upper_all_set and abs(p1.z - p0.z) < 0.0012:
                continue
            r1 = (p1 - e_ctr).length
            req_r_mid = (upper_safe_r + 0.0005) if (vi in upper_all_set) else (safe_r + 0.0004)
            d_mid = Vector((0.0, 0.0, 0.0))
            for _ in range(2):
                for t in (0.50, 0.35, 0.65, 0.25, 0.75):
                    w_arc = 4.0 * t * (1.0 - t)
                    p_t = p0.lerp(p1, t) + d_mid * w_arc
                    rel = p_t - e_ctr
                    if (rel.y * forward_sign) <= 0.12 * e_rad:
                        continue
                    dist = rel.length
                    t_req = min(req_r_mid, (1.0 - t) * max(r0, e_rad) + t * max(r1, req_r_mid))
                    if 1e-6 < dist < t_req:
                        xz_sq = rel.x * rel.x + rel.z * rel.z
                        if xz_sq < t_req * t_req * 0.92:
                            req_fwd = math.sqrt(max(t_req * t_req - xz_sq, 0.0))
                            p_safe = Vector((p_t.x, e_ctr.y + forward_sign * req_fwd, p_t.z))
                        else:
                            p_safe = e_ctr + rel * (t_req / dist)
                        d_mid = d_mid + (p_safe - p_t) / max(w_arc, 0.50)
            if d_mid.length > max_arc_len:
                d_mid = d_mid * (max_arc_len / d_mid.length)
            if d_mid.length > 1e-4:
                delta_mid[vi] = d_mid

        if delta_mid:
            # 2 smooth diffusion passes on delta_mid (strictly front-of-eyeball vertices only!)
            min_fwd_req = {vi: d.y * forward_sign for vi, d in delta_mid.items()}
            arc_pool = {
                vi for vi in ((set(delta_mid.keys()) | upper_all_set) - protected_freeze)
                if (basis_w[vi] - e_ctr).length >= e_rad - 0.0004
            }
            for _ in range(2):
                nxt_d: Dict[int, Vector] = {}
                for vi in arc_pool:
                    if basis_w[vi].z >= _brow_cut_z_at(basis_w[vi].x):
                        continue
                    nbs = [
                        nb for nb in adj[vi]
                        if nb not in protected_freeze and (basis_w[nb] - e_ctr).length >= e_rad - 0.0004
                    ]
                    if len(nbs) < 2:
                        continue
                    cur = delta_mid.get(vi, Vector((0.0, 0.0, 0.0)))
                    avg = sum((delta_mid.get(nb, Vector((0.0, 0.0, 0.0))) for nb in nbs), Vector()) / len(nbs)
                    sm = cur.lerp(avg, 0.42)
                    req_f = min_fwd_req.get(vi, 0.0)
                    if sm.y * forward_sign < req_f:
                        sm.y = req_f * forward_sign
                    if sm.length > max_arc_len:
                        sm = sm * (max_arc_len / sm.length)
                    if sm.length > 1e-5:
                        nxt_d[vi] = sm
                delta_mid.update(nxt_d)

            # Carry Ring 1 tarsal shelf along with parent rim arc so inner eyelid margin stays
            # 100% outside the eyeball at mid-blink t=0.25..0.75 too!
            for vi, parents in tarsal_parent_map.items():
                p_arcs = [delta_mid[p] for p in parents if p in delta_mid]
                if p_arcs:
                    avg_a = sum(p_arcs, Vector()) / len(p_arcs)
                    delta_mid[vi] = avg_a * 0.90

            arc_name = f"ai_blink_arc_{side}"
            arc_kb = sk.key_blocks.get(arc_name)
            if arc_kb is None:
                arc_kb = main_mesh.shape_key_add(name=arc_name, from_mix=False)
            for i in range(len(basis.data)):
                arc_kb.data[i].co = basis.data[i].co
            for vi, d_vec in delta_mid.items():
                arc_kb.data[vi].co = mw_inv @ (basis_w[vi] + d_vec)
            _add_shapekey_simple_driver(
                sk,
                f'key_blocks["{arc_name}"].value',
                main_mesh,
                sk_name,
                "4.0 * max(0.0, min(1.0, v)) * (1.0 - max(0.0, min(1.0, v)))",
            )

        # 7. PROCEDURAL CURVED 3D EYELASH RIBBON (`AI_Eyelash_L/R`) + PAINTED-LASH UV INPAINT QUEUE:
        #    Upgrade BOTH messy Tripo 3D lash shells (e.g. ipme.glb) AND baked painted-eyelash smears
        #    on stretching upper eyelids (e.g. ip角色男.glb) to sleek, symmetric, non-deforming 3D
        #    eyelashes tracked across ALL eye expressions!
        if not preserve_source_lashes and (removed_3d_lash_cnt > 0 or has_painted_lash_band) and upper_rim:
            lash_res = _create_procedural_eyelash_ribbon(
                side=side,
                sk_name=sk_name,
                main_mesh=main_mesh,
                e_ctr=e_ctr,
                e_rad=e_rad,
                forward_sign=forward_sign,
                side_sgn=side_sgn,
                upper_rim=upper_rim,
                basis_w=basis_w,
                blink_w=blink_w,
                delta_mid=delta_mid,
                lash_rgb=lash_rgb,
                is_cartoon=bool(analysis.get("is_stylized_proportions") or has_painted_lash_band),
            )
            if isinstance(lash_res, tuple) and len(lash_res) == 2 and callable(lash_res[1]):
                lash_sync_callbacks.append(lash_res[1])
                if has_painted_lash_band and upper_rings:
                    uv_clean_upper_vids.update(set().union(*upper_rings[:2]))
                    if lower_rings:
                        uv_clean_lower_vids.update(lower_rings[0])
                    if len(upper_rings)>=4:
                        uv_clean_skin_vids.update(set().union(*upper_rings[2:4]))
                    uv_clean_eye_specs.append((e_ctr,e_rad))

        if inner_sock_vg is not None:
            main_mesh.vertex_groups.remove(inner_sock_vg)

    # Pure-NumPy UV Eyelid Texture Inpainting: when painted dark eyelash smears & baked white sclera
    # bleed exist on stretching upper/lower eyelid skin (e.g. Pixar Boy), clean ONLY those exact eyelid
    # UV triangles to pure local skin color so closing the eye NEVER stretches a dark smudge!
    if not preserve_source_lashes and uv_clean_upper_vids and main_mesh.data.uv_layers.active is not None:
        bm_uv = bmesh.new()
        bm_uv.from_mesh(main_mesh.data)
        bm_uv.verts.ensure_lookup_table()
        bm_uv.faces.index_update()
        uv_l = bm_uv.loops.layers.uv.active
        upper_tris = []
        lower_tris = []
        skin_uv_pts = []
        protected_tris = []
        source_slot = None
        candidates = []
        all_faces = []
        if uv_l is not None:
            for vi in uv_clean_skin_vids:
                if vi < len(bm_uv.verts) and vi not in protected_freeze:
                    v=bm_uv.verts[vi]
                    if v.link_loops:
                        uv=v.link_loops[0][uv_l].uv
                        skin_uv_pts.append((float(uv.x),float(uv.y)))
            for f in bm_uv.faces:
                fv_ids=[v.index for v in f.verts]
                f_uvs=[(float(lp[uv_l].uv.x),float(lp[uv_l].uv.y)) for lp in f.loops]
                tris=[(f_uvs[0],f_uvs[ti],f_uvs[ti+1]) for ti in range(1,len(f_uvs)-1)]
                all_faces.append((f.index,f.material_index,tris))
                if any(vi in protected_freeze for vi in fv_ids):
                    continue
                # All face vertices must belong to the confirmed lid rings.
                # Preserve adjacent faces and actual lash shells using shared UVs.
                in_up=all(vi in uv_clean_upper_vids for vi in fv_ids)
                in_lo=all(vi in uv_clean_lower_vids for vi in fv_ids)
                if not (in_up or in_lo):
                    continue
                f_ctr=sum((basis_w[vi] for vi in fv_ids),Vector())/len(fv_ids)
                if not any((f_ctr-ec).length<1.48*er for ec,er in uv_clean_eye_specs):
                    continue
                candidates.append((f.index,f.material_index,in_up,tris))
            slots={slot for _,slot,_,_ in candidates}
            if len(slots)==1:
                source_slot=next(iter(slots))
                if eyelid_atlas_source(main_mesh,source_slot) is not None:
                    chosen={fi for fi,_,_,_ in candidates}
                    for _,_,in_up,tris in candidates:
                        (upper_tris if in_up else lower_tris).extend(tris)
                    for fi,slot,tris in all_faces:
                        if slot==source_slot and fi not in chosen:
                            protected_tris.extend(tris)
        bm_uv.free()
        skin_srgb_val=analysis.get("appearance",{}).get("skin_srgb",[.75,.58,.50])
        count=clean_painted_eyelid_texture_uvs(
            main_mesh=main_mesh,upper_lid_tris=upper_tris,lower_lid_tris=lower_tris,
            clean_skin_uvs=skin_uv_pts,skin_srgb=tuple(float(c) for c in skin_srgb_val[:3]),
            source_slot=source_slot,protected_tris=protected_tris)
        main_mesh["afp_lid_atlas_cleanup_pixels"]=int(count)

    # Remove temporary eyelid-rim & retractable hood helper vertex groups after both sides are refined
    for side_k in ("L", "R"):
        for vg_nm in (
            f"ai_eyelid_rim_{side_k}",
            f"ai_eyelid_hood_{side_k}_1",
            f"ai_eyelid_hood_{side_k}_2",
            f"ai_eyelid_hood_{side_k}_3",
            f"ai_eyelid_hood_{side_k}_4",
        ):
            rvg = main_mesh.vertex_groups.get(vg_nm)
            if rvg is not None:
                main_mesh.vertex_groups.remove(rvg)

    return lash_sync_callbacks


def _protect_hair_and_brows_shapekeys(
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
    masks: Optional[Dict[str, Any]] = None,
) -> None:
    """Universal hair-bang lock, eyebrow anti-stretch guard, and cohesive eyebrow motion pass
    across ALL 52 baked ARKit shape keys!

    1. Locks detected hair & front-overhanging bangs (`hair_vids`) to 0.000mm across all 52 shape keys
       (with a gentle 1-ring scalp transition above eyebrows) so bangs NEVER twitch with eye/brow rigs.
    2. Prevents eye-movement shape keys (`eyeBlink*`, `eyeLook*`, `eyeSquint*`) from pulling or
       stretching painted or 3D eyebrows, and caps `eyeWide*` brow bleed to <= 15%.
    3. Smooths displacement vectors cohesively inside 3D eyebrow shells and painted eyebrow bands
       during `browInnerUp`, `browOuterUp*`, and `browDown*` so brows arch/frown cleanly without distortion.
    """
    sk = main_mesh.data.shape_keys
    if sk is None or "Basis" not in sk.key_blocks:
        return

    masks = masks or detect_hair_and_brow_masks(main_mesh, analysis)
    hair_vids: Set[int] = masks.get("hair_vids", set())
    brow_shell_vids_map: Dict[str, Set[int]] = masks.get("brow_shell_vids", {"L": set(), "R": set()})
    all_brow_shell_vids: Set[int] = masks.get("all_brow_shell_vids", set())
    brows_info: Dict[str, Dict[str, Any]] = masks.get("brows", {})

    basis = sk.key_blocks["Basis"]
    mw = main_mesh.matrix_world.copy()
    mw_inv = mw.inverted()
    forward_sign = float(analysis["forward_sign"])
    cx = float(analysis["head_bounds"]["center_x"])
    n_verts = len(basis.data)
    basis_w = [mw @ basis.data[i].co for i in range(n_verts)]

    # Build vertex adjacency once
    adj: List[List[int]] = [[] for _ in range(n_verts)]
    for e in main_mesh.data.edges:
        a, b = e.vertices[0], e.vertices[1]
        adj[a].append(b)
        adj[b].append(a)

    # Resolve live eye centers & radii
    eye_specs: Dict[str, Tuple[Vector, float]] = {}
    for side, ename in (("L", "AI_Eye_L"), ("R", "AI_Eye_R")):
        eo = bpy.data.objects.get(ename)
        if eo is not None and len(eo.data.vertices) > 0:
            emw = eo.matrix_world
            ecs = [emw @ v.co for v in eo.data.vertices]
            ec = Vector((
                0.5 * (min(c.x for c in ecs) + max(c.x for c in ecs)),
                0.5 * (min(c.y for c in ecs) + max(c.y for c in ecs)),
                0.5 * (min(c.z for c in ecs) + max(c.z for c in ecs)),
            ))
            er = max((c - ec).length for c in ecs)
            eye_specs[side] = (ec, er)
        else:
            ei = analysis["eyes"][side]
            eye_specs[side] = (Vector(ei["center"]), float(ei["radius"]))

    brow_z_max_global = max(
        float(brows_info.get("L", {}).get("z_max", eye_specs["L"][0].z + 1.5 * eye_specs["L"][1])),
        float(brows_info.get("R", {}).get("z_max", eye_specs["R"][0].z + 1.5 * eye_specs["R"][1])),
    )

    # 1. Universal Hair & Bangs Lock across ALL 52 ARKit shape keys!
    if hair_vids:
        hair_fade_1: Set[int] = set()
        for vi in hair_vids:
            for nb in adj[vi]:
                if nb not in hair_vids and nb not in all_brow_shell_vids and basis_w[nb].z >= brow_z_max_global:
                    hair_fade_1.add(nb)
        for kb in sk.key_blocks:
            if kb.name == "Basis" or kb.name.startswith("ai_"):
                continue
            for vi in hair_vids:
                kb.data[vi].co = basis.data[vi].co
            for vi in hair_fade_1:
                bco = basis.data[vi].co
                d = kb.data[vi].co - bco
                if d.length_squared > 1e-12:
                    kb.data[vi].co = bco + d * 0.35

    # 2. Prevent Eye-movement ARKit shape keys from stretching or pulling painted/3D eyebrows!
    painted_brow_vids_map: Dict[str, Set[int]] = masks.get("painted_brow_vids", {"L": set(), "R": set()})
    all_painted_brow_vids: Set[int] = painted_brow_vids_map.get("L", set()) | painted_brow_vids_map.get("R", set())
    brow_floor_pts_map: Dict[str, List[Tuple[float, float]]] = masks.get("brow_floor_pts", {"L": [], "R": []})
    all_brow_freeze_vids: Set[int] = all_brow_shell_vids | all_painted_brow_vids

    eye_freeze_map = {
        "L": ("eyeBlinkLeft", "eyeLookUpLeft", "eyeLookDownLeft", "eyeLookInLeft", "eyeLookOutLeft", "eyeSquintLeft"),
        "R": ("eyeBlinkRight", "eyeLookUpRight", "eyeLookDownRight", "eyeLookInRight", "eyeLookOutRight", "eyeSquintRight"),
    }
    eye_wide_map = {"L": "eyeWideLeft", "R": "eyeWideRight"}

    for side in ("L", "R"):
        side_sgn = +1.0 if side == "L" else -1.0
        ec, er = eye_specs[side]
        b_info = brows_info.get(side, {})
        brow_z_min = float(b_info.get("z_min", ec.z + 1.15 * er))
        brow_margin = max(0.0022, 0.15 * er) if (b_info.get("detected") and not b_info.get("is_3d_shell")) else max(0.0012, 0.07 * er)
        brow_cut_z = brow_z_min - brow_margin
        fade_band = max(0.0032, 0.24 * er)
        floor_pts = brow_floor_pts_map.get(side, [])

        def _prot_cut_z(x_val: float) -> float:
            if not floor_pts:
                return brow_cut_z
            if x_val <= floor_pts[0][0]:
                z_fl = floor_pts[0][1]
            elif x_val >= floor_pts[-1][0]:
                z_fl = floor_pts[-1][1]
            else:
                z_fl = brow_z_min
                for j in range(len(floor_pts) - 1):
                    x0, z0 = floor_pts[j]
                    x1, z1 = floor_pts[j + 1]
                    if x0 <= x_val <= x1:
                        t_f = (x_val - x0) / max(x1 - x0, 1e-6)
                        z_fl = z0 * (1.0 - t_f) + z1 * t_f
                        break
            return min(brow_cut_z, z_fl - brow_margin)

        # Precompute per-side arched brow protection vertices once
        side_brow_above: List[int] = []
        side_brow_fade: List[Tuple[int, float]] = []
        for vi in range(n_verts):
            if vi in hair_vids or vi in all_brow_freeze_vids:
                continue
            p0 = basis_w[vi]
            if (p0.x - cx) * side_sgn <= -0.004 or (p0 - ec).length >= 3.2 * er:
                continue
            loc_cut = _prot_cut_z(p0.x)
            if p0.z >= loc_cut:
                side_brow_above.append(vi)
            elif p0.z > loc_cut - fade_band:
                keep = max(0.0, min(1.0, (loc_cut - p0.z) / fade_band)) ** 1.6
                side_brow_fade.append((vi, keep))

        for sk_nm in eye_freeze_map[side]:
            kb = sk.key_blocks.get(sk_nm)
            if kb is None:
                continue
            for vi in all_brow_freeze_vids:
                kb.data[vi].co = basis.data[vi].co
            for vi in side_brow_above:
                kb.data[vi].co = basis.data[vi].co
            for vi, keep in side_brow_fade:
                bco = basis.data[vi].co
                d = kb.data[vi].co - bco
                if d.length_squared > 1e-12:
                    kb.data[vi].co = bco + d * keep

        # eyeWide: allow subtle <=15% cohesive brow lift without eyebrow distortion
        wide_kb = sk.key_blocks.get(eye_wide_map[side])
        if wide_kb is not None:
            for vi in all_brow_freeze_vids:
                bco = basis.data[vi].co
                wide_kb.data[vi].co = bco + (wide_kb.data[vi].co - bco) * 0.12
            for vi in side_brow_above:
                bco = basis.data[vi].co
                wide_kb.data[vi].co = bco + (wide_kb.data[vi].co - bco) * 0.15

    # 3. Cohesive displacement smoothing inside 3D eyebrow shells & painted eyebrow bands during brow* keys!
    painted_brow_bands: Dict[str, Set[int]] = {"L": set(), "R": set()}
    for side in ("L", "R"):
        b_info = brows_info.get(side, {})
        if b_info.get("detected") and not b_info.get("is_3d_shell"):
            side_sgn = +1.0 if side == "L" else -1.0
            ec, er = eye_specs[side]
            z0 = float(b_info["z_min"]) - 0.0012
            z1 = float(b_info["z_max"]) + 0.0012
            for vi in range(n_verts):
                if vi in hair_vids:
                    continue
                p0 = basis_w[vi]
                if (
                    (p0.x - cx) * side_sgn > 0.002
                    and abs(p0.x - ec.x) < 1.38 * er
                    and z0 <= p0.z <= z1
                    and (p0.y - ec.y) * forward_sign > 0.20 * er
                ):
                    painted_brow_bands[side].add(vi)

    brow_key_names = (
        "browInnerUp",
        "browOuterUpLeft",
        "browOuterUpRight",
        "browDownLeft",
        "browDownRight",
    )
    for b_sk_nm in brow_key_names:
        kb = sk.key_blocks.get(b_sk_nm)
        if kb is None:
            continue
        for side in ("L", "R"):
            shell_vs = brow_shell_vids_map.get(side, set())
            if shell_vs:
                disp = {vi: (mw @ kb.data[vi].co) - basis_w[vi] for vi in shell_vs}
                for _ in range(6):
                    nxt: Dict[int, Vector] = {}
                    for vi in shell_vs:
                        nbs = [nb for nb in adj[vi] if nb in shell_vs]
                        if not nbs:
                            continue
                        avg_d = sum((disp[nb] for nb in nbs), Vector()) / len(nbs)
                        nxt[vi] = disp[vi].lerp(avg_d, 0.55)
                    disp.update(nxt)
                for vi, d_sm in disp.items():
                    kb.data[vi].co = mw_inv @ (basis_w[vi] + d_sm)
            elif painted_brow_bands[side]:
                band_vs = painted_brow_bands[side]
                disp = {vi: (mw @ kb.data[vi].co) - basis_w[vi] for vi in band_vs}
                for _ in range(4):
                    nxt = {}
                    for vi in band_vs:
                        nbs = [nb for nb in adj[vi] if nb in band_vs]
                        if not nbs:
                            continue
                        avg_d = sum((disp[nb] for nb in nbs), Vector()) / len(nbs)
                        nxt[vi] = disp[vi].lerp(avg_d, 0.50)
                    disp.update(nxt)
                for vi, d_sm in disp.items():
                    kb.data[vi].co = mw_inv @ (basis_w[vi] + d_sm)

    # 4. Universal Mocap Expressiveness Calibration for Brows & Nose (`brow*`, `noseSneer*`)!
    #    On realistic / smaller heads (e.g. ipme.glb), Faceit's default ARKit bake yields subtle
    #    ~2-3mm peak brow/nose travel, which at typical Live Link Face values (0.35-0.55) is only
    #    ~1mm and looks nearly frozen! Calibrate under-driven brow & nose shape keys smoothly up to
    #    natural anatomical scale-invariant ARKit travel while keeping hair_vids 0.000mm frozen and
    #    guaranteeing strict eyeball clearance!
    head_h = float(analysis["head_bounds"]["head_height"])
    hair_fade_all: Set[int] = set()
    if hair_vids:
        for vi in hair_vids:
            for nb in adj[vi]:
                if nb not in hair_vids and nb not in all_brow_shell_vids and basis_w[nb].z >= brow_z_max_global:
                    hair_fade_all.add(nb)

    calib_specs = (
        ("browInnerUp", 0.038 * head_h, 2.25, False),
        ("browOuterUpLeft", 0.038 * head_h, 2.40, False),
        ("browOuterUpRight", 0.038 * head_h, 2.40, False),
        ("browDownLeft", 0.036 * head_h, 2.05, True),
        ("browDownRight", 0.036 * head_h, 2.05, True),
        ("noseSneerLeft", 0.034 * head_h, 2.10, True),
        ("noseSneerRight", 0.034 * head_h, 2.10, True),
    )

    for sk_nm, target_peak, max_scale, check_eye_guard in calib_specs:
        kb = sk.key_blocks.get(sk_nm)
        if kb is None:
            continue
        # Measure robust 98th-percentile travel strictly outside hair_vids so L/R symmetry stays crisp!
        nonzero_lens: List[float] = []
        for vi in range(n_verts):
            if vi in hair_vids:
                continue
            d_len = ((mw @ kb.data[vi].co) - basis_w[vi]).length
            if d_len > 0.0005:
                nonzero_lens.append(d_len)
        if len(nonzero_lens) < 6:
            continue
        nonzero_lens.sort()
        ref_peak = nonzero_lens[max(0, int(0.98 * (len(nonzero_lens) - 1)))]
        if ref_peak < 0.0008 or ref_peak >= target_peak:
            continue
        scale = min(max_scale, target_peak / ref_peak)
        if scale <= 1.04:
            continue

        for vi in range(n_verts):
            if vi in hair_vids:
                kb.data[vi].co = basis.data[vi].co
                continue
            p0 = basis_w[vi]
            d = (mw @ kb.data[vi].co) - p0
            if d.length_squared < 1e-12:
                continue
            # Taper boost smoothly along the 1-ring hair border so forehead glides cleanly under bangs
            eff_scale = (1.0 + (scale - 1.0) * 0.45) if (vi in hair_fade_all) else scale
            p_new = p0 + d * eff_scale

            # Strictly prevent scaled browDown / noseSneer from clipping either eyeball!
            if check_eye_guard:
                for side_e in ("L", "R"):
                    ec_e, er_e = eye_specs[side_e]
                    safe_r = er_e + max(0.0012, 0.07 * er_e)
                    rel = p_new - ec_e
                    if (rel.y * forward_sign) > 0.15 * er_e and 1e-6 < rel.length < safe_r:
                        # Only push out vertices that started outside the eyeball
                        if (p0 - ec_e).length >= er_e - 0.0003:
                            p_new = ec_e + rel * (safe_r / rel.length)

            kb.data[vi].co = mw_inv @ p_new

    # 5. 3.2.7: relax the displacement field of brow / nose / wide-eye keys over the skin mesh.
    # Carved eye sockets (and the lid bones weighting their rims) split the periorbital skin into
    # islands that the raw bake moves by very different amounts; the seam then tears open on
    # browDown / noseSneer while the mouth is open (Meshy f112). A short Laplacian relaxation of the
    # displacement vectors keeps the field continuous across the eye rim without moving static skin.
    smooth_specs = (
        ("browInnerUp", 10), ("browOuterUpLeft", 10), ("browOuterUpRight", 10),
        ("browDownLeft", 10), ("browDownRight", 10),
        ("noseSneerLeft", 10), ("noseSneerRight", 10),
        ("eyeWideLeft", 6), ("eyeWideRight", 6),
        ("eyeSquintLeft", 6), ("eyeSquintRight", 6),
    )
    # 5b. 3.2.7: brow / nose keys must not drag the eye aperture itself (the carved eye rim and
    # the painted lash corner then shear against the fixed eyelid shells - Meshy browDown). Attenuate
    # their displacement inside each eye aperture before the relaxation; the upper lid (rel.z high)
    # still follows the brow partially so the expression stays natural.
    brow_keys_fade = {"browInnerUp", "browOuterUpLeft", "browOuterUpRight",
                      "browDownLeft", "browDownRight", "noseSneerLeft", "noseSneerRight"}

    def _ss(a: float, b: float, x: float) -> float:
        t = max(0.0, min(1.0, (x - a) / max(b - a, 1e-9)))
        return t * t * (3.0 - 2.0 * t)

    for sk_nm in brow_keys_fade:
        kb = sk.key_blocks.get(sk_nm)
        if kb is None:
            continue
        for vi in range(n_verts):
            if vi in hair_vids:
                continue
            p0 = basis_w[vi]
            d_w = (mw @ kb.data[vi].co) - p0
            if d_w.length_squared < 1e-14:
                continue
            fac = 1.0
            for side_e in ("L", "R"):
                ec_e, er_e = eye_specs[side_e]
                rel = p0 - ec_e
                if (rel.y * forward_sign) > -0.15 * er_e:
                    r_len = rel.length
                    fade_rad = _ss(0.95 * er_e, 1.80 * er_e, r_len)
                    allow_up = _ss(0.25 * er_e, 1.00 * er_e, rel.z)
                    m_eye = max(fade_rad, allow_up)
                    # 3.2.7b: the lower lid / canthus never follows brow keys; without this the
                    # inner-lower lid skin (painted lash line) gets dragged 2-3 mm and smears its
                    # eyelash texture (Meshy browDown eye-corner blemish).
                    below = 1.0 - _ss(0.10 * er_e, 0.55 * er_e, rel.z)
                    if below > 1e-4:
                        m_low = max(0.04, _ss(1.35 * er_e, 2.45 * er_e, r_len))
                        m_eye = m_eye * (1.0 - below) + min(m_eye, m_low) * below
                    fac = min(fac, m_eye)
            if fac < 0.999:
                kb.data[vi].co = mw_inv @ (p0 + d_w * max(0.08, fac))

    for sk_nm, n_iter in smooth_specs:
        kb = sk.key_blocks.get(sk_nm)
        if kb is None:
            continue
        disp = {vi: (mw @ kb.data[vi].co) - basis_w[vi] for vi in range(n_verts)}
        active: List[int] = []
        for vi in range(n_verts):
            if vi in hair_vids:
                continue
            if disp[vi].length_squared > 1e-14 or any(disp[nb].length_squared > 1e-14 for nb in adj[vi]):
                active.append(vi)
        for _ in range(n_iter):
            nxt: Dict[int, Vector] = {}
            for vi in active:
                nbs = adj[vi]
                if not nbs:
                    continue
                avg = sum((disp[nb] for nb in nbs), Vector()) / len(nbs)
                nxt[vi] = disp[vi].lerp(avg, 0.55)
            disp.update(nxt)
        for vi in active:
            kb.data[vi].co = mw_inv @ (basis_w[vi] + disp[vi])


def _refine_tongue_out_shapekey(main_mesh: bpy.types.Object, analysis: Dict[str, Any]) -> None:
    """Universal anatomical anti-clip corridor solver for baked `AI_Tongue` (`jawOpen` & `tongueOut`).

    Solves `jawOpen` FIRST and `tongueOut` SECOND against ALL FOUR live anatomical boundaries
    (Upper Lip, Upper Teeth, Lower Teeth, Lower Lip):
    1. Grounds `AI_Tongue [jawOpen]` naturally on the lower jaw floor behind `AI_Lower_Teeth`.
    2. Guides `AI_Tongue [tongueOut]` strictly through the live open mouth corridor — flattening
       gently when the mouth aperture is narrow (e.g. realistic `ipme.glb`) so the tongue NEVER
       pierces the upper lip, upper incisors, lower teeth, or lower lip across `jawOpen=0.4..1.0`!
    """
    tongue_obj = bpy.data.objects.get("AI_Tongue")
    lower_teeth_obj = bpy.data.objects.get("AI_Lower_Teeth")
    upper_teeth_obj = bpy.data.objects.get("AI_Upper_Teeth")
    if tongue_obj is None or tongue_obj.data.shape_keys is None:
        return
    t_kbs = tongue_obj.data.shape_keys.key_blocks
    if "Basis" not in t_kbs:
        return

    forward_sign = float(analysis["forward_sign"])
    cx = float(analysis["head_bounds"]["center_x"])
    lip_outer_fwd = float(analysis["mouth"]["lip_outer_y"]) * forward_sign
    mouth_z = float(analysis["mouth"]["mouth_z"])
    mouth_w = max(0.024, float(analysis["landmarks_summary"]["mouth_width"]))

    tg_mw = tongue_obj.matrix_world.copy()
    tg_mw_inv = tg_mw.inverted()
    tg_basis = t_kbs["Basis"]
    basis_w = [tg_mw @ tg_basis.data[i].co for i in range(len(tg_basis.data))]
    if not basis_w:
        return

    def _smoothstep(edge0: float, edge1: float, x: float) -> float:
        t = max(0.0, min(1.0, (x - edge0) / max(edge1 - edge0, 1e-6)))
        return t * t * (3.0 - 2.0 * t)

    # Measure live front lower incisor bite edge & lingual/labial bounds at Basis AND at jawOpen=1.0
    lt_bite_z_rest = mouth_z - 0.001
    lt_bite_z_jaw = mouth_z - 0.012
    lt_front_rest = lip_outer_fwd - 0.010
    lt_front_jaw = lip_outer_fwd - 0.011
    lt_back_rest = lip_outer_fwd - 0.014
    lt_j_lingual_fwd = None
    if lower_teeth_obj is not None and len(lower_teeth_obj.data.vertices) > 0:
        lt_mw = lower_teeth_obj.matrix_world
        lt_sk = lower_teeth_obj.data.shape_keys
        lt_basis_pts = (
            [lt_mw @ lt_sk.key_blocks["Basis"].data[i].co for i in range(len(lt_sk.key_blocks["Basis"].data))]
            if (lt_sk and "Basis" in lt_sk.key_blocks)
            else [lt_mw @ v.co for v in lower_teeth_obj.data.vertices]
        )
        lt_max_fwd = max(p.y * forward_sign for p in lt_basis_pts)
        front_incisors = [
            p for p in lt_basis_pts
            if abs(p.x - cx) < 0.34 * mouth_w and (p.y * forward_sign) >= lt_max_fwd - max(0.006, 0.14 * mouth_w)
        ]
        # Bite height is measured on the CENTRAL incisors only: the 0.34*mouth_w band also
        # reaches the canines, whose tips sit ~1 cm higher than the front teeth once the jaw
        # rotates open, and using them as the tongue ceiling leaves the tongue covering the
        # lower incisors.
        center_rest = [p for p in front_incisors if abs(p.x - cx) < 0.16 * mouth_w]
        lt_bite_z_rest = max(p.z for p in (center_rest or front_incisors)) if front_incisors else max(p.z for p in lt_basis_pts)
        lt_front_rest = lt_max_fwd
        lt_back_rest = min(p.y * forward_sign for p in front_incisors) if front_incisors else (lt_max_fwd - 0.004)
        lt_front_jaw = lt_front_rest
        if lt_sk and "jawOpen" in lt_sk.key_blocks:
            lt_jaw_kb = lt_sk.key_blocks["jawOpen"]
            lt_jaw_pts = [lt_mw @ lt_jaw_kb.data[i].co for i in range(len(lt_jaw_kb.data))]
            lt_j_max_fwd = max(p.y * forward_sign for p in lt_jaw_pts)
            lt_front_jaw = lt_j_max_fwd
            lt_j_front = [
                p for p in lt_jaw_pts
                if abs(p.x - cx) < 0.34 * mouth_w and (p.y * forward_sign) >= lt_j_max_fwd - max(0.006, 0.14 * mouth_w)
            ]
            if lt_j_front:
                lt_j_lingual_fwd = min(p.y * forward_sign for p in lt_j_front)
                lt_j_center = [p for p in lt_j_front if abs(p.x - cx) < 0.16 * mouth_w]
                lt_bite_z_jaw = max(p.z for p in (lt_j_center or lt_j_front))
            else:
                lt_bite_z_jaw = max(p.z for p in lt_jaw_pts)
    lt_front_fwd = 0.5 * (lt_front_rest + lt_front_jaw)
    lt_back_jaw = lt_j_lingual_fwd if lt_j_lingual_fwd is not None else lt_back_rest

    # Measure live front upper incisor lower edge (AI_Upper_Teeth)
    ut_bite_z = mouth_z + 0.008
    if upper_teeth_obj is not None and len(upper_teeth_obj.data.vertices) > 0:
        ut_mw = upper_teeth_obj.matrix_world
        ut_sk = upper_teeth_obj.data.shape_keys
        ut_pts = (
            [ut_mw @ ut_sk.key_blocks["Basis"].data[i].co for i in range(len(ut_sk.key_blocks["Basis"].data))]
            if (ut_sk and "Basis" in ut_sk.key_blocks)
            else [ut_mw @ v.co for v in upper_teeth_obj.data.vertices]
        )
        ut_max_fwd = max(p.y * forward_sign for p in ut_pts)
        ut_front = [
            p for p in ut_pts
            if abs(p.x - cx) < 0.34 * mouth_w and (p.y * forward_sign) >= ut_max_fwd - max(0.006, 0.14 * mouth_w)
        ]
        if ut_front:
            ut_bite_z = min(p.z for p in ut_front)

    # Measure live front-center UPPER LIP bottom ceiling & LOWER LIP top floor from main_mesh [jawOpen]!
    # 3.2.11: keep rest Z + jawOpen delta samples so lip bounds can be evaluated at every jawOpen
    # sample of the multi-jaw tongue corridor (not only at w_ref).
    w_ref = 0.65
    up_lip_z0: List[float] = []
    up_lip_dz: List[float] = []
    lo_lip_z0: List[float] = []
    lo_lip_dz: List[float] = []
    if main_mesh.data.shape_keys and "jawOpen" in main_mesh.data.shape_keys.key_blocks:
        m_mw = main_mesh.matrix_world
        m_bas = main_mesh.data.shape_keys.key_blocks["Basis"]
        m_jaw = main_mesh.data.shape_keys.key_blocks["jawOpen"]
        z_band = max(0.010, 0.28 * mouth_w)
        fwd_cut = lip_outer_fwd - max(0.010, 0.22 * mouth_w)
        for i in range(len(m_bas.data)):
            p0 = m_mw @ m_bas.data[i].co
            if abs(p0.x - cx) > 0.26 * mouth_w or abs(p0.z - mouth_z) > z_band:
                continue
            if (p0.y * forward_sign) < fwd_cut:
                continue
            p1 = m_mw @ m_jaw.data[i].co
            dz = p1.z - p0.z
            if dz > -0.0035:
                up_lip_z0.append(float(p0.z))
                up_lip_dz.append(float(dz))
            else:
                lo_lip_z0.append(float(p0.z))
                lo_lip_dz.append(float(dz))

    def _up_lip_at(w: float) -> float:
        if up_lip_z0:
            return min(z + w * d for z, d in zip(up_lip_z0, up_lip_dz))
        return mouth_z + 0.003

    def _lo_lip_at(w: float) -> float:
        if lo_lip_z0:
            return max(z + w * d for z, d in zip(lo_lip_z0, lo_lip_dz))
        return lt_bite_z_rest + w * (lt_bite_z_jaw - lt_bite_z_rest) - 0.002

    up_lip_z_ref = _up_lip_at(w_ref)
    lo_lip_z_ref = _lo_lip_at(w_ref)

    # 1. FIRST: Ground `AI_Tongue [jawOpen]` naturally with `AI_Lower_Teeth [jawOpen]` & keep behind lower teeth!
    tg_jaw_kb = t_kbs.get("jawOpen")
    tg_jaw_w = [p.copy() for p in basis_w]
    if tg_jaw_kb is not None:
        tg_jaw_w = [tg_mw @ tg_jaw_kb.data[i].co for i in range(len(tg_jaw_kb.data))]
        tg_fwds_b = [p.y * forward_sign for p in basis_w]
        y_r_b, y_t_b = min(tg_fwds_b), max(tg_fwds_b)
        span_b = max(y_t_b - y_r_b, 1e-4)
        if lt_j_lingual_fwd is not None and not main_mesh.get("afp_jaw_corrected"):
            lt_drop_z = lt_bite_z_jaw - lt_bite_z_rest  # negative when jaw opens
            front_tg_dzs = [
                tg_jaw_w[i].z - basis_w[i].z
                for i in range(len(basis_w))
                if (tg_fwds_b[i] - y_r_b) / span_b > 0.72
            ]
            avg_tg_drop = (sum(front_tg_dzs) / len(front_tg_dzs)) if front_tg_dzs else 0.0
            extra_drop = (lt_drop_z * 0.90) - avg_tg_drop
            if extra_drop < -0.0005:
                for i, p in enumerate(tg_jaw_w):
                    u_b = max(0.0, min(1.0, (tg_fwds_b[i] - y_r_b) / span_b))
                    tg_jaw_w[i] = Vector((p.x, p.y, p.z + extra_drop * (0.35 + 0.65 * u_b)))
                    tg_jaw_kb.data[i].co = tg_mw_inv @ tg_jaw_w[i]
        if lt_j_lingual_fwd is not None:
            # 3.2.7 universal tongue grounding: on the measured-jaw path the rigid rotation around
            # the high hinge lifts the tongue's back root above mouth_z (it filled the open mouth
            # and hid the upper incisors). Drop the crown to the lower incisor bite level at jawOpen,
            # dropping the back more than the front tip so the tongue lies on the mouth floor.
            top_limit = lt_bite_z_jaw - max(0.0010, 0.030 * mouth_w)
            dz0 = 0.0
            for i, p in enumerate(tg_jaw_w):
                u_b = max(0.0, min(1.0, (tg_fwds_b[i] - y_r_b) / span_b))
                f_i = 0.55 + 0.45 * (1.0 - u_b)
                cand = (top_limit - p.z) / f_i
                if cand < dz0:
                    dz0 = cand
            if dz0 < -0.0005:
                for i, p in enumerate(tg_jaw_w):
                    u_b = max(0.0, min(1.0, (tg_fwds_b[i] - y_r_b) / span_b))
                    f_i = 0.55 + 0.45 * (1.0 - u_b)
                    tg_jaw_w[i] = Vector((p.x, p.y, p.z + dz0 * f_i))
                    tg_jaw_kb.data[i].co = tg_mw_inv @ tg_jaw_w[i]

            # Guard AI_Tongue [jawOpen] against clipping the lingual back face of AI_Lower_Teeth
            safe_fwd = lt_j_lingual_fwd - 0.0012
            max_intrusion = 0.0
            for p in tg_jaw_w:
                pf = p.y * forward_sign
                if p.z < lt_bite_z_jaw + 0.0005 and pf > safe_fwd:
                    max_intrusion = max(max_intrusion, pf - safe_fwd)
            if max_intrusion > 1e-4:
                tg_j_fwds = [p.y * forward_sign for p in tg_jaw_w]
                j_min, j_max = min(tg_j_fwds), max(tg_j_fwds)
                j_span = max(j_max - j_min, 1e-4)
                for i, p in enumerate(tg_jaw_w):
                    u_j = max(0.0, min(1.0, (tg_j_fwds[i] - j_min) / j_span))
                    pull = max_intrusion * (u_j ** 1.4)
                    tg_jaw_w[i] = Vector((p.x, (tg_j_fwds[i] - pull) * forward_sign, p.z))
                    tg_jaw_kb.data[i].co = tg_mw_inv @ tg_jaw_w[i]

    # 2. SECOND: Solve `AI_Tongue [tongueOut]` inside the live open-mouth corridor (Upper Lip / Upper Teeth
    #    ceiling AND Lower Teeth / Lower Lip floor) so the tongue glides cleanly out with 0 lip/teeth clipping!
    to_kb = t_kbs.get("tongueOut")
    if to_kb is not None:
        tg_fwds = [p.y * forward_sign for p in basis_w]
        y_root_fwd, y_tip_fwd = min(tg_fwds), max(tg_fwds)
        tg_len = max(y_tip_fwd - y_root_fwd, 1e-4)

        # Measure smooth jaw-open tongue cross-section envelope [bot(u)..top(u)] at w_ref=0.65
        # Use 8 broad bins + 3 smoothing passes so slightly slanted dorsal/ventral rings never zigzag!
        ref_z = [basis_w[i].z + w_ref * (tg_jaw_w[i].z - basis_w[i].z) for i in range(len(basis_w))]
        n_bins = 8
        bin_z_min: List[Optional[float]] = [None] * n_bins
        bin_z_max: List[Optional[float]] = [None] * n_bins
        for rz, pf in zip(ref_z, tg_fwds):
            bi = min(n_bins - 1, max(0, int(((pf - y_root_fwd) / tg_len) * n_bins)))
            if bin_z_min[bi] is None or rz < bin_z_min[bi]:
                bin_z_min[bi] = rz
            if bin_z_max[bi] is None or rz > bin_z_max[bi]:
                bin_z_max[bi] = rz
        fb_min, fb_max = min(ref_z), max(ref_z)
        for bi in range(n_bins):
            if bin_z_min[bi] is None:
                bin_z_min[bi] = fb_min
            if bin_z_max[bi] is None:
                bin_z_max[bi] = fb_max
        for _ in range(3):
            bmin_s = list(bin_z_min)
            bmax_s = list(bin_z_max)
            for bi in range(n_bins):
                lo = max(0, bi - 1)
                hi = min(n_bins - 1, bi + 1)
                bmin_s[bi] = 0.25 * bin_z_min[lo] + 0.50 * bin_z_min[bi] + 0.25 * bin_z_min[hi]
                bmax_s[bi] = 0.25 * bin_z_max[lo] + 0.50 * bin_z_max[bi] + 0.25 * bin_z_max[hi]
            bin_z_min = bmin_s
            bin_z_max = bmax_s

        def _interp_bin(arr: List[float], u_val: float) -> float:
            pos = max(0.0, min(n_bins - 1.0, u_val * (n_bins - 1)))
            i0 = int(pos)
            i1 = min(n_bins - 1, i0 + 1)
            f = pos - i0
            return arr[i0] * (1.0 - f) + arr[i1] * f

        protrude_past_lip = max(0.0065, min(0.015, 0.20 * mouth_w))
        target_tip_fwd = lip_outer_fwd + protrude_past_lip
        tip_adv = max(0.007, target_tip_fwd - y_tip_fwd)

        lt_bite_z_ref = lt_bite_z_rest + w_ref * (lt_bite_z_jaw - lt_bite_z_rest)
        lt_back_ref = lt_back_rest + w_ref * (lt_back_jaw - lt_back_rest)
        lt_front_ref = lt_front_rest + w_ref * (lt_front_jaw - lt_front_rest)
        z_ceil = min(up_lip_z_ref, ut_bite_z) - max(0.0009, 0.018 * mouth_w)
        z_floor_teeth = lt_bite_z_ref + max(0.0011, 0.020 * mouth_w)
        z_floor_lip = min(z_floor_teeth, lo_lip_z_ref + max(0.0009, 0.018 * mouth_w))

        teeth_ramp_end = lt_back_ref - 0.0005
        teeth_ramp_start = teeth_ramp_end - max(0.007, 0.24 * tg_len)

        corridor = LinearTongueCorridor(
            mouth_width=mouth_w,
            lip_outer_fwd=lip_outer_fwd,
            ut_bite_z=ut_bite_z,
            lt_bite_rest=lt_bite_z_rest,
            lt_bite_jaw=lt_bite_z_jaw,
            lt_back_rest=lt_back_rest,
            lt_back_jaw=lt_back_jaw,
            lt_front_rest=lt_front_rest,
            lt_front_jaw=lt_front_jaw,
            tg_len=tg_len,
            up_lip_at=_up_lip_at,
            lo_lip_at=_lo_lip_at,
        )

        to_w: List[Vector] = []
        to_dz_target: List[float] = []
        to_fwd_final: List[float] = []
        to_half_h: List[float] = []
        for i, p0 in enumerate(basis_w):
            p0_fwd = tg_fwds[i]
            u_i = max(0.0, min(1.0, (p0_fwd - y_root_fwd) / tg_len))
            adv = tip_adv * (0.24 * u_i + 0.76 * (u_i ** 1.30))
            new_fwd = p0_fwd + adv

            # Gently slim width along protruding blade so rounded U-tip clears canines & lip corners cleanly
            lat_scale = 1.0 - 0.16 * (u_i ** 1.40)
            new_x = cx + (p0.x - cx) * lat_scale

            over_w = _smoothstep(teeth_ramp_start, teeth_ramp_end, new_fwd)
            past_teeth_w = _smoothstep(lt_front_ref + 0.0016, max(lt_front_ref + 0.0055, lip_outer_fwd + 0.0025), new_fwd)

            z_floor_local = z_floor_teeth * (1.0 - past_teeth_w) + z_floor_lip * past_teeth_w
            # Guarantee non-degenerate vertical corridor even on tiny mouths
            z_ceil_eff = max(z_ceil, z_floor_local + 0.0018)
            corridor_h = z_ceil_eff - z_floor_local

            cur_bot = _interp_bin(bin_z_min, u_i)
            cur_top = _interp_bin(bin_z_max, u_i)
            cur_mid = 0.5 * (cur_bot + cur_top)
            cur_half_h = max(0.5 * (cur_top - cur_bot), 0.0005)

            # Natural vertical blade flattening ONLY where corridor is tighter than rest tongue thickness!
            thick_scale = max(0.42, min(1.0, (corridor_h * 0.84) / max(2.0 * cur_half_h, 1e-4)))
            eff_scale = 1.0 - over_w + over_w * thick_scale
            eff_half_h = cur_half_h * eff_scale

            # Position centerline cleanly inside [z_floor_local + eff_half_h, z_ceil_eff - eff_half_h]
            min_mid = z_floor_local + eff_half_h
            max_mid = max(min_mid, z_ceil_eff - eff_half_h)
            target_mid = cur_mid
            if over_w > 1e-4:
                clamped_mid = max(min_mid, min(max_mid, cur_mid))
                target_mid = cur_mid * (1.0 - over_w) + clamped_mid * over_w

            # Graceful slight downward tip droop strictly OUTSIDE outer lips (clearing lower lip cleanly!)
            outside_lip = max(0.0, new_fwd - (lip_outer_fwd + 0.0012))
            droop_cap = max(0.0, (target_mid - eff_half_h) - (lo_lip_z_ref + 0.0008))
            droop_z = min(0.28 * outside_lip, droop_cap)

            z_comb = (target_mid - droop_z) + (ref_z[i] - cur_mid) * eff_scale
            # Final strict ceiling clamp in front of teeth so dorsal surface NEVER touches upper lip!
            if over_w > 0.25 and z_comb > z_ceil_eff:
                z_comb = z_comb * (1.0 - over_w) + z_ceil_eff * over_w

            # Convert combined (jawOpen=w_ref + tongueOut=1.0) Z cleanly back into pure tongueOut delta!
            new_z = p0.z + (z_comb - ref_z[i])
            new_y = new_fwd * forward_sign
            p_to = Vector((new_x, new_y, new_z))
            to_w.append(p_to)
            to_dz_target.append(new_z - p0.z)
            to_fwd_final.append(new_fwd)
            to_half_h.append(cur_half_h)

        # 3.2.11 MULTI-JAW ENVELOPE: the same tongueOut key blends with jawOpen 0..1. Trim its Z
        # delta so every sampled jaw (0.35/0.50/0.65/0.80/1.00) stays inside the corridor instead
        # of solving only at w_ref=0.65 (low jaw pierced upper incisors, high jaw hit lower teeth
        # / the mouth floor). Vertices behind the teeth (over_w <= 0.25) keep their root path.
        to_dz_arr, corridor_info = solve_multi_jaw_to_dz(
            basis_z=np.array([p.z for p in basis_w], dtype=float),
            jaw_dz=np.array([tg_jaw_w[i].z - basis_w[i].z for i in range(len(basis_w))], dtype=float),
            to_dz_target=np.array(to_dz_target, dtype=float),
            new_fwd=np.array(to_fwd_final, dtype=float),
            cur_half_h=np.array(to_half_h, dtype=float),
            corridor=corridor,
        )
        corridor_info['w_ref'] = w_ref
        try:
            main_mesh["afp_tongue_corridor"] = json.dumps(corridor_info, ensure_ascii=False)
        except Exception:
            pass
        for i, p_to in enumerate(to_w):
            p_to.z = basis_w[i].z + float(to_dz_arr[i])
            to_kb.data[i].co = tg_mw_inv @ p_to

        # 3. THIRD: mid-protrusion arch corrective, split into a low-jaw key (`ai_tongue_arc`,
        #    weight 4t(1-t)) and a high-jaw add-on (`ai_tongue_arc_jaw`, weight 4t(1-t)*ramp(j),
        #    ramp 0 at jaw<=0.5 -> 1 at jaw>=1.0), both sandbox-safe Simple Expressions on
        #    tongueOut `v` and jawOpen `j`. Because the resting tongue sits below the lower
        #    incisors, a straight linear shape key chord dips through them around tongueOut=0.35..0.65.
        #    A single shared arc could not serve both ends: the low jaw has a tight ceiling under the
        #    upper incisors while the high jaw needs more lift over the lower incisors. 3.2.11 solves
        #    the low-jaw pairs first, then the high-jaw pairs on top of that lift, intersecting
        #    per-pair bounds instead of last-write-wins. Both keys vanish at tongueOut 0 and 1.
        tg_sk = tongue_obj.data.shape_keys
        for _arc_name in ("ai_tongue_arc", "ai_tongue_arc_jaw"):
            if _arc_name in tg_sk.key_blocks:
                tongue_obj.shape_key_remove(tg_sk.key_blocks[_arc_name])

        jaw_d = [tg_jaw_w[i] - basis_w[i] for i in range(len(basis_w))]
        to_d = [to_w[i] - basis_w[i] for i in range(len(basis_w))]
        n_tg = len(basis_w)

        tg_adj: List[List[int]] = [[] for _ in range(n_tg)]
        for e in tongue_obj.data.edges:
            a, b = e.vertices[0], e.vertices[1]
            tg_adj[a].append(b)
            tg_adj[b].append(a)

        arc_lo_pairs = (
            (0.35, 0.50), (0.35, 0.35), (0.28, 0.25), (0.40, 0.50), (0.50, 0.65),
            (0.50, 0.50), (0.50, 0.35), (0.45, 0.75), (0.50, 0.75),
        )
        arc_hi_pairs = (
            (0.65, 0.50), (0.75, 0.50), (0.80, 0.50), (0.90, 0.50), (1.00, 0.50),
            (0.80, 0.25), (0.90, 0.25), (1.00, 0.25), (0.75, 0.75), (0.80, 0.75),
            (0.90, 0.75), (1.00, 0.75), (1.00, 0.80),
        )
        main_sk = main_mesh.data.shape_keys
        has_jaw_key = main_sk is not None and "jawOpen" in main_sk.key_blocks

        def _arc_weight(w_j: float, w_t: float, high: bool) -> float:
            w = 4.0 * w_t * (1.0 - w_t)
            if high:
                w *= max(0.0, min(1.0, (w_j - 0.5) * 2.0))
            return w

        def _pick_in_interval(target: float, lo: float, hi: float) -> float:
            if lo > hi:
                return 0.5 * (lo + hi)
            return max(lo, min(hi, target))

        def _collect_arc_bounds(pairs, high: bool, base_dz: List[float], hard_floor: bool):
            lo = [-1e9] * n_tg
            hi = [1e9] * n_tg
            for w_j, w_t in pairs:
                w_pair = _arc_weight(w_j, w_t, high)
                if w_pair <= 1e-4:
                    continue
                w_full = 4.0 * w_t * (1.0 - w_t)
                lt_bite_z_t = lt_bite_z_rest + w_j * (lt_bite_z_jaw - lt_bite_z_rest)
                lt_back_t = lt_back_rest + w_j * (lt_back_jaw - lt_back_rest)
                lt_front_t = lt_front_rest + w_j * (lt_front_jaw - lt_front_rest)
                up_lip_t = _up_lip_at(w_j)
                lo_lip_t = _lo_lip_at(w_j)
                for i, p0 in enumerate(basis_w):
                    p_lin = p0 + jaw_d[i] * w_j + to_d[i] * w_t
                    pf = p_lin.y * forward_sign
                    if pf <= lt_back_t - 0.0025:
                        continue
                    in_teeth = 1.0 if (hard_floor and pf > lt_back_t - 0.0002) else _smoothstep(
                        lt_back_t - 0.0025, lt_back_t + 0.0002, pf
                    )
                    if in_teeth <= 1e-4:
                        continue
                    past_t = _smoothstep(lt_front_t + 0.0014, lt_front_t + 0.0050, pf)
                    req_floor_t = lt_bite_z_t + 0.00055
                    req_floor_lip = min(req_floor_t, lo_lip_t + 0.0006)
                    req_floor = req_floor_t * (1.0 - past_t) + req_floor_lip * past_t

                    near_lip = pf >= (lip_outer_fwd - 0.007)
                    raw_ceil = (min(up_lip_t, ut_bite_z) if near_lip else ut_bite_z) - 0.00045
                    req_ceil = max(raw_ceil, req_floor + 0.0006)

                    z_base = p_lin.z + w_full * base_dz[i]
                    lo_b = in_teeth * (req_floor - z_base) / w_pair
                    hi_b = in_teeth * (req_ceil - z_base) / w_pair
                    if lo_b > lo[i]:
                        lo[i] = lo_b
                    if hi_b < hi[i]:
                        hi[i] = hi_b
            return lo, hi

        def _solve_arc_key(pairs, high: bool, base_dz: List[float]):
            lo_soft, hi_soft = _collect_arc_bounds(pairs, high, base_dz, hard_floor=False)
            dz = [_pick_in_interval(0.0, lo_soft[i], hi_soft[i]) for i in range(n_tg)]
            for _ in range(2):
                nxt_dz = list(dz)
                for i in range(n_tg):
                    nbs = tg_adj[i]
                    if nbs:
                        avg_nb = sum(dz[nb] for nb in nbs) / len(nbs)
                        nxt_dz[i] = dz[i] * 0.65 + avg_nb * 0.35
                dz = nxt_dz
            lo_hard, hi_hard = _collect_arc_bounds(pairs, high, base_dz, hard_floor=True)
            constrained = 0
            infeasible = 0
            for i in range(n_tg):
                lo_i = max(lo_soft[i], lo_hard[i])
                hi_i = min(hi_soft[i], hi_hard[i])
                if lo_i > hi_i:
                    infeasible += 1
                if lo_i > -1e8 or hi_i < 1e8:
                    constrained += 1
                dz[i] = _pick_in_interval(dz[i], lo_i, hi_i)
            return dz, constrained, infeasible

        arc_lo_dz, lo_constrained, lo_infeasible = _solve_arc_key(arc_lo_pairs, False, [0.0] * n_tg)
        if has_jaw_key:
            arc_hi_dz, hi_constrained, hi_infeasible = _solve_arc_key(arc_hi_pairs, True, arc_lo_dz)
        else:
            arc_hi_dz, hi_constrained, hi_infeasible = [0.0] * n_tg, 0, 0

        def _write_arc_key(name: str, dz: List[float], expression: str, with_jaw: bool) -> bool:
            if max((abs(d) for d in dz), default=0.0) <= 1e-4:
                return False
            arc_kb = tongue_obj.shape_key_add(name=name, from_mix=False)
            arc_kb.slider_min = 0.0
            arc_kb.slider_max = 1.0
            arc_kb.value = 0.0
            for i, p0 in enumerate(basis_w):
                dz_clamped = max(-0.012, min(0.014, dz[i]))
                arc_kb.data[i].co = tg_mw_inv @ Vector((p0.x, p0.y, p0.z + dz_clamped))
            fcurve = arc_kb.driver_add("value")
            drv = fcurve.driver
            drv.type = "SCRIPTED"
            for v_old in list(drv.variables):
                drv.variables.remove(v_old)
            var = drv.variables.new()
            var.name = "v"
            var.type = "SINGLE_PROP"
            tgt = var.targets[0]
            tgt.id_type = "KEY"
            tgt.id = tg_sk
            tgt.data_path = 'key_blocks["tongueOut"].value'
            if with_jaw:
                jvar = drv.variables.new()
                jvar.name = "j"
                jvar.type = "SINGLE_PROP"
                jtgt = jvar.targets[0]
                jtgt.id_type = "KEY"
                jtgt.id = main_sk
                jtgt.data_path = 'key_blocks["jawOpen"].value'
            drv.expression = expression
            return True

        _cv = "max(0.0, min(1.0, v))"
        wrote_lo = _write_arc_key(
            "ai_tongue_arc", arc_lo_dz,
            "4.0 * %s * (1.0 - %s)" % (_cv, _cv), False)
        wrote_hi = False
        if has_jaw_key:
            wrote_hi = _write_arc_key(
                "ai_tongue_arc_jaw", arc_hi_dz,
                "4.0 * %s * (1.0 - %s) * max(0.0, min(1.0, (j - 0.5) * 2.0))" % (_cv, _cv), True)
        try:
            main_mesh["afp_tongue_arc"] = json.dumps({
                "low_pairs": [list(p) for p in arc_lo_pairs],
                "high_pairs": [list(p) for p in arc_hi_pairs] if has_jaw_key else [],
                "low": {
                    "constrained": lo_constrained, "infeasible": lo_infeasible,
                    "min_mm": round(min(arc_lo_dz, default=0.0) * 1000.0, 3),
                    "max_mm": round(max(arc_lo_dz, default=0.0) * 1000.0, 3),
                    "written": wrote_lo,
                },
                "high": {
                    "constrained": hi_constrained, "infeasible": hi_infeasible,
                    "min_mm": round(min(arc_hi_dz, default=0.0) * 1000.0, 3),
                    "max_mm": round(max(arc_hi_dz, default=0.0) * 1000.0, 3),
                    "written": wrote_hi,
                },
            }, ensure_ascii=False)
        except Exception:
            pass


def _refine_mouth_smile_shapekeys(main_mesh: bpy.types.Object, analysis: Dict[str, Any]) -> None:
    """Keep baked mouthSmileLeft / mouthSmileRight natural, anatomically proportioned and crease-free:

    1. Caps excessive vertical corner-yank anisotropy (`dz >> dx`) so corners widen smoothly outward
       and gently upward instead of forming sharp vertical Joker hooks.
    2. Prevents lower-chin pinch with an idempotent magnitude cap (3.2.10 multiplied the delta by the
       keep factor on every run, so re-running shrank the chin repeatedly).
    3. 3.2.11 self-check: evaluates the combined smile pose with the face_diag crease metric and
       damps the deltas around newly creased edges (left mouth-corner folds) until no new folds
       remain; stores the report in `main_mesh["afp_smile_guard"]`.
    """
    sk = main_mesh.data.shape_keys
    if sk is None or "Basis" not in sk.key_blocks:
        return

    basis = sk.key_blocks["Basis"]
    mw = main_mesh.matrix_world.copy()
    mw_inv = mw.inverted()
    hb = analysis["head_bounds"]
    z_chin = float(hb["z_chin"])
    head_h = float(hb["head_height"])
    cx = float(hb["center_x"])
    mouth_z = float(analysis["mouth"]["mouth_z"])
    mouth_w = max(0.025, float(analysis["landmarks_summary"]["mouth_width"]))

    basis_w = [mw @ basis.data[i].co for i in range(len(basis.data))]
    basis_np = np.array([tuple(p) for p in basis_w], dtype=float).reshape(-1, 3)
    zs = basis_np[:, 2] if len(basis_np) else np.zeros(0)

    smile_keys = []
    per_side = {}
    for side, sk_name in (("L", "mouthSmileLeft"), ("R", "mouthSmileRight")):
        smile_kb = sk.key_blocks.get(sk_name)
        if smile_kb is None:
            continue
        side_sgn = 1.0 if side == "L" else -1.0

        # Measure peak corner horizontal vs vertical smile displacement
        max_dx = 0.0
        max_dz = 0.0
        for i in range(len(basis_w)):
            p0 = basis_w[i]
            if (p0.x - cx) * side_sgn < 0.15 * mouth_w or abs(p0.z - mouth_z) > 0.12 * head_h:
                continue
            d = (mw @ smile_kb.data[i].co) - p0
            if d.x * side_sgn > max_dx:
                max_dx = d.x * side_sgn
            if d.z > max_dz:
                max_dz = d.z

        # Natural warm smile keeps corner lift proportional to mouth width & horizontal widening!
        max_natural_dz = max(0.145 * mouth_w, 1.08 * max_dx)
        z_scale = min(1.0, max_natural_dz / max_dz) if max_dz > 1e-5 else 1.0
        # Gently enhance lateral widening slightly when curbing excessive vertical yank
        x_scale = 1.12 if z_scale < 0.78 else 1.0

        for i in range(len(basis_w)):
            p0 = basis_w[i]
            p1 = mw @ smile_kb.data[i].co
            d = p1 - p0
            if d.length_squared < 1e-12:
                continue
            # 1. Curb excessive vertical lift while keeping full natural lateral smile width
            if d.z > 0.0 and z_scale < 1.0:
                d.z *= z_scale
            if d.x * side_sgn > 0.0 and x_scale != 1.0:
                d.x *= x_scale
            smile_kb.data[i].co = mw_inv @ (p0 + d)

        # 2. Idempotent chin protection: cap |delta| at d_ref * keep(z) below chin_hi.
        delta_np = np.array(
            [tuple((mw @ smile_kb.data[i].co) - basis_w[i]) for i in range(len(basis_w))],
            dtype=float,
        ).reshape(-1, 3)
        delta_np, chin_info = cap_chin_delta(zs, delta_np, z_chin, head_h)
        for i in range(len(basis_w)):
            if delta_np[i].any():
                smile_kb.data[i].co = mw_inv @ (basis_w[i] + Vector(tuple(delta_np[i])))
        per_side[side] = {'z_scale': float(z_scale), 'x_scale': float(x_scale),
                          'max_dx': float(max_dx), 'max_dz': float(max_dz),
                          'chin_capped': int(chin_info['capped'])}
        smile_keys.append((side, smile_kb))

    if not smile_keys:
        return

    # 3. 3.2.11 crease self-check on the combined smile pose (same metric as face_diag).
    polys = [tuple(p.vertices) for p in main_mesh.data.polygons]
    if not polys or len(basis_np) == 0:
        return
    metric = FoldMetric(polys)
    side_deltas = {}
    for side, smile_kb in smile_keys:
        side_deltas[side] = np.array(
            [tuple((mw @ smile_kb.data[i].co) - basis_w[i]) for i in range(len(basis_w))],
            dtype=float,
        ).reshape(-1, 3)
    combined = np.zeros_like(basis_np)
    for arr in side_deltas.values():
        combined += arr
    new_delta, guard = damp_new_folds(basis_np, combined, metric, target=0)
    change = new_delta - combined
    changed = np.flatnonzero(np.linalg.norm(change, axis=1) > 1e-9)
    if len(changed):
        mags = {side: np.linalg.norm(arr, axis=1) for side, arr in side_deltas.items()}
        total_mag = sum(mags.values())
        for i in changed.tolist():
            tmag = float(total_mag[i])
            if tmag <= 1e-12:
                continue
            for side, smile_kb in smile_keys:
                w_side = float(mags[side][i]) / tmag
                if w_side <= 0.0:
                    continue
                d_new = side_deltas[side][i] + change[i] * w_side
                smile_kb.data[i].co = mw_inv @ (basis_w[i] + Vector(tuple(d_new)))
    report = {
        'sides': per_side,
        'guard': {k: v for k, v in guard.items() if k != 'fold_new_edges'},
        'damped_verts': int(len(changed)),
        'safe_slider_max': 1.2,
    }
    try:
        main_mesh["afp_smile_guard"] = json.dumps(report, ensure_ascii=False)
    except Exception:
        pass


def _remove_stale_mocap_head_rig(arm_obj: Optional[bpy.types.Object] = None) -> None:
    """Cleanly remove any previous AI_Mocap_* helper empties and bone constraints."""
    helper_names = (
        "AI_Mocap_Head_Target",
        "AI_Mocap_Head_Root",
        "AI_Mocap_Head_Follow",
        "AI_Mocap_Head_Out",
        "AI_Mocap_Neck_Root",
        "AI_Mocap_Neck_Follow",
        "AI_Mocap_Neck_Out",
    )
    # Remove any AI_Mocap_* constraints across all armatures (or the specific body armature)
    arms = [arm_obj] if arm_obj is not None else [o for o in bpy.data.objects if o.type == "ARMATURE"]
    for arm in arms:
        if arm is None or arm.pose is None:
            continue
        for pb in arm.pose.bones:
            for con in list(pb.constraints):
                if con.name.startswith("AI_Mocap_"):
                    pb.constraints.remove(con)
    for nm in helper_names:
        o = bpy.data.objects.get(nm)
        if o is not None:
            bpy.data.objects.remove(o, do_unlink=True)


def setup_additive_mocap_head_neck_rig(
    context: bpy.types.Context,
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
    head_influence: Optional[float] = None,
    neck_influence: Optional[float] = None,
    mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a 100% native-constraint, zero-conflict Additive Head + Neck Mocap Rig for Faceit!

    Why this works without conflicting with body skeleton animation:
    1. Faceit Live Link Face / Face Cap / iFacialMocap writes incoming head rotation ONLY to a
       dedicated Empty (`AI_Mocap_Head_Target`) — keeping its Action 100% separate from the body
       `Armature`'s Action!
    2. For both `Neck` (default 35%) and `Head` (default 65%), a native C++ 3-Empty rest-frame
       conjugator (`Root -> Follow -> Out`, works even under `--disable-autoexec`!) transforms
       the world-space mocap quaternion into each bone's exact rest-aligned local rotation frame
       (immune to 90-degree-rolled Mixamo/glTF/FBX bone axes!).
    3. `COPY_ROTATION` (`owner_space='LOCAL', mix_mode='AFTER'`) layers mocap head+neck turning
       non-destructively ON TOP of the body skeleton's animation (including turned Spine/Hips AND
       existing body Head keyframes!), and users can switch live between ADD / REPLACE / OFF or
       keyframe Head/Neck weights in the N-panel at any time!
    """
    scene = context.scene
    arm_obj, head_bone_name, neck_bone_name = find_body_armature(main_mesh)
    _remove_stale_mocap_head_rig(arm_obj)

    if arm_obj is None or not head_bone_name or head_bone_name not in arm_obj.pose.bones:
        return {
            "enabled": False,
            "target_object": None,
            "armature": None,
            "head_bone": None,
            "neck_bone": None,
        }

    # Resolve live UI defaults if available
    props = getattr(scene, "ai_face_prep", None)
    eff_mode = mode if mode is not None else (getattr(props, "mocap_head_mode", "ADD") if props else "ADD")
    eff_head_inf = (
        float(head_influence)
        if head_influence is not None
        else (float(getattr(props, "mocap_head_influence", 0.65)) if props else 0.65)
    )
    eff_neck_inf = (
        float(neck_influence)
        if neck_influence is not None
        else (float(getattr(props, "mocap_neck_influence", 0.35)) if props else 0.35)
    )

    head_h = float(analysis.get("head_bounds", {}).get("head_height", 0.20))
    forward_sign = float(analysis.get("forward_sign", -1.0))
    # Standard Blender/Faceit mocap expects characters facing -Y; conjugate by Z-180 if facing +Y!
    facing_fix = Quaternion((0.0, 0.0, 0.0, 1.0)) if forward_sign > 0.0 else Quaternion((1.0, 0.0, 0.0, 0.0))

    head_bone_rest = arm_obj.data.bones[head_bone_name]
    head_world_pos = arm_obj.matrix_world @ head_bone_rest.head_local

    # Ensure clean collection structure: Target in main scene collection, hidden math helpers in AI_Mocap_Helpers
    main_col = scene.collection
    helper_col = bpy.data.collections.get("AI_Mocap_Helpers")
    if helper_col is None:
        helper_col = bpy.data.collections.new("AI_Mocap_Helpers")
        main_col.children.link(helper_col)

    tgt = bpy.data.objects.new("AI_Mocap_Head_Target", None)
    tgt.empty_display_type = "ARROWS"
    tgt.empty_display_size = max(0.035, 0.25 * head_h)
    tgt.location = head_world_pos
    tgt.rotation_mode = "QUATERNION"
    tgt.rotation_quaternion = Quaternion((1.0, 0.0, 0.0, 0.0))
    tgt.hide_render = True
    tgt.show_in_front = False
    tgt["ai_mocap_armature"] = arm_obj.name
    tgt["ai_mocap_head_bone"] = head_bone_name
    tgt["ai_mocap_neck_bone"] = neck_bone_name or ""
    main_col.objects.link(tgt)

    has_neck = bool(neck_bone_name and neck_bone_name != head_bone_name and neck_bone_name in arm_obj.pose.bones)
    if has_neck:
        bone_specs = [
            ("Neck", neck_bone_name, eff_neck_inf),
            ("Head", head_bone_name, eff_head_inf),
        ]
    else:
        bone_specs = [
            ("Head", head_bone_name, min(1.0, eff_head_inf + eff_neck_inf)),
        ]

    for role, b_name, inf_val in bone_specs:
        b_rest = arm_obj.data.bones[b_name]
        rest_q = (arm_obj.matrix_world @ b_rest.matrix_local).to_quaternion().normalized()
        conj_q = (facing_fix @ rest_q).normalized()

        root_o = bpy.data.objects.new(f"AI_Mocap_{role}_Root", None)
        root_o.location = head_world_pos
        root_o.rotation_mode = "QUATERNION"
        root_o.rotation_quaternion = conj_q.inverted()
        root_o.empty_display_size = 0.005
        helper_col.objects.link(root_o)

        fol_o = bpy.data.objects.new(f"AI_Mocap_{role}_Follow", None)
        fol_o.parent = root_o
        fol_o.rotation_mode = "QUATERNION"
        fol_o.rotation_quaternion = Quaternion((1.0, 0.0, 0.0, 0.0))
        fol_o.empty_display_size = 0.005
        helper_col.objects.link(fol_o)
        c_fol = fol_o.constraints.new("COPY_ROTATION")
        c_fol.name = f"AI_Mocap_{role}_CopyTarget"
        c_fol.target = tgt
        c_fol.target_space = "WORLD"
        c_fol.owner_space = "LOCAL"
        c_fol.mix_mode = "REPLACE"

        out_o = bpy.data.objects.new(f"AI_Mocap_{role}_Out", None)
        out_o.parent = fol_o
        out_o.rotation_mode = "QUATERNION"
        out_o.rotation_quaternion = conj_q
        out_o.empty_display_size = 0.005
        helper_col.objects.link(out_o)

        for ho in (root_o, fol_o, out_o):
            ho.hide_viewport = True
            ho.hide_render = True
            ho.hide_select = True

        pb = arm_obj.pose.bones[b_name]
        # 1. Local-space zeroing gate (active ONLY in REPLACE mode so body Head/Neck keyframes are
        #    cleanly overridden while still following Spine/Hips world orientation AND preserving
        #    exact 35% Neck + 65% Head split without SLERP bleed from old body keyframes!).
        c_zero = pb.constraints.new("LIMIT_ROTATION")
        c_zero.name = f"AI_Mocap_{role}_Zero"
        c_zero.owner_space = "LOCAL"
        c_zero.use_limit_x = True
        c_zero.use_limit_y = True
        c_zero.use_limit_z = True
        c_zero.min_x = c_zero.max_x = 0.0
        c_zero.min_y = c_zero.max_y = 0.0
        c_zero.min_z = c_zero.max_z = 0.0
        c_zero.influence = 1.0
        c_zero.mute = (eff_mode != "REPLACE")

        # 2. Additive local-space mocap rotation (`mix_mode='AFTER'`):
        #    - ADD: adds exact Neck(35%)+Head(65%) on top of body Head/Neck animation!
        #    - REPLACE: adds exact Neck(35%)+Head(65%) on top of zeroed local bone (still inherits Spine!).
        #    - OFF: influence=0.0, pure body Head/Neck animation!
        con = pb.constraints.new("COPY_ROTATION")
        con.name = f"AI_Mocap_{role}_Add"
        con.target = out_o
        con.target_space = "WORLD"
        con.owner_space = "LOCAL"
        con.mix_mode = "AFTER"
        con.influence = 0.0 if eff_mode == "OFF" else max(0.0, min(1.0, inf_val))

    # Automatically wire Faceit Mocap Head Target & enable head rotation across all live engines!
    if hasattr(scene, "mianling_head_target_object"):
        scene.mianling_head_target_object = tgt
    if hasattr(scene, "mianling_head_sub_target"):
        scene.mianling_head_sub_target = ""
    if hasattr(scene, "mianling_live_mocap_settings"):
        for eng_name in ("EPIC", "FACECAP", "IFACIALMOCAP"):
            eng = scene.mianling_live_mocap_settings.get(eng_name)
            if eng is not None:
                if hasattr(eng, "animate_shapes"):
                    eng.animate_shapes = True
                if hasattr(eng, "animate_head_rotation"):
                    eng.animate_head_rotation = True
                if hasattr(eng, "animate_head_location"):
                    eng.animate_head_location = False

    return {
        "enabled": True,
        "target_object": tgt.name,
        "armature": arm_obj.name,
        "head_bone": head_bone_name,
        "neck_bone": neck_bone_name if has_neck else None,
        "head_influence": eff_head_inf,
        "neck_influence": eff_neck_inf if has_neck else 0.0,
        "mode": eff_mode,
    }


def update_additive_mocap_head_neck_rig(scene: bpy.types.Scene) -> bool:
    """Sync live N-panel Head/Neck Mocap blend mode and weights directly to the body Armature constraints."""
    tgt = bpy.data.objects.get("AI_Mocap_Head_Target")
    props = getattr(scene, "ai_face_prep", None)
    if tgt is None or props is None:
        return False

    arm_name = str(tgt.get("ai_mocap_armature", ""))
    arm_obj = bpy.data.objects.get(arm_name) if arm_name else None
    if arm_obj is None or arm_obj.type != "ARMATURE":
        arm_obj = next((o for o in bpy.data.objects if o.type == "ARMATURE" and any(c.name.startswith("AI_Mocap_") for pb in o.pose.bones for c in pb.constraints)), None)
    if arm_obj is None or arm_obj.pose is None:
        return False

    mode = str(getattr(props, "mocap_head_mode", "ADD"))
    head_inf = max(0.0, min(1.0, float(getattr(props, "mocap_head_influence", 0.65))))
    neck_inf = max(0.0, min(1.0, float(getattr(props, "mocap_neck_influence", 0.35))))

    neck_bone_name = str(tgt.get("ai_mocap_neck_bone", ""))
    has_neck = bool(neck_bone_name and neck_bone_name in arm_obj.pose.bones and arm_obj.pose.bones[neck_bone_name].constraints.get("AI_Mocap_Neck_Add"))

    updated = False
    for pb in arm_obj.pose.bones:
        c_hz = pb.constraints.get("AI_Mocap_Head_Zero")
        if c_hz is not None:
            c_hz.mute = (mode != "REPLACE")
        c_nz = pb.constraints.get("AI_Mocap_Neck_Zero")
        if c_nz is not None:
            c_nz.mute = (mode != "REPLACE")
        c_head = pb.constraints.get("AI_Mocap_Head_Add")
        if c_head is not None:
            c_head.mix_mode = "AFTER"
            c_head.influence = 0.0 if mode == "OFF" else (head_inf if has_neck else min(1.0, head_inf + neck_inf))
            updated = True
        c_neck = pb.constraints.get("AI_Mocap_Neck_Add")
        if c_neck is not None:
            c_neck.mix_mode = "AFTER"
            c_neck.influence = 0.0 if mode == "OFF" else neck_inf
            updated = True
    return updated


def reset_mocap_head_target(scene: bpy.types.Scene) -> bool:
    """Reset `AI_Mocap_Head_Target` rotation cleanly to neutral identity without touching the body Armature."""
    tgt = bpy.data.objects.get("AI_Mocap_Head_Target")
    if tgt is None:
        return False
    tgt.rotation_mode = "QUATERNION"
    tgt.rotation_quaternion = Quaternion((1.0, 0.0, 0.0, 0.0))
    tgt.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    return True


def _restore_measured_jaw(main_mesh, parts, scene):
    """Use the existing native ARKit key, not a parallel driver or a second bone rotation."""
    if not main_mesh.get("afp_mouth_repaired"):
        return None
    attr = main_mesh.data.attributes.get("afp_jaw_weight")
    sides = main_mesh.data.attributes.get("afp_lip_side")
    if attr is None or sides is None:
        raise RuntimeError("Faceit 烘焙后丢失真实唇缘数据，停止报告成功。")
    weights = np.array([a.value for a in attr.data],dtype=float)
    side = np.array([a.value for a in sides.data],dtype=int)
    upper = np.flatnonzero(side==1).tolist(); lower=np.flatnonzero(side==-1).tolist()
    if min(len(upper),len(lower))<2:
        raise RuntimeError("Faceit 烘焙后无法验证独立上下唇。")
    forward = float(main_mesh["afp_mouth_forward"])
    pivot = np.array(main_mesh["afp_jaw_pivot"],dtype=float)
    angle = float(main_mesh["afp_jaw_angle"])
    h = float(main_mesh["afp_mouth_head_h"]); cx=float(main_mesh["afp_mouth_cx"])
    raw=main_mesh.get("afp_jaw_matrix")
    repair_matrix=Matrix([list(raw)[i:i+4] for i in range(0,16,4)]) if raw is not None else main_mesh.matrix_world.copy()
    frame=repair_matrix @ main_mesh.matrix_world.inverted()
    def read_world(obj, key):
        p=np.array([tuple(frame @ obj.matrix_world @ v.co) for v in key.data],dtype=float)
        p[:,1]*=forward; return p
    def write_world(obj,key,coords):
        pts=coords.copy();pts[:,1]*=forward
        inv=(frame @ obj.matrix_world).inverted()
        for v,co in zip(key.data,pts):v.co=inv @ Vector(co.tolist())
    keys=main_mesh.data.shape_keys
    if keys is None or not keys.use_relative or keys.key_blocks.get("jawOpen") is None:
        raise RuntimeError("Faceit 未生成标准相对 jawOpen 形态键。")
    basis=keys.reference_key; jaw=keys.key_blocks["jawOpen"]
    if len(basis.data)!=len(weights):raise RuntimeError("烘焙改变了顶点数量，停止修正。")
    p=read_world(main_mesh,basis); old=read_world(main_mesh,jaw)
    gap0=lip_gap(p,upper,lower,cx); old_gain=lip_gap(old,upper,lower,cx)-gap0
    old_upper=float(np.max(np.linalg.norm(old[upper]-p[upper],axis=1)))
    # Keep a good existing Faceit bake on human/cartoon models; repair only failed or unstable motion.
    # Flattened-cavity / deficient jaw motion needs a common rotation for all oral assets.
    required=bool(main_mesh.get("afp_collapsed_fan")) or old_gain<.085*h or old_upper>.045*h
    q=rotate_jaw(p,pivot,angle,weights)
    gain=lip_gap(q,upper,lower,cx)-gap0
    # 3.2.3: bone-heat weights tear fused realistic lips (folded/over-stretched triangles on
    # the lower lip). Compare deformation damage of the baked key with the measured rotation.
    from .jaw_geometry import deformation_damage
    tri=[list(pg.vertices) for pg in main_mesh.data.polygons]
    region=np.flatnonzero((weights>0.01)|(side!=0))
    dmg_old=deformation_damage(p,old,tri,region); dmg_new=deformation_damage(p,q,tri,region)
    torn=(dmg_old["flipped"]>max(2,2*dmg_new["flipped"]) or
          (dmg_old["max_stretch"]>3.0 and dmg_old["max_stretch"]>1.5*dmg_new["max_stretch"]))
    prefer=bool(main_mesh.get("afp_prefer_measured_jaw"))
    main_mesh["afp_jaw_damage"]=json.dumps({"baked":dmg_old,"measured":dmg_new,"torn":bool(torn)})
    correction=required or ((torn or prefer) and gain>=.065*h)
    if correction:
        if gain<.065*h:raise RuntimeError("jawOpen 几何开口验证未通过。")
        if jaw.relative_key!=basis:jaw.relative_key=basis
        jaw.vertex_group=""; jaw.mute=False
        write_world(main_mesh,jaw,q)
        for obj in parts:
            if obj.name not in ("AI_Upper_Teeth","AI_Lower_Teeth","AI_Tongue"):continue
            sk=obj.data.shape_keys
            if sk is None:obj.shape_key_add(name="Basis",from_mix=False);sk=obj.data.shape_keys
            ref=sk.reference_key; kb=sk.key_blocks.get("jawOpen") or obj.shape_key_add(name="jawOpen",from_mix=False)
            kb.relative_key=ref;kb.vertex_group="";kb.mute=False
            xyz=read_world(obj,ref)
            # The lower dental arch follows 75 % of the measured jaw rotation: the lip shell
            # rotates the full angle, so the incisal edges clear the lower lip mucosa when
            # the mouth opens instead of staying hidden behind the inner lip edge.
            low_angle = angle if obj.name == "AI_Tongue" else angle * 0.75
            write_world(obj,kb,xyz if obj.name=="AI_Upper_Teeth" else rotate_jaw(xyz,pivot,low_angle))
            # ARKit mouthClose is a lip expression, not a second rigid jaw rotation.
            close=sk.key_blocks.get("mouthClose")
            if close is not None:write_world(obj,close,xyz)
        close=keys.key_blocks.get("mouthClose")
        if close is not None:
            close_ref=read_world(main_mesh,close.relative_key)
            close_delta=read_world(main_mesh,close)-close_ref
            combined_gap=lip_gap(q+close_delta,upper,lower,cx)
            # Correct only a negative gap (crossed lips), not natural lip closure.
            open_gap=lip_gap(q,upper,lower,cx)
            if combined_gap < -0.002*h and open_gap>0:
                factor=float(np.clip(open_gap/max(open_gap-combined_gap,1e-9),0,1))
                write_world(main_mesh,close,close_ref+close_delta*factor)
    else:gain=old_gain
    # Native Faceit scene mapping. A live session caches it, so reconnect after binding.
    retarget=getattr(scene,"mianling_arkit_retarget_shapes",None)
    if retarget is None:raise RuntimeError("Faceit ARKit 重定向集合不存在。")
    item=retarget.get("jawOpen")
    if item is None:
        item=retarget.add();item.name="jawOpen";item.region="Mouth"
    if [t.name for t in item.target_shapes] != ["jawOpen"]:
        item.target_shapes.clear(); item.target_shapes.add().name="jawOpen"
    item.use_animation=True
    main_mesh["afp_jaw_corrected"] = bool(correction)
    main_mesh["afp_jaw_gain_over_head"] = float(gain/h)
    main_mesh["afp_jaw_original_gain_over_head"] = float(old_gain/h)
    return {"corrected":correction,"gap_gain_over_head":float(gain/h)}


def _refine_mouth_close_shapekey(main_mesh, parts, scene):
    """3.2.10: rebuild mouthClose when Faceit tears an open-mouth/beak asset or leaves
    a visibly open rest mouth unclosed. The closure is the measured jaw hinge reversed
    (same lip weights/pivot as jawOpen), so it is additive with jawOpen and never folds."""
    if not main_mesh.get("afp_mouth_repaired"):
        return None
    attr = main_mesh.data.attributes.get("afp_jaw_weight")
    sides = main_mesh.data.attributes.get("afp_lip_side")
    if attr is None or sides is None:
        return None
    weights = np.array([a.value for a in attr.data], dtype=float)
    side = np.array([a.value for a in sides.data], dtype=int)
    upper = np.flatnonzero(side == 1).tolist(); lower = np.flatnonzero(side == -1).tolist()
    if min(len(upper), len(lower)) < 2:
        return None
    keys = main_mesh.data.shape_keys
    if keys is None or not keys.use_relative or keys.key_blocks.get("jawOpen") is None:
        return None
    forward = float(main_mesh["afp_mouth_forward"])
    pivot = np.array(main_mesh["afp_jaw_pivot"], dtype=float)
    angle = float(main_mesh["afp_jaw_angle"])
    h = float(main_mesh["afp_mouth_head_h"]); cx = float(main_mesh["afp_mouth_cx"])
    raw = main_mesh.get("afp_jaw_matrix")
    repair_matrix = Matrix([list(raw)[i:i+4] for i in range(0, 16, 4)]) if raw is not None else main_mesh.matrix_world.copy()
    frame = repair_matrix @ main_mesh.matrix_world.inverted()
    def read_world(obj, key):
        p = np.array([tuple(frame @ obj.matrix_world @ v.co) for v in key.data], dtype=float)
        p[:, 1] *= forward
        return p
    def write_world(obj, key, coords):
        pts = coords.copy(); pts[:, 1] *= forward
        inv = (frame @ obj.matrix_world).inverted()
        for v, co in zip(key.data, pts):
            v.co = inv @ Vector(co.tolist())
    muc_idx = {i for i, m in enumerate(main_mesh.data.materials) if m and "mucosa" in m.name.lower()}
    if not muc_idx:
        return None
    basis = keys.reference_key; jaw = keys.key_blocks["jawOpen"]
    p = read_world(main_mesh, basis)
    if len(p) != len(weights):
        return None
    rim = p[upper + lower]
    zc = 0.5 * (float(rim[:, 2].min()) + float(rim[:, 2].max()))
    xspan = float(rim[:, 0].max() - rim[:, 0].min())
    half_x = max(0.085 * h, 0.36 * xspan); half_z = 0.10 * h; step = 0.005 * h
    xs = np.arange(cx - half_x, cx + half_x + 1e-9, step)
    zs = np.arange(zc - half_z, zc + half_z + 1e-9, step)
    sub_polys = []; sub_mats = []
    for pg in main_mesh.data.polygons:
        sub_polys.append([int(v) for v in pg.vertices])
        sub_mats.append(1 if pg.material_index in muc_idx else 0)
    if not sub_polys:
        return None
    fwd = Vector((0.0, forward, 0.0)); rd = -fwd
    front_coord = float(p[:, 1].max()) + 0.05 * h
    ray_len = max(1e-3, 2.0 * (float(p[:, 1].max()) + 0.1 * h))
    def visible_mucosa_frac(q):
        pts = q.copy(); pts[:, 1] *= forward
        verts = [Vector(pts[i]) for i in range(len(pts))]
        bvh = BVHTree.FromPolygons(verts, sub_polys, all_triangles=False)
        n = 0
        for x in xs:
            for z in zs:
                origin = Vector((float(x), forward * front_coord, float(z)))
                hit = bvh.ray_cast(origin, rd, ray_len)
                if hit[0] is not None and sub_mats[hit[2]] == 1:
                    n += 1
        return n * (step ** 2) / (h * h)
    from .jaw_geometry import deformation_damage
    tri = [list(pg.vertices) for pg in main_mesh.data.polygons]
    region = np.flatnonzero((weights > 0.01) | (side != 0))
    def rotate(pts, theta):
        return rotate_jaw(pts, pivot, theta, weights)
    rest_frac = visible_mucosa_frac(p)
    close = keys.key_blocks.get("mouthClose")
    old = read_world(main_mesh, close) if close is not None else None
    old_frac = visible_mucosa_frac(old) if old is not None else rest_frac
    base_theta = -0.25 * angle
    dmg_base = deformation_damage(p, rotate(p, base_theta), tri, region)
    dmg_close = deformation_damage(p, old, tri, region) if old is not None else None
    torn = bool(dmg_close is not None and (
        dmg_close["max_stretch"] > max(6.0, 1.8 * dmg_base["max_stretch"]) or
        (dmg_close["flipped"] >= 10 and dmg_close["flipped"] >= 2 * max(dmg_base["flipped"], 1))))
    rest_open = rest_frac > 0.002
    unclosed = bool(rest_open and old_frac > 0.5 * rest_frac)
    if not (torn or unclosed):
        return {"replaced": False, "torn": False, "rest_frac": float(rest_frac),
                "old_frac": float(old_frac), "theta_deg": 0.0}
    flip_limit = max(6, 2 * int(dmg_base["flipped"]))
    stretch_limit = max(4.5, 1.45 * float(dmg_base["max_stretch"]))
    open_deg = math.degrees(angle)
    lo = max(2.0, 0.12 * open_deg); hi = min(24.0, 0.65 * open_deg)
    thetas = [float(t) for t in np.arange(-hi, -lo + 1e-9, 0.5)]
    if not thetas:
        thetas = [-0.35 * open_deg]
    best = None
    for deg in thetas:
        q = rotate(p, math.radians(deg))
        dmg = deformation_damage(p, q, tri, region)
        if dmg["flipped"] > flip_limit or dmg["max_stretch"] > stretch_limit:
            continue
        frac = visible_mucosa_frac(q)
        score = frac + 1e-9 * abs(deg)
        if best is None or score < best[0]:
            best = (score, deg, frac, dmg)
    if best is None:
        deg = -0.35 * open_deg
        q = rotate(p, math.radians(deg))
        best = (visible_mucosa_frac(q), deg, visible_mucosa_frac(q),
                deformation_damage(p, q, tri, region))
    _, best_deg, new_frac, best_dmg = best
    theta = math.radians(best_deg)
    if close is None:
        main_mesh.shape_key_add(name="mouthClose", from_mix=False)
        close = keys.key_blocks["mouthClose"]
    close.relative_key = basis; close.vertex_group = ""; close.mute = False
    write_world(main_mesh, close, rotate(p, theta))
    if jaw.relative_key != basis:
        jaw.relative_key = basis
    for obj in parts:
        if obj.name not in ("AI_Lower_Teeth", "AI_Tongue"):
            continue
        sk = obj.data.shape_keys
        if sk is None or sk.reference_key is None:
            continue
        kb = sk.key_blocks.get("mouthClose")
        if kb is None:
            continue
        ratio = 1.0 if obj.name == "AI_Tongue" else 0.75
        ref = sk.reference_key
        kb.relative_key = ref; kb.vertex_group = ""; kb.mute = False
        xyz = read_world(obj, ref)
        write_world(obj, kb, rotate_jaw(xyz, pivot, theta * ratio))
    report = {"replaced": True, "torn": torn, "unclosed": unclosed,
              "rest_frac": float(rest_frac), "old_frac": float(old_frac),
              "new_frac": float(new_frac), "theta_deg": float(best_deg),
              "damage": best_dmg}
    main_mesh["afp_mouth_close_fix"] = json.dumps(report, ensure_ascii=False)
    return report


def _validate_native_jaw_input(context, main_mesh, parts):
    """Run Faceit's real live processor and measure *evaluated* vertices, not just key names.
    No UDP connection or hardware is used. Restore all touched values afterwards.
    """
    if not main_mesh.get("afp_mouth_repaired"):return None
    scene=context.scene
    retarget=scene.mianling_arkit_retarget_shapes
    jaw_item=retarget.get("jawOpen")
    if jaw_item is None or not jaw_item.use_animation:raise RuntimeError("jawOpen 未启用 Faceit 映射。")
    mod=_import_mianling_submodule("mocap.mocap_importers")
    player=mod.LiveAnimator();player.animate_shapes=True
    player.use_region_filter=False;player.use_smoothing_face=False
    player.set_source_shape_reference(["jawOpen"])
    player.set_shape_targets(objects=parts,retarget_shapes=retarget)
    main_key=main_mesh.data.shape_keys.key_blocks.get("jawOpen")
    if main_key not in player.target_shapes_dict.get("jawOpen",[]):
        raise RuntimeError("Faceit 实时处理器没有找到主网格 jawOpen。")
    stored=[(kb,float(kb.value)) for obj in parts if obj.data.shape_keys for kb in obj.data.shape_keys.key_blocks if kb!=obj.data.shape_keys.reference_key]
    sides=main_mesh.data.attributes["afp_lip_side"]
    upper=[i for i,v in enumerate(sides.data) if v.value==1];lower=[i for i,v in enumerate(sides.data) if v.value==-1]
    h=float(main_mesh["afp_mouth_head_h"]);cx=float(main_mesh["afp_mouth_cx"])
    forward=float(main_mesh["afp_mouth_forward"])
    raw=main_mesh.get("afp_jaw_matrix")
    repair_matrix=Matrix([list(raw)[i:i+4] for i in range(0,16,4)]) if raw is not None else main_mesh.matrix_world.copy()
    frame=repair_matrix @ main_mesh.matrix_world.inverted()
    body,_,_=find_body_armature(main_mesh);pose=body.data.pose_position if body else None
    def sample():
        context.view_layer.update()
        ev=main_mesh.evaluated_get(context.evaluated_depsgraph_get())
        mesh=ev.to_mesh()
        try:
            if len(mesh.vertices)!=len(sides.data):raise RuntimeError("评估网格顶点数变化，无法验证真实唇缘。")
            p=np.array([tuple(frame @ ev.matrix_world @ v.co) for v in mesh.vertices],dtype=float)
            p[:,1]*=forward
            return lip_gap(p,upper,lower,cx)
        finally:ev.to_mesh_clear()
    try:
        if body:body.data.pose_position="REST"
        for kb,_ in stored:kb.value=0.0
        gaps=[]
        for i,a in enumerate((0.0,.25,.5,.75,1.0,0.0)):
            player.process_data((float(i),"/W",[0,a]));gaps.append(sample())
        gain=(gaps[4]-gaps[0])/h
        if gain<.055 or any(b<a-.003*h for a,b in zip(gaps[:4],gaps[1:5])) or abs(gaps[-1]-gaps[0])>.003*h:
            raise RuntimeError(f"Faceit 输入后的真实唇缘验证失败：开口增量/头高 {gain:.1%}，请勿将绑定视为成功。")
        main_mesh["afp_native_jaw_gain"] = float(gain)
        return {"gain":float(gain),"gaps":[float(x) for x in gaps]}
    finally:
        for kb,val in stored:kb.value=val
        if body:body.data.pose_position=pose
        context.view_layer.update()


def apply_spherical_blink(main_mesh, analysis: Dict[str, Any], masks: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """3.2.3: replace the baked eyeBlink keys of painted realistic eyes with a spherical blink.

    Lids rotate over the generated globe, upper and lower margins meet with a slight overlap,
    the painted lash band moves rigidly (no smeared lash texture) and the quadratic
    ai_blink_arc_* corrective carries the half-blink rotation so lids never cut the globe.
    Faceit's own blink motion is kept outside the eyelid zone (smooth blend).
    3.2.8: the procedural motion is masked by the detected hair / painted-brow regions and
    a soft eyebrow-floor fade so blinking never drags the painted eyebrows downward.
    """
    from .eyelid_blink import spherical_blink
    from .eye_shapes import fit_sphere_center
    keys = main_mesh.data.shape_keys
    if keys is None:
        return {}
    forward_sign = float(analysis.get("forward_sign", -1.0))
    if masks is None:
        masks = detect_hair_and_brow_masks(main_mesh, analysis)
    hair_vids: Set[int] = set(masks.get("hair_vids", set()))
    shell_map = masks.get("brow_shell_vids", {}) or {}
    painted_map = masks.get("painted_brow_vids", {}) or {}
    all_brow_vids: Set[int] = set(shell_map.get("L", set())) | set(shell_map.get("R", set()))
    all_brow_vids |= set(masks.get("all_brow_shell_vids", set()) or set())
    all_brow_vids |= set(painted_map.get("L", set())) | set(painted_map.get("R", set()))
    hard_freeze_ids = np.array(sorted(hair_vids | all_brow_vids), dtype=np.int64)
    brows_info = masks.get("brows", {}) or {}
    floor_map = masks.get("brow_floor_pts", {}) or {}
    M = np.array([list(r) for r in main_mesh.matrix_world], dtype=np.float64)
    Minv = np.linalg.inv(M)
    n = len(main_mesh.data.vertices)
    buf = np.zeros(n * 3, dtype=np.float32)

    def read(kb):
        kb.data.foreach_get("co", buf)
        loc = buf.reshape(-1, 3).astype(np.float64)
        return loc @ M[:3, :3].T + M[:3, 3]

    def write(kb, world):
        kb.data.foreach_set("co", (world @ Minv[:3, :3].T + Minv[:3, 3]).astype(np.float32).ravel())

    ref = keys.reference_key
    basis = read(ref)
    report: Dict[str, Any] = {}
    for side, sk_name, eye_name in (("L", "eyeBlinkLeft", "AI_Eye_L"), ("R", "eyeBlinkRight", "AI_Eye_R")):
        info = (analysis.get("eyes") or {}).get(side) or {}
        ap = info.get("painted_aperture") or {}
        kb = keys.key_blocks.get(sk_name)
        eye = bpy.data.objects.get(eye_name)
        if info.get("mode") != "painted_sealed" or not ap.get("contour") or kb is None or eye is None:
            continue
        if info.get("painted_preserved"):
            # Painted-only eyes keep their texture-drawn iris; a synthetic globe blink would
            # tear the untouched painted corners, so leave the (already neutralized) key alone.
            continue
        ev = np.array([list(eye.matrix_world @ v.co) for v in eye.data.vertices], dtype=np.float64)
        if len(ev) < 8:
            continue
        c, r = fit_sphere_center(ev)
        rmax = float(np.max(np.linalg.norm(ev - c, axis=1)))
        closed, half, support, binfo = spherical_blink(basis, c, r, forward_sign, ap["contour"],
                                                       clearance_radius=1.05 * rmax)
        # 3.2.8: protect hair and painted/3D eyebrows from the procedural lid rotation.
        keep = np.ones(n, dtype=np.float64)
        if len(hard_freeze_ids):
            keep[hard_freeze_ids] = 0.0
        b_info = brows_info.get(side, {}) or {}
        brow_z_min = float(b_info.get("z_min", c[2] + 1.15 * r))
        margin = max(0.0012, 0.055 * r) if b_info.get("detected") else max(0.0012, 0.045 * r)
        fade_band = max(0.0018, 0.14 * r)
        fpts = sorted(floor_map.get(side, []) or [])
        fxs = np.array([float(p[0]) for p in fpts], dtype=np.float64)
        fzs = np.array([float(p[1]) for p in fpts], dtype=np.float64)
        if len(fxs) >= 2:
            z_floor = np.interp(basis[:, 0], fxs, fzs)
        else:
            z_floor = np.full(n, brow_z_min, dtype=np.float64)
        cut_z = np.minimum(brow_z_min - margin, z_floor - margin)
        keep_floor = np.clip((cut_z - basis[:, 2]) / fade_band, 0.0, 1.0) ** 1.4
        side_sgn = 1.0 if side == "L" else -1.0
        near_eye = ((basis[:, 0] - c[0]) * side_sgn > -1.2 * r) & (np.linalg.norm(basis - c, axis=1) < 3.4 * r)
        keep = np.where(near_eye, np.minimum(keep, keep_floor), keep)
        sup = (support * keep)[:, None]
        old = read(kb)
        final = basis + sup * (closed - basis) + (1.0 - sup) * (old - basis)
        if len(hard_freeze_ids):
            final[hard_freeze_ids] = basis[hard_freeze_ids]
        write(kb, final)
        arc_name = f"ai_blink_arc_{side}"
        arc = keys.key_blocks.get(arc_name)
        created = arc is None
        if created:
            arc = main_mesh.shape_key_add(name=arc_name, from_mix=False)
            write(arc, basis)
        old_arc = read(arc)
        lin_mid = 0.5 * (basis + final)
        arc_new = basis + sup * (half - lin_mid) + (1.0 - sup) * (old_arc - basis)
        if len(hard_freeze_ids):
            arc_new[hard_freeze_ids] = basis[hard_freeze_ids]
        write(arc, arc_new)
        if created:
            _add_shapekey_simple_driver(keys, f'key_blocks["{arc_name}"].value', main_mesh, sk_name,
                                        "4.0 * max(0.0, min(1.0, v)) * (1.0 - max(0.0, min(1.0, v)))")
        report[side] = {"moved": int(binfo["moved"]), "max_travel_mm": round(1000 * binfo["max_travel"], 2)}
    main_mesh.data.update()
    return report


def sanitize_eyeball_shape_keys(analysis: Dict[str, Any]) -> Dict[str, Any]:
    """3.2.2: make every baked eyeball shape key rigid (rotation about the globe centre only).

    Gaze keys of the eye's own side keep their baked rotation when it is sane; every other
    key (other eye's gaze, blink, squint, wide, brow, jaw ...) leaves the eyeball at rest.
    Prevents eyeballs from drifting out of the sockets during the demo / mocap.
    """
    import numpy as np
    from .eye_shapes import sanitize_eyeball_keys
    forward_sign = float(analysis.get("forward_sign", -1.0))
    result: Dict[str, Any] = {}
    for side, name in (("L", "AI_Eye_L"), ("R", "AI_Eye_R")):
        obj = bpy.data.objects.get(name)
        if obj is None or obj.type != "MESH" or obj.data.shape_keys is None:
            continue
        kbs = obj.data.shape_keys.key_blocks
        ref = obj.data.shape_keys.reference_key
        n = len(obj.data.vertices)
        if n == 0 or ref is None:
            continue
        M = np.array([list(r) for r in obj.matrix_world], dtype=np.float64)
        Minv = np.linalg.inv(M)

        def to_world(local):
            return local @ M[:3, :3].T + M[:3, 3]

        def to_local(world):
            return world @ Minv[:3, :3].T + Minv[:3, 3]

        buf = np.zeros(n * 3, dtype=np.float32)
        ref.data.foreach_get("co", buf)
        basis_w = to_world(buf.reshape(-1, 3).astype(np.float64))
        keys_w = {}
        for kb in kbs:
            if kb == ref or kb.name.startswith("ai_"):
                continue
            kb.data.foreach_get("co", buf)
            keys_w[kb.name] = to_world(buf.reshape(-1, 3).astype(np.float64))
        if not keys_w:
            continue
        fixed, report = sanitize_eyeball_keys(basis_w, keys_w, side, forward_sign)
        for kname, world in fixed.items():
            kbs[kname].data.foreach_set("co", to_local(world).astype(np.float32).ravel())
        obj.data.update()
        result[side] = report
    return result


def refine_bound_mouth(context, main_mesh, do_smile=True, do_mouth_close=True, do_tongue=True):
    """3.2.11 incremental mouth refinement on an already bound/baked character (no re-bind).

    Re-runs the saved-analysis post-bake passes in place:
      - `_refine_mouth_smile_shapekeys` (smile clamp + idempotent chin cap + crease guard)
      - `_refine_mouth_close_shapekey` (rebuild mouthClose only when torn / unclosed)
      - `_refine_tongue_out_shapekey` (multi-jaw tongue corridor + jawOpen grounding)
    Topology is unchanged and every pass is idempotent (a second run changes nothing).
    """
    if main_mesh is None or main_mesh.type != "MESH":
        raise ValueError("需要人物主网格。")
    if main_mesh.data.shape_keys is None or "Basis" not in main_mesh.data.shape_keys.key_blocks:
        raise ValueError("主网格没有已烘焙的形态键；请先完成第 4 步绑定与烘焙。")
    scene = context.scene
    props = getattr(scene, "ai_face_prep", None)
    try:
        analysis = json.loads(props.analysis_json) if (props is not None and props.analysis_json) else {}
    except (TypeError, ValueError):
        analysis = {}
    if not isinstance(analysis, dict) or not analysis.get("head_bounds") or not analysis.get("mouth"):
        raise ValueError("缺少可用的原始分析记录（Scene.ai_face_prep.analysis_json）；不能在已绑定网格上重新分析。")
    if analysis.get("mesh_name") != main_mesh.name:
        raise ValueError("保存的分析记录属于 %r，与当前网格 %r 不匹配。" % (analysis.get("mesh_name"), main_mesh.name))
    if not main_mesh.get("afp_mouth_repaired"):
        raise ValueError("当前主网格不是面灵已修复口部的角色（缺少 afp_mouth_repaired）。")
    parts = [o for o in (scene.objects.get(n) for n in ("AI_Upper_Teeth", "AI_Lower_Teeth", "AI_Tongue")) if o is not None]
    report: Dict[str, Any] = {}
    notes = []
    if do_smile:
        _refine_mouth_smile_shapekeys(main_mesh, analysis)
        try:
            g = json.loads(main_mesh.get("afp_smile_guard", "{}") or "{}")
        except (TypeError, ValueError):
            g = {}
        guard = g.get("guard", {}) if isinstance(g, dict) else {}
        report["smile"] = g
        notes.append("微笑防折 %s→%s（阻尼 %s 点）" % (
            guard.get("fold_new_before", "-"), guard.get("fold_new_after", "-"), g.get("damped_verts", 0)))
    if do_mouth_close:
        close = _refine_mouth_close_shapekey(main_mesh, parts, scene)
        report["mouth_close"] = close
        if close is None:
            notes.append("mouthClose 跳过（无口部属性/无闭合风险）")
        elif close.get("replaced"):
            notes.append("mouthClose 已重建 θ=%.1f°" % float(close.get("theta_deg", 0.0)))
        else:
            notes.append("mouthClose 无需重建")
    if do_tongue:
        if main_mesh.get("afp_no_tongue") or scene.objects.get("AI_Tongue") is None:
            report["tongue"] = {"skipped": True}
            notes.append("舌走廊跳过（无舌头）")
        else:
            _refine_tongue_out_shapekey(main_mesh, analysis)
            try:
                tc = json.loads(main_mesh.get("afp_tongue_corridor", "{}") or "{}")
            except (TypeError, ValueError):
                tc = {}
            report["tongue"] = tc
            notes.append("舌走廊多 jaw 采样 %s，修正 %s 点（最大 %.1fmm）" % (
                tc.get("samples", []), tc.get("trimmed", 0), tc.get("max_trim_mm", 0.0)))
    main_mesh["afp_mouth_refine"] = json.dumps(report, ensure_ascii=False)
    main_mesh.data.update()
    msg = "精修已绑定口部完成（未重绑）：" + "；".join(notes)
    return {"report": report, "message": msg}


def run_mianling_rig_bind_and_bake(context, main_mesh, analysis,
                                 bake_arkit_shapekeys=True, keep_mianling_rig_active=False):
    from .coexistence import require_own_target
    require_own_target(main_mesh, context)
    # Original body rig is only temporarily neutralized by Faceit; restore transforms on every exit.
    arm, _, _=find_body_armature(main_mesh)
    state = [(pb.name,pb.matrix_basis.copy()) for pb in arm.pose.bones] if arm else []
    pose_position=arm.data.pose_position if arm else None
    try:
        if main_mesh.get("afp_mouth_repaired") and bake_arkit_shapekeys and keep_mianling_rig_active:
            raise RuntimeError("请取消‘烘焙后保留 Faceit 骨骼激活’，避免双重张嘴变形。")
        return _run_mianling_rig_bind_and_bake(context,main_mesh,analysis,bake_arkit_shapekeys,keep_mianling_rig_active)
    finally:
        if arm:
            for name,matrix in state:
                if arm.pose.bones.get(name):arm.pose.bones[name].matrix_basis=matrix
            arm.data.pose_position=pose_position
            context.view_layer.update()


def _run_mianling_rig_bind_and_bake(
    context: bpy.types.Context,
    main_mesh: bpy.types.Object,
    analysis: Dict[str, Any],
    bake_arkit_shapekeys: bool = True,
    keep_mianling_rig_active: bool = False,
) -> Dict[str, Any]:
    """Execute the full Faceit Generate Rig -> Smart Bind -> ARKit Expressions -> Bake pipeline."""
    scene = context.scene
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    ok, msg = ensure_mianling_available()
    if not ok:
        raise RuntimeError(msg)

    # Reset stale Faceit state cleanly so users can rig multiple characters sequentially in one .blend file
    if hasattr(scene, "mianling_shapes_generated"):
        scene.mianling_shapes_generated = False
    if hasattr(scene, "mianling_armature"):
        scene.mianling_armature = None
    if hasattr(scene, "mianling_expression_list"):
        scene.mianling_expression_list.clear()
    for stale_name in ("MianLingRig", "mianling_landmarks"):
        stale = bpy.data.objects.get(stale_name)
        if stale is not None:
            bpy.data.objects.remove(stale, do_unlink=True)

    # Step 1: Register objects & auto-fit landmarks
    parts = register_objects_in_faceit(context, main_mesh, analysis)
    lm_obj = auto_fit_mianling_landmarks(context, main_mesh, analysis)

    # Step 2: Generate Faceit Rig
    res_rig = bpy.ops.mianling.generate_rig("EXEC_DEFAULT")
    if "FINISHED" not in res_rig:
        raise RuntimeError(f"Faceit 生成骨骼失败: {res_rig}")
    mianling_rig = bpy.data.objects.get("MianLingRig") or scene.mianling_armature
    if mianling_rig is None:
        raise RuntimeError("MianLingRig 生成后未找到。")

    # Step 3: Smart Bind (auto weights for mianling_main + exact bone weights for eyes, teeth, tongue!)
    # Temporarily apply bind-only lip separation so Bone Heat Weighting achieves 0% lip cross-bleeding,
    # then IMMEDIATELY restore the 100% closed neutral mouth before baking ARKit shape keys!
    saved_neutral_coords = _apply_temporary_lip_bind_parting(main_mesh)
    try:
        res_bind = bpy.ops.mianling.smart_bind(
            "EXEC_DEFAULT",
            smart_weights=True,
            smooth_main_edges=True,
            weight_eyes=True,
            weight_teeth=True,
            weight_tongue=not bool(main_mesh.get("afp_no_tongue")),
            smooth_bind=True,
            smooth_factor=0.5,
            smooth_steps=2,
        )
        if "FINISHED" not in res_bind:
            raise RuntimeError(f"Faceit Smart Bind 失败: {res_bind}")
    finally:
        _restore_neutral_lip_coords(main_mesh, saved_neutral_coords)

    # Guarantee smooth tongue weights even in headless/background runs where weight_from_bones skips
    if not main_mesh.get("afp_no_tongue"):
        _ensure_tongue_bone_weights(mianling_rig, parts, float(analysis["forward_sign"]))
    try:
        _sanitize_face_bone_weights(mianling_rig, main_mesh, analysis)
    except Exception as exc:  # never lose a finished bind over the hygiene pass
        print("[面灵] face bone weight hygiene skipped:", exc)

    # Step 4: Load ARKit 52 Expressions onto MianLingRig
    res_exp = bpy.ops.mianling.append_action_to_mianling_rig(
        "EXEC_DEFAULT",
        expressions_type="ARKIT",
        load_method="OVERWRITE",
    )
    if "FINISHED" not in res_exp:
        raise RuntimeError(f"Faceit 加载 ARKit 表情库失败: {res_exp}")

    baked_shapes_count = 0
    jaw_validation = None
    # Step 5: Bake all 52 ARKit Shape Keys onto main mesh, eyes, teeth, and tongue!
    if bake_arkit_shapekeys:
        mod_utils = _import_mianling_submodule("core.modifier_utils")
        mod_utils.populate_bake_modifier_items(parts)
        # Ensure ONLY the Faceit Armature modifier is marked for baking (NOT the Mixamo body armature!)
        for item in scene.mianling_face_objects:
            for m_item in item.modifiers:
                obj = item.get_object()
                if obj is None:
                    continue
                mod = obj.modifiers.get(m_item.name)
                if mod and mod.type == "ARMATURE":
                    m_item.bake = (mod.object == mianling_rig)

        bake_kwargs = dict(
            modifier_action="FACEIT",
            load_action="NONE",
            init_arkit_shape_list=True,
            keep_mianling_rig_active=keep_mianling_rig_active,
            bake_duplicate_option="OVERWRITE",
        )
        # 面灵修复（2026-12-14）：烘焙期间把身体骨架切到 REST 并暂停其动画。
        # Faceit 在每个表情自带的帧号上求值，而身体动画（例如 glTF 的 Running）
        # 也在同一时间线上；否则跑步姿态差会被烘焙进 ARKit 形态键（眨眼键拉丝）。
        body_arm, _, _ = find_body_armature(main_mesh)
        _body_state = None
        if body_arm is not None:
            _ad = body_arm.animation_data
            _body_state = (body_arm, body_arm.data.pose_position,
                           _ad.action if _ad else None,
                           [(t, t.mute) for t in _ad.nla_tracks] if _ad else [])
            body_arm.data.pose_position = "REST"
            if _ad:
                _ad.action = None
                for t in _ad.nla_tracks:
                    t.mute = True
        try:
            # In --background headless runs context.area may be None, which makes Faceit's
            # init_retargeting UI redraw fail unless we override with an existing screen area!
            if context.area is None and context.screen and len(context.screen.areas) > 0:
                area = next((a for a in context.screen.areas if a.type == "VIEW_3D"), context.screen.areas[0])
                with context.temp_override(area=area):
                    res_bake = bpy.ops.mianling.generate_shapekeys("EXEC_DEFAULT", **bake_kwargs)
            else:
                if context.area is None:
                    bake_kwargs["init_arkit_shape_list"] = False
                res_bake = bpy.ops.mianling.generate_shapekeys("EXEC_DEFAULT", **bake_kwargs)
            if "FINISHED" not in res_bake:
                raise RuntimeError(f"Faceit 烘焙 ARKit 形态键失败: {res_bake}")
        finally:
            if _body_state is not None:
                _arm, _pp, _act, _tracks = _body_state
                _arm.data.pose_position = _pp
                _ad = _arm.animation_data
                if _ad is not None:
                    _ad.action = _act
                    for _t, _m in _tracks:
                        _t.mute = _m

        # Universal post-bake anatomical refinements:
        # 1. Detect hair/bangs & painted/3D eyebrow masks once for universal protection!
        # 2. Spherical-wrap & lash-to-lash blink closure + Quadratic-Bezier mid-blink arc drivers
        #    + Pixar rotating eyelid shells + procedural curved 3D eyelashes (0 clipping at all t!).
        # 3. Universal hair-bang lock, eyebrow anti-stretch protection & cohesive brow motion.
        # 4. Natural chin-safe smile curve (eliminates vertical Joker-hook overshoot & V-chin pinch!).
        # 5. Anti-clip broad rounded tongueOut & jawOpen refinement (glides cleanly over lower incisors!).
        masks = detect_hair_and_brow_masks(main_mesh, analysis)
        lash_sync_callbacks = _refine_eyelid_blink_shapekeys(main_mesh, analysis, masks=masks) or []
        _protect_hair_and_brows_shapekeys(main_mesh, analysis, masks=masks)
        for _sync_fn in lash_sync_callbacks:
            _sync_fn()
        _refine_mouth_smile_shapekeys(main_mesh, analysis)
        _restore_measured_jaw(main_mesh, parts, scene)
        _refine_mouth_close_shapekey(main_mesh, parts, scene)
        if not main_mesh.get("afp_no_tongue"):
            _refine_tongue_out_shapekey(main_mesh, analysis)
        jaw_validation = _validate_native_jaw_input(context,main_mesh,parts)
        try:
            main_mesh["afp_eyeball_keys"] = json.dumps(sanitize_eyeball_shape_keys(analysis), ensure_ascii=False)[:4000]
        except Exception as exc:  # never lose a finished bake over the safety pass
            print("[面灵] eyeball shape key sanitize skipped:", exc)
        try:
            main_mesh["afp_spherical_blink"] = json.dumps(apply_spherical_blink(main_mesh, analysis, masks=masks), ensure_ascii=False)
        except Exception as exc:
            print("[面灵] spherical blink skipped:", exc)

        # Clean up temporary bind-only attribute now that weights & shape keys are baked
        tmp_attr = main_mesh.data.attributes.get("ai_lip_bind_offset")
        if tmp_attr is not None:
            main_mesh.data.attributes.remove(tmp_attr)

        if main_mesh.data.shape_keys:
            baked_shapes_count = sum(
                1 for kb in main_mesh.data.shape_keys.key_blocks
                if kb.name != "Basis" and not kb.name.startswith("ai_")
            )

        # Hide MianLingRig cleanly if not kept active (keeps viewport clean while body Armature stays live!)
        if not keep_mianling_rig_active and mianling_rig:
            mianling_rig.hide_viewport = True
            mianling_rig.hide_render = True
        if lm_obj:
            lm_obj.hide_viewport = True
            lm_obj.hide_render = True

    # Step 6: Auto-wire Zero-Conflict Additive Head + Neck Mocap Rig for Faceit Live Link Face / Face Cap / iFacialMocap!
    mocap_head_info = setup_additive_mocap_head_neck_rig(context, main_mesh, analysis)

    return {
        "mianling_rig": mianling_rig,
        "landmarks": lm_obj,
        "registered_objects": [o.name for o in parts],
        "arkit_shapekeys_baked": baked_shapes_count,
        "jaw_validation": jaw_validation,
        "mocap_head_rig": mocap_head_info,
    }


def create_demo_facial_animation(
    context: bpy.types.Context,
    main_mesh: bpy.types.Object,
    plan: Dict[str, Any],
) -> Dict[str, Any]:
    """Create a smooth showcase facial + head animation on baked ARKit shape keys & body armature."""
    scene = context.scene
    if context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    # Collect all objects that carry the baked ARKit shape keys
    face_objs: List[bpy.types.Object] = []
    if hasattr(scene, "mianling_face_objects") and len(scene.mianling_face_objects) > 0:
        for item in scene.mianling_face_objects:
            o = item.get_object()
            if o and o.type == "MESH" and o.data.shape_keys:
                face_objs.append(o)
    if not face_objs and main_mesh.data.shape_keys:
        face_objs = [main_mesh]

    if not face_objs:
        raise RuntimeError("未找到已烘焙的 ARKit 形态键，请先执行 Faceit 绑定与烘焙。")

    sequence = plan.get("demo_sequence") or []
    if not sequence:
        raise RuntimeError("演示动作序列为空。")

    if main_mesh.get("afp_no_tongue"):
        # Keep the same keyframes and all other mouth/head movements. The
        # omitted tongue's channel simply remains neutral in the showcase.
        sequence = [dict(step, shapes={k:v for k,v in step.get("shapes", {}).items()
                                       if k != "tongueOut"}) for step in sequence]

    # Collect all shape key names used across the demo sequence
    used_shapes: Set[str] = set()
    for step in sequence:
        for sk_name in step.get("shapes", {}).keys():
            used_shapes.add(sk_name)

    # Clear existing shape key actions on these objects so our demo action is clean
    for obj in face_objs:
        sk_id = obj.data.shape_keys
        if sk_id.animation_data:
            sk_id.animation_data.action = None
        for kb in sk_id.key_blocks:
            if kb.name != "Basis" and not kb.name.startswith("ai_"):
                kb.value = 0.0

    # Keyframe every ARKit shape key cleanly at each demo keyframe across ALL registered facial parts
    # (so eyelids, eyeballs, lips, upper/lower teeth, and tongue move in 100% lockstep!)
    max_frame = 1
    keyed_shapes = 0
    for step in sequence:
        fr = int(step["frame"])
        max_frame = max(max_frame, fr)
        step_shapes = step.get("shapes", {})
        for obj in face_objs:
            kbs = obj.data.shape_keys.key_blocks
            for sk_name in used_shapes:
                kb = kbs.get(sk_name)
                if kb is None or kb.name.startswith("ai_"):
                    continue
                kb.value = float(step_shapes.get(sk_name, 0.0))
                kb.keyframe_insert(data_path="value", frame=fr)
                keyed_shapes += 1

    # Also animate subtle natural head & neck motion on the body Armature so we prove
    # Body Rig + ARKit Facial Shape Keys work together seamlessly!
    arm_obj, head_bone, neck_bone = find_body_armature(main_mesh)
    head_keyed = False
    if arm_obj is not None and head_bone and head_bone in arm_obj.pose.bones:
        arm_obj.data.pose_position = "POSE"
        pb_head = arm_obj.pose.bones[head_bone]
        pb_head.rotation_mode = "XYZ"
        pb_neck = arm_obj.pose.bones.get(neck_bone) if neck_bone else None
        if pb_neck is not None:
            pb_neck.rotation_mode = "XYZ"

        for step in sequence:
            fr = int(step["frame"])
            rot_deg = step.get("head_rot_deg", [0.0, 0.0, 0.0])
            # Mixamo Head bone local axes: X=pitch, Y=yaw, Z=roll (split 65% head / 35% neck!)
            rx = math.radians(float(rot_deg[0]))
            rz = math.radians(float(rot_deg[1]))
            ry = math.radians(float(rot_deg[2]))
            pb_head.rotation_euler = Euler((rx * 0.65, ry * 0.65, rz * 0.65), "XYZ")
            pb_head.keyframe_insert(data_path="rotation_euler", frame=fr)
            if pb_neck is not None:
                pb_neck.rotation_euler = Euler((rx * 0.35, ry * 0.35, rz * 0.35), "XYZ")
                pb_neck.keyframe_insert(data_path="rotation_euler", frame=fr)
        head_keyed = True

    scene.frame_start = 1
    scene.frame_end = max(180, max_frame)
    scene.frame_set(1)

    return {
        "objects_animated": [o.name for o in face_objs],
        "keyframes": len(sequence),
        "frame_end": scene.frame_end,
        "head_armature_animated": head_keyed,
    }
