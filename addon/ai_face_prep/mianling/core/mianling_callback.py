# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
import bpy
import bmesh

from .. import ADDON_PACKAGE as base_package
from ..landmarks.landmarks_utils import unlock_3d_view


_MSGBUS_OWNER = object()
_our_landmarks_active = False


class MIANLING_OT_SubscribeSettings(bpy.types.Operator):
    '''Subscribe msgbus to the active object'''
    bl_idname = "mianling.subscribe_settings"
    bl_label = "订阅"

    def execute(self, context):
        context.scene.mianling_subscribed = False
        msgbus(self, context)
        return {'FINISHED'}


def msgbus(self, context):
    '''Activates the subscribtion to the active object'''
    if context.scene.mianling_subscribed is True:
        return

    bpy.msgbus.clear_by_owner(_MSGBUS_OWNER)
    subscribe_to_active_object = bpy.types.LayerObjects, "active"
    bpy.msgbus.subscribe_rna(
        key=subscribe_to_active_object,
        owner=_MSGBUS_OWNER,
        args=(context,),
        notify=mianling_active_object_callback,
    )
    subscribe_to_mode = bpy.types.Object, "mode"
    bpy.msgbus.subscribe_rna(
        key=subscribe_to_mode,
        owner=_MSGBUS_OWNER,
        args=(context,),
        notify=mianling_switch_modes_callback,
    )
    context.scene.mianling_subscribed = True


def mianling_switch_modes_callback(context):
    '''Runs when the object mode changes'''
    obj = context.object
    if obj is None:
        return
    if obj.name == "mianling_landmarks":
        if obj.mode == 'EDIT':
            if obj["state"] == 3 and context.preferences.addons[base_package].preferences.auto_lock_3d_view:
                bpy.ops.mianling.lock_3d_view_front('INVOKE_DEFAULT', set_edit_mode=False,
                                                  find_area_by_mouse_position=True)
        else:
            unlock_3d_view()


def mianling_active_object_callback(context):
    '''Runs every time the active object changes'''
    global _our_landmarks_active
    scene = context.scene
    active_object = bpy.context.active_object
    if active_object is None:
        return
    is_ours = active_object.name == "mianling_landmarks"
    prefs = bpy.context.preferences.addons[base_package].preferences
    if is_ours and prefs.use_vertex_size_scaling:
        bpy.context.preferences.themes[0].view_3d.vertex_size = prefs.landmarks_vertex_size
    elif _our_landmarks_active and prefs.use_vertex_size_scaling:
        from ...core.coexistence import is_external_faceit_object
        if not is_external_faceit_object(active_object):
            bpy.context.preferences.themes[0].view_3d.vertex_size = prefs.default_vertex_size
    _our_landmarks_active = is_ours
    # set the active control rig
    if active_object.get("mianling_ctrl_rig_version"):
        scene.mianling_control_armature = active_object
    # Set the active mianling_objects index
    if scene.mianling_workspace.active_tab in ('SETUP', 'BAKE'):
        if active_object.name in scene.mianling_face_objects:
            index = scene.mianling_face_objects.find(active_object.name)
            if index not in (-1, scene.mianling_face_index):
                scene.mianling_face_index = index


def unregister():
    bpy.msgbus.clear_by_owner(_MSGBUS_OWNER)
