# Modified 2026-12-06: MianLing GPL compatibility fork; see FORK_NOTICE.md.

import bpy
from bpy.types import Context, UILayout, Action
from bpy.props import EnumProperty
from ..animate.anim_utils import find_slot_by_handle

from ..properties.fbx_retarget_scene_properties import ML_FBX_Retargeting
from .ui import MIANLING_PT_Base

from ..core.retarget_list_base import (DrawTargetShapesListBase,
                                       TargetShapesListBase)
from ..core.retarget_list_utils import get_index_of_collection_item



def get_slot_items(self, context):
    """
    Get the items for the slot selector.
    """
    action:Action = context.scene.mianling_retarget_fbx_mapping.source_action
    if not action:
        return []
    list = []
    for slot in action.slots:
        if slot.target_id_type == self.target_id_type:
            list.append((str(slot.handle), slot.name_display, slot.identifier))
    return list


class MIANLING_OT_SelectSourceSlot(bpy.types.Operator):
    bl_idname = "mianling.select_source_slot"
    bl_label = "选择源插槽"
    bl_description = "选择操作的槽位"
    bl_options = {'REGISTER', 'UNDO'}

    target_id_type: EnumProperty(
        items=[('ACTION', 'ACTION', 'ACTION'),
               ('ARMATURE', 'ARMATURE', 'ARMATURE'),
               ('BRUSH', 'BRUSH', 'BRUSH'),
               ('CACHEFILE', 'CACHEFILE', 'CACHEFILE'),
               ('CAMERA', 'CAMERA', 'CAMERA'),
               ('COLLECTION', 'COLLECTION', 'COLLECTION'),
               ('CURVE', 'CURVE', 'CURVE'),
               ('CURVES', 'CURVES', 'CURVES'),
               ('FONT', 'FONT', 'FONT'),
               ('GREASEPENCIL', 'GREASEPENCIL', 'GREASEPENCIL'),
               ('GREASEPENCIL_V3', 'GREASEPENCIL_V3', 'GREASEPENCIL_V3'),
               ('IMAGE', 'IMAGE', 'IMAGE'),
               ('KEY', 'KEY', 'KEY'),
               ('LATTICE', 'LATTICE', 'LATTICE'),
               ('LIBRARY', 'LIBRARY', 'LIBRARY'),
               ('LIGHT', 'LIGHT', 'LIGHT'),
               ('LIGHT_PROBE', 'LIGHT_PROBE', 'LIGHT_PROBE'),
               ('LINESTYLE', 'LINESTYLE', 'LINESTYLE'),
               ('MASK', 'MASK', 'MASK'),
               ('MATERIAL', 'MATERIAL', 'MATERIAL'),
               ('MESH', 'MESH', 'MESH'),
               ('META', 'META', 'META'),
               ('MOVIECLIP', 'MOVIECLIP', 'MOVIECLIP'),
               ('NODETREE', 'NODETREE', 'NODETREE'),
               ('OBJECT', 'OBJECT', 'OBJECT'),
               ('PAINTCURVE', 'PAINTCURVE', 'PAINTCURVE'),
               ('PALETTE', 'PALETTE', 'PALETTE'),
               ('PARTICLE', 'PARTICLE', 'PARTICLE'),
               ('POINTCLOUD', 'POINTCLOUD', 'POINTCLOUD'),
               ('SCENE', 'SCENE', 'SCENE'),
               ('SCREEN', 'SCREEN', 'SCREEN'),
               ('SOUND', 'SOUND', 'SOUND'),
               ('SPEAKER', 'SPEAKER', 'SPEAKER'),
               ('TEXT', 'TEXT', 'TEXT'),
               ('TEXTURE', 'TEXTURE', 'TEXTURE'),
               ('VOLUME', 'VOLUME', 'VOLUME'),
               ('WINDOWMANAGER', 'WINDOWMANAGER', 'WINDOWMANAGER'),
               ('WORKSPACE', 'WORKSPACE', 'WORKSPACE'),
               ('WORLD', 'WORLD', 'WORLD'),
               ('UNSPECIFIED', 'UNSPECIFIED', 'UNSPECIFIED'),
               ],
        name="Target ID Type",
        description="目标ID的类型",
        default='KEY',
    )  # type: ignore
    slot_handle: EnumProperty(
        items=get_slot_items,
        name="Slot",
        description="选择操作的槽位",
    )

    def execute(self, context):
        action = context.scene.mianling_retarget_fbx_mapping.source_action
        if not action:
            return {'CANCELLED'}
        print(int(self.slot_handle))
        context.scene.mianling_retarget_fbx_mapping.source_slot_handle = int(self.slot_handle)
        return {'FINISHED'}


