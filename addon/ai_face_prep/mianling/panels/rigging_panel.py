# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
# Modified 2026-12-06: MianLing GPL compatibility fork; see FORK_NOTICE.md.

import bpy

from .. import ADDON_PACKAGE as base_package
from ..properties.rig_scene_properties import get_enum_vgroups
from ..core import mianling_utils as futils
from . import draw_utils
from .ui import MIANLING_PT_Base, MIANLING_PT_BaseSub


class MIANLING_PT_BaseRig(MIANLING_PT_Base):
    UI_TABS = ('CREATE')

    @classmethod
    def poll(cls, context):
        return super().poll(context)


class MIANLING_PT_Landmarks(MIANLING_PT_BaseRig, bpy.types.Panel):
    bl_label = '地标'
    bl_options = set()
    bl_idname = 'MIANLING_PT_Landmarks'
    UI_TABS = ('CREATE', 'CONTROL')
    weblink = "https://faceit-doc.readthedocs.io/en/latest/landmarks/"

    @classmethod
    def poll(cls, context):
        if super().poll(context):
            scene = context.scene
            active_tab = scene.mianling_workspace.active_tab
            if scene.mianling_face_objects:
                is_ctrl_lm = scene.mianling_show_landmarks_ctrl_rig and active_tab == 'CONTROL'
                is_rig_lm = not futils.get_mianling_armature(force_original=True) and active_tab == 'CREATE'
                return is_rig_lm or is_ctrl_lm

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        lm_obj = futils.get_object('mianling_landmarks')
        adaption_state = 0
        col = layout.column(align=True)
        # landmarks setup
        text = 'Generate Landmarks'
        if lm_obj:
            if lm_obj.get("state") and lm_obj["state"] == -1:
                layout.row().label(text='地标需要更新！')
                layout.row().operator('mianling.reset_facial_landmarks', text='重置地标')
                return
            adaption_state = 1
            adaption_state += lm_obj["state"]
            if adaption_state:
                if adaption_state == 1:
                    text = 'Align to Chin'
                elif adaption_state == 11:
                    text = 'Align Rotation'
                elif adaption_state == 2:
                    text = 'Match Face Height'
                elif adaption_state == 3:
                    text = 'Match Face Width'
        if adaption_state == 0:
            row = col.row()
            row.prop(scene, 'mianling_asymmetric', text='不对称', icon='MOD_MIRROR')
        if adaption_state in (0, 1, 11, 2, 3):
            row = col.row()
            row.operator('mianling.mianling_landmarks', text=text, icon='TRACKER')
        if adaption_state == 0:
            row = col.row(align=True)
            main_obj = futils.get_main_mianling_object(clear_invalid_objects=False)
            if scene.mianling_workspace.active_tab == 'CONTROL':
                row.label(text="帮手")
                row = col.row(align=True)
                picker_running = context.scene.mianling_picker_options.picking_group == "main"
                op = row.operator('mianling.vertex_group_picker', text='设置主组',
                                  icon='EYEDROPPER', depress=picker_running)
                op.additive_group = True
                op.single_surface = True
                if main_obj:
                    row = col.row(align=True)
                    mod = main_obj.modifiers.get("Main Mask")
                    if mod:
                        row.operator('mianling.unmask_main', icon='X')
                    else:
                        row.operator('mianling.mask_main', icon='MOD_MASK')
            else:
                if main_obj:
                    row.label(text="帮手")
                    row = col.row(align=True)
                    row = col.row(align=True)
                    mod = main_obj.modifiers.get("Main Mask")
                    if mod:
                        row.operator('mianling.unmask_main', icon='X')
                    else:
                        row.operator('mianling.mask_main', icon='MOD_MASK')
        if adaption_state == 4:
            row = col.row()
            row.label(text='返回')
            row = col.row(align=True)
            row.operator('mianling.reset_facial_landmarks', icon='BACK')
            col.label(text='地标')
            col.operator('mianling.project_landmarks', icon='CHECKMARK')
        elif adaption_state == 5:
            row = col.row()
            row.label(text='返回')
            row = col.row(align=True)
            row.operator('mianling.reset_facial_landmarks', icon='BACK')
            row = col.row(align=True)
            row.operator('mianling.edit_landmarks', icon='EDITMODE_HLT')
            row.operator('mianling.finish_edit_landmarks', text='', icon='CHECKMARK')


