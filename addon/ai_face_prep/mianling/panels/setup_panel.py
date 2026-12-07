# Modified 2026-12-06: MianLing GPL compatibility fork; see FORK_NOTICE.md.

import bpy
from bpy.props import StringProperty

from ..core import mianling_utils as futils
from ..core import vgroup_utils as vg_utils
from .ui import MIANLING_PT_Base


class MIANLING_PT_BaseSetup(MIANLING_PT_Base):
    UI_TABS = ('SETUP',)


class MIANLING_PT_SetupRegister(MIANLING_PT_BaseSetup, bpy.types.Panel):
    bl_label = '注册对象'
    bl_idname = 'MIANLING_PT_SetupRegister'
    bl_options = set()
    weblink = "https://faceit-doc.readthedocs.io/en/latest/setup/#register-geometry"

    @classmethod
    def poll(cls, context):
        return super().poll(context)

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        col = layout.column(align=True)

        # row = col.row(align=True)
        # row.label(text='Registration')

        # draw_utils.draw_web_link(row, 'https://faceit-doc.readthedocs.io/en/latest/setup/')

        if not scene.mianling_face_objects:
            row = col.row(align=True)
            op = row.operator('mianling.add_facial_part', text='注册人脸对象', icon='ADD')
            op.facial_part = 'main'
        else:
            col.separator(factor=1.0)
            row = col.row()
            row.template_list('ML_FACE_OBJECTS_UL_list', '', scene, 'mianling_face_objects', scene, 'mianling_face_index')
            col_ul = row.column(align=True)
            # row.prop(scene, 'mianling_show_warnings', text='', icon='ERROR')
            row = col_ul.row(align=True)
            op = row.operator('mianling.add_facial_part', text='', icon='ADD')
            row = col_ul.row(align=True)
            op = row.operator('mianling.remove_facial_part', text='', icon='REMOVE')
            op.prompt = False
            col_ul.separator()
            row = col_ul.row()
            row.menu('MIANLING_MT_FaceitObjects', text='', icon='DOWNARROW_HLT')
            col_ul.separator()
            row = col_ul.row(align=True)
            op = row.operator('mianling.move_face_object', text='', icon='TRIA_UP')
            op.direction = 'UP'
            row = col_ul.row(align=True)
            op = row.operator('mianling.move_face_object', text='', icon='TRIA_DOWN')
            op.direction = 'DOWN'
            row = col.row(align=True)
            op = row.operator('mianling.add_facial_part', icon='ADD')
            row = col.row(align=True)
            if scene.mianling_workspace.workspace != 'MOCAP' and not scene.mianling_use_existing_armature:
                row = col.row(align=True)
                op = row.operator('mianling.face_object_warning_check', text='检查几何形状', icon='CHECKMARK')
                op.item_name = 'ALL'
                op.set_show_warnings = True
                op.check_main = True
                icon_hide = 'HIDE_OFF' if scene.mianling_show_warnings else 'HIDE_ON'
                row.prop(scene, 'mianling_show_warnings', icon=icon_hide)
            row = col.row(align=True)
            row.label(text="现有钻机")
            row = col.row(align=True)
            row.prop(scene, "mianling_body_armature", text="", icon='ARMATURE_DATA')
            if scene.mianling_use_existing_armature:  # or scene.mianling_eye_pivot_options == 'COPY_PIVOT'
                row.enabled = False
            if scene.mianling_body_armature:
                row = col.row(align=True)
                row.prop(scene.mianling_body_armature.data, "pose_position", expand=True)
                if scene.mianling_workspace.workspace != 'MOCAP':
                    col.separator()
                    row = col.row(align=True)
                    row.prop(scene, 'mianling_use_existing_armature', icon='ARMATURE_DATA')
                    if scene.mianling_use_existing_armature:
                        row = col.row(align=True)
                        row.operator("mianling.register_control_bones",
                                     text="Register Control Bones (Pose Mode)", icon='ADD')
                        row.operator("mianling.select_control_bones", text="", icon='RESTRICT_SELECT_OFF')
                        row.operator("mianling.clear_control_bones", text="", icon='X')


