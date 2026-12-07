# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
import bpy
from bpy.props import BoolProperty, EnumProperty, PointerProperty, StringProperty, IntProperty, FloatProperty, CollectionProperty
from bpy.types import PropertyGroup, Scene, Object, Action

from ..mocap.mocap_utils import SmoothBaseProperties

from ..core.retarget_list_base import ML_FaceRegionsBase


class ML_Mocap_Engine_Properties(SmoothBaseProperties, PropertyGroup):
    '''Mocap Engine Properties'''
    filename: StringProperty(
        name='Filename',
        default='',
    )
    audio_filename: StringProperty(
        name='Audio File',
        default='',
    )
    address: StringProperty(
        name='Address',
        default='0.0.0.0',
        description='输入应用程序当前运行的IP地址。'
    )
    port: IntProperty(
        name='Port',
        default=19001,
        description='默认端口 = 19001',
    )
    rotation_units: EnumProperty(
        name='Rotation Units',
        items=(
            ('DEG', 'Degrees', 'Degrees'),
            ('RAD', 'Radians', 'Radians'),
        ),
        default='DEG',
    )
    show_record_options: BoolProperty(
        name='Options',
        default=False,
    )
    rotation_units_variable: BoolProperty(
        name='Variable Rotation Units',
        default=False,
    )
    mirror_x: BoolProperty(
        name='Mirror X',
        default=False,
    )
    use_regions_filter: BoolProperty(
        name='Use Face Regions Filter'
    )
    region_filter: PointerProperty(
        name='Face Regions',
        type=ML_FaceRegionsBase,
    )
    animate_shapes: BoolProperty(
        name='Animate Shapes',
        description='是否对 ARKit 目标形状键进行动画处理。',
        default=True,
    )
    animate_head_rotation: BoolProperty(
        name="Head Rotation",
        description="是否设置头部旋转动画。",
        default=True,
    )
    animate_head_location: BoolProperty(
        name="Head Location",
        description="是否对头部位置进行动画处理。",
        default=False,
    )
    head_location_multiplier: FloatProperty(
        name="Location Multiplier",
        default=1.0,
        description="加强或削弱头部定位效果。"
    )
    use_head_location_offset: BoolProperty(
        name="Use Head Offset",
        description="使用当前位置作为位置偏移。 （仅适用于网格物体）",
        default=True
    )
    animate_eye_rotation_shapes: BoolProperty(
        name="Shapes",
        description="（默认）使用形状键设置眼睛旋转动画。注意：形状键存储顶点的线性平移，不能代表真实的旋转。使用形状键设置旋转动画会导致剪切伪影。",
        default=True
    )
    animate_eye_rotation_bones: BoolProperty(
        name="Bones",
        description="启用此选项后，眼睛（眼骨）的旋转将被动画化/记录。如果您的眼睑不是由骨骼旋转驱动的，则可能需要混合形状。",
        default=True
    )
    can_animate_head_location: BoolProperty(
        default=True
    )
    can_animate_head_rotation: BoolProperty(
        default=True
    )
    can_animate_eye_rotation: BoolProperty(
        default=True
    )


def shapes_action_poll(self, action):
    '''Check if the action is suitable for shape key animation.'''
    if bpy.app.version >= (4, 4, 0):
        if action.name in ("mianling_shape_action", "mianling_overwrite_shape_action"):
            return False
        return True
    return any(['key_block' in fc.data_path for fc in action.fcurves]) or len(action.fcurves) == 0


def rig_action_poll(self, action):
    '''Check if the action is suitable for bone animation'''
    if action.name in ("mianling_shape_action", "mianling_overwrite_shape_action"):
        return False
    if bpy.app.version >= (4, 4, 0):
        return True
    return any(['pose.bones' in fc.data_path for fc in action.fcurves]) or len(action.fcurves) == 0


def update_head_target_object(self, context):
    '''Create animation data. Check if the sub target is valid for assigned armature.'''
    head_obj = self.mianling_head_target_object
    if not head_obj:
        return
    if not head_obj.animation_data:
        head_obj.animation_data_create()
    head_bone_name = self.mianling_head_sub_target
    if head_bone_name:
        if head_obj.type == 'ARMATURE':
            self.mianling_head_sub_target = head_bone_name if head_obj.pose.bones.get(head_bone_name) else ""


def update_mocap_action(self, context):
    action = self.mianling_mocap_action
    if action is None:
        bpy.ops.mianling.populate_action(remove_action=True, set_mocap_action=False)
    else:
        bpy.ops.mianling.populate_action(action_name=action.name, set_mocap_action=False)