class MIANLING_OT_SearchVertexGroups(bpy.types.Operator):
    '''Invoke a search popup for all vertex groups and store the selection in a specific property.'''
    bl_idname = 'mianling.search_vertex_groups'
    bl_label = '搜索顶点组'
    bl_options = {'REGISTER', 'UNDO'}
    bl_property = 'my_enum'

    my_enum: bpy.props.EnumProperty(
        items=get_enum_vgroups
    )
    vgroup_property_name: bpy.props.StringProperty(
        options={'HIDDEN'}
    )
    is_pivot_group: bpy.props.BoolProperty(
        default=True,
        options={'HIDDEN'}
    )

    def invoke(self, context, event):
        wm = context.window_manager
        wm.invoke_search_popup(self)
        return {'FINISHED'}

    def execute(self, context):
        scene = context.scene
        setattr(scene, self.vgroup_property_name, self.my_enum)
        if self.is_pivot_group:
            pass
        return {'FINISHED'}


class MIANLING_OT_ClearVertexGroup(bpy.types.Operator):
    '''Clear the vertex group of the selected object.'''
    bl_idname = 'mianling.clear_vertex_group'
    bl_label = '清除顶点组'
    bl_options = {'REGISTER', 'UNDO'}

    vgroup_property_name: bpy.props.StringProperty(
        options={'HIDDEN'}
    )

    def execute(self, context):
        scene = context.scene
        grp_name = getattr(scene, self.vgroup_property_name)
        if grp_name in ('mianling_left_eyeball', 'mianling_right_eyeball'):
            for obj in futils.get_mianling_objects_list():
                vgroup = obj.vertex_groups.get(grp_name)
                if vgroup:
                    obj.vertex_groups.remove(vgroup)
        setattr(scene, self.vgroup_property_name, '')
        return {'FINISHED'}


