# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
# Modified 2026-12-06: MianLing GPL compatibility fork; see FORK_NOTICE.md.

import os

import bpy


from .draw_utils import draw_text_block
from ..ctrl_rig.control_rig_utils import is_control_rig_connected

from ..core import mianling_data as fdata
from ..core.retarget_list_base import (DrawRegionsFilterBase,
                                       DrawTargetShapesListBase,
                                       ResetRegionsOperatorBase,
                                       RetargetShapesListBase,
                                       TargetShapesListBase)
from ..retargeting.retarget_list_operators import get_active_retarget_list

from .ui import MIANLING_PT_Base, MIANLING_PT_BaseSub


class MIANLING_PT_BaseRetargetShapes(MIANLING_PT_Base):
    UI_TABS = ('SHAPES',)
    weblink = "https://faceit-doc.readthedocs.io/en/latest/target_shapes/"


class MIANLING_PT_TargetShapeLists(MIANLING_PT_BaseRetargetShapes, bpy.types.Panel):
    bl_label = '目标形态键'
    bl_options = set()
    bl_idname = 'MIANLING_PT_TargetShapeLists'

    @classmethod
    def poll(cls, context):
        return super().poll(context)

    def draw(self, context):
        layout = self.layout

        scene = context.scene
        ctrl_rig_connected = False
        ctrl_rig = scene.mianling_control_armature
        if ctrl_rig is not None:
            ctrl_rig_connected = is_control_rig_connected(ctrl_rig)

        col = layout.column(align=True)

        box = col.box()
        row = box.row()
        row.label(text='显示表达式')
        row = box.row()
        row.prop(scene, 'mianling_display_retarget_list', expand=True)

        col.separator()

        if scene.mianling_display_retarget_list == 'ARKIT':
            # ARKIT
            col_arkit = col.column(align=True)
            if scene.mianling_arkit_retarget_shapes:
                row = col_arkit.row()
                row.label(text='源形状')
                row.label(text='目标形状')
                col_arkit.template_list('MIANLING_UL_ShapeRetargetList', '', bpy.context.scene,
                                        'mianling_arkit_retarget_shapes', scene, 'mianling_arkit_retarget_shapes_index')
                row = col_arkit.row(align=True)
                row.operator('mianling.reset_expression_values', icon='LOOP_BACK')
                if ctrl_rig_connected:
                    col_arkit.enabled = False
            else:
                row = col_arkit.row(align=True)
                row.operator_context = 'EXEC_DEFAULT'
                op = row.operator('mianling.init_retargeting', text='查找 ARKit 形状', icon='LONGDISPLAY')
                op.expression_sets = 'ARKIT'
                row = col_arkit.row()
                row.label(text='捕获配置文件')

                row = col_arkit.row(align=True)
                row.operator_context = 'INVOKE_DEFAULT'

                row.operator('mianling.import_retargeting_map', text='负载曲线').expression_sets = 'ARKIT'
                row.menu('MIANLING_MT_PresetImport', text='', icon='DOWNARROW_HLT')
                row.operator('mianling.export_retargeting_map', text='保存个人资料').expression_sets = 'ARKIT'
            if ctrl_rig_connected:
                draw_text_block(
                    context,
                    col,
                    text="Can't edit ARKit target shapes while the control rig is connected. See CONTROL tab.",
                    heading="WARNING")
                # Disable Panel if the control rig is connected.
                # .... Or disable each expression individually if they are connected to drivers..
                # ctrl_rig = scene.mianling_control_armature
                # if ctrl_rig is not None:
                #     if is_control_rig_connected(ctrl_rig):
                #         col_arkit.enabled = False
        elif scene.mianling_display_retarget_list == 'A2F':
            # A2F
            a2f_col = col.column(align=True)
            if scene.mianling_a2f_retarget_shapes:
                row = a2f_col.row()
                row.label(text='源形状')
                row.label(text='目标形状')
                a2f_col.template_list('MIANLING_UL_ShapeRetargetList', '', bpy.context.scene,
                                      'mianling_a2f_retarget_shapes', scene, 'mianling_a2f_retarget_shapes_index')
                row = a2f_col.row(align=True)
                row.operator('mianling.reset_expression_values', icon='LOOP_BACK')
            else:
                row = a2f_col.row(align=True)
                row.operator_context = 'EXEC_DEFAULT'
                op = row.operator('mianling.init_retargeting', text='找到 A2F 形状', icon='LONGDISPLAY')
                op.expression_sets = 'A2F'
                row = a2f_col.row()
                row.label(text='捕获配置文件')

                row = a2f_col.row(align=True)
                row.operator_context = 'INVOKE_DEFAULT'
                row.operator('mianling.import_retargeting_map', text='负载曲线').expression_sets = 'A2F'
                # row.menu('MIANLING_MT_PresetImport', text='', icon='DOWNARROW_HLT')
                row.operator('mianling.export_retargeting_map', text='保存个人资料').expression_sets = 'A2F'