def register():
    ############## Mocap General ##################

    Scene.mianling_mocap_action = PointerProperty(
        type=bpy.types.Action,
        name='Shapes Action',
        poll=shapes_action_poll,
        update=update_mocap_action,
    )
    Scene.mianling_mocap_slot_handle = IntProperty(
        name='Action Slot',
        default=0,
    )
    Scene.mianling_bake_crig_to_sk_action = PointerProperty(
        type=bpy.types.Action,
        name='Ctrl Rig Action',
        poll=rig_action_poll,
    )
    Scene.mianling_head_target_object = PointerProperty(
        type=Object,
        name="Head Object",
        description="头部目标对象。网格或电枢",
        update=update_head_target_object
    )
    Scene.mianling_head_sub_target = StringProperty(
        name="Head Bone",
        description="OSC 动画的目标骨骼。"
    )
    Scene.mianling_use_head_location_offset = BoolProperty(
        name="Use Head Offset",
        description="使用当前位置作为位置偏移。 （仅适用于网格物体）",
        default=True
    )
    Scene.mianling_head_action = PointerProperty(
        name="Head Action",
        type=Action,
        description="对头部物体的主动动作。骨架或骨骼",
    )
    Scene.mianling_eye_action = PointerProperty(
        name="Head Action",
        type=Action,
        description="对头部物体的主动动作。骨架或骨骼",
    )
    Scene.mianling_eye_target_rig = PointerProperty(
        type=Object,
        name="Eye Rig",
        description="眼睛装备对象。电枢",
    )
    Scene.mianling_eye_L_sub_target = StringProperty(
        name="Eye L Bone",
        description="动画的目标骨骼。"
    )
    Scene.mianling_eye_R_sub_target = StringProperty(
        name="Eye R Bone",
        description="动画的目标骨骼。"
    )
    ############## Live Mocap ##################

    Scene.mianling_live_mocap_settings = CollectionProperty(
        type=ML_Mocap_Engine_Properties,
        name='Mocap Properties',
    )
    ############## Face Cap App ##################
    if bpy.app.version >= (4, 4, 0):
        bpy.types.SoundStrip.mianling_audio = BoolProperty(
            name='Faceit Audio',
            description='这是否是Faceit音频序列',
            default=False
        )
    else:
        bpy.types.SoundSequence.mianling_audio = BoolProperty(
            name='Faceit Audio',
            description='这是否是Faceit音频序列',
            default=False
        )

    ############## OSC #####################

    Scene.mianling_live_source = EnumProperty(
        name="Live Source",
        items=(
            ('EPIC', 'Live Link Face', 'Epic Live Link Face '),
            ('FACECAP', 'Face Cap', 'Face Cap App '),
            ('IFACIALMOCAP', 'iFacialMocap', 'iFacialMocap '),
        ),
        default='FACECAP'
    )
    Scene.mianling_osc_receiver_enabled = BoolProperty(
        name="Receiver Enabled",
        default=False,
        description="OSC 连接打开/关闭。"
    )
    Scene.mianling_auto_disconnect_ctrl_rig = BoolProperty(
        name="Auto Disconnect Drivers",
        description="录制时断开控制设备驱动程序。",
        default=True,
    )


def unregister():
    # Remove only the RNA names installed by this module.
    owner = getattr(bpy.types, "SoundSequence", None)
    if owner is not None and hasattr(owner, "mianling_audio"):
        delattr(owner, "mianling_audio")
    owner = getattr(bpy.types, "SoundStrip", None)
    if owner is not None and hasattr(owner, "mianling_audio"):
        delattr(owner, "mianling_audio")
    if hasattr(Scene, "mianling_auto_disconnect_ctrl_rig"):
        delattr(Scene, "mianling_auto_disconnect_ctrl_rig")
    if hasattr(Scene, "mianling_osc_receiver_enabled"):
        delattr(Scene, "mianling_osc_receiver_enabled")
    if hasattr(Scene, "mianling_live_source"):
        delattr(Scene, "mianling_live_source")
    if hasattr(Scene, "mianling_live_mocap_settings"):
        delattr(Scene, "mianling_live_mocap_settings")
    if hasattr(Scene, "mianling_eye_R_sub_target"):
        delattr(Scene, "mianling_eye_R_sub_target")
    if hasattr(Scene, "mianling_eye_L_sub_target"):
        delattr(Scene, "mianling_eye_L_sub_target")
    if hasattr(Scene, "mianling_eye_target_rig"):
        delattr(Scene, "mianling_eye_target_rig")
    if hasattr(Scene, "mianling_eye_action"):
        delattr(Scene, "mianling_eye_action")
    if hasattr(Scene, "mianling_head_action"):
        delattr(Scene, "mianling_head_action")
    if hasattr(Scene, "mianling_use_head_location_offset"):
        delattr(Scene, "mianling_use_head_location_offset")
    if hasattr(Scene, "mianling_head_sub_target"):
        delattr(Scene, "mianling_head_sub_target")
    if hasattr(Scene, "mianling_head_target_object"):
        delattr(Scene, "mianling_head_target_object")
    if hasattr(Scene, "mianling_bake_crig_to_sk_action"):
        delattr(Scene, "mianling_bake_crig_to_sk_action")
    if hasattr(Scene, "mianling_mocap_slot_handle"):
        delattr(Scene, "mianling_mocap_slot_handle")
    if hasattr(Scene, "mianling_mocap_action"):
        delattr(Scene, "mianling_mocap_action")
