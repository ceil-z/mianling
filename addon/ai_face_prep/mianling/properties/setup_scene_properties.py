# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty,
                       IntProperty, PointerProperty, StringProperty, FloatProperty)
from bpy.types import Object, PropertyGroup, Scene, Armature, Modifier, FCurve, ID


from ..core import mianling_utils as futils


class MianLingBakeModDrivers(PropertyGroup):
    data_path: StringProperty(name='数据路径', default='')
    is_muted: BoolProperty(name='静音', default=False)


class MianLingBakeModifiers(PropertyGroup):
    '''
    Collection of modifiers on faceit objects that can be baked to shape keys.
    Bakeable modifiers are:
    - ARMATURE
    - SURFACE_DEFORM
    - SHRINKWRAP
    '''
    name: StringProperty(
        name="Modifier Name",
    )
    type: StringProperty(
        name="Modifier Type",
    )
    is_mianling_modifier: BoolProperty()
    # obj_item: PointerProperty(
    #     name="Faceit Object",
    #     type=MianLingObjects,
    # )
    can_bake: BoolProperty(
        name="Can Bake",
        default=False,
        description="该修改器是否可以烘焙到形状键",
    )
    bake: BoolProperty(
        name='Bake',
        default=False,
        description='将此修改器烘焙为形状键。'
    )
    recreate: BoolProperty(
        name='Restore',
        description='如果找不到该修改器，则恢复该修改器',
        default=False,
    )
    mod_icon: StringProperty(
        name="Modifier Icon",
        default='MODIFIER',
    )
    index: IntProperty()
    # Modifier properties
    show_viewport: BoolProperty(
        name="Show"
    )
    show_render: BoolProperty(
        name="Show"
    )
    show_in_editmode: BoolProperty(
        name="Show"
    )
    show_on_cage: BoolProperty(
        name="Show"
    )
    show_expanded: BoolProperty(
        name="Show"
    )
    show_in_editmode: BoolProperty(
        name="Show"
    )
    show_in_editmode: BoolProperty(
        name="Show"
    )
    drivers: CollectionProperty(
        name="Drivers",
        type=MianLingBakeModDrivers
    )
    # is_active
    # use_apply_on_spline
    # is_override_data
    # SURFACE_DEFORM
    is_bound: BoolProperty()
    falloff: FloatProperty()
    invert_vertex_group: BoolProperty()
    strength: FloatProperty()
    target: PointerProperty(type=Object)
    use_sparse_bind: BoolProperty()
    vertex_group: StringProperty()
    # SHRINKWRAP
    auxilliary_target: PointerProperty(type=Object)
    cull_face: EnumProperty(
        items=(
            ('OFF', 'Off', 'Off'),
            ('FRONT', 'Front', 'Front'),
            ('BACK', 'Back', 'Back'),
        )
    )
    offset: FloatProperty()
    project_limit: FloatProperty()
    subsurf_levels: IntProperty()
    use_invert_cull: BoolProperty()
    use_negative_direction: BoolProperty()
    use_positive_direction: BoolProperty()
    use_project_x: BoolProperty()
    use_project_y: BoolProperty()
    use_project_z: BoolProperty()
    wrap_method: EnumProperty(
        items=(
            ('NEAREST_SURFACEPOINT', 'Nearest Surfacepoint', 'Nearest Surfacepoint'),
            ('PROJECT', 'Project', 'Project'),
            ('NEAREST_VERTEX', 'Nearest Vertex', 'Nearest Vertex'),
            ('TARGET_PROJECT', 'Target Project', 'Target Project'),
        )
    )
    wrap_mode: EnumProperty(
        items=(
            ('ON_SURFACE', 'On Surface', 'On Surface'),
            ('INSIDE', 'Inside', 'Inside'),
            ('OUTSIDE', 'Outside', 'Outside'),
            ('OUTSIDE_SURFACE', 'Outside Surface', 'Outside Surface'),
            ('ABOVE_SURFACE', 'Above Surface', 'Above Surface'),
        )
    )
    # ARMATURE
    object: PointerProperty(type=Object)
    use_bone_envelopes: BoolProperty()
    use_deform_preserve_volume: BoolProperty()
    use_multi_modifier: BoolProperty()
    use_vertex_groups: BoolProperty()
    # CORRECTIVE SMOOTH
    factor: FloatProperty()
    is_bind: BoolProperty()
    iterations: IntProperty()
    smooth_type: EnumProperty(
        items=(
            ('ORCO', 'Original Coordinates', 'Original Coordinates'),
            ('BIND', 'Bind Coordinates', 'Bind Coordinates'),
        )
    )
    scale: FloatProperty()
    smooth_type: EnumProperty(
        items=(
            ('SIMPLE', 'Simple', 'Simple'),
            ('LENGTH_WEIGHTED', 'Length Weight', 'Length Weight'),
        )
    )
    use_only_smooth: BoolProperty()
    use_pin_boundary: BoolProperty()
    # LATTICE
    # object
    # strength
    # SMOOTH
    # factor
    # iterations
    use_x: BoolProperty()
    use_y: BoolProperty()
    use_z: BoolProperty()
    # LAPLACIANSMOOTH
    # iterations
    lambda_border: FloatProperty()
    lambda_factor: FloatProperty()
    use_normalized: BoolProperty()
    use_volume_preserve: BoolProperty()
    # use_x
    # use_y
    # use_z
    # MESH_DEFORM
    precision: IntProperty()
    use_dynamic_bind: BoolProperty()
    # object
    # is_bound


