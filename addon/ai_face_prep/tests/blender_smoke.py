"""Run AFTER installing the integrated extension, preferably with factory settings.
Example: blender --background --python tests/blender_smoke.py
The installed extension must be discoverable; no model geometry is modified.
"""
import bpy
import addon_utils
import importlib

candidates = [m.__name__ for m in addon_utils.modules(refresh=True)
              if m.__name__.rsplit(".", 1)[-1] == "ai_face_prep"
              and tuple(getattr(m, "bl_info", {}).get("version", ())) == (3, 2, 11)]
if len(candidates) != 1:
    raise RuntimeError("Install exactly one ai_face_prep 3.2.11 first: " + repr(candidates))
name = candidates[0]
# Leave a user's original Faceit enabled if it is already installed and enabled.
original_enabled = sorted(a.module for a in bpy.context.preferences.addons
                          if a.module.rsplit(".", 1)[-1] == "faceit")
original_rna = hasattr(bpy.types.Scene, "faceit_face_objects")

if bpy.context.preferences.addons.get(name):
    bpy.ops.preferences.addon_disable(module=name)
for _ in range(2):
    result = bpy.ops.preferences.addon_enable(module=name)
    assert "FINISHED" in result, result
    pkg = importlib.import_module(name)
    backend = importlib.import_module(name + ".mianling")
    assert backend.is_registered()
    # The RNA instance property ``preferences.bl_idname`` returns an internal
    # value on some Blender versions (e.g. 5.x); check the registered class
    # attribute instead, which must equal the add-on module name.
    assert type(bpy.context.preferences.addons[name].preferences).bl_idname == name
    assert hasattr(bpy.types.Scene, "ai_face_prep")
    assert hasattr(bpy.types.Scene, "mianling_face_objects")
    for op in ("generate_rig", "smart_bind", "append_action_to_mianling_rig",
               "generate_shapekeys", "face_object_warning_check"):
        getattr(bpy.ops.mianling, op).get_rna_type()
    for aop in ("one_click_all", "refine_bound_mouth", "clean_weights_safe", "export_diagnostics"):
        getattr(bpy.ops.aifaceprep, aop).get_rna_type()
    bridge = importlib.import_module(name + ".core.mianling_bridge")
    assert bridge.ensure_mianling_available()[0]
    assert bridge._import_mianling_submodule("core.mianling_data").__name__ == name + ".mianling.core.mianling_data"
    result = bpy.ops.preferences.addon_disable(module=name)
    assert "FINISHED" in result, result
    assert not backend.is_registered()
    assert hasattr(bpy.types.Scene, "faceit_face_objects") == original_rna
    assert sorted(a.module for a in bpy.context.preferences.addons
                  if a.module.rsplit(".", 1)[-1] == "faceit") == original_enabled
    for prop in ("ai_face_prep", "mianling_face_objects", "mianling_live_mocap_settings",
                 "mianling_body_armature", "mianling_mocap_slot_handle"):
        assert not hasattr(bpy.types.Scene, prop), prop
print("MianLing registration / cleanup smoke test passed; geometry not tested.")