class MIANLING_PT_PivotSetup(MIANLING_PT_BaseSub, bpy.types.Panel):
    bl_label = '旋转中心设置'
    bl_options = set()
    bl_parent_id = 'MIANLING_PT_Landmarks'
    bl_idname = 'MIANLING_PT_PivotSetup'
    mianling_predecessor = 'MIANLING_PT_LandmarkHelpers'
    weblink = "https://faceit-doc.readthedocs.io/en/latest/landmarks/#pivot-settings"

    @classmethod
    def poll(cls, context):
        if super().poll(context):
            lm_obj = futils.get_object('mianling_landmarks')
            if lm_obj:
                if lm_obj["state"] >= 4:
                    return True

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        col = layout.column(align=True)
        col.use_property_split = True
        col.use_property_decorate = False
        row = col.row(align=True)
        row.label(text="眼睛枢轴")
        row = col.row(align=True)
        is_manual = scene.mianling_eye_pivot_placement == 'MANUAL'
        row.operator('mianling.remove_manual_pivot_vertex', text='汽车', depress=not is_manual)
        row.operator('mianling.add_manual_pivot_vertex', text='手册', depress=is_manual)
        if scene.mianling_eye_pivot_placement == 'AUTO':
            col.separator()
            row = col.row(align=True)
            row.prop(scene, 'mianling_eye_geometry_type', expand=True)
            if scene.mianling_eye_geometry_type == 'SPHERE':
                picking_group = context.scene.mianling_picker_options.picking_group
                # EYEBALLS / SHPERES
                row = col.row(align=True)
                sub = row.split(factor=0.4)
                sub.alignment = 'RIGHT'
                sub.label(text='从顶点组中查找')
                sub.separator()
                # Left Eye
                row = col.row(align=True)
                sub = row.split(factor=0.4)
                sub.alignment = 'RIGHT'
                sub.label(text='左眼')
                row = sub.row(align=True)
                row.operator('mianling.search_vertex_groups', text=scene.mianling_eye_pivot_group_L or 'No Group Selected',
                             icon='VIEWZOOM', emboss=True).vgroup_property_name = 'mianling_eye_pivot_group_L'
                picker_running = picking_group == "left_eyeball"
                op = row.operator('mianling.vertex_group_picker', text='',
                                  icon='EYEDROPPER', depress=picker_running)
                op.vertex_group_name = 'left_eyeball'
                op.is_pivot_group = True
                op.additive_group = True
                # op.single_surface = True
                op = row.operator('mianling.draw_mianling_vertex_group', text='', icon='HIDE_OFF')
                op.mianling_vertex_group_name = scene.mianling_eye_pivot_group_L
                op = row.operator('mianling.assign_group', text='', icon='GROUP_VERTEX')
                op.vertex_group = 'left_eyeball'
                op.is_pivot_group = True
                op = row.operator('mianling.clear_vertex_group', text='', icon='X')
                op.vgroup_property_name = 'mianling_eye_pivot_group_L'
                # Right Eye
                row = col.row(align=True)
                sub = row.split(factor=0.4)
                sub.alignment = 'RIGHT'
                sub.label(text='右眼')
                row = sub.row(align=True)
                row.operator('mianling.search_vertex_groups', text=scene.mianling_eye_pivot_group_R or 'No Group Selected',
                             icon='VIEWZOOM', emboss=True).vgroup_property_name = 'mianling_eye_pivot_group_R'
                picker_running = picking_group == "right_eyeball"
                op = row.operator('mianling.vertex_group_picker', text='',
                                  icon='EYEDROPPER', depress=picker_running)
                op.vertex_group_name = 'right_eyeball'
                op.is_pivot_group = True
                op.additive_group = True
                # op.single_surface = True
                op = row.operator('mianling.draw_mianling_vertex_group', text='', icon='HIDE_OFF')
                op.mianling_vertex_group_name = scene.mianling_eye_pivot_group_R
                op = row.operator('mianling.assign_group', text='', icon='GROUP_VERTEX')
                op.vertex_group = 'right_eyeball'
                op.is_pivot_group = True
                op = row.operator('mianling.clear_vertex_group', text='', icon='X')
                op.vgroup_property_name = 'mianling_eye_pivot_group_R'
                if not scene.mianling_eye_pivot_group_L or not scene.mianling_eye_pivot_group_R:
                    row = col.row(align=True)
                    sub = row.split(factor=0.4)
                    sub.separator()
                    row = sub.row(align=True)
                    row.label(text='未找到顶点组')
            else:
                # FLAT EYE GEOMETRY (ANIME)
                row = col.row(align=True)
                sub = row.split(factor=0.4)
                sub.alignment = 'RIGHT'
                sub.label(text='从现有骨骼复制枢轴')
                sub.separator()
                row = col.row(align=True)
                sub = row.split(factor=0.4)
                sub.alignment = 'RIGHT'
                sub.label(text='参考电枢')
                row = sub.row(align=True)
                row.prop(scene, 'mianling_pivot_ref_armature', text='', icon='ARMATURE_DATA')
                ref_rig = scene.mianling_pivot_ref_armature
                if not ref_rig:
                    row = col.row(align=True)
                    sub = row.split(factor=0.4)
                    sub.separator()
                    row = sub.row(align=True)
                    row.label(text='没有分配现有钻机。', icon='ERROR')
                else:
                    row = col.row(align=True)
                    row.prop_search(scene, 'mianling_eye_pivot_bone_L',
                                    ref_rig.data, 'bones', text='左眼骨')
                    row = col.row(align=True)
                    row.prop_search(scene, 'mianling_eye_pivot_bone_R',
                                    ref_rig.data, 'bones', text='右眼骨')
        else:
            row = col.row(align=True)
            sub = row.split(factor=0.4)
            sub.separator()
            row = sub.row(align=True)
            row.label(text="放置枢轴顶点", icon='EMPTY_AXIS')
            row = col.row(align=True)
            sub = row.split(factor=0.4)
            sub.separator()
            row = sub.row(align=True)
            row.operator('mianling.reset_manual_pivots', text='Reset', icon='LOOP_BACK')
            row = col.row(align=True)
            row.prop(scene, 'mianling_pivot_vertex_auto_snap', text='自动捕捉')
        row = col.row(align=True)
        row.prop(scene, 'mianling_draw_pivot_locators')
        row = col.row(align=True)
        row.label(text="下颌枢轴")
        row = col.row(align=True)
        row.operator('mianling.add_jaw_pivot_empty', text='添加下颌枢轴', icon='SPHERE')
        jaw_pivot_object = context.scene.objects.get('Jaw Pivot')
        if jaw_pivot_object:
            row.operator('mianling.remove_jaw_pivot_empty', text='', icon='X')
            row = col.row(align=True)
            sub = row.split(factor=0.4)
            sub.separator()
            sub.label(text='将枢轴放置为空', icon='SPHERE')
            row = col.row(align=True)
            sub = row.split(factor=0.4)
            sub.separator()
            sub.alignment = 'RIGHT'
            sub.operator('mianling.reset_jaw_pivot_empty', text='Reset', icon='LOOP_BACK')