class MIANLING_PT_SetupVertexGroups(MIANLING_PT_BaseSetup, bpy.types.Panel):
    bl_label = '分配顶点组'
    bl_idname = 'MIANLING_PT_SetupVertexGroups'
    bl_options = set()
    mianling_predecessor = 'MIANLING_PT_SetupRegister'
    UI_WORKSPACES = ('ALL', 'RIG')
    weblink = "https://faceit-doc.readthedocs.io/en/latest/setup/#assign-vertex-groups"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mianling_predecessor = 'MIANLING_PT_SetupRegister'
        self.mask_modifiers = {}
        self.assigned_vertex_groups = []

    @classmethod
    def poll(cls, context):
        if super().poll(context):
            if context.scene.mianling_face_objects:
                return not context.scene.mianling_use_existing_armature

    def draw_assign_group_options(self, row, grp_name, grp_name_ui, can_pick=True, is_pivot_group=False, picker_running=False):
        # vgroup_names = get_list_mianling_groups()
        mianling_grp_name = 'mianling_' + grp_name
        is_assigned = mianling_grp_name in self.assigned_vertex_groups
        is_masked = f"Mask {mianling_grp_name}" in self.mask_modifiers
        mask_inverted = self.mask_modifiers.get(f"Mask {mianling_grp_name}", False)
        is_drawn = False
        single_surface = False
        additive_group = False
        if 'main' in grp_name:
            row.operator('mianling.assign_main', text=grp_name_ui, icon='GROUP_VERTEX')
            single_surface = True
            additive_group = True
        else:
            op = row.operator('mianling.assign_group', text=grp_name_ui,
                              icon='GROUP_VERTEX')
            op.vertex_group = grp_name
            op.is_pivot_group = is_pivot_group
        if can_pick:
            op = row.operator('mianling.vertex_group_picker', text='', icon='EYEDROPPER', depress=picker_running)
            op.vertex_group_name = grp_name
            op.single_surface = single_surface
            op.additive_group = additive_group
        sub = row.row(align=True)
        sub.enabled = is_assigned
        op = sub.operator('mianling.draw_mianling_vertex_group', text='',
                          icon='HIDE_OFF', depress=is_drawn)
        op.mianling_vertex_group_name = 'mianling_' + grp_name
        op = sub.operator('mianling.mask_group', text='', icon='MOD_MASK',
                          depress=is_masked)
        op.vgroup_name = 'mianling_' + grp_name
        op.operation = 'REMOVE' if is_masked else 'ADD'
        if is_masked:
            op = sub.operator('mianling.mask_group', text='', icon='ARROW_LEFTRIGHT',
                              depress=mask_inverted)
            op.vgroup_name = 'mianling_' + grp_name
            op.operation = 'INVERT'
        sub.operator('mianling.remove_mianling_groups', text='',
                     icon='X').vgroup_name = 'mianling_' + grp_name

    def get_all_mask_modifiers(self, objects):
        mask_modifiers = {}
        for obj in objects:
            for mod in obj.modifiers:
                if mod.type == 'MASK':
                    if 'mianling' in mod.name:
                        mask_modifiers[mod.name] = mod.invert_vertex_group
                        continue
        return mask_modifiers

    def draw(self, context):
        layout = self.layout
        objects = futils.get_mianling_objects_list()
        self.assigned_vertex_groups = vg_utils.get_assigned_mianling_vertex_groups(objects=objects)
        self.mask_modifiers = self.get_all_mask_modifiers(objects=objects)
        box = layout.box()
        coll_pick = box.column(align=True)
        picker_options = context.scene.mianling_picker_options
        picking_group = picker_options.picking_group
        row = coll_pick.row(align=True)
        row.label(text='选择器选项', icon='EYEDROPPER')
        row = coll_pick.row(align=True)
        row.prop(picker_options, 'pick_geometry', expand=True)
        row = coll_pick.row(align=True)
        row.prop(picker_options, 'hide_assigned', icon='HIDE_OFF', toggle=True)
        box = layout.box()
        col_main = box.column(align=True)
        row = col_main.row(align=True)
        row.label(text='面主（必选）')
        row = col_main.row(align=True)
        row = col_main.row(align=True)

        self.draw_assign_group_options(
            row,
            'main',
            'Main',
            can_pick=True,
            picker_running=picking_group == 'main',
        )
        box = layout.box()
        col = box.column(align=True)
        separate_factor = .3
        col.separator(factor=separate_factor)
        col.label(text='眼睛（眼球、角膜、虹膜、斑点、亮点）')

        grid = col.grid_flow(columns=2, align=False)
        row = grid.row(align=True)
        self.draw_assign_group_options(row, 'right_eyes_other', 'Right Eye',
                                       is_pivot_group=True, picker_running=picking_group == 'right_eyes_other')

        row = grid.row(align=True)
        self.draw_assign_group_options(row, 'left_eyes_other', 'Left Eye', is_pivot_group=True,
                                       picker_running=picking_group == 'left_eyes_other')

        col.separator(factor=separate_factor)
        col.label(text='牙齿、牙龈')

        row = col.row(align=True)
        self.draw_assign_group_options(
            row,
            'upper_teeth',
            'Upper Teeth',
            picker_running=picking_group == 'upper_teeth'
        )

        row = col.row(align=True)
        self.draw_assign_group_options(
            row,
            'lower_teeth',
            'Lower Teeth',
            picker_running=picking_group == 'lower_teeth'
        )

        # Tongue
        col.separator(factor=separate_factor)
        col.label(text='舌头')

        row = col.row(align=True)
        self.draw_assign_group_options(
            row,
            'tongue',
            'Tongue',
            picker_running=picking_group == 'tongue'
        )

        # Eyelashes
        col.separator(factor=separate_factor)
        col.label(text='睫毛、眼壳、泪痕')

        row = col.row(align=True)
        self.draw_assign_group_options(
            row,
            'eyelashes',
            'Eyelashes',
            picker_running=picking_group == 'eyelashes'
        )

        # Facial Hair
        col.separator(factor=separate_factor)
        col.label(text='眉毛、胡须、面部毛发等。')

        row = col.row(align=True)
        self.draw_assign_group_options(
            row,
            'facial_hair',
            'Facial Hair',
            picker_running=picking_group == 'facial_hair'
        )

        # Rigid
        col.separator(factor=separate_factor)
        col.label(text='刚性、不变形')

        row = col.row(align=True)
        self.draw_assign_group_options(
            row,
            'rigid',
            'Rigid',
            picker_running=picking_group == 'rigid'
        )

        if context.object:
            if context.object.mode != 'OBJECT':
                if context.object.type != 'MESH':
                    layout.enabled = False

        box = layout.box()
        col_utils = box.column(align=True)
        row = col_utils.row(align=True)
        row.label(text='公用事业')
        row = col_utils.row(align=True)
        row.operator('mianling.draw_mianling_vertex_group', text='显示未分配',
                     icon='HIDE_OFF', depress=False).mianling_vertex_group_name = 'UNASSIGNED'
        col_utils.separator()
        row = col_utils.row(align=True)
        row.operator('mianling.remove_all_mianling_groups', text='全部重置', icon='TRASH')


