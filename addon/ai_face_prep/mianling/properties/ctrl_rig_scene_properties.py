# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty,
                       FloatProperty, IntProperty, PointerProperty,
                       StringProperty)
from bpy.types import Object, PropertyGroup, Scene

from .. import ADDON_PACKAGE as base_package
from ..core.pose_utils import set_pose_bone_selected
from ..core.retarget_list_base import ML_FaceRegionsBase, RetargetShapesBase
from ..core.retarget_list_utils import (get_index_of_collection_item,
                                        get_target_shape_keys)
from ..core.shape_key_utils import set_slider_max
from ..ctrl_rig.control_rig_utils import (
    get_crig_objects_list, get_slider_bone_name_from_arkit_driver_dict)
from ..ctrl_rig.custom_slider_utils import (
    get_custom_sliders_enum_for_active_ctrl_rig, get_slider_from_shape)


def is_armature_object(self, obj):
    if obj.library:
        return False
    if obj.type == 'ARMATURE' and obj.name in bpy.context.scene.objects:
        if 'MianLingControlRig' in obj.name or 'mianling_ctrl_rig_id' in obj:
            return True


class ML_Target_Objects(PropertyGroup):
    name: StringProperty(
        name='Object Name',
        description='对象名称'
    )
    # Problem with object ids, they have to be deleted globally,
    # otherwise they will never be none. Even if deleted from scene..
    obj_pointer: PointerProperty(
        name='Object',
        type=Object
    )

    def get_object(self):
        '''Try to get the object that uses this shape key'''
        obj = None
        try:
            obj = self.obj_pointer
            name = getattr(obj, "name")
            if name in bpy.context.scene.objects:
                return obj
        except (ReferenceError, AttributeError) as e:
            print(e)
            return None


def update_amplify_id_property(expression_name, amplify_value, ctrl_rig):
    '''Updates the amplify value for the specific expression on the rig object
        This is important because the control rig otherwise can't be used without the faceit add-on.
        Examples: animators / renderfarms / ...
    '''
    ctrl_rig[expression_name] = amplify_value


def update_shape_key_ranges_based_on_amplify(target_shape_item, ctrl_rig):
    '''Update the shape key ranges based on the amplify value'''
    target_sk = get_target_shape_keys(target_shape_item, objects=get_crig_objects_list(ctrl_rig))
    for sk in target_sk:
        set_slider_max(sk, value=target_shape_item.amplify)
        sk.value = target_shape_item.amplify


def update_ctrl_rig_amplify_value(self, context):
    '''Update function for the amplify values on the control rig.'''
    # get the control rig that holds the data.
    ctrl_rig = self.id_data
    # set the active index
    idx = get_index_of_collection_item(self)
    setattr(ctrl_rig, "mianling_crig_targets_index", idx)
    # update the shape key ranges
    if bpy.context.preferences.addons[base_package].preferences.dynamic_shape_key_ranges:
        update_shape_key_ranges_based_on_amplify(self, ctrl_rig)
    # Store the value for drivers.
    update_amplify_id_property(self.name, self.amplify, ctrl_rig)


class ML_ControlRigShapes(RetargetShapesBase, PropertyGroup):

    custom_slider: BoolProperty(
        name='Custom Slider',
        default=False,
        description='这是自定义滑块还是标准 ARKit 目标',
    )
    slider_range: EnumProperty(
        name='Slider Range',
        items=(
            ('FULL', 'Full', 'Full Range'),
            ('POS', 'Positive', 'Positive Range'),
            ('NONE', 'None', 'No Range set')
        ),
        default='NONE',
    )
    slider_name: StringProperty(
        name='Bone Name',
        description='控制该形状的滑块的名称',
        default='',
    )
    if bpy.app.version >= (2, 90, 0):
        amplify: FloatProperty(
            name='Amplify Value',
            default=1.0,
            description='使用放大值将所有动画值乘以一个因子。增加形状关键点范围以使其超出范围 [0,1]',
            soft_min=0.0,
            soft_max=3.0,
            min=-1.0,
            max=10.0,
            override={'LIBRARY_OVERRIDABLE'},
            update=update_ctrl_rig_amplify_value
        )
    else:
        amplify: FloatProperty(
            name='Amplify Value',
            default=1.0,
            description='使用放大值将所有动画值乘以一个因子。增加形状关键点范围以使其超出范围 [0,1]',
            soft_min=0.0,
            soft_max=3.0,
            min=-1.0,
            max=10.0,
            update=update_ctrl_rig_amplify_value
        )

    def get_slider_bone(self):
        # Get the bone that controls this shape
        pass


def update_slider_rows(self, context):
    if context.mode in ('OBJECT', 'POSE'):
        bpy.ops.mianling.rearrange_custom_controllers('EXEC_DEFAULT')


def update_crig_target_index(self, context):
    c_rig:Object = context.scene.mianling_control_armature
    active_target = c_rig.mianling_crig_targets[c_rig.mianling_crig_targets_index]
    if not c_rig.mode == 'POSE':
        return
    slider_name = active_target.slider_name
    slider = None
    if not slider_name:
        if active_target.custom_slider:
            slider = get_slider_from_shape(c_rig, active_target.name, custom_only=False)
        else:
            slider_name = get_slider_bone_name_from_arkit_driver_dict(c_rig, active_target.name)
    if not slider:
        slider = c_rig.pose.bones.get(slider_name)
    if slider:
        for pb in c_rig.pose.bones:
            set_pose_bone_selected(pb, False)
        c_rig.data.bones.active = slider.bone
        set_pose_bone_selected(slider, True)
    # try:
    #     bpy.ops.mianling.select_bone_from_source_shape('EXEC_DEFAULT', expression=active_target.name)
    # except RuntimeError:
    #     pass


