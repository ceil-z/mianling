# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty,
                       IntProperty, PointerProperty, StringProperty)
from bpy.types import Action, Object, PropertyGroup, Scene

from ..animate.anim_utils import action_get_first_suitable_slot, find_slot_by_handle, get_action_fcurves

from ..core import mianling_utils as futils
from ..core.retarget_list_base import RetargetShapesBase


def poll_is_obj_type_mesh(self, object):
    return object.type == 'MESH'


def poll_is_action_shape_key(self, action):
    fcurves = get_action_fcurves(action, id_type='KEY')
    if fcurves:
        return any(['key_block' in fc.data_path for fc in fcurves])
    return False


def get_mapping_targets_enum(self, context):
    items = (
        ('FACEIT', 'Registered Faceit Objects', 'Use all registered Faceit objects to find a valid shape key mapping'),
        ('TARGET', 'Single Target Object', 'Use a specific object to find a valid shape key mapping'),
    )
    c_rig = futils.get_mianling_control_armature()
    if c_rig:
        if c_rig.mianling_crig_objects:
            items += (('CRIG', 'Control Rig Targets', 'Use the control rig target objects as mapping targets'),)
    return items


class ML_FBXRetargetShapes(RetargetShapesBase, PropertyGroup):
    pass


def update_source_action(self:'ML_FBX_Retargeting', context):
    action = self.source_action
    if action is None:
        pass
    elif bpy.app.version >= (4, 4, 0):
        slot = None
        slot_handle = self.source_slot_handle
        if slot_handle != 0:
            slot = find_slot_by_handle(action, slot_handle, id_type='KEY')
        if slot is None:
            slot = action_get_first_suitable_slot(action, 'KEY')
        if slot:
            self.source_slot_handle = slot.handle



class ML_FBX_Retargeting(PropertyGroup):

    mapping_target: EnumProperty(
        items=get_mapping_targets_enum,
    )
    source_action: PointerProperty(
        type=Action,
        name='Source Action',
        poll=poll_is_action_shape_key,
        update=update_source_action,
        description='从形状键操作中查找源形状键'
    )
    source_slot_handle: IntProperty(
        name='Action Slot',
        default=0,
    )
    target_obj: PointerProperty(
        type=Object,
        name='Target Object',
        poll=poll_is_obj_type_mesh,
        description='使用特定对象查找有效的形状键映射（仅限网格类型）',
    )
    mapping_list: CollectionProperty(
        type=ML_FBXRetargetShapes,
        name='Retarget Shape Key Mapping'
    )
    mapping_list_index: IntProperty(
        name='List Index',
        default=0,
        options=set(),
    )
    expand_ui: BoolProperty(
        name='Expand UI',
        default=False,
        description='扩展重定向 UI',
    )
    # shapes_index = IntProperty(
    #     name='Expression Index',
    #     default=0,
    #     options=set(),
    # )


def register():
    ############## Mocap General ##################

    Scene.mianling_retarget_fbx_mapping = PointerProperty(
        type=ML_FBX_Retargeting,
        name='FBX Mapping'
    )

    # Scene.mianling_retarget_fbx_shapes_index = IntProperty(
    #     name='Expression Index',
    #     default=0,
    #     options=set(),
    # )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_retarget_fbx_mapping"):
        delattr(Scene, "mianling_retarget_fbx_mapping")
