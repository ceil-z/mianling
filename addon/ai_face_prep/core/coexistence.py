"""Read-only compatibility guard: never bind or repair a Faceit-owned model."""
def is_external_faceit_object(obj, context=None):
    if obj is None:
        return False
    import bpy
    name = getattr(obj, "name", "")
    # Original addon registers objects independently of their group assignment.
    for scene in bpy.data.scenes:
        for item in getattr(scene, "faceit_face_objects", ()):
            if getattr(item, "obj_pointer", None) == obj or getattr(item, "name", None) == name:
                return True
        if obj == getattr(scene, "faceit_armature", None) or obj == getattr(scene, "faceit_control_armature", None):
            return True
    if name.startswith(("FaceitRig", "FaceitControlRig", "facial_landmarks")):
        return True
    if obj.get("faceit_rig_id") or obj.get("ctrl_rig_id"):
        return True
    if any(group.name.startswith("faceit_") for group in getattr(obj, "vertex_groups", ())):
        return True
    for mod in getattr(obj, "modifiers", ()):
        if mod.name.lower().startswith("faceit"):
            return True
        target = getattr(mod, "object", None)
        if target is not None and (target.get("faceit_rig_id") or target.name.startswith("FaceitRig")):
            return True
    return False


def require_own_target(obj, context=None):
    if is_external_faceit_object(obj, context):
        raise RuntimeError("该角色已由原版 Faceit 或旧版共享引擎管理。请用未绑定的角色副本，避免覆盖原权重和表情。")
