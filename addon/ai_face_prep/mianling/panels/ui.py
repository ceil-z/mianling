# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
# Modified 2026-12-06: MianLing GPL compatibility fork; see FORK_NOTICE.md.
import bpy

from .. import ADDON_PACKAGE as base_package
from ..core import mianling_utils as futils
from . import draw_utils


class MIANLING_PT_Base():
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '面灵'
    bl_label = '基础面板'
    bl_options = {'DEFAULT_CLOSED'}

    mianling_predecessor = 'MIANLING_PT_MainPanel'
    UI_TABS = ('SETUP',)
    UI_WORKSPACES = ('ALL', 'RIG', 'MOCAP')
    weblink = "https://faceit-doc.readthedocs.io/en/latest/"

    @classmethod
    def poll(cls, context):
        workspace = context.scene.mianling_workspace
        if workspace.workspace in cls.UI_WORKSPACES:
            pin_panel = bpy.context.scene.mianling_pin_panels
            return workspace.active_tab in cls.UI_TABS or pin_panel.get_pin(
                cls.bl_idname)

    def draw_header_preset(self, context):
        row = self.layout.row()
        pin_panel = bpy.context.scene.mianling_pin_panels

        if pin_panel.get_pin(self.bl_idname):
            if context.scene.mianling_workspace.active_tab not in self.UI_TABS:
                row.label(text=self.UI_TABS[0])
            icon = 'PINNED'
        else:
            icon = 'UNPINNED'
        row.prop(pin_panel, self.bl_idname, text='', emboss=False, icon=icon)
        if self.weblink and context.preferences.addons[base_package].preferences.web_links:
            draw_utils.draw_web_link(
                layout=row,
                link=self.weblink,
            )
        if self.use_pin:
            row.label(text="", icon='BLANK1')

    def draw(self, context):
        pass


class MIANLING_PT_BaseSub():
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '面灵'
    bl_label = '子面板'
    bl_options = {'DEFAULT_CLOSED'}
    bl_parent_id = ''
    mianling_predecessor = ''
    weblink = ""

    @classmethod
    def poll(cls, context):
        return True

    def draw(self, context):
        layout = self.layout

    def draw_header_preset(self, context):
        row = self.layout.row()
        if self.weblink and context.preferences.addons[base_package].preferences.web_links:
            draw_utils.draw_web_link(
                layout=row,
                link=self.weblink,
            )


class MIANLING_PT_MainPanel(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '面灵'
    bl_label = '高级面部动画工具'
    bl_idname = 'MIANLING_PT_MainPanel'
    # bl_options = {'HIDE_HEADER'}
    bl_order = 0

    def draw(self, context):
        scene = context.scene
        layout = self.layout
        info = layout.column(align=True)
        info.label(text="面灵 3.2.11 · 内置动画引擎")
        info.label(text="基于 Faceit 2.3.73 / Fynn Braren")
        info.label(text="GPL-3.0-or-later · 无担保")
        box = layout.box()
        row = box.row()
        mianling_workspace = scene.mianling_workspace
        if mianling_workspace.expand_ui:
            icon = 'TRIA_DOWN'
        else:
            icon = 'TRIA_RIGHT'
        row.prop(mianling_workspace, 'expand_ui', text='选择工作空间',
                 icon=icon, icon_only=True, emboss=False)
        if mianling_workspace.expand_ui:
            box.row().prop(mianling_workspace, 'workspace', expand=True, icon='CUBE')
        active_tab = mianling_workspace.active_tab
        layout.row().prop(mianling_workspace, 'active_tab', expand=True)
        layout.separator()
        rig = context.scene.mianling_armature
        if active_tab != 'SETUP':
            if not scene.mianling_face_objects and not scene.mianling_control_armature:
                col = layout.column()
                row = col.row()
                row.alert = True
                op = row.operator('mianling.go_to_tab', text='首先完成设置...')
                op.tab = 'SETUP'
                return
        if active_tab in ('CONTROL', 'MOCAP'):
            if not scene.mianling_arkit_retarget_shapes and not scene.mianling_arkit_retarget_shapes and not scene.mianling_control_armature:
                col = layout.column()
                row = col.row()
                row.alert = True
                op = row.operator('mianling.go_to_tab', text='未找到目标形状...')
                op.tab = 'SHAPES'
                return
            if active_tab == 'CONTROL':
                if scene.mianling_face_objects:
                    col = layout.column()
                    if scene.mianling_pin_panels.MIANLING_PT_Landmarks:
                        icon = 'PINNED'
                    else:
                        icon = 'UNPINNED'
                    row = col.row()
                    row.prop(scene, "mianling_show_landmarks_ctrl_rig", text="显示地标面板", icon=icon)

        elif active_tab in ('EXPRESSIONS', 'BAKE', 'CREATE'):
            if rig is None:
                if scene.mianling_armature_missing:
                    col = layout.column()
                    row = col.row()
                    row.alert = True
                    row.label(text="警告：Faceit Rig 已被删除。")
                if active_tab != 'CREATE':
                    col = layout.column()
                    row = col.row()
                    row.alert = True
                    op = row.operator('mianling.go_to_tab', text='首先生成面部骨架...')
                    op.tab = 'CREATE'
            elif active_tab == 'BAKE':
                if 'mianling_overwrite_shape_action' not in bpy.data.actions or not scene.mianling_expression_list:
                    col = layout.column()
                    row = col.row()
                    row.alert = True
                    op = row.operator('mianling.go_to_tab', text='首先生成表情...')
                    op.tab = 'EXPRESSIONS'

        if futils.get_any_view_locked():
            row = layout.row()
            row.operator("mianling.unlock_3d_view", icon='LOCKED', depress=True)
