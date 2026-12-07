# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
# Modified 2026-12-06: MianLing GPL compatibility fork; see FORK_NOTICE.md.
import bpy
from bpy.props import BoolProperty
from bpy.types import Panel, UI_UL_list
from mathutils import Vector

from .ui import MIANLING_PT_Base
from .. import ADDON_PACKAGE as base_package
from ..core.retarget_list_utils import get_index_of_parent_collection_item
from ..core.mianling_utils import get_mianling_armature
from ..panels.draw_utils import draw_text_block


class MIANLING_PT_BaseBake(MIANLING_PT_Base):
    UI_TABS = ('BAKE',)


def draw_bake_modifier_list(layout, context):
    '''Draw the bake object and modifier lists'''
    scene = context.scene
    col = layout.column(align=True)
    row = col.row()
    if scene.mianling_face_objects:
        row = col.row()
        active_item = scene.mianling_face_objects[scene.mianling_face_index]
        obj = active_item.get_object()
        found_mods = obj.modifiers
        # split = layout.split(factor=0.5)
        row.label(text="对象")
        row.label(text="烘焙调节剂")
        row = col.row(align=True)
        split = row.split()
        split.template_list('ML_FACE_OBJECTS_MODIFIERS_UL_list', '', scene,
                            'mianling_face_objects', scene, 'mianling_face_index')

        split.template_list('ML_BAKE_MODIFIERS_UL_list', '', active_item,
                            'modifiers', active_item, 'active_mod_index')
        if found_mods:
            col_ul = row.column(align=True)
            col_ul.operator('mianling.move_bake_modifier', text='', icon='TRIA_UP').direction = 'UP'
            col_ul.operator('mianling.move_bake_modifier', text='', icon='TRIA_DOWN').direction = 'DOWN'


class MIANLING_PT_BakeExpressions(MIANLING_PT_BaseBake, Panel):
    bl_label = '烘焙形态键'
    bl_options = set()
    bl_idname = 'MIANLING_PT_BakeExpressions'
    weblink = "https://faceit-doc.readthedocs.io/en/latest/bake/"

    @classmethod
    def poll(cls, context):
        return super().poll(context)

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.use_property_split = True
        col.use_property_decorate = False
        # row = col.row()
        # row.label(text='Bake and Finalize')
        # draw_utils.draw_web_link(row, 'https://faceit-doc.readthedocs.io/en/latest/bake/')
        if context.scene.mianling_shapes_generated:
            row = col.row()
            row.label(text="返回")
            row = col.row(align=True)
            row.operator('mianling.back_to_rigging', icon='BACK')
        else:
            draw_bake_modifier_list(col, context)
            col.separator(factor=1.0)
            row = col.row(align=True)
            row.operator('mianling.generate_shapekeys', icon='USER')
        col.separator(factor=2)


class MIANLING_PT_ShapeKeyUtils(MIANLING_PT_BaseBake, Panel):
    bl_label = '形态键工具'
    bl_idname = 'MIANLING_PT_ShapeKeyUtils'
    mianling_predecessor = 'MIANLING_PT_RigUtils'
    weblink = "https://faceit-doc.readthedocs.io/en/latest/utils/#shape-key-utils"

    @classmethod
    def poll(cls, context):
        return super().poll(context)

    def draw(self, context):

        layout = self.layout
        scene = context.scene
        col = layout.column()
        row = col.row(align=True)
        row.prop(context.preferences.addons[base_package].preferences, 'dynamic_shape_key_ranges', icon='SHAPEKEY_DATA')

        if not context.preferences.addons[base_package].preferences.dynamic_shape_key_ranges:
            row = col.row(align=True)
            row.label(text='设置形状键滑块范围')

            row = col.row()
            sub = row.column(align=True)
            # sk_options = scene.mianling_shape_key_options
            sub.prop(scene, 'mianling_shape_key_slider_min', text='最小范围')
            sub.prop(scene, 'mianling_shape_key_slider_max', text='麦克斯')

            row = col.row(align=True)
            row.operator('mianling.set_shape_key_range')