class MIANLING_OT_UnlinkSourceSlot(bpy.types.Operator):
    '''Unlink the shape key action slot'''
    bl_idname = "mianling.unlink_source_slot"
    bl_label = "取消链接源插槽"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.scene.mianling_retarget_fbx_mapping.source_action

    def execute(self, context):
        context.scene.mianling_retarget_fbx_mapping.source_slot_handle = 0
        return {'FINISHED'}


def draw_source_action(layout: UILayout, context: Context, split=True, fbx_props:ML_FBX_Retargeting=None):
    """
    Draw the mocap shapes action layout and slot selector.
    """
    if split:
        row = layout.row(align=True)
        sub = row.split(factor=0.4, align=True)
        sub.alignment = 'RIGHT'
        sub.label(text="源行动")
    else:
        sub = layout
    col = sub.column(align=True)
    row = col.row(align=True)
    row.prop_search(fbx_props, 'source_action', bpy.data, "actions",
                    icon="ACTION", text="")
    if bpy.app.version >= (4, 4, 0):
        action = fbx_props.source_action
        if not action:
            return
        row = col.row(align=True)
        slot_handle = fbx_props.source_slot_handle
        slot = find_slot_by_handle(action, slot_handle)
        row.operator_menu_enum("mianling.select_source_slot", property="slot_handle", text="", icon='ACTION_SLOT',)
        if slot:
            row.prop(slot, "name_display", text="")
            # row.operator("mianling.new_mocap_action_slot", text="", icon='DUPLICATE')
            row.operator("mianling.unlink_source_slot", text="", icon='X')
        else:
            row.label(text="未选择有效的插槽")
        #     row.operator("mianling.new_mocap_action_slot", text="New", icon='ADD')

class MIANLING_PT_RetargetFBX(MIANLING_PT_Base, bpy.types.Panel):
    bl_label = '形态键重定向（FBX）'
    bl_idname = 'MIANLING_PT_RetargetFBX'
    # bl_options = set()
    mianling_predecessor = 'MIANLING_PT_MocapLive'
    weblink = "https://faceit-doc.readthedocs.io/en/latest/fbx_retargeting/"
    UI_TABS = ('MOCAP',)

    @classmethod
    def poll(cls, context):
        return super().poll(context)

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        col = layout.column(align=True)

        retarget_fbx_props = scene.mianling_retarget_fbx_mapping

        # box_retarget_fbx = layout.box()
        # row = box_retarget_fbx.row()
        # draw_utils.draw_web_link(row, 'https://faceit-doc.readthedocs.io/en/latest/fbx_retargeting/')

        # if retarget_fbx_props.expand_ui:
        row = col.row()
        draw_source_action(row, context, split=True, fbx_props=retarget_fbx_props)
        # row.prop_search(retarget_fbx_props, 'source_action', bpy.data, "actions",
        #                 icon="ACTION")  # Search Bar with picker
        
        row = col.row()
        row.label(text='目标')
        row = col.row()
        row.prop(retarget_fbx_props, 'mapping_target', expand=True)
        if retarget_fbx_props.mapping_target == 'TARGET':
            row = col.row()
            row.prop_search(retarget_fbx_props, 'target_obj', context.scene, "objects",
                            icon="OUTLINER_OB_MESH")  # Search Bar with picker

        row = col.row()
        row.label(text='初始化')

        row = col.row(align=True)
        row.operator('mianling.init_fbx_retargeting', icon='FILE_REFRESH')

        if retarget_fbx_props.mapping_list:

            row.operator('mianling.init_fbx_retargeting', text='Reset', icon='LOOP_BACK').empty = True

            row = col.row()
            row.label(text='重新定位')
            row = col.row()
            row.operator('mianling.retarget_fbx_action', text='重新定位行动', icon='ACTION')

            # col.separator()
            row = col.row()
            row.label(text='来源')
            row.label(text='目标')
            if retarget_fbx_props.mapping_list:
                col.template_list('MIANLING_UL_FBXRetargetList', '', retarget_fbx_props,
                                  'mapping_list', retarget_fbx_props, 'mapping_list_index')