class MIANLING_PT_LandmarkHelpers(MIANLING_PT_BaseSub, bpy.types.Panel):
    bl_label = '地标助手'
    bl_options = set()
    bl_parent_id = 'MIANLING_PT_Landmarks'
    bl_idname = 'MIANLING_PT_LandmarkHelpers'

    @classmethod
    def poll(cls, context):
        if super().poll(context):
            lm_obj = futils.get_object('mianling_landmarks')
            if lm_obj:
                if lm_obj["state"] >= 3:
                    if context.mode == 'EDIT_MESH':  # context.view_layer.objects.active == lm_obj and
                        return True

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        col = layout.column(align=True)
        lm_obj = futils.get_object('mianling_landmarks')
        adaption_state = lm_obj["state"]
        if scene.mianling_asymmetric and not futils.get_hide_obj(lm_obj):
            row = col.row(align=True)
            row.label(text="不对称")
            row = col.row(align=True)
            row.prop(lm_obj.data, 'use_mirror_x', text='', icon='MOD_MIRROR')
            row.separator()
            row.operator('mianling.mirror_selected_verts', icon='ARROW_LEFTRIGHT')
            if context.mode != 'EDIT_MESH':
                row.enabled = False
        main_obj = futils.get_main_mianling_object()
        if main_obj:
            row = col.row(align=True)
            mod = main_obj.modifiers.get("Main Mask")
            if mod:
                row.operator('mianling.unmask_main', icon='X')
            else:
                row.operator('mianling.mask_main', icon='MOD_MASK')
        row = col.row(align=True)
        row.label(text="设置")
        if adaption_state in range(0, 4):
            row = col.row(align=True)
            prefs = context.preferences.addons[base_package].preferences
            row.prop(prefs, "auto_lock_3d_view", icon='RESTRICT_VIEW_ON')
            if futils.get_any_view_locked():
                row = col.row(align=True)
                row.operator("mianling.unlock_3d_view", icon='LOCKED', depress=True)
            else:
                row = col.row(align=True)
                row.operator("mianling.lock_3d_view_front", icon='UNLOCKED')

        if adaption_state == 4:
            if context.view_layer.objects.active == lm_obj and context.mode == 'EDIT_MESH':
                row = col.row(align=True)
                row.prop(scene.tool_settings, "use_snap", icon='SNAP_OFF')
                row.operator("mianling.reset_snap_settings", text="", icon='LOOP_BACK')
        row = col.row(align=True)
        row.operator("mianling.landmark_vertex_size", text="顶点大小设置")