class MIANLING_PT_RigUtils(MIANLING_PT_BaseBake, Panel):
    bl_label = '骨架工具'
    bl_idname = 'MIANLING_PT_RigUtils'
    mianling_predecessor = 'MIANLING_PT_BakeExpressions'
    weblink = "https://faceit-doc.readthedocs.io/en/latest/utils/#rig-utils"

    @classmethod
    def poll(cls, context):
        if super().poll(context):  # and context.scene.mianling_armature
            return not context.scene.mianling_use_existing_armature

    def draw(self, context):
        layout = self.layout
        col = layout.column()
        scene = context.scene
        row = col.row()
        row.prop(scene, 'mianling_armature')
        rig = get_mianling_armature(force_original=True)
        if rig:
            row = col.row(align=True)
            row.operator('mianling.unhide_rig', icon='HIDE_ON')
            row = col.row(align=True)
            row.operator('mianling.reconnect_rig', icon='LINKED')
            body_rig = scene.mianling_body_armature
            if rig is not body_rig:
                col = col.box()
                row = col.row(align=False)
                row.label(text='连接到身体骨架')
                row = col.row(align=True)
                row.prop(scene, 'mianling_body_armature', text="身体装备")
                if body_rig:
                    if body_rig.scale != Vector((1,) * 3):
                        draw_text_block(
                            context,
                            layout=col,
                            text=f"Apply the scale on {body_rig.name} before joining!",
                            heading='WARNING'
                        )
                    row = col.row(align=True)
                    row.prop_search(scene, 'mianling_body_armature_head_bone',
                                    body_rig.data, 'bones', text='骨头')
                row = col.row(align=True)
                row.operator('mianling.join_with_body_armature')


class MIANLING_PT_Other(MIANLING_PT_BaseBake, Panel):
    bl_label = '其他工具'
    bl_idname = 'MIANLING_PT_Other'
    mianling_predecessor = 'MIANLING_PT_ShapeKeyUtils'
    weblink = "https://faceit-doc.readthedocs.io/en/latest/utils/#other"

    @classmethod
    def poll(cls, context):
        return super().poll(context)

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        if context.object:
            row = col.row(align=True)
            row.label(text='应用修饰符')

            row = col.row(align=True)
            row.operator('mianling.apply_modifier_object_with_shape_keys', icon='SHAPEKEY_DATA')
            row = col.row(align=True)
            row.label(text='应用形状键')
            row = col.row(align=True)
            row.operator('mianling.apply_shape_keys_to_mesh', icon='SHAPEKEY_DATA').obj_name = context.object.name


class ML_FACE_OBJECTS_MODIFIERS_UL_list(bpy.types.UIList):

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            row = layout.row(align=True)
            row.label(text=item.name, icon='OUTLINER_OB_MESH')
            # row.operator("mianling.draw_bake_modifiers", text="modifiers",
            #              emboss=True, icon='DOWNARROW_HLT').obj_name = item.name
        else:
            layout.alignment = 'CENTER'
            layout.label(text='',)


class ML_BAKE_MODIFIERS_UL_list(bpy.types.UIList):
    filter_bake_only: BoolProperty(
        name='Bake Only',
        default=False,
        description='仅显示可以烘焙到形状键的修改器。'
    )

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):

        if self.layout_type in {'DEFAULT', 'COMPACT'}:

            layout.use_property_split = True
            layout.use_property_decorate = False

            row = layout.row(align=True)
            row.prop(item, 'name', text='', emboss=False, icon=item.mod_icon)
            if item.can_bake is False:
                row.enabled = False

            row = layout.row(align=True)
            # if item.type in BAKE_MOD_TYPES:
            obj_item = context.scene.mianling_face_objects[get_index_of_parent_collection_item(item)]
            obj = obj_item.get_object()
            if obj:
                mod = obj.modifiers.get(item.name)
                if mod:
                    row.prop(mod, 'show_viewport', text='', icon='RESTRICT_VIEW_ON')

            if item.can_bake:
                row.prop(item, 'bake', text='', icon='CHECKBOX_HLT' if item.bake else 'CHECKBOX_DEHLT')
            else:
                row.label(text='', icon='BLANK1')

    def draw_filter(self, context, layout):
        col = layout.column(align=True)
        col.use_property_split = True
        col.use_property_decorate = True
        row = col.row(align=True)
        row.prop(self, 'filter_bake_only', text='隐藏无效', icon='FILTER')

    def filter_mod_items(self, bitflag, items, flags=None):
        ''' Filter mods and return true for bake only'''
        if not self.filter_bake_only or not items:
            return flags or []
        if not flags:
            flags = [0] * len(items)
        for i, item in enumerate(items):
            if item.can_bake:
                flags[i] |= bitflag
        return flags

    def filter_items(self, context, data, propname):
        ''' Filter and order items in a list '''
        items = getattr(data, "modifiers")
        filtered = []
        ordered = []
        filtered = self.filter_mod_items(self.bitflag_filter_item, items)
        return filtered, ordered
