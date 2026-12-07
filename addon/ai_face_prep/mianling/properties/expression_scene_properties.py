# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.


import bpy
from bpy.props import (BoolProperty, CollectionProperty, IntProperty,
                       StringProperty, EnumProperty, FloatProperty)
from bpy.types import PropertyGroup, Scene

from ..shape_keys.corrective_shape_keys_utils import mute_corrective_shape_keys, reevaluate_corrective_shape_keys

from ..core import mianling_utils as futils
from ..core import shape_key_utils

# --------------- CLASSES --------------------
# | - Property Groups (Collection-/PointerProperty)
# ----------------------------------------------

PROCEDURAL_EXPRESSION_ITEMS = (
    ('NONE', 'None', 'Not a procedural expression'),
    ('EYEBLINKS', 'EyeBlinks', 'Eye blink expressions (can affect L R or N)'),
    ('MOUTHCLOSE', 'MouthClose', 'Jaw open, mouth closed')
)


class MianLingExpressions(PropertyGroup):
    '''Properties stored in each expression item'''
    name: StringProperty(
        options=set(),
    )
    side: StringProperty(
        options=set(),
    )
    frame: IntProperty(
        options=set(),
    )
    index: IntProperty(
        options=set(),
    )
    mirror_name: StringProperty(
        options=set(),
    )
    corr_shape_key: BoolProperty(
        name='Shape Key',
        description='修正形状键在此表达式上处于活动状态',
        default=False
    )
    procedural: EnumProperty(
        name='Procedural Expression',
        items=PROCEDURAL_EXPRESSION_ITEMS,
    )


# --------------- FUNCTIONS --------------------
# | - Update/Getter/Setter
# ----------------------------------------------


def update_expression_list_index(self, context):
    scene = self
    if scene.mianling_expression_list:
        new_expression = scene.mianling_expression_list[scene.mianling_expression_list_index]
        rig = futils.get_mianling_armature()
        if rig:
            actions_disabled = rig.hide_viewport is True or scene.mianling_shapes_generated
        else:
            actions_disabled = scene.mianling_shapes_generated
        if actions_disabled:
            if new_expression:
                bpy.ops.mianling.set_active_shape_key_index(
                    'EXEC_DEFAULT',
                    shape_name=new_expression.name,
                    get_active_target_shapes=False,
                )
        else:
            bpy.ops.mianling.reset_expression_values()
            use_mirror = new_expression.mirror_name == ''
            scene.frame_current = new_expression.frame
            if rig and scene.mianling_use_auto_mirror_x:
                rig.pose.use_mirror_x = use_mirror
            if context.scene.mianling_try_mirror_corrective_shapes:
                for obj in futils.get_mianling_objects_list():
                    obj.data.use_mirror_x = use_mirror
            # Get corrective shape on new index
            if scene.mianling_use_corrective_shapes and new_expression.corr_shape_key:
                corr_sk_name = 'mianling_cc_' + new_expression.name
                for obj in futils.get_mianling_objects_list():
                    if shape_key_utils.has_shape_keys(obj):
                        shape_keys = obj.data.shape_keys.key_blocks
                        if corr_sk_name in shape_keys:
                            obj.active_shape_key_index = shape_keys.find(corr_sk_name)
            if rig.data.pose_position == 'REST':
                rig.data.pose_position = 'POSE'


def update_corrective_shape_key_values(self, context):
    '''Update function for '''
    if self.mianling_use_corrective_shapes:
        reevaluate_corrective_shape_keys()
    else:
        mute_corrective_shape_keys()


def update_auto_mirror_x(self, context):
    rig = futils.get_mianling_armature()
    expression = self.mianling_expression_list[self.mianling_expression_list_index]
    use_mirror = expression.mirror_name == ''
    if rig is not None:
        rig.pose.use_mirror_x = use_mirror
    if expression.corr_shape_key and context.scene.mianling_try_mirror_corrective_shapes:
        for obj in futils.get_mianling_objects_list():
            obj.data.use_mirror_x = use_mirror


# --------------- REGISTER/UNREGISTER --------------------
# |
# --------------------------------------------------------


def register():

    Scene.mianling_expression_list_index = IntProperty(
        default=0,
        update=update_expression_list_index,
        options=set(),
    )

    Scene.mianling_expression_list = CollectionProperty(
        name='animation property collection',
        description='保存所有表达式',
        type=MianLingExpressions,
        options=set(),
    )

    Scene.mianling_use_corrective_shapes = BoolProperty(
        name='Use Corrective Shape Keys',
        description='Add Corrective Shape Keys to all generated Expressions. Shows options to add corrective shape for active object. (Prefix: "mianling_cc_")',
        default=True, update=update_corrective_shape_key_values,)

    Scene.mianling_try_mirror_corrective_shapes = BoolProperty(
        name='Mirror Corrective Shapes',
        description='Try to mirror the Corrective Shape Key for mirrored Expressions. all registered objects. (Prefix: "mianling_cc_")',
        default=True, update=update_corrective_shape_key_values,)

    Scene.mianling_corrective_sk_mirror_method = EnumProperty(
        name='Mirror Method',
        items=(
            ('NORMAL', 'Normal', 'Default Blender Shape Key Mirror'),
            ('TOPOLOGY', 'Topology', 'Topology Blender Shape Key Mirror'),
            ('FORCE', 'Force', 'Force Mirror with a kdtree Find Method'),
        ),
        default='NORMAL',
    )

    Scene.mianling_corrective_sk_mirror_affect_only_selected_objects = BoolProperty(
        name='Mirror Selected Objects Only',
        default=False,
        description='仅镜像选定对象上的校正形状关键点。',
    )
    Scene.mianling_corrective_shape_keys_edit_mode = EnumProperty(
        name='Default Editing Mode',
        items=(
            ('SCULPT', 'Sculpt', 'Edit corrective Shape Keys in Sculpt mode. Feel free to switch manually'),
            ('EDIT', 'Edit', 'Edit corrective Shape Keys in Edit mode. Feel free to switch manually'),
        ),
        default='SCULPT',
    )

    Scene.mianling_use_auto_mirror_x = BoolProperty(
        name='Auto Mirror X',
        default=True,
        description='表情变化时自动启用mirrorX姿势选项',
        update=update_auto_mirror_x,
    )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_use_auto_mirror_x"):
        delattr(Scene, "mianling_use_auto_mirror_x")
    if hasattr(Scene, "mianling_corrective_shape_keys_edit_mode"):
        delattr(Scene, "mianling_corrective_shape_keys_edit_mode")
    if hasattr(Scene, "mianling_corrective_sk_mirror_affect_only_selected_objects"):
        delattr(Scene, "mianling_corrective_sk_mirror_affect_only_selected_objects")
    if hasattr(Scene, "mianling_corrective_sk_mirror_method"):
        delattr(Scene, "mianling_corrective_sk_mirror_method")
    if hasattr(Scene, "mianling_try_mirror_corrective_shapes"):
        delattr(Scene, "mianling_try_mirror_corrective_shapes")
    if hasattr(Scene, "mianling_use_corrective_shapes"):
        delattr(Scene, "mianling_use_corrective_shapes")
    if hasattr(Scene, "mianling_expression_list"):
        delattr(Scene, "mianling_expression_list")
    if hasattr(Scene, "mianling_expression_list_index"):
        delattr(Scene, "mianling_expression_list_index")