class MIANLING_PT_RetargetShapesSetup(MIANLING_PT_BaseRetargetShapes, bpy.types.Panel):
    bl_label = '目标形态键设置'
    bl_options = set()
    bl_idname = 'MIANLING_PT_RetargetShapesSetup'
    mianling_predecessor = 'MIANLING_PT_TargetShapeLists'

    @classmethod
    def poll(cls, context):
        if super().poll(context):
            scene = context.scene
            if scene.mianling_display_retarget_list == 'ARKIT' and scene.mianling_arkit_retarget_shapes:
                ctrl_rig = scene.mianling_control_armature
                if ctrl_rig is not None:
                    if is_control_rig_connected(ctrl_rig):
                        return False
                return True
            if scene.mianling_display_retarget_list == 'A2F' and scene.mianling_a2f_retarget_shapes:
                return True

    def draw(self, context):
        layout = self.layout

        scene = context.scene

        box = layout.box()
        col = box.column(align=True)

        if not scene.mianling_face_objects:
            row = col.row()
            row.alert = True
            op = row.operator('mianling.go_to_tab', text='首先注册对象...')
            op.tab = 'SETUP'
        else:
            # row = col.row()
            # row.label(text='设置')

            row = col.row(align=True)
            op = row.operator('mianling.init_retargeting', text='寻找目标形状', icon='FILE_REFRESH')
            op.expression_sets = scene.mianling_display_retarget_list
            row = col.row(align=True)
            op = row.operator('mianling.reset_retarget_shapes', text='Reset', icon='TRASH')
            op.expression_sets = scene.mianling_display_retarget_list
            col.separator(factor=.5)
            row = col.row(align=True)
            row.operator('mianling.set_default_regions', text='重置区域', icon='LOOP_BACK')
            row.operator('mianling.set_default_amplify_values', text='重置放大', icon='LOOP_BACK')

            row = col.row()
            row.label(text='捕获配置文件')
            row = col.row(align=True)

            row.operator_context = 'INVOKE_DEFAULT'
            op = row.operator('mianling.import_retargeting_map', text='负载曲线')
            op.expression_sets = scene.mianling_display_retarget_list
            if scene.mianling_display_retarget_list == 'ARKIT':
                row.menu('MIANLING_MT_PresetImport', text='', icon='DOWNARROW_HLT')

            op = row.operator('mianling.export_retargeting_map', text='保存个人资料')
            op.expression_sets = scene.mianling_display_retarget_list