class MIANLING_UL_FbxTargetShapesList(TargetShapesListBase, bpy.types.UIList):

    # the edit target shapes operator
    edit_target_shapes_operator = 'mianling.edit_fbx_target_shape'
    # the edit target shapes operator
    remove_target_shapes_operator = 'mianling.remove_fbx_target_shape'


class MIANLING_OT_DrawFBXTargetShapesList(DrawTargetShapesListBase, bpy.types.Operator):
    bl_idname = 'mianling.draw_fbx_target_shapes_list'

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.scene.mianling_retarget_fbx_mapping.mapping_list

    edit_target_shapes_operator = 'mianling.edit_fbx_target_shape'
    target_shapes_list = 'MIANLING_UL_FbxTargetShapesList'
    use_display_name = False

    @staticmethod
    def get_retarget_shapes():
        return bpy.context.scene.mianling_retarget_fbx_mapping.mapping_list


class MIANLING_UL_FBXRetargetList(bpy.types.UIList):
    show_use_animation = True
    # the edit target shapes operator
    edit_target_shapes_operator = 'mianling.edit_fbx_target_shape'
    # the clear target shapes operator
    clear_target_shapes_operator = 'mianling.clear_fbx_target_shapes'

    draw_target_shapes_operator = 'mianling.draw_fbx_target_shapes_list'

    def draw_alert(self, item):
        ''' if return statement is true the row is red. '''
        return False
        # sk_names = get_shape_key_names_from_objects()
        # return any([item.name not in sk_names for item in item.target_shapes])

    def draw_active(self, item):
        ''' If the return statement is false the row is drawn deactivated '''
        return bool(item.use_animation and item.target_shapes)

    def get_display_text_target_shapes(self, item):
        display_text = '---'
        if item.target_shapes:
            display_text = ', '.join([t.name for t in item.target_shapes])
        return display_text

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):

        self.use_filter_show = True

        if self.layout_type in {'DEFAULT', 'COMPACT'}:

            row = layout.row(align=True)

            first_col = row.row(align=True)

            if self.show_use_animation:

                if item.use_animation is True:
                    icon = 'CHECKBOX_HLT'
                else:
                    icon = 'CHECKBOX_DEHLT'

                first_col.prop(item, 'use_animation', text='', expand=False, icon=icon)

            second_col = row.row(align=True)

            second_col.alert = self.draw_alert(item)
            second_col.enabled = self.draw_active(item)

            second_col.prop(item, 'name', emboss=False, text='')

            op = second_col.operator(self.draw_target_shapes_operator, text=self.get_display_text_target_shapes(item),
                                     emboss=True, icon='DOWNARROW_HLT')
            op.source_shape = item.name

            third_col = row.row(align=True)

            op = third_col.operator(self.edit_target_shapes_operator, text='', icon='ADD')
            op.source_shape_index = get_index_of_collection_item(item)

            third_col.operator(self.clear_target_shapes_operator, text='', icon='TRASH').source_shape_name = item.name
