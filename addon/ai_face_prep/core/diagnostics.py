"""Diagnostics report export for a processed AI Face Prep character (3.2.11).

`build_report` / `resolve_report_path` / `write_report` are pure and unit-testable without bpy.
`collect_report` / `export_diagnostics_report` gather the live Blender state:
  - Scene.ai_face_prep: analysis_json, plan_json, ai_summary, status_message, options
  - main mesh: counts, shape keys, every `afp_*` custom property (JSON strings parsed),
    modifiers, vertex groups
  - facial parts (eyes, eyelids, lashes, teeth, tongue): shape keys, object and shape-key
    drivers (expressions + variable names only - never secrets)
  - armatures, mocap head/neck rig objects and constraints, facial rig presence
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone

SCHEMA = 'afp.diagnostics/1'
PART_NAMES = (
    'AI_Eye_L', 'AI_Eye_R', 'AI_Eyelid_L', 'AI_Eyelid_R', 'AI_Eyelash_L', 'AI_Eyelash_R',
    'AI_Eyelid_Pivot_L', 'AI_Eyelid_Pivot_R', 'AI_Upper_Teeth', 'AI_Lower_Teeth', 'AI_Tongue',
)


def plugin_version(pkg_dir=None):
    """Read the version from blender_manifest.toml (Blender extension packages may hide bl_info)."""
    if pkg_dir is None:
        pkg_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mf = os.path.join(pkg_dir, 'blender_manifest.toml')
    try:
        with open(mf, encoding='utf-8') as f:
            m = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M)
        if m:
            return m.group(1)
    except OSError:
        pass
    try:
        from .. import bl_info
        return '.'.join(str(x) for x in bl_info.get('version', ()))
    except Exception:
        return ''


def _now_utc():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def json_safe(value):
    """Convert Blender ID properties / arrays / Vectors into plain JSON-serialisable values."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(v) for v in value]
    for attr in ('to_list', 'to_dict'):
        fn = getattr(value, attr, None)
        if callable(fn):
            try:
                return json_safe(fn())
            except Exception:
                pass
    try:
        return [json_safe(v) for v in value]
    except TypeError:
        return str(value)


def parse_json_maybe(value):
    """Parse embedded JSON strings ({...} / [...]) into structures; leave other strings as-is."""
    if isinstance(value, str):
        s = value.strip()
        if s[:1] in ('{', '[') and s[-1:] in ('}', ']'):
            try:
                return json.loads(s)
            except Exception:
                return value
    return value


def resolve_report_path(raw, blend_file=None, cwd=None):
    """Resolve the report path: `//x.json` is relative to the .blend (or cwd when unsaved)."""
    raw = (raw or '').strip() or '//mianling_diagnostics.json'
    base = os.path.abspath(cwd or os.getcwd())
    if raw.startswith('//'):
        rest = raw[2:]
        root = os.path.dirname(os.path.abspath(blend_file)) if blend_file else base
        return os.path.normpath(os.path.join(root, rest))
    path = os.path.expanduser(raw)
    if not os.path.isabs(path):
        path = os.path.join(base, path)
    return os.path.normpath(os.path.abspath(path))


def build_report(*, plugin_version, blender_version, blend_file, scene_props, mesh, parts,
                 mocap_rig=None, extra=None, generated_at=None):
    """Assemble the diagnostics dict from already-collected JSON-safe sections."""
    report = {
        'schema': SCHEMA,
        'generated_at': generated_at or _now_utc(),
        'plugin_version': str(plugin_version),
        'blender_version': str(blender_version),
        'blend_file': str(blend_file or ''),
        'scene': scene_props or {},
        'mesh': mesh or {},
        'parts': parts or {},
        'mocap_head_rig': mocap_rig or {},
    }
    if extra:
        report.update(extra)
    return report