class ML_FACE_OBJECTS_UL_list(bpy.types.UIList):

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        scene = context.scene
        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            obj = futils.get_object(item.name)
            row = layout.row(align=True)
            sub = row.row(align=True)
            sub.label(text=item.name, icon='OUTLINER_OB_MESH')
            if obj:
                if vg_utils.get_mianling_vertex_grps(obj):
                    row.operator('mianling.draw_assigned_groups_list', text='', icon='GROUP_VERTEX').obj_name = item.name
                if futils.get_hide_obj(obj):
                    sub.enabled = False
            if item.warnings and scene.mianling_show_warnings:
                op = row.operator('mianling.face_object_warning', text='', icon='ERROR')
                op.item_name = item.name
            op = row.operator('mianling.remove_facial_part', text='', icon='X')
            op.prompt = False
            op.remove_item = item.name
        else:
            layout.alignment = 'CENTER'
            layout.label(text='',)


class MIANLING_MT_FaceitObjects(bpy.types.Menu):
    bl_label = "面部对象注册选项"

    def draw(self, context):
        layout = self.layout

        row = layout.row(align=True)
        op = row.operator('mianling.clear_mianling_objects', text='清除所有注册对象', icon='TRASH')
        row = layout.row(align=True)
        row.operator('mianling.remove_all_mianling_groups', text='重置所有顶点组', icon='TRASH')
        # op = row.operator('mianling.remove_mianling_groups', text='重置所有顶点组', icon='TRASH')
        op.all_groups = True


class MIANLING_OT_DrawAssignedGroupsList(bpy.types.Operator):
    bl_label = "分配顶点组"
    bl_idname = 'mianling.draw_assigned_groups_list'

    obj_name: StringProperty()

    def invoke(self, context, event):
        wm = context.window_manager
        return wm.invoke_popup(self)

    def draw(self, context):

        layout = self.layout
        obj = futils.get_object(self.obj_name)
        if obj:
            mianling_groups = vg_utils.get_mianling_vertex_grps(obj)
            if mianling_groups:
                layout.label(text='Faceit顶点组')

                box = layout.box()
                col = box.column()

                index = context.scene.mianling_face_objects.find(self.obj_name)
                for fgroup in mianling_groups:

                    row = col.row(align=True)
                    op = row.operator('mianling.remove_mianling_group_list', text='', icon='X')
                    op.vgroup_name = fgroup
                    op.object_list_index = index
                    op = row.operator('mianling.select_mianling_groups', text='', icon='EDITMODE_HLT')
                    op.mianling_vertex_group_name = fgroup
                    op.object_list_index = index
                    row.label(text=fgroup)

    def execute(self, context):
        return {'FINISHED'}
