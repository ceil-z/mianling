# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
import bpy
from bpy.props import (PointerProperty, StringProperty, BoolProperty,
                       EnumProperty, FloatVectorProperty, CollectionProperty)
from bpy.types import Bone, Object, Scene, Armature
from mathutils import Vector


from ..rigging.pivot_manager import PivotManager, copy_pivot_from_bone, get_eye_pivot_from_landmarks
from ..core.vgroup_utils import get_vertex_groups_from_objects
from ..core.modifier_utils import populate_bake_modifier_items
from ..core.mianling_utils import get_rig_type, is_mianling_original_armature, get_mianling_objects_list
from ..core.mianling_data import MIANLING_CTRL_BONES


def mianling_armature_poll(self, obj):
    '''Return True if the object is a valid faceit rig (armature).'''
    from ...core.coexistence import is_external_faceit_object
    if obj.type == 'ARMATURE' and obj.name in self.objects and not is_external_faceit_object(obj):
        return True


def update_mianling_armature(self, context):
    if self.mianling_armature is not None:
        self.mianling_armature_missing = False
        rig_type = get_rig_type(self.mianling_armature)
        self.mianling_armature_type = rig_type
        rig = self.mianling_armature
        if not rig.data.mianling_control_bones:
            # Populate the control bones list
            ctrl_bone_names = []
            if rig_type in ('RIGIFY', 'RIGIFY_NEW'):
                # ctrl_bone_names = MIANLING_CTRL_BONES
                # Even better would be to get the control bones from the collection / layers
                # The faceit rig should be adapted to match the rigify layers / collections
                # Get the first three layers
                if bpy.app.version < (4, 0, 0):
                    ctrl_bone_names = [b.name for b in rig.data.bones if any(b.layers[:3])]
                else:
                    colls = rig.data.collections[:3]
                    for b in rig.data.bones:
                        if any(coll in colls for coll in b.collections):
                            ctrl_bone_names.append(b.name)
                # elif rig_type == 'RIGIFY_NEW':
                #     ctrl_bone_names = MIANLING_CTRL_BONES
            else:
                # ANY type needs to be populated manually
                pass
            for b in rig.data.bones:
                if b.name in ctrl_bone_names:
                    ctrl_bone = rig.data.mianling_control_bones.add()
                    ctrl_bone.name = b.name


def body_armature_poll(self, obj):
    '''Return True if the object is a valid body rig (armature).'''
    from ...core.coexistence import is_external_faceit_object
    if obj.type == 'ARMATURE' and obj.name in self.objects and not is_external_faceit_object(obj):
        if not is_mianling_original_armature(obj):
            return True


def update_body_armature(self, context):
    rig = self.mianling_body_armature
    self.mianling_use_existing_armature = False
    if rig is None:
        return
    if get_rig_type(rig) in ('RIGIFY', 'RIGIFY_NEW'):
        self.mianling_use_existing_armature = True
    # try to find head bone name
    for b in rig.data.bones:
        if b.use_deform:
            b_name = b.name.lower()
            if "head" in b_name:
                self.mianling_body_armature_head_bone = b.name
                break


def update_use_existing_armature(self, context):
    if self.mianling_use_existing_armature:
        if not self.mianling_armature:
            self.mianling_armature = self.mianling_body_armature
        self.mianling_show_warnings = False
        objects = get_mianling_objects_list()
        # clear bake modifiers
        for obj_item in context.scene.mianling_face_objects:
            obj_item.modifiers.clear()
        populate_bake_modifier_items(objects)
    else:
        if self.mianling_armature == self.mianling_body_armature:
            self.mianling_armature = None


def update_eye_bone_pivots(self, context):
    rig = self.mianling_pivot_ref_armature
    if not rig:
        return
    # Find the eye bones
    left_eye_bones = []
    right_eye_bones = []
    for b in rig.data.bones:
        if not b.use_deform:
            continue
        b_name = b.name.lower()
        if "eye" in b_name:
            if "left" in b_name or b_name.endswith("_l") or b_name.endswith(".l") or "_l_" in b_name:
                left_eye_bones.append(b.name)
            elif "right" in b_name or b_name.endswith("_r") or b_name.endswith(".r") or "_r_" in b_name:
                right_eye_bones.append(b.name)
    if left_eye_bones and right_eye_bones:
        self.mianling_eye_pivot_bone_L = min(left_eye_bones, key=len)
        self.mianling_eye_pivot_bone_R = min(right_eye_bones, key=len)
        update_eye_pivot_from_bone(self, context)


def update_eye_pivot_from_bone(self, context):
    if self.mianling_eye_pivot_bone_L:
        self.mianling_eye_pivot_point_L = copy_pivot_from_bone(
            self.mianling_pivot_ref_armature, self.mianling_eye_pivot_bone_L)
    else:
        self.mianling_eye_pivot_point_L = get_eye_pivot_from_landmarks(context)
    if self.mianling_eye_pivot_bone_R:
        self.mianling_eye_pivot_point_R = copy_pivot_from_bone(
            self.mianling_pivot_ref_armature, self.mianling_eye_pivot_bone_R)
    else:
        self.mianling_eye_pivot_point_R = get_eye_pivot_from_landmarks(context)