class MIANLING_PT_RenameTargetShapes(MIANLING_PT_BaseSub, bpy.types.Panel):
    bl_label = 'ARKit 命名方案'
    bl_idname = 'MIANLING_PT_RenameTargetShapes'
    bl_parent_id = 'MIANLING_PT_RetargetShapesSetup'

    @classmethod
    def poll(cls, context):
        scene = context.scene
        return scene.mianling_display_retarget_list == 'ARKIT' and scene.mianling_arkit_retarget_shapes

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        scene = context.scene
        row = col.row()
        row.label(text='名称和索引')
        row = col.row()
        row.prop(scene, 'mianling_retargeting_naming_scheme', text='命名方案', expand=True)

        row = col.row()
        row.operator('mianling.retarget_names', icon='FILE_FONT')
        row = col.row()
        row.operator_context = 'EXEC_DEFAULT'
        row.operator('mianling.reorder_keys', icon='FILE_FONT').order = scene.mianling_retargeting_naming_scheme
        row.operator_context = 'INVOKE_DEFAULT'


class MIANLING_UL_TargetShapes(TargetShapesListBase, bpy.types.UIList):
    # the edit target shapes operator
    edit_target_shapes_operator = 'mianling.edit_target_shape'
    # the edit target shapes operator
    remove_target_shapes_operator = 'mianling.remove_target_shape'


class MIANLING_OT_DrawTargetShapesList(DrawTargetShapesListBase, bpy.types.Operator):
    bl_label = "目标形态键"
    bl_idname = 'mianling.draw_target_shapes_list'

    edit_target_shapes_operator = 'mianling.edit_target_shape'
    target_shapes_list = 'MIANLING_UL_TargetShapes'
    use_display_name = True

    @classmethod
    def poll(cls, context):
        return super().poll(context)

    @staticmethod
    def get_retarget_shapes():
        ''' Get the retarget_list property group '''
        return get_active_retarget_list()
        # return bpy.context.scene.mianling_arkit_retarget_shapes

# --------------- Expression Retarget Listen  --------------------
# | - ARKit retarget shapes
# | - A2F retarget shapes
# ----------------------------------------------


class MIANLING_UL_ShapeRetargetList(RetargetShapesListBase, bpy.types.UIList):
    # the edit target shapes operator
    edit_target_shapes_operator = 'mianling.edit_target_shape'
    # the remove target shapes operator
    remove_target_shapes_operator = 'mianling.remove_target_shape'
    # the clear target shapes operator
    clear_target_shapes_operator = 'mianling.clear_target_shapes'

    draw_target_shapes_operator = 'mianling.draw_target_shapes_list'

    draw_region_filter_operator = 'mianling.draw_regions_filter'
    reset_regions_filter_operator = 'mianling.reset_regions_filter'

    property_name = 'display_name'


class MIANLING_MT_PresetImport(bpy.types.Menu):
    bl_label = '导入重定向预设'

    def draw(self, _context):
        layout = self.layout
        file_path = fdata.get_retargeting_presets()
        if not os.path.isdir(file_path):
            layout.label(text="未配置重定向预设资源", icon="INFO")
            return
        layout.operator_context = 'EXEC_DEFAULT'
        row = layout.row()
        row.operator('mianling.import_retargeting_map', text='CC4').filepath = os.path.join(file_path, 'cc4.json')
        row = layout.row()
        row.operator('mianling.import_retargeting_map', text='CC3+').filepath = os.path.join(file_path, 'cc3+.json')
        row = layout.row()
        row.operator('mianling.import_retargeting_map', text='CC3').filepath = os.path.join(file_path, 'cc3.json')
        row = layout.row()
        row.operator(
            'mianling.import_retargeting_map', text='DazGen8').filepath = os.path.join(
            file_path, 'daz_gen8.json')


class MIANLING_OT_DrawRegionsFilter(DrawRegionsFilterBase, bpy.types.Operator):
    ''' Filter the displayed expressions by face regions'''

    bl_label = "过滤区域"
    bl_idname = 'mianling.draw_regions_filter'

    @classmethod
    def poll(cls, context):
        return super().poll(context)


class MIANLING_OT_ResetRegionsFilter(ResetRegionsOperatorBase, bpy.types.Operator):
    ''' Reset the regions filter to default settings'''
    bl_idname = 'mianling.reset_regions_filter'

    @staticmethod
    def get_face_regions(context):
        # return get_active_retarget_list()
        return context.scene.mianling_face_regions
