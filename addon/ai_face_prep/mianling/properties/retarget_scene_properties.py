# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty,
                       IntProperty, PointerProperty, StringProperty)
from bpy.types import PropertyGroup, Scene

from ..core.retarget_list_base import ML_FaceRegionsBase, RetargetShapesBase


class ML_RetargetShapes(RetargetShapesBase, PropertyGroup):

    name: StringProperty(
        name='ARKit Expression',
        description='ARKit 表达式名称（源形状）',
        options=set(),
    )

    display_name: StringProperty(
        name='ARKit Expression',
        description='ARKit 表达式显示名称（源形状）',
        options=set(),
    )


def update_retargeting_scheme(self, context):
    if context is None:
        return
    if self.mianling_arkit_retarget_shapes:
        bpy.ops.mianling.change_retargeting_name_scheme()


def update_retarget_index(self, context):
    if context is None:
        return
    active_shape_item = None
    if self.mianling_display_retarget_list == 'ARKIT':
        if self.mianling_arkit_retarget_shapes:
            active_shape_item = self.mianling_arkit_retarget_shapes[self.mianling_arkit_retarget_shapes_index]
    else:
        if self.mianling_a2f_retarget_shapes:
            active_shape_item = self.mianling_a2f_retarget_shapes[self.mianling_a2f_retarget_shapes_index]

    if active_shape_item:
        shape_name = active_shape_item.name
        bpy.ops.mianling.set_active_shape_key_index(
            'EXEC_DEFAULT',
            shape_name=shape_name,
            get_active_target_shapes=True,
            amplify=active_shape_item.amplify,
        )


def register():
    ############## Retargeting Shapes ##################

    Scene.mianling_arkit_retarget_shapes = CollectionProperty(
        name='ARKIT Target Expressions',
        type=ML_RetargetShapes,
    )

    Scene.mianling_arkit_retarget_shapes_index = IntProperty(
        name='Expression Index',
        default=0,
        update=update_retarget_index,
        options=set(),
    )
    Scene.mianling_a2f_retarget_shapes = CollectionProperty(
        name='Audio2Face Target Expressions',
        type=ML_RetargetShapes,
    )
    Scene.mianling_a2f_retarget_shapes_index = IntProperty(
        name='Expression Index',
        default=0,
        update=update_retarget_index,
        options=set(),
    )

    Scene.mianling_face_regions = PointerProperty(
        name='Face Regions',
        type=ML_FaceRegionsBase,
    )
    Scene.mianling_display_retarget_list = EnumProperty(
        items=(
            ('ARKIT', 'ARKit', 'ARKit Native'),
            ('A2F', 'Audio2Face', 'Nvidia Audio2Face'),
        ),
        default='ARKIT',
    )
    Scene.mianling_retargeting_naming_scheme = EnumProperty(
        items=(
            ('ARKIT', 'ARKit Native', 'ARKit Native'),
            ('FACECAP', 'FaceCap', 'bannaflak FaceCap'),
        ),
        default='ARKIT',
        update=update_retargeting_scheme,
    )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_retargeting_naming_scheme"):
        delattr(Scene, "mianling_retargeting_naming_scheme")
    if hasattr(Scene, "mianling_display_retarget_list"):
        delattr(Scene, "mianling_display_retarget_list")
    if hasattr(Scene, "mianling_face_regions"):
        delattr(Scene, "mianling_face_regions")
    if hasattr(Scene, "mianling_a2f_retarget_shapes_index"):
        delattr(Scene, "mianling_a2f_retarget_shapes_index")
    if hasattr(Scene, "mianling_a2f_retarget_shapes"):
        delattr(Scene, "mianling_a2f_retarget_shapes")
    if hasattr(Scene, "mianling_arkit_retarget_shapes_index"):
        delattr(Scene, "mianling_arkit_retarget_shapes_index")
    if hasattr(Scene, "mianling_arkit_retarget_shapes"):
        delattr(Scene, "mianling_arkit_retarget_shapes")