def update_eye_pivot_options(self, context):
    pass


def update_pivot_geo_type(self, context):
    if self.mianling_eye_geometry_type == 'SPHERE':
        update_right_pivot_from_vertex_group(self, context)
        update_left_pivot_from_vertex_group(self, context)
    else:
        if not self.mianling_pivot_ref_armature:
            self.mianling_pivot_ref_armature = self.mianling_body_armature
        update_eye_pivot_from_bone(self, context)


def update_left_pivot_from_vertex_group(self, context):
    if self.mianling_eye_pivot_group_L:
        self.mianling_eye_pivot_point_L = PivotManager.get_eye_pivot_from_vertex_group(
            context,
            vgroup_name=self.mianling_eye_pivot_group_L)


def update_right_pivot_from_vertex_group(self, context):
    if self.mianling_eye_pivot_group_R:
        self.mianling_eye_pivot_point_R = PivotManager.get_eye_pivot_from_vertex_group(
            context,
            vgroup_name=self.mianling_eye_pivot_group_R)


def update_pivot_placement_method(self, context):
    if self.mianling_eye_pivot_placement == 'AUTO':
        if self.mianling_eye_geometry_type == 'SPHERE':
            update_right_pivot_from_vertex_group(self, context)
            update_left_pivot_from_vertex_group(self, context)
        else:
            update_eye_pivot_from_bone(self, context)
    # if self.mianling_eye_pivot_placement == 'MANUAL':


def update_draw_pivots(self, context):
    if self.mianling_draw_pivot_locators:
        PivotManager.start_drawing(context)


def get_enum_vgroups(self, context):
    global vg_items
    vg_items = []
    vgroups = get_vertex_groups_from_objects()
    # for a in get_all_shape_key_actions():
    for vg in vgroups:
        vg_items.append((vg,) * 3)

    if not vg_items:
        vg_items.append(("None", "None", "None"))

    return vg_items


class MianLingBones(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="骨骼名称")