def register():

    Scene.mianling_draw_handler_name = StringProperty(
        name='draw handler',
        default=''
    )
    Scene.mianling_show_landmarks_ctrl_rig = BoolProperty(
        name="Show Landmarks Panel",
        description="在控制装备选项卡中显示地标面板",
        default=False,
    )
    Scene.mianling_control_armature = PointerProperty(
        name='The Control Rig',
        description='用于控制和操纵 Faceit 表达式的控制装置。创建覆盖以加载链接的控制装置。',
        type=Object, poll=is_armature_object)

    Scene.mianling_crig_targets = CollectionProperty(
        name='Control Rig Target Expressions',
        type=ML_ControlRigShapes,
    )
    Scene.mianling_crig_targets_index = IntProperty(
        name='CRig Shapes Index',
        default=0,
        options=set(),
        update=update_crig_target_index,
    )
    # Scene.mianling_crig_force_mouth_close_slider_position_index = IntProperty(
    #     name='Force Mouth Close Slider Index',
    #     default=0,
    #     min=0,
    # )
    Scene.mianling_new_slider = EnumProperty(
        name='Target',
        items=get_custom_sliders_enum_for_active_ctrl_rig,
        description='新控制器将驱动的 Shape',
    )
    if bpy.app.version >= (2, 90, 0):
        Object.mianling_crig_targets_index = IntProperty(
            name='CRig Shapes Index',
            default=0,
            options=set(),
            override={'LIBRARY_OVERRIDABLE'},
            update=update_crig_target_index,
        )

        Object.mianling_crig_targets = CollectionProperty(
            name='Control Rig Target Expressions',
            type=ML_ControlRigShapes,
            override={'LIBRARY_OVERRIDABLE'},
        )

        Object.mianling_crig_objects = CollectionProperty(
            name='Objects Driven',
            type=ML_Target_Objects,
        )

        Object.mianling_crig_objects_index = IntProperty(
            name='CRig Objects Index',
            default=0,
            options=set(),
            override={'LIBRARY_OVERRIDABLE'},
        )

        Object.mianling_crig_face_regions = PointerProperty(
            name='Face Regions (Control Rig)',
            type=ML_FaceRegionsBase,
            override={'LIBRARY_OVERRIDABLE'},
        )
        Object.mianling_crig_rows = IntProperty(
            name='Custom Slider Rows',
            default=10,
            min=1,
            max=1000,
            description='控制装置中自定义滑块面板的行数',
            update=update_slider_rows,
            override={'LIBRARY_OVERRIDABLE'},
        )
    else:
        Object.mianling_crig_targets_index = IntProperty(
            name='CRig Shapes Index',
            default=0,
            options=set(),
            update=update_crig_target_index,
        )

        Object.mianling_crig_targets = CollectionProperty(
            name='Control Rig Target Expressions',
            type=ML_ControlRigShapes,
        )

        Object.mianling_crig_objects = CollectionProperty(
            name='Objects Driven',
            type=ML_Target_Objects,
        )

        Object.mianling_crig_objects_index = IntProperty(
            name='CRig Objects Index',
            default=0,
            options=set(),
        )
        Object.mianling_crig_face_regions = PointerProperty(
            name='Face Regions (Control Rig)',
            type=ML_FaceRegionsBase,
        )
        Object.mianling_crig_rows = IntProperty(
            name='Custom Slider Rows',
            default=10,
            min=1,
            max=1000,
            description='控制装置中自定义滑块面板的行数',
            update=update_slider_rows,
            options=set(),
        )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Object, "mianling_crig_rows"):
        delattr(Object, "mianling_crig_rows")
    if hasattr(Object, "mianling_crig_face_regions"):
        delattr(Object, "mianling_crig_face_regions")
    if hasattr(Object, "mianling_crig_objects_index"):
        delattr(Object, "mianling_crig_objects_index")
    if hasattr(Object, "mianling_crig_objects"):
        delattr(Object, "mianling_crig_objects")
    if hasattr(Object, "mianling_crig_targets"):
        delattr(Object, "mianling_crig_targets")
    if hasattr(Object, "mianling_crig_targets_index"):
        delattr(Object, "mianling_crig_targets_index")
    if hasattr(Scene, "mianling_new_slider"):
        delattr(Scene, "mianling_new_slider")
    if hasattr(Scene, "mianling_crig_targets_index"):
        delattr(Scene, "mianling_crig_targets_index")
    if hasattr(Scene, "mianling_crig_targets"):
        delattr(Scene, "mianling_crig_targets")
    if hasattr(Scene, "mianling_control_armature"):
        delattr(Scene, "mianling_control_armature")
    if hasattr(Scene, "mianling_show_landmarks_ctrl_rig"):
        delattr(Scene, "mianling_show_landmarks_ctrl_rig")
    if hasattr(Scene, "mianling_draw_handler_name"):
        delattr(Scene, "mianling_draw_handler_name")