def write_report(report, path):
    path = os.path.abspath(path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
        f.write('\n')
    return path


def _drivers_info(anim_data):
    out = []
    if anim_data is None:
        return out
    for fc in anim_data.drivers:
        drv = fc.driver
        variables = []
        for var in drv.variables:
            targets = []
            for tgt in var.targets:
                tid = getattr(tgt, 'id', None)
                targets.append({
                    'id_type': tgt.id_type,
                    'id': getattr(tid, 'name', None) if tid is not None else None,
                    'data_path': tgt.data_path,
                    'bone_target': getattr(tgt, 'bone_target', ''),
                })
            variables.append({'name': var.name, 'type': var.type, 'targets': targets})
        out.append({
            'data_path': fc.data_path,
            'index': int(fc.array_index),
            'type': drv.type,
            'expression': drv.expression,
            'variables': variables,
        })
    return out


def _part_info(obj):
    info = {'name': obj.name, 'verts': len(obj.data.vertices), 'polys': len(obj.data.polygons)}
    sk = obj.data.shape_keys
    info['shape_keys'] = [kb.name for kb in sk.key_blocks] if sk is not None else []
    obj_drv = _drivers_info(obj.animation_data)
    if obj_drv:
        info['object_drivers'] = obj_drv
    sk_drv = _drivers_info(sk.animation_data) if sk is not None else []
    if sk_drv:
        info['shape_key_drivers'] = sk_drv
    return info


def collect_report(context, mesh_obj):
    """Collect the full diagnostics report from the live Blender scene (requires bpy)."""
    import bpy
    scene = context.scene
    props = getattr(scene, 'ai_face_prep', None)

    def _saved(raw):
        try:
            data = json.loads(raw) if raw else {}
            return data if isinstance(data, dict) else {}
        except (TypeError, ValueError):
            return {}

    scene_props = {}
    if props is not None:
        scene_props = {
            'analysis': _saved(props.analysis_json),
            'plan': _saved(props.plan_json),
            'ai_summary': str(getattr(props, 'ai_summary', '') or ''),
            'status_message': str(getattr(props, 'status_message', '') or ''),
            'character_prompt': str(getattr(props, 'character_prompt', '') or ''),
            'model_style': str(getattr(props, 'model_style', '') or ''),
            'eyelash_mode': str(getattr(props, 'eyelash_mode', '') or ''),
            'override_lip_parting': bool(getattr(props, 'override_lip_parting', False)),
            'lip_parting_mm': float(getattr(props, 'lip_parting_mm', 0.0) or 0.0),
            'bake_arkit_shapekeys': bool(getattr(props, 'bake_arkit_shapekeys', False)),
            'keep_mianling_rig_active': bool(getattr(props, 'keep_mianling_rig_active', False)),
            'create_demo_anim': bool(getattr(props, 'create_demo_anim', False)),
            'mocap_head_mode': str(getattr(props, 'mocap_head_mode', '') or ''),
            'mocap_head_influence': float(getattr(props, 'mocap_head_influence', 0.0) or 0.0),
            'mocap_neck_influence': float(getattr(props, 'mocap_neck_influence', 0.0) or 0.0),
            'report_json_path': str(getattr(props, 'report_json_path', '') or ''),
            'auto_export_report': bool(getattr(props, 'auto_export_report', False)),
        }

    me = mesh_obj.data
    sk = me.shape_keys
    afp_props = {}
    for key, value in mesh_obj.items():
        if isinstance(key, str) and key.startswith('afp_'):
            afp_props[key] = parse_json_maybe(json_safe(value))
    mesh = {
        'name': mesh_obj.name,
        'verts': len(me.vertices),
        'polys': len(me.polygons),
        'materials': [m.name if m is not None else None for m in me.materials],
        'shape_keys': [kb.name for kb in sk.key_blocks] if sk is not None else [],
        'afp_properties': afp_props,
        'modifiers': [
            {'name': m.name, 'type': m.type,
             'object': getattr(getattr(m, 'object', None), 'name', None),
             'show_viewport': bool(m.show_viewport), 'show_render': bool(m.show_render)}
            for m in mesh_obj.modifiers
        ],
        'vertex_groups': {
            'count': len(mesh_obj.vertex_groups),
            'names': [g.name for g in mesh_obj.vertex_groups],
        },
        'object_drivers': _drivers_info(mesh_obj.animation_data),
        'shape_key_drivers': _drivers_info(sk.animation_data) if sk is not None else [],
        'parent': getattr(getattr(mesh_obj, 'parent', None), 'name', None),
    }

    parts = {}
    for name in PART_NAMES:
        obj = scene.objects.get(name)
        if obj is not None and obj.type == 'MESH':
            parts[name] = _part_info(obj)

    armatures = []
    mocap_constraints = []
    for o in scene.objects:
        if o.type != 'ARMATURE':
            continue
        armatures.append({
            'name': o.name,
            'bones': len(o.data.bones),
            'deform_bones': int(sum(1 for b in o.data.bones if b.use_deform)),
            'is_body_rig_candidate': o.name not in ('MianLingRig',),
        })
        if o.pose is not None:
            for pb in o.pose.bones:
                for con in pb.constraints:
                    if con.name.startswith('AI_Mocap_'):
                        mocap_constraints.append({
                            'armature': o.name, 'bone': pb.name, 'constraint': con.name,
                            'type': con.type, 'influence': float(getattr(con, 'influence', 1.0)),
                        })
    tgt = scene.objects.get('AI_Mocap_Head_Target')
    mocap_rig = {
        'target_object': tgt.name if tgt is not None else None,
        'head_bone': str(tgt.get('ai_mocap_head_bone', '')) if tgt is not None else '',
        'neck_bone': str(tgt.get('ai_mocap_neck_bone', '')) if tgt is not None else '',
        'constraints': mocap_constraints,
    }
    extra = {
        'armatures': armatures,
        'facial_rig': {
            'MianLingRig_present': scene.objects.get('MianLingRig') is not None,
            'landmarks_present': scene.objects.get('mianling_landmarks') is not None,
            'mianling_face_objects': (
                [it.name for it in scene.mianling_face_objects]
                if hasattr(scene, 'mianling_face_objects') else []
            ),
        },
    }
    return build_report(
        plugin_version=plugin_version(),
        blender_version=bpy.app.version_string,
        blend_file=bpy.data.filepath,
        scene_props=scene_props,
        mesh=mesh,
        parts=parts,
        mocap_rig=mocap_rig,
        extra=extra,
    )


def export_diagnostics_report(context, mesh_obj, path_raw=None):
    """Collect + write the diagnostics JSON; returns (absolute_path, report)."""
    import bpy
    props = getattr(context.scene, 'ai_face_prep', None)
    if path_raw is None:
        path_raw = getattr(props, 'report_json_path', '') if props is not None else ''
    path = resolve_report_path(path_raw, bpy.data.filepath)
    report = collect_report(context, mesh_obj)
    write_report(report, path)
    return path, report
