# Modified 2026-12-06: MianLing GPL compatibility fork; see FORK_NOTICE.md.

import bpy

from ..core.shape_key_utils import has_shape_keys
from ..__init__ import VERSION
from ..core.mianling_utils import get_mianling_armature
from . import draw_utils
from .ui import MIANLING_PT_Base


class MIANLING_PT_BaseExpressions(MIANLING_PT_Base):
    UI_TABS = ('EXPRESSIONS',)

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        return bool(get_mianling_armature())


class MIANLING_PT_Expressions(MIANLING_PT_BaseExpressions, bpy.types.Panel):
    '''The expressions Panel'''
    bl_label = '表情'
    bl_options = set()
    bl_idname = 'MIANLING_PT_Expressions'
    weblink = "https://faceit-doc.readthedocs.io/en/latest/expressions/"

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        rig = get_mianling_armature()
        return rig.name in context.scene.objects

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        rig = get_mianling_armature()
        shapes_baked = rig.hide_viewport is True or scene.mianling_shapes_generated
        col = layout.column(align=True)

# START ####################### VERSION 2 ONLY #######################

        if not shapes_baked and VERSION == 2:
            box = col.box()
            row = box.row()
            if scene.mianling_expression_init_expand_ui:
                icon = 'TRIA_DOWN'
            else:
                icon = 'TRIA_RIGHT'

            row.prop(scene, 'mianling_expression_init_expand_ui', text='创造',
                     icon=icon, icon_only=True, emboss=False)
            draw_utils.draw_web_link(row, link="https://faceit-doc.readthedocs.io/en/latest/create-expressions/")
            if scene.mianling_expression_init_expand_ui:
                col_above_list = box.column(align=True)
                if shapes_baked:
                    col_above_list.enabled = False
                if scene.mianling_armature_type == 'ANY':
                    # if not rig.data.mianling_control_bones:
                    #     draw_utils.draw_text_block(
                    #         col_above_list,
                    #         text="No Control Bones registered for Faceit Rig (see Setup).",
                    #         heading_icon='ERROR'
                    #     )
                    row = col_above_list.row(align=True)
                    row.operator("mianling.register_control_bones",
                                 text="Register Control Bones (Pose Mode)", icon='ADD')
                    row.operator("mianling.select_control_bones", text="", icon='RESTRICT_SELECT_OFF')
                    row.operator("mianling.clear_control_bones", text="", icon='X')
                    row = col_above_list.row(align=True)
                    row.operator("mianling.update_control_bones")
                    col_above_list.separator()
                    row = col_above_list.row(align=True)
                    # row.operator('mianling.load_empty_expressions', text='加载空表达式', icon='ACTION')
                    row.operator('mianling.append_action_to_mianling_rig', text='加载空表达式', icon='ACTION')
                else:
                    row = col_above_list.row(align=True)
                    row.operator('mianling.append_action_to_mianling_rig', text='加载 Faceit 表达式', icon='ACTION')
                row = col_above_list.row(align=True)
                op = row.operator('mianling.append_action_to_mianling_rig',
                                  text='Load Custom Expressions', icon='IMPORT')
                op.load_custom_path = True
                row.operator('mianling.export_expressions', text='导出自定义表达式', icon='EXPORT')
                row = col_above_list.row(align=True)
                op = row.operator('mianling.add_expression_item', text='添加自定义表达式', icon='ADD')
                op.custom_shape = True

# END ######################### VERSION 2 ONLY #######################

# START ######################### VERSION 1 ONLY #######################
        if not shapes_baked and VERSION == 1:
            row = col.row(align=True)
            # TODO: check for the rig type. Version 1 should probably only work with Rigify rigs...
            op = row.operator('mianling.append_action_to_mianling_rig',
                              text='Load ARKit Expressions', icon='ACTION')
            op.is_version_one = True
            op.load_method = 'OVERWRITE'
            op.expressions_type = 'ARKIT'

# END ######################### VERSION 1 ONLY #######################

        if shapes_baked:
            row = col.row()
            row.label(text="返回")
            row = col.row()
            row.operator('mianling.back_to_rigging', icon='BACK')
            col.separator(factor=2)
            row = col.row()
            row.template_list('MIANLING_UL_ExpressionsBaked', '', bpy.context.scene,
                              'mianling_expression_list', scene, 'mianling_expression_list_index')
            row = col.row(align=True)
            row.label(text='测试')
            row = col.row(align=True)
            row.operator('mianling.test_action', icon='ACTION')
        elif 'mianling_overwrite_shape_action' in bpy.data.actions and scene.mianling_expression_list:
            col.separator()
            row = col.row()
            row.template_list('MIANLING_UL_Expressions', '', bpy.context.scene,
                              'mianling_expression_list', scene, 'mianling_expression_list_index')
            col_ul = row.column(align=True)

# START ####################### VERSION 2 ONLY #######################

            if VERSION == 2:

                row = col_ul.row(align=True)
                op = row.operator('mianling.add_expression_item', text='', icon='ADD')
                op.custom_shape = True

                row = col_ul.row(align=True)
                op = row.operator('mianling.remove_expression_item', text='', icon='REMOVE')
                # op.prompt = False