def update_mod_index(self, context):
    '''Set the active modifier when the mianling_modifiers list index changes.'''
    face_item = self
    bpy.context.scene.mianling_face_index = bpy.context.scene.mianling_face_objects.find(face_item.name)
    obj = futils.get_object(face_item.name)
    if obj:
        mod = obj.modifiers[face_item.active_mod_index]
        if mod:
            obj.modifiers.active = mod
            # mod.show_expanded = True


class MianLingObjects(PropertyGroup):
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
    part: StringProperty(
        name='Facial Part',
        description='该对象代表的面部部分'
    )
    warnings: StringProperty(
        name='Warnigns',
        default=''
    )
    modifiers: CollectionProperty(
        name='Faceit Modifiers',
        type=MianLingBakeModifiers,
    )
    active_mod_index: IntProperty(
        name="Active Modifier Index",
        default=0,
        update=update_mod_index
    )

    def get_object(self):
        return futils.get_object(self.name)


class ML_PickerOptions(PropertyGroup):
    hide_assigned: BoolProperty(
        name='Hide Assigned',
        default=True,
        description='隐藏已分配给 Faceit 顶点组的所有顶点。'
    )
    pick_geometry: EnumProperty(
        name='Pick Geometry',
        items=(
            ('SURFACE', 'Surface', 'Assign based on connected vertices (Surfaces/Islands)'),
            ('OBJECT', 'Object', 'Assign the vertex group to the entire object'),
        ),
        default='SURFACE',
    )
    picking_group: StringProperty(
        name='Picking Group',
        description='当前正在拾取的顶点组',
        default='',
    )


def update_object_index(self, context):
    '''Set the active object when the mianling_objects list index changes.'''
    scene = self
    mianling_objects = scene.mianling_face_objects
    index = scene.mianling_face_index
    item = mianling_objects[index]
    object_name = item.name
    if context.active_object:
        if object_name != context.active_object.name or context.selected_objects != [context.active_object]:
            if context.active_object.hide_viewport is False:
                bpy.ops.object.mode_set(mode='OBJECT')
        else:
            return
    if futils.get_object(object_name):
        bpy.ops.mianling.select_facial_part('INVOKE_DEFAULT', object_name=object_name)
    else:
        scene.mianling_face_objects.remove(index)


def register():

    Scene.mianling_face_objects = CollectionProperty(
        type=MianLingObjects
    )
    Scene.mianling_subscribed = BoolProperty(
        name="Subscribed",
        default=False,
        description="msgbus是否订阅了活动对象"
    )
    Scene.mianling_face_index = IntProperty(
        default=0,
        update=update_object_index
    )

    Scene.mianling_show_warnings = BoolProperty(
        name='Show Warnings',
        default=False,
    )
    Scene.mianling_picker_options = PointerProperty(
        name='Picker Options',
        type=ML_PickerOptions
    )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_picker_options"):
        delattr(Scene, "mianling_picker_options")
    if hasattr(Scene, "mianling_show_warnings"):
        delattr(Scene, "mianling_show_warnings")
    if hasattr(Scene, "mianling_face_index"):
        delattr(Scene, "mianling_face_index")
    if hasattr(Scene, "mianling_subscribed"):
        delattr(Scene, "mianling_subscribed")
    if hasattr(Scene, "mianling_face_objects"):
        delattr(Scene, "mianling_face_objects")
