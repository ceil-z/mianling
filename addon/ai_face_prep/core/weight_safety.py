"""Safe vertex-group cleanup for already-bound characters (3.2.11).

MianLing/Faceit adds dozens of non-bone vertex groups (`mianling_main`, `DEF-*`). Blender's
weight operators in `group_select_mode='ALL'` destroy those groups (for example `limit_total 2`
cuts `DEF-jaw.L.001` from 627 to 11 assignments). `clean_weights_safe` only ever touches groups
that belong to deform bones of the mesh's body armature (`group_select_mode='BONE_DEFORM'`):
clean(0.01, keep_single) -> limit_total(4) -> normalize_all. Non-bone groups are preserved
bit-for-bit and verified through a digest. The pure helpers below are unit-testable without bpy.
"""
from __future__ import annotations

import hashlib

CLEAN_LIMIT = 0.01
LIMIT_TOTAL = 4
GROUP_MODE = 'BONE_DEFORM'


def is_mianling_residual_name(name, body_bone_names):
    """A residual MianLing/Faceit group: DEF-* or mianling*, and not a bone of the body armature."""
    n = str(name)
    return n not in body_bone_names and n.startswith(('DEF-', 'DEF_', 'mianling'))


def weight_stats(entries, deform_names):
    """Influence stats over deform-bone groups from (vert_index, group_name, weight) entries."""
    per = {}
    assigned = 0
    for vi, name, w in entries:
        if name in deform_names and w > 0.0:
            per[vi] = per.get(vi, 0) + 1
            assigned += 1
    counts = list(per.values()) or [0]
    return {
        'deform_assigned': int(assigned),
        'weighted_verts': int(len(per)),
        'verts_over_4': int(sum(1 for c in counts if c > 4)),
        'max_influences': int(max(counts)),
    }


def nonbone_digest(entries, nonbone_names):
    """Order-stable digest of all weights in non-bone groups (exact set + weights)."""
    rows = []
    for vi, name, w in entries:
        if name in nonbone_names:
            rows.append((int(vi), str(name), round(float(w), 6)))
    rows.sort()
    h = hashlib.sha256()
    for vi, name, w in rows:
        h.update(('%d\0%s\0%.6f\n' % (vi, name, w)).encode('utf-8'))
    return h.hexdigest(), len(rows)


def _iter_weights(obj):
    names = [g.name for g in obj.vertex_groups]
    for v in obj.data.vertices:
        vidx = v.index
        for g in v.groups:
            if 0 <= g.group < len(names):
                yield vidx, names[g.group], float(g.weight)


def _armature_modifiers(obj):
    arms = []
    for m in obj.modifiers:
        if m.type == 'ARMATURE' and m.object is not None and m.object.type == 'ARMATURE':
            arms.append((m, m.object))
    return arms


def _face_rig_in_use(context, obj, arms):
    """Return the facial rig object still bound to this mesh, if any."""
    import bpy
    scene = context.scene
    face_rig = getattr(scene, 'mianling_armature', None)
    if face_rig is not None and face_rig.name in bpy.data.objects:
        return face_rig
    for _m, arm in arms:
        if arm.name == 'MianLingRig' or arm.get('mianling_armature'):
            return arm
    rig = bpy.data.objects.get('MianLingRig')
    if rig is not None and rig.type == 'ARMATURE' and rig.name in scene.objects:
        return rig
    return None