# END ######################### VERSION 2 ONLY #######################

            col_ul.separator()
            col_ul.row().menu('MIANLING_MT_ExpressionList', text='', icon='DOWNARROW_HLT')
            col_ul.separator()
            # Move the indices
            row = col_ul.row(align=True)
            op = row.operator('mianling.move_expression_item', text='', icon='TRIA_UP')
            op.direction = 'UP'
            row = col_ul.row(align=True)
            op = row.operator('mianling.move_expression_item', text='', icon='TRIA_DOWN')
            op.direction = 'DOWN'
            row = col.row()
            row.operator('mianling.force_zero_frames', icon='FILE_REFRESH')

        elif 'mianling_overwrite_shape_action' not in bpy.data.actions and scene.mianling_expression_list:
            col.separator()
            row = col.row()
            draw_utils.draw_text_block(context, row, text='表达式动作已被删除。')


class MIANLING_PT_ExpressionOptions(MIANLING_PT_BaseExpressions, bpy.types.Panel):
    bl_label = '选项'
    bl_idname = 'MIANLING_PT_ExpressionOptions'
    bl_options = set()
    mianling_predecessor = 'MIANLING_PT_Expressions'
    weblink = ""

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        scene = context.scene
        rig = scene.mianling_armature
        if rig:
            if rig.hide_viewport is True or scene.mianling_shapes_generated:
                return False
        else:
            return False
        return 'mianling_overwrite_shape_action' in bpy.data.actions and scene.mianling_expression_list

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        col = layout.column(align=True)
        row = col.row(align=True)
        row.prop(scene, 'mianling_use_auto_mirror_x',
                 text='Auto Mirror X', icon='MOD_MIRROR')
        row = col.row(align=True)
        row.prop(scene.tool_settings, 'use_keyframe_insert_auto', icon='RADIOBUT_ON')
        col.separator()
        row = col.row(align=True)
        row.label(text='矫正雕塑')
        row = col.row(align=True)
        row.prop(scene, 'mianling_use_corrective_shapes', icon='SCULPTMODE_HLT')
        if scene.mianling_use_corrective_shapes:
            row = col.row(align=True)
            row.prop(scene, 'mianling_try_mirror_corrective_shapes', expand=True, icon='MOD_MIRROR')
            # row = col.row(align=True)
            row.prop(scene, 'mianling_corrective_sk_mirror_affect_only_selected_objects',
                     text='', icon='RESTRICT_SELECT_OFF')
            if scene.mianling_try_mirror_corrective_shapes:
                row = col.row(align=True)
                row.prop(scene, 'mianling_corrective_sk_mirror_method', expand=True, icon='MOD_MIRROR')
            row = col.row(align=True)
            row.label(text='编辑模式')
            row = col.row(align=True)
            row.prop(scene, 'mianling_corrective_shape_keys_edit_mode', icon='EDITMODE_HLT', expand=True)


class MIANLING_UL_Expressions(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):

        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            scene = context.scene
            row = layout.row(align=True)
            row.prop(item, 'name', text='', emboss=False, icon='KEYFRAME')
            if item.mirror_name:
                op = row.operator('mianling.mirror_overwrite', text='', icon='MOD_MIRROR')
                op.expression_to_mirror = item.name
            elif scene.mianling_use_auto_mirror_x:
                row.label(text='', icon='MOD_MIRROR')
            op = row.operator('mianling.pose_amplify', text='', icon='ARROW_LEFTRIGHT')
            op.expression_index = scene.mianling_expression_list.find(item.name)
            op = row.operator('mianling.reset_expression', text='', icon='LOOP_BACK')
            op.expression_to_reset = item.name
            if scene.mianling_use_corrective_shapes:
                op = row.operator('mianling.add_corrective_shape_key_to_expression', text='', icon='SCULPTMODE_HLT')
                op.expression = item.name
                sub = row.row(align=True)
                if item.corr_shape_key:
                    op = sub.operator('mianling.remove_corrective_shape_key', text='', icon='X')
                    op.expression = item.name
                else:
                    op = sub.operator('mianling.remove_corrective_shape_key', text='',
                                      emboss=False, icon='RADIOBUT_OFF')
                    op.expression = item.name
                    sub.enabled = False


class MIANLING_UL_ExpressionsBaked(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):

        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            row = layout.row(align=True)
            row.prop(item, 'name', text='', emboss=False, icon='KEYFRAME')


class MIANLING_MT_ExpressionList(bpy.types.Menu):
    bl_label = '表情列表菜单'

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        row = layout.row()
        row.operator('mianling.load_arkit_refernce', icon='USER')
        if VERSION == 2:
            row = layout.row()
            row.operator('mianling.clear_mianling_expressions', icon='TRASH')
        row = layout.row(align=True)
        op = row.operator('mianling.force_zero_frames', icon='FILE_REFRESH')
        row = layout.row(align=True)
        op = row.operator('mianling.cleanup_unused_fcurves', icon='FCURVE')
        row = layout.row(align=True)
        op = row.operator('mianling.reevaluate_corrective_shape_keys', icon='SHAPEKEY_DATA')