def register():
    Scene.mianling_armature = PointerProperty(
        name='Faceit Armature',
        description='用于装订和烘烤操作器的电枢。需要是 Rigify 布局。',
        type=Object,
        poll=mianling_armature_poll,
        update=update_mianling_armature,
    )
    Scene.mianling_armature_type = EnumProperty(
        name='Armature Type',
        items=(
            ('RIGIFY', 'Rigify', 'The armature is a Rigify face rig.'),
            ('RIGIFY_NEW', 'Rigify New', 'The armature is a Rigify face rig (3.6+).'),
            ('ANY', 'Any', 'The armature is a custom rig or currently not supported.'),
        ),
        default='RIGIFY',
    )
    Armature.mianling_control_bones = CollectionProperty(
        name='Pose Bones',
        type=MianLingBones,
    )
    Scene.mianling_armature_missing = BoolProperty(
        name='Missing Armature',
        description='电枢缺失。你是故意删掉的吗？',
    )
    Scene.mianling_body_armature = PointerProperty(
        name='Existing Rig',
        type=Object,
        poll=body_armature_poll,
        update=update_body_armature
    )
    Scene.mianling_body_armature_head_bone = StringProperty(
        name='Bone',
        default='',
    )
    Scene.mianling_use_existing_armature = BoolProperty(
        name='Use Existing Face Rig', default=False,
        description='使用角色现有的面部装备来创建面部表情。预制表情包仅适用于 Rigify 面部装备。',
        update=update_use_existing_armature)
    Scene.mianling_pivot_manager_initialized = BoolProperty(
        name='Pivot Manager Initialized',
        default=False,
    )
    Scene.mianling_eye_pivot_placement = EnumProperty(
        name='Eye Pivot Placement Method',
        items=[('AUTO', 'Auto Find',
                'The pivot locator will be placed automatically, based on assigned vertex groups or existing eye bones.'),
               ('MANUAL', 'Manual', 'The pivot locator will be placed manually, using empties.'), ],
        default='AUTO', update=update_pivot_placement_method,)
    Scene.mianling_eye_geometry_type = EnumProperty(
        name='Geometry Type',
        items=[
            ('SPHERE', 'Spherical', 'The eye geometry is a  sphere or half sphere.'),
            ('FLAT', 'Flat', 'The eye geometry is flat. Typical in anime characters.'),
        ],
        default=0,
        update=update_pivot_geo_type,
    )
    Scene.mianling_pivot_vertex_auto_snap = BoolProperty(
        name='Auto Snap',
        default=True,
        description='启用后，捕捉设置将在选择枢轴顶点时自动禁用，并在选择其他顶点时重新启用。目前此设置不尊重用户偏好。',
    )
    Scene.mianling_draw_pivot_locators = BoolProperty(
        name='Draw Pivot Locators',
        default=True,
        description='在视口中绘制枢轴定位器。',
        update=update_draw_pivots
    )
    Scene.mianling_pivot_ref_armature = PointerProperty(
        name='Pivot Reference Armature',
        type=Object,
        poll=mianling_armature_poll,
        update=update_eye_bone_pivots
    )
    Scene.mianling_eye_pivot_group_L = StringProperty(
        name='Left Eye Geometry',
        update=update_left_pivot_from_vertex_group
    )
    Scene.mianling_eye_pivot_group_R = StringProperty(
        name='Left Eye Geometry',
        update=update_right_pivot_from_vertex_group
    )
    Scene.mianling_eye_pivot_point_L = FloatVectorProperty(
        name='Eye Pivot Point Left',
        default=(0, 0, 0),
        subtype='XYZ',
        size=3,
        update=update_eye_pivot_options,
    )
    Scene.mianling_eye_pivot_point_R = FloatVectorProperty(
        name='Eye Pivot Point Right',
        default=(0, 0, 0),
        subtype='XYZ',
        size=3,
        update=update_eye_pivot_options,
    )
    Scene.mianling_eye_manual_pivot_point_L = FloatVectorProperty(
        name='Eye Pivot Point Left',
        default=(0, 0, 0),
        subtype='XYZ',
        size=3,
        update=update_eye_pivot_options,
    )
    Scene.mianling_eye_manual_pivot_point_R = FloatVectorProperty(
        name='Eye Pivot Point Right',
        default=(0, 0, 0),
        subtype='XYZ',
        size=3,
        update=update_eye_pivot_options,
    )
    Scene.mianling_eye_pivot_bone_L = StringProperty(
        name="Left Eye Bone",
        description="动漫人物的左眼骨。",
        default="",
        update=update_eye_pivot_from_bone,
    )
    Scene.mianling_eye_pivot_bone_R = StringProperty(
        name="Right Eye Bone",
        description="动漫人物的右眼骨。",
        default="",
        update=update_eye_pivot_from_bone,
    )
    Scene.mianling_jaw_pivot = FloatVectorProperty(
        name='Jaw Pivot',
        default=(0, 0, 0),
        subtype='XYZ',
        size=3,
    )
    Scene.mianling_use_jaw_pivot = BoolProperty(
        name='Use Jaw Pivot',
        default=False,
    )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_use_jaw_pivot"):
        delattr(Scene, "mianling_use_jaw_pivot")
    if hasattr(Scene, "mianling_jaw_pivot"):
        delattr(Scene, "mianling_jaw_pivot")
    if hasattr(Scene, "mianling_eye_pivot_bone_R"):
        delattr(Scene, "mianling_eye_pivot_bone_R")
    if hasattr(Scene, "mianling_eye_pivot_bone_L"):
        delattr(Scene, "mianling_eye_pivot_bone_L")
    if hasattr(Scene, "mianling_eye_manual_pivot_point_R"):
        delattr(Scene, "mianling_eye_manual_pivot_point_R")
    if hasattr(Scene, "mianling_eye_manual_pivot_point_L"):
        delattr(Scene, "mianling_eye_manual_pivot_point_L")
    if hasattr(Scene, "mianling_eye_pivot_point_R"):
        delattr(Scene, "mianling_eye_pivot_point_R")
    if hasattr(Scene, "mianling_eye_pivot_point_L"):
        delattr(Scene, "mianling_eye_pivot_point_L")
    if hasattr(Scene, "mianling_eye_pivot_group_R"):
        delattr(Scene, "mianling_eye_pivot_group_R")
    if hasattr(Scene, "mianling_eye_pivot_group_L"):
        delattr(Scene, "mianling_eye_pivot_group_L")
    if hasattr(Scene, "mianling_pivot_ref_armature"):
        delattr(Scene, "mianling_pivot_ref_armature")
    if hasattr(Scene, "mianling_draw_pivot_locators"):
        delattr(Scene, "mianling_draw_pivot_locators")
    if hasattr(Scene, "mianling_pivot_vertex_auto_snap"):
        delattr(Scene, "mianling_pivot_vertex_auto_snap")
    if hasattr(Scene, "mianling_eye_geometry_type"):
        delattr(Scene, "mianling_eye_geometry_type")
    if hasattr(Scene, "mianling_eye_pivot_placement"):
        delattr(Scene, "mianling_eye_pivot_placement")
    if hasattr(Scene, "mianling_pivot_manager_initialized"):
        delattr(Scene, "mianling_pivot_manager_initialized")
    if hasattr(Scene, "mianling_use_existing_armature"):
        delattr(Scene, "mianling_use_existing_armature")
    if hasattr(Scene, "mianling_body_armature_head_bone"):
        delattr(Scene, "mianling_body_armature_head_bone")
    if hasattr(Scene, "mianling_body_armature"):
        delattr(Scene, "mianling_body_armature")
    if hasattr(Scene, "mianling_armature_missing"):
        delattr(Scene, "mianling_armature_missing")
    if hasattr(Armature, "mianling_control_bones"):
        delattr(Armature, "mianling_control_bones")
    if hasattr(Scene, "mianling_armature_type"):
        delattr(Scene, "mianling_armature_type")
    if hasattr(Scene, "mianling_armature"):
        delattr(Scene, "mianling_armature")