def clean_weights_safe(context, obj, purge_mianling_groups=False):
    """Run clean -> limit_total -> normalize_all with BONE_DEFORM only; never touches non-bone groups."""
    import bpy
    if obj is None or obj.type != 'MESH':
        raise ValueError('需要人物主网格。')
    if context.mode != 'OBJECT':
        raise RuntimeError('请在物体模式执行安全清理。')
    arms = _armature_modifiers(obj)
    face_rig = _face_rig_in_use(context, obj, arms)
    if face_rig is not None:
        raise RuntimeError(
            '主网格仍绑定面灵面部骨架 %r；BONE_DEFORM 会把面灵 DEF-* 组当作变形骨组清理。'
            '请先解除面部绑定（mianling.unbind_facial，remove_deform_groups=True）并删除 MianLingRig，再执行安全清理。'
            % face_rig.name
        )
    arm_objs = [arm for _m, arm in arms]
    if not arm_objs and obj.parent is not None and obj.parent.type == 'ARMATURE':
        arm_objs = [obj.parent]
    if not arm_objs:
        return {'applied': False, 'reason': '主网格没有身体骨架（Armature 修改器/父级），没有可清理的变形骨组。'}
    deform_names = set()
    body_bone_names = set()
    for arm in arm_objs:
        for b in arm.data.bones:
            body_bone_names.add(b.name)
            if b.use_deform:
                deform_names.add(b.name)
    group_names = [g.name for g in obj.vertex_groups]
    deform_present = [n for n in group_names if n in deform_names]
    if not deform_present:
        return {'applied': False, 'reason': '主网格没有与身体骨架变形骨同名的顶点组，未执行清理。'}

    purge_names = []
    locked_skipped = []
    if purge_mianling_groups:
        for g in list(obj.vertex_groups):
            if is_mianling_residual_name(g.name, body_bone_names):
                if g.lock_weight:
                    locked_skipped.append(g.name)
                else:
                    purge_names.append(g.name)
    nonbone_names = set(n for n in group_names
                        if n not in deform_names and n not in purge_names)

    before_entries = list(_iter_weights(obj))
    stats_before = weight_stats(before_entries, deform_names)
    digest_before, nonbone_count_before = nonbone_digest(before_entries, nonbone_names)

    for name in purge_names:
        vg = obj.vertex_groups.get(name)
        if vg is not None:
            obj.vertex_groups.remove(vg)

    ops_res = {}
    # clean / limit_total act on the real active+selected object; a context.temp_override alone is
    # ignored by them in background (normalize_all honours it, which masked the issue in 3.2.11-rc).
    view_layer = getattr(context, 'view_layer', None) or bpy.context.view_layer
    prev_active = view_layer.objects.active
    try:
        prev_selected = [o for o in context.selected_objects if o is not None]
    except Exception:
        prev_selected = []
    for o in prev_selected:
        try:
            o.select_set(False)
        except Exception:
            pass
    obj.select_set(True)
    view_layer.objects.active = obj
    try:
        view_layer.update()
        r1 = bpy.ops.object.vertex_group_clean(group_select_mode=GROUP_MODE, limit=CLEAN_LIMIT, keep_single=True)
        r2 = bpy.ops.object.vertex_group_limit_total(group_select_mode=GROUP_MODE, limit=LIMIT_TOTAL)
        r3 = bpy.ops.object.vertex_group_normalize_all(group_select_mode=GROUP_MODE, lock_active=False)
    finally:
        try:
            obj.select_set(False)
        except Exception:
            pass
        for o in prev_selected:
            try:
                o.select_set(True)
            except Exception:
                pass
        try:
            view_layer.objects.active = prev_active
        except Exception:
            pass
    for key, res in (('clean', r1), ('limit_total', r2), ('normalize_all', r3)):
        ops_res[key] = sorted(res) if res else []
        if res and 'FINISHED' not in res:
            raise RuntimeError('权重算子 %s 未完成: %r' % (key, res))

    after_entries = list(_iter_weights(obj))
    stats_after = weight_stats(after_entries, deform_names)
    digest_after, nonbone_count_after = nonbone_digest(after_entries, nonbone_names)
    changed = 0
    before_map = {(vi, n): w for vi, n, w in before_entries if n in deform_names}
    after_map = {(vi, n): w for vi, n, w in after_entries if n in deform_names}
    for key in set(before_map) | set(after_map):
        if abs(before_map.get(key, 0.0) - after_map.get(key, 0.0)) > 1e-6:
            changed += 1
    nonbone_names_after = [g.name for g in obj.vertex_groups if g.name not in deform_names]
    report = {
        'applied': True,
        'mode': GROUP_MODE,
        'armatures': [a.name for a in arm_objs],
        'params': {'clean_limit': CLEAN_LIMIT, 'keep_single': True,
                   'limit_total': LIMIT_TOTAL, 'normalize_all': True},
        'deform_groups': len(deform_present),
        'before': stats_before,
        'after': stats_after,
        'changed_weights': int(changed),
        'nonbone_groups_before': int(len(nonbone_names)),
        'nonbone_groups_after': int(len(nonbone_names_after)),
        'nonbone_weights_before': int(nonbone_count_before),
        'nonbone_weights_after': int(nonbone_count_after),
        'nonbone_digest_before': digest_before,
        'nonbone_digest_after': digest_after,
        'nonbone_preserved': bool(digest_before == digest_after),
        'purged_groups': purge_names,
        'locked_skipped': locked_skipped,
        'ops': ops_res,
    }
    return report