class MIANLING_OT_LandmarkVertexSize(bpy.types.Operator):
    bl_label = '地标顶点大小'
    bl_idname = 'mianling.landmark_vertex_size'
    bl_options = {'UNDO', 'INTERNAL'}

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self)

    def draw(self, context):
        col = self.layout.column(align=True)
        prefs = context.preferences.addons[base_package].preferences

        row = col.row(align=True)
        context.preferences.themes[0].view_3d.vertex_size
        row.prop(context.preferences.themes[0].view_3d, 'vertex_size', text="Theme Vertex Size")
        col.separator()
        row = col.row(align=True)
        row.prop(prefs, 'use_vertex_size_scaling', icon='PROP_OFF')
        if prefs.use_vertex_size_scaling:
            row = col.row(align=True)
            row.label(text='顶点大小默认值')
            col.use_property_split = True
            col.use_property_decorate = False
            row = col.row(align=True)
            row.prop(prefs, 'default_vertex_size')
            row = col.row(align=True)
            row.prop(prefs, 'landmarks_vertex_size')

    def execute(self, context):
        return {'FINISHED'}


class MIANLING_PT_Rigging(MIANLING_PT_BaseRig, bpy.types.Panel):
    bl_label = '生成骨架与绑定'
    bl_options = set()
    bl_idname = 'MIANLING_PT_Rigging'

    mianling_predecessor = 'MIANLING_PT_Landmarks'
    weblink = "https://faceit-doc.readthedocs.io/en/latest/rigging/"

    @classmethod
    def poll(cls, context):
        if super().poll(context):
            lm_obj = futils.get_object('mianling_landmarks')
            rig = futils.get_mianling_armature(force_original=True)
            if lm_obj:
                if lm_obj.get("state") == 4 or futils.get_hide_obj(lm_obj):
                    return True
            elif rig is not None:
                return True

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        if scene.mianling_shapes_generated:
            col_reset = layout.column(align=True)
            row = col_reset.row()
            row.operator('mianling.back_to_rigging', icon='BACK')
            col_reset.separator(factor=2)
        col = layout.column(align=True)
        col.enabled = not scene.mianling_shapes_generated or scene.mianling_armature_missing

        if futils.get_mianling_armature(force_original=True):

            row = col.row()
            row.label(text='返回')

            # draw_utils.draw_web_link(row, 'https://faceit-doc.readthedocs.io/en/latest/rigging/#1-generate-rig')

            # else:
            row = col.row(align=True)
            row.operator('mianling.reset_to_landmarks', icon='BACK')
            row = col.row()
            row.label(text='绑定')

            draw_utils.draw_web_link(row, 'https://faceit-doc.readthedocs.io/en/latest/rigging/#2-bind-weights')

            row = col.row(align=True)
            row.operator('mianling.smart_bind', text='绑定', icon='OUTLINER_OB_ARMATURE')

        else:
            row = col.row()
            row.label(text='生成')

            # draw_utils.draw_web_link(row, 'https://faceit-doc.readthedocs.io/en/latest/rigging/')

            row = col.row()
            col.operator('mianling.generate_rig', text='生成 Faceit 装备', icon='ARMATURE_DATA')
            row = col.row()
            row.label(text='实验')
            row = col.row()
            row.operator('mianling.generate_new_rigify_rig', text='生成 Rigify Rig', icon='ARMATURE_DATA')
            if context.object.get("is_mianling_metarig"):
                row = col.row()
                row.operator('mianling.generate_rig_from_meta_rig',
                             text='Generate Rig From Meta Rig', icon='ARMATURE_DATA')


class MIANLING_PT_ModifierOptions(MIANLING_PT_BaseSub, bpy.types.Panel):
    bl_label = '其他修改器'
    bl_parent_id = 'MIANLING_PT_Rigging'
    bl_idname = 'MIANLING_PT_ModifierOptions'

    @classmethod
    def poll(cls, context):
        if super().poll(context):
            lm_obj = futils.get_object('mianling_landmarks')
            if lm_obj:
                if lm_obj["state"] >= 4:
                    return futils.get_mianling_armature(force_original=True)

    def draw(self, context):
        col = self.layout.column()
        col.operator("mianling.smooth_correct", icon='MOD_SMOOTH')
