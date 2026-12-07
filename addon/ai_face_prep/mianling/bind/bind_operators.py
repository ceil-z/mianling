import io
import time
from contextlib import redirect_stdout
from typing import Dict, List

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from bpy.types import Key, Object, Context
from mathutils import Vector

from ..core import mianling_utils as futils
from ..core import mesh_utils, shape_key_utils
from ..core import vgroup_utils as vg_utils
from ..core.mianling_data import GENERATORS
from ..core.modifier_utils import (add_mianling_armature_modifier,
                                   get_mianling_armature_modifier,
                                   set_bake_modifier_item)
from ..core.pose_utils import set_pose_bone_selected
from . import bind_utils


class MIANLING_OT_SmartBind(bpy.types.Operator):
    '''Bind main objects (Face, Eyes, Teeth, Tongue)'''
    bl_idname = "mianling.smart_bind"
    bl_label = "绑定"
    bl_options = {'UNDO', 'INTERNAL', 'REGISTER'}

    show_advanced_settings: BoolProperty(
        name="Show Advanced Options",
        default=False,
    )
    smart_weights: BoolProperty(
        name="Smart Weights",
        description="通过检测刚性头骨/身体顶点并将其分配给 DEF-face 组，提高了大多数角色的权重",
        default=True)
    smooth_main_edges: BoolProperty(
        name="Smooth Main borders/edge",
        description="确保面部和身体/刚性几何体之间的平滑过渡。",
        default=True
    )
    main_smooth_factor: FloatProperty(
        name="Smooth Factor",
        description="平滑因子。",
        default=0.5,
        min=0.0,
        max=1.0,
    )
    main_smooth_steps: IntProperty(
        name="Smooth Steps",
        description="平滑步骤数（迭代）。",
        default=10,
        min=1,
        max=10000
    )
    main_smooth_expand: FloatProperty(
        name="Smooth Expand",
        description="平滑期间扩大/收缩权重",
        default=0.1,
        min=-1.0,
        max=1.0,
    )
    weight_eyes: BoolProperty(
        name="Eyes",
        description="使用特定骨骼权重覆盖 Faceit 顶点组（眼睛）",
        default=True
    )
    weight_teeth: BoolProperty(
        name="Teeth",
        description="使用特定骨骼权重（牙齿）覆盖 Faceit 顶点组",
        default=True
    )
    weight_tongue: BoolProperty(
        name="Tongue",
        description="单独对舌头几何形状进行自动加权。",
        default=True
    )
    transfer_targets: EnumProperty(
        name="Transfer Targets",
        items=(
            ('ALL', "All", "Transfer weights to all geometry that is not assigned to a Faceit vertex group."),
            ('HAIR_ONLY', "Hair Only",
             "Transfer weights only to geometry that is assigned to the Facial Hair vertex group (mianling_facial_hair)."),
        ),
        description="定义哪个几何体接收从自动绑定几何体传输的权重。",
        default='ALL',
    )
    remove_rigid_weights: BoolProperty(
        name="Clear Rigid Geometry",
        description="从分配给mianling_rigid组的几何体中删除所有权重。",
        default=True
    )
    debug: BoolProperty(
        name="Debug",
        description="调试模式。保留分割对象以供检查。当绑定失败时这会很有用。",
        default=False
    )
    smooth_bind: BoolProperty(
        name="Apply Smoothing",
        description="绑定后应用自动重量平滑。影响所有变形骨骼。",
        default=True
    )
    smooth_factor: FloatProperty(
        name="Smooth Factor",
        description="平滑因子。",
        default=0.5,
        min=0.0,
        max=1.0,
    )
    smooth_steps: IntProperty(
        name="Smooth Steps",
        description="平滑步骤数（迭代）。",
        default=1,
        min=1,
        max=10000
    )
    smooth_expand: FloatProperty(
        name="Smooth Expand",
        description="平滑期间扩大/收缩权重",
        default=0.0,
        min=-1.0,
        max=1.0,
    )
    clean_eyelashes_weights: BoolProperty(
        name="Clean Eyelashes Weights",
        description="从睫毛几何图形中删除所有非眼睑变形组。仅当在设置中定义了睫毛时才可用。",
        default=True,)
    smooth_expand_eyelashes: BoolProperty(
        name="Smooth Expand Eyelashes",
        description="额外抚平睫毛。",
        default=True,
    )
    eyelashes_smooth_factor: FloatProperty(
        name="Smooth Factor",
        description="平滑因子。",
        default=0.5,
        min=0.0,
        max=1.0,
    )
    eyelashes_smooth_steps: IntProperty(
        name="Smooth Steps",
        description="平滑步骤数（迭代）。",
        default=2,
        min=1,
        max=10000
    )
    eyelashes_smooth_expand: FloatProperty(
        name="Smooth Expand",
        description="平滑期间扩大/收缩权重",
        default=1.0,
        min=-1.0,
        max=1.0,
    )

    @classmethod
    def poll(cls, context):
        mianling_objects = futils.get_mianling_objects_list()
        rig = futils.get_mianling_armature()
        if rig and mianling_objects:
            if rig.hide_viewport is False and context.mode == 'OBJECT':
                return True

    def invoke(self, context, event):
        wm = context.window_manager
        return wm.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        row = layout.row()
        row.prop(self, "show_advanced_settings", icon="COLLAPSEMENU")
        col = layout.column()
        col.use_property_decorate = False
        col.use_property_split = True
        if self.show_advanced_settings:
            row = col.row()
            row.prop(self, "smart_weights")
            if self.smart_weights:
                row = col.row()
                row.prop(self, "smooth_main_edges")
                if self.smooth_main_edges:
                    # col_bind.use_property_split = True
                    row = col.row()
                    row.prop(self, "main_smooth_factor")
                    row = col.row()
                    row.prop(self, "main_smooth_steps")
                    row = col.row()
                    row.prop(self, "main_smooth_expand")
                    # col_bind.use_property_split = False
                    row = col.row()
            col.separator()
            row = col.row()
            row.label(text="注意：在设置中分配组。")
            row = col.row()
            row.prop(self, "weight_eyes")
            row = col.row()
            row.prop(self, "weight_teeth")
            row = col.row()
            row.prop(self, "weight_tongue")
            row = col.row()
            row.prop(self, "remove_rigid_weights", text="透明刚性")
            row = col.row()
            row.prop(self, "transfer_targets", expand=True)
            row = col.row()
            row.prop(self, "clean_eyelashes_weights")
            col.separator()
            row = col.row()
            row.prop(self, "smooth_bind")
            if self.smooth_bind:
                row = col.row()
                row.prop(self, "smooth_factor")
                row = col.row()
                row.prop(self, "smooth_steps")
                row = col.row()
                row.prop(self, "smooth_expand")
            if self.clean_eyelashes_weights:
                row = col.row()
                row.prop(self, "smooth_expand_eyelashes")
                if self.smooth_expand_eyelashes:
                    row = col.row()
                    row.prop(self, "eyelashes_smooth_factor")
                    row = col.row()
                    row.prop(self, "eyelashes_smooth_steps")
                    row = col.row()
                    row.prop(self, "eyelashes_smooth_expand")
                    row = col.row()
            col.separator()
            col.use_property_split = False
            row = col.row()
            row.prop(self, "debug", icon='ERROR')

    def execute(self, context):
        scene = context.scene
        # --------------- RELEVANT OBJECTS -------------------
        start_time = time.time()

        mianling_objects = futils.get_mianling_objects_list()
        if not mianling_objects:
            self.report({'ERROR'}, "没有注册任何对象！完成设置")
            return {'FINISHED'}
        lm_obj = futils.get_object("mianling_landmarks")
        if not lm_obj:
            self.report({'ERROR'}, "Faceit 地标未找到！")
            return {'FINISHED'}
        rig = futils.get_mianling_armature()
        if not rig:
            self.report({'ERROR'}, "Faceit 设备未找到！")
            return {'FINISHED'}
        # --------------- SCENE SETTINGS -------------------
        scene_settings = {
            "auto_key": scene.tool_settings.use_keyframe_insert_auto,
            "use_auto_normalize": scene.tool_settings.use_auto_normalize,
            "transform_orientation": scene.transform_orientation_slots[0].type,
            "mesh_select_mode": scene.tool_settings.mesh_select_mode[:],
            "pivot_setting": scene.tool_settings.transform_pivot_point,
            "simplify_value": scene.render.use_simplify,
            "simplify_subd": scene.render.simplify_subdivision,
            "overlay_relationships": None,
        }
        if context.space_data and hasattr(context.space_data, "overlay"):
            scene_settings["overlay_relationships"] = context.space_data.overlay.show_relationship_lines

        rig_layer_state = None
        obj_mod_show_dict = {}
        obj_mod_drivers = {}
        obj_settings = {}
        dup_objects_dict = {}
        dup_face_objects = []
        debug_split_objects = []  # Track debug duplicates for scaling/modifier setup
        scale_factor = 100.0
        is_scaled = False
        scaled_objects = []

        try:
            _time = time.time()
            if context.active_object is not None:
                if context.mode != 'OBJECT':
                    bpy.ops.object.mode_set()
            scene.tool_settings.use_auto_normalize = False
            scene.transform_orientation_slots[0].type = 'GLOBAL'
            scene.tool_settings.mesh_select_mode = (True, True, True)
            scene.tool_settings.use_keyframe_insert_auto = False
            scene.render.use_simplify = True
            scene.render.simplify_subdivision = 0

            futils.set_hide_obj(lm_obj, False)
            futils.set_hide_obj(rig, False)
            rig.data.pose_position = 'REST'
            # enable all armature layers
            if bpy.app.version < (4, 0, 0):
                layer_state = rig.data.layers[:]
                # enable all armature layers; needed for armature operators to work properly
                for i in range(len(rig.data.layers)):
                    rig.data.layers[i] = True
            else:
                layer_state = [c.is_visible for c in rig.data.collections]
                for c in rig.data.collections:
                    c.is_visible = True
            # --------------- OBJECT & ARMATURE SETTINGS -------------------
            # | - Unhide Objects
            # | - Hide Generators (Modifier)
            # | - Set Mirror Settings (asymmetry or not)
            # -------------------------------------------------------
            # TODO: disconnect expressions and mocap module before binding

            deform_groups = vg_utils.get_deform_bones_from_armature(rig)
            futils.clear_object_selection()
            for obj in mianling_objects:
                obj_settings[obj.name] = {
                    "lock_location": obj.lock_location[:],
                    "lock_rotation": obj.lock_rotation[:],
                    "lock_scale": obj.lock_scale[:],
                }
                obj.lock_scale[:] = (False,) * 3
                obj.lock_location[:] = (False,) * 3
                obj.lock_rotation[:] = (False,) * 3
                obj.data.use_mirror_x = not scene.mianling_asymmetric

                if obj.data.users > 1:
                    self.report(
                        {'WARNING'},
                        f"The object {obj.name} has multiple users. Check Make Single User in Bind Settings if binding fails.")

                futils.set_hidden_state_object(obj, False, False)
                # unhide all vertices
                mesh_utils.reveal_mesh(obj)

                # Hide Modifiers and mute drivers if necessary
                mod_show = {}
                if obj.animation_data:
                    driver_paths = []
                    for dr in obj.animation_data.drivers:
                        if dr.mute:
                            continue
                        if "modifiers" in dr.data_path:
                            driver_paths.append(dr.data_path)
                            dr.mute = True
                    if driver_paths:
                        obj_mod_drivers[obj.name] = driver_paths
                for mod in obj.modifiers:
                    if mod.type in GENERATORS:
                        mod_show[mod.name] = mod.show_viewport
                        mod.show_viewport = False
                if mod_show:
                    obj_mod_show_dict[obj.name] = mod_show

                OLD_EYE_GRPS = (
                    'mianling_right_eyeball',
                    'mianling_left_eyeball',
                )
                # Remove old weights
                for grp in obj.vertex_groups[:]:
                    if grp.name in deform_groups:
                        obj.vertex_groups.remove(grp)
                        continue
                    if grp.name in OLD_EYE_GRPS:
                        # Update eye grps
                        if grp.name == 'mianling_right_eyeball':
                            target_name = 'mianling_right_eyes_other'
                        else:
                            target_name = 'mianling_left_eyes_other'
                        target_grp = obj.vertex_groups.get(target_name)
                        if target_grp is None:
                            target_grp = obj.vertex_groups.new(name=target_name)
                        # add all vertices from old group to new group (for binding)
                        for v in obj.data.vertices:
                            for g in v.groups:
                                if g.group == grp.index:
                                    target_grp.add([v.index], 1.0, 'ADD')
                        # obj.vertex_groups.remove(grp)

                if shape_key_utils.has_shape_keys(obj):
                    for sk in obj.data.shape_keys.key_blocks:
                        if sk.name.startswith('mianling_cc_'):
                            sk.mute = True
            print("Preprocessing in {}".format(round(time.time() - _time, 2)))
            _time = time.time()
            dg = bpy.context.evaluated_depsgraph_get()
            for obj in mianling_objects:
                # Create static duplicates of all meshes for binding.
                if bpy.app.version < (3, 1, 0):
                    # this is a workaround... new_from_object disregards the vertex groups
                    dup_obj = obj.copy()
                    dup_obj.data = obj.data.copy()
                else:
                    obj_eval = obj.evaluated_get(dg)
                    me = bpy.data.meshes.new_from_object(obj_eval)
                    dup_obj = bpy.data.objects.new(obj.name, me)
                    dup_obj.matrix_world = obj.matrix_world
                    dup_objects_dict[obj] = dup_obj
                dup_face_objects.append(dup_obj)
                scene.collection.objects.link(dup_obj)
                dup_obj.select_set(state=True)
                # Remove parent - keep transform! Parent objects with Transforms can mess up the process!
                if dup_obj.parent:
                    mat = dup_obj.matrix_world.copy()
                    dup_obj.parent = None
                    dup_obj.matrix_world = mat
                # Remove all vertex groups from duplicates, except for faceitgroups
                for grp in dup_obj.vertex_groups:
                    if "mianling_" not in grp.name:
                        dup_obj.vertex_groups.remove(grp)
                    else:
                        # unlock faceit groups
                        grp.lock_weight = False
            print("Created duplicates in {}".format(round(time.time() - _time, 2)))
            _time = time.time()
            # --------------- SCALE OBJECT(S) -----------------------
            # | - Scale armature, bind objects, landmarks to avoid Auto Weight error. Known Issue in Blender
            # -------------------------------------------------------
            scene.cursor.location = Vector()
            scene.tool_settings.transform_pivot_point = 'CURSOR'
            scaled_objects = [rig, *dup_face_objects, lm_obj]
            bind_utils.scale_bind_objects(factor=scale_factor, objects=scaled_objects)
            is_scaled = True
            print("Scaled objects in {}".format(round(time.time() - _time, 2)))
            _time = time.time()
            # --------------- MAIN BINDING PROCESS -------------------
            # | - Bind (main geo) +
            # | - Data Transfer (hair, beard,brows etc.) +
            # | - Secondary Assigns (eyes, teeth, tongue)
            # -------------------------------------------------------
            bind_success, debug_objs = self._bind(
                context,
                bind_objects=dup_face_objects,
                rig=rig,
                lm_obj=lm_obj,
            )
            debug_split_objects.extend(debug_objs)
            # --------------- RESTORE SCALE(S) -------------------
            bind_utils.scale_bind_objects(factor=scale_factor, objects=scaled_objects, reverse=True)
            if debug_split_objects:
                bind_utils.scale_bind_objects(factor=scale_factor, objects=debug_split_objects, reverse=True)
            is_scaled = False
            _time = time.time()
            for obj in mianling_objects:
                # --------------- RESTORE OBJECT DATA -------------------
                # | - Transfer the weights by coordinate mapping
                # -------------------------------------------------------
                dup_obj = dup_objects_dict.pop(obj, None)
                if not dup_obj:
                    print(f"No duplicate found for {obj.name}, skipping data transfer.")
                    continue
                if self.debug:
                    print(f"\n[DEBUG] Transferring weights from duplicate to original object")
                bind_utils.data_transfer_vertex_groups(
                    obj_from=dup_obj, obj_to=obj, debug=self.debug, method='EDGE_NEAREST')
                if dup_obj and dup_obj.name in bpy.data.objects:
                    bpy.data.objects.remove(dup_obj, do_unlink=True)
                    dup_obj = None
                # ----------------- FACEIT MODIFIER --------------------------
                # | - Check for bind groups and ensure the modifier is applied
                # -------------------------------------------------------------
                if not any(grp.name in deform_groups for grp in obj.vertex_groups):
                    continue
                add_mianling_armature_modifier(obj, rig)
            print(f"Data transfer to originals in {round(time.time() - _time, 2)} seconds")

            # Add armature modifiers to debug split objects if they were kept
            if debug_split_objects:
                print(f"[DEBUG] Adding armature modifiers to {len(debug_split_objects)} debug split objects")
                for debug_obj in debug_split_objects:
                    if debug_obj and debug_obj.name in bpy.data.objects:
                        add_mianling_armature_modifier(debug_obj, rig)
                        print(f"[DEBUG] Added armature modifier to {debug_obj.name}")

            if bind_success:
                self.report({'INFO'}, "Faceit绑定成功")
                print("Bound in {}".format(round(time.time() - start_time, 2)))
        except Exception:
            raise
        finally:
            # --------------- RESTORE SCALE(S) -------------------
            if is_scaled:
                bind_utils.scale_bind_objects(factor=scale_factor, objects=[rig, lm_obj], reverse=True)
                rig.scale = Vector((1,) * 3)
                if debug_split_objects:
                    bind_utils.scale_bind_objects(factor=scale_factor, objects=debug_split_objects, reverse=True)
            # cleanup any leftover duplicates
            # if self.debug:
            #     print(
            #         f"[DEBUG] Keeping duplicate objects for inspection: {[obj.name for obj in dup_objects_dict.values() if obj and obj.name in bpy.data.objects]}")
            # else:
            for dup_obj in dup_objects_dict.values():
                if dup_obj and dup_obj.name in bpy.data.objects:
                    bpy.data.objects.remove(dup_obj, do_unlink=True)

            for obj in mianling_objects:
                settings = obj_settings.get(obj.name)
                if settings:
                    obj.lock_location = settings["lock_location"]
                    obj.lock_rotation = settings["lock_rotation"]
                    obj.lock_scale = settings["lock_scale"]

                dr_dict = obj_mod_drivers.get(obj.name)
                if dr_dict and obj.animation_data:
                    for dr_dp in dr_dict:
                        dr = obj.animation_data.drivers.find(dr_dp)
                        if dr:
                            dr.mute = False

                show_mod_dict = obj_mod_show_dict.get(obj.name)
                if show_mod_dict:
                    for mod_name, show_value in show_mod_dict.items():
                        mod = obj.modifiers.get(mod_name)
                        if mod:
                            mod.show_viewport = show_value

            rig.data.pose_position = 'POSE'
            # restore the layer visibillity to its original state
            if bpy.app.version < (4, 0, 0):
                rig.data.layers = layer_state[:]
            else:
                for i, c in enumerate(rig.data.collections):
                    c.is_visible = layer_state[i]

            futils.set_hidden_state_object(lm_obj, True, True)
            scene.tool_settings.transform_pivot_point = scene_settings["pivot_setting"]
            context.scene.tool_settings.use_auto_normalize = scene_settings["use_auto_normalize"]
            scene.transform_orientation_slots[0].type = scene_settings["transform_orientation"]
            if scene_settings["overlay_relationships"] is not None and context.space_data and hasattr(context.space_data, "overlay"):
                context.space_data.overlay.show_relationship_lines = scene_settings["overlay_relationships"]
            scene.tool_settings.use_keyframe_insert_auto = scene_settings["auto_key"]
            scene.render.use_simplify = scene_settings["simplify_value"]
            scene.render.simplify_subdivision = scene_settings["simplify_subd"]
            scene.tool_settings.mesh_select_mode = scene_settings["mesh_select_mode"]
            futils.clear_object_selection()
            if rig and rig.name in bpy.data.objects:
                futils.set_active_object(rig.name)
        return {'FINISHED'}

    def _bind(self, context: Context, bind_objects: list[Object], rig: Object, lm_obj: Object) -> tuple[bool, list[Object]]:
        """Start the Faceit Binding progress on the passed bind objects
        Args:
            @context [bpy.types.Context]: the context
            @bind_objects: the bind objects. Should have cleared vertex groups except for faceit groups
            @rig: the armature object to bind to
            @lm_obj: the landmarks object
        Returns:
            tuple: (bool: True if binding was successful, list[Object]: debug duplicate objects if kept)
        """

        bind_problem = False
        debug_duplicates = []  # Collect debug objects to return
        _time = time.time()
        split_data = self._split_and_categorize_bind_objects(bind_objects)
        print("Split and categorized bind objects in {}".format(round(time.time() - _time, 2)))
        all_split_objects = split_data["all_split_objects"]
        split_bind_objects_dict = split_data["split_bind_objects_dict"]
        main_obj = split_data["main_obj"]
        transfer_weights_objects = split_data["transfer_weights_objects"]
        eyelashes_objects = split_data["eyelashes_objects"]
        secondary_bind_objects = split_data["secondary_bind_objects"]
        auto_weight_objects = []

        auto_weight_objects = [main_obj] if main_obj else []

        if self.debug:
            print("\n========== BIND DEBUG INFO ==========")
            print(f"Total split objects: {len(all_split_objects)}")
            print("------- SPLIT OBJECTS ----------")
            for obj in all_split_objects:
                vgroups = [g.name for g in obj.vertex_groups if g.name.startswith('mianling_')]
                print(f"  {obj.name}: {vgroups} ({len(obj.data.vertices)} verts)")
            print("------- Auto Bind ----------")
            for obj in auto_weight_objects:
                print(f"  {obj.name} ({len(obj.data.vertices)} verts)")
            print("------- Data Transfer ----------")
            for obj in transfer_weights_objects:
                vgroups = [g.name for g in obj.vertex_groups if g.name.startswith('mianling_')]
                print(f"  {obj.name}: {vgroups} ({len(obj.data.vertices)} verts)")
            print("------- Secondary Bind ----------")
            for obj in secondary_bind_objects:
                vgroups = [g.name for g in obj.vertex_groups if g.name.startswith('mianling_')]
                print(f"  {obj.name}: {vgroups} ({len(obj.data.vertices)} verts)")
            print("====================================\n")
        # --------------- AUTO WEIGHT ---------------------------
        # | - ...
        # -------------------------------------------------------
        start_time = time.time()
        bind_problem, warnings = self._auto_weight_objects(
            auto_weight_objects,
            rig,
        )
        if warnings:
            warning_text = "\n".join(warnings)
            self.report(
                {'ERROR'}, f"Automatic Weights failed for one or more object.\nTry change the bind method to 'Transfer' or use a higher Scaling Factor.\nIt might be necessary to fix artefacts in Mesh topology for Automatic Weights to work.\nConsole Output:\n{warning_text}")
        print("Auto Weights in {}".format(round(time.time() - start_time, 2)))
        # ----------------------- SMART WEIGHTS ---------------------------
        # | Remove weights out of the face.
        # -----------------------------------------------------------------
        if self.smart_weights:
            start_time = time.time()
            self._apply_smart_weighting(
                context,
                auto_weight_objects,
                rig,
                lm_obj,
                smooth_weights=self.smooth_main_edges
            )
            print("Smart Weights in {}".format(
                round(time.time() - start_time, 2)))

        # ----------------------- TRANSFER WEIGHTS ---------------------------
        # | Transfer Weights from auto bound geo to secondary geo (hair,...)
        # --------------------------------------------------------------------
        if transfer_weights_objects:
            start_time = time.time()
            self._transfer_weights(
                auto_weight_objects,
                transfer_weights_objects,
            )
            print("Transfer Weights in {}".format(
                round(time.time() - start_time, 2)))
        if eyelashes_objects:
            if self.clean_eyelashes_weights:
                start_time = time.time()
                objects_with_vgroup = vg_utils.get_objects_with_vertex_group(
                    "mianling_eyelashes", objects=eyelashes_objects, get_all=True)
                lid_bones = [b.name for b in rig.data.bones if "DEF-lid" in b.name and b.use_deform]
                self.overwrite_mianling_group(
                    bind_objects, "mianling_eyelashes", new_grp=None)
                self._auto_weight_selection_to_bones(
                    objects_with_vgroup, rig, lid_bones, "mianling_eyelashes")
                print("Eyelashes Weights in {}".format(
                    round(time.time() - start_time, 2)))
            if self.smooth_expand_eyelashes:
                self.smooth_selected_weights(
                    eyelashes_objects,
                    rig,
                    lid_bones,
                    factor=self.eyelashes_smooth_factor,
                    steps=self.eyelashes_smooth_steps,
                    expand=self.eyelashes_smooth_expand,
                )
        # ----------------------- USER WEIGHTS ---------------------------
        # | Faceit groups -> eyes, teeth, tongue, rigid
        # --------------------------------------------------------------------
        bind_grps_time = time.time()
        if self.weight_eyes:
            eye_grps = ("mianling_left_eyes_other", "mianling_right_eyes_other")
            for vgroup in eye_grps:
                if "DEF-eye.L" in rig.pose.bones:
                    new_grp = "DEF-eye.L" if "left" in vgroup else "DEF-eye.R"
                elif "DEF_eye.L" in rig.pose.bones:
                    new_grp = "DEF_eye.L" if "left" in vgroup else "DEF_eye.R"
                self.overwrite_mianling_group(all_split_objects, vgroup, new_grp)

        if self.weight_teeth:
            teeth_grps = ("mianling_upper_teeth", "mianling_lower_teeth")
            for vgroup in teeth_grps:
                if "lower_teeth" in vgroup:
                    if rig.pose.bones.get("DEF-teeth.B"):
                        new_grp = "DEF-teeth.B"
                    else:
                        continue
                if "upper_teeth" in vgroup:
                    if rig.pose.bones.get("DEF-teeth.T"):
                        new_grp = "DEF-teeth.T"
                    else:
                        continue
                self.overwrite_mianling_group(all_split_objects, vgroup, new_grp)

        if self.weight_tongue:
            objects_with_vgroup = vg_utils.get_objects_with_vertex_group(
                "mianling_tongue", objects=secondary_bind_objects, get_all=True)
            tongue_bones = [b.name for b in rig.data.bones if "DEF-tongue" in b.name and b.use_deform]
            self._auto_weight_selection_to_bones(
                objects_with_vgroup, rig, tongue_bones, "mianling_tongue")

        print("User Weights in {}".format(round(time.time() - bind_grps_time, 2)))
        # ----------------------- MERGE SPLIT OBJECTS ---------------------------
        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set()
        for obj, split_objects in split_bind_objects_dict.items():
            futils.clear_object_selection()
            for s_obj in split_objects:
                if s_obj:
                    if self.debug:
                        debug_duplicate = s_obj.copy()
                        debug_duplicate.data = s_obj.data.copy()
                        context.scene.collection.objects.link(debug_duplicate)
                        debug_duplicate.name = debug_duplicate.name + "_debug"
                        debug_duplicates.append(debug_duplicate)
                        print(f"[DEBUG] Created debug duplicate: {debug_duplicate.name}")
                    futils.set_active_object(s_obj.name)
            if len(split_objects) > 1:
                futils.set_active_object(obj.name)
                bpy.ops.object.join()
            add_mianling_armature_modifier(obj, rig)

        # ----------------------- SMOOTH ALL ---------------------------
        # | Smooth pass on all bind objects
        # -----------------------------------------------------------------
        if self.smooth_bind:
            self.smooth_selected_weights(
                objects=bind_objects,
                rig=rig,
                factor=self.smooth_factor,
                steps=self.smooth_steps,
                expand=self.smooth_expand,
            )
        # ----------------------- REMOVE RIGID ---------------------------
        # | Remove Weights from Verts with mianling_rigid group (pass only mianling_rigid)
        # -----------------------------------------------------------------
        if self.remove_rigid_weights:
            self.overwrite_mianling_group(
                bind_objects, "mianling_rigid", new_grp=None)

        for obj in bind_objects:
            for grp in obj.vertex_groups:
                if "mianling_" in grp.name:
                    obj.vertex_groups.remove(grp)

        return not bind_problem, debug_duplicates

    def _split_and_categorize_bind_objects(self, bind_objects: list[Object]) -> dict:
        """Split bind objects by Faceit groups and classify them for bind stages.

        This method centralizes the split/classification logic so the main bind
        pipeline stays easier to read and reason about.
        """
        mianling_secondary_groups = {
            "mianling_left_eyes_other",
            "mianling_right_eyes_other",
            "mianling_upper_teeth",
            "mianling_lower_teeth",
            "mianling_tongue",
        }

        main_obj = None
        transfer_weights_objects = []
        eyelashes_objects = []
        secondary_bind_objects = []
        all_split_objects = []
        split_bind_objects_dict = {}
        seen_split_object_names = set()

        def _remove_partial_mianling_groups(split_obj: Object) -> set[str]:
            """Remove faceit groups that do not fully cover the split object.

            Returns the remaining vertex group names after cleanup.
            """
            if not split_obj.vertex_groups:
                return set()

            # Build a fast lookup for faceit group indices on this object.
            mianling_group_indices = {
                grp.index: grp.name
                for grp in split_obj.vertex_groups
                if grp.name.startswith("mianling_")
            }
            if not mianling_group_indices:
                return {grp.name for grp in split_obj.vertex_groups}

            total_vertices = len(split_obj.data.vertices)
            if total_vertices == 0:
                return {grp.name for grp in split_obj.vertex_groups}

            mianling_group_counts = {idx: 0 for idx in mianling_group_indices}
            for v in split_obj.data.vertices:
                for assignment in v.groups:
                    if assignment.group in mianling_group_counts and assignment.weight > 0.0:
                        mianling_group_counts[assignment.group] += 1

            fully_covering_group_names = {
                mianling_group_indices[idx]
                for idx, count in mianling_group_counts.items()
                if count == total_vertices
            }

            for grp in list(split_obj.vertex_groups):
                if grp.name.startswith("mianling_") and grp.name not in fully_covering_group_names:
                    split_obj.vertex_groups.remove(grp)

            return {grp.name for grp in split_obj.vertex_groups}

        for obj in bind_objects:
            split_objects = bind_utils.split_by_mianling_groups(obj)
            for split_obj in split_objects:
                if split_obj.name in seen_split_object_names:
                    continue
                seen_split_object_names.add(split_obj.name)
                all_split_objects.append(split_obj)
            split_bind_objects_dict[obj] = split_objects

        for split_obj in all_split_objects:
            split_groups = {grp.name for grp in split_obj.vertex_groups}

            if "mianling_main" in split_groups and len(split_groups) == 1:
                main_obj = split_obj
                continue

            # Keep only faceit groups that fully cover this split object.
            split_groups = _remove_partial_mianling_groups(split_obj)

            if split_groups & mianling_secondary_groups:
                secondary_bind_objects.append(split_obj)
                continue

            if self.transfer_targets == "ALL" or "mianling_facial_hair" in split_groups:
                transfer_weights_objects.append(split_obj)
            if "mianling_eyelashes" in split_groups:
                if self.clean_eyelashes_weights:
                    eyelashes_objects.append(split_obj)
                else:
                    transfer_weights_objects.append(split_obj)

                # if "mianling_rigid" in split_groups:
                #     continue

        return {
            "all_split_objects": all_split_objects,
            "split_bind_objects_dict": split_bind_objects_dict,
            "main_obj": main_obj,
            "transfer_weights_objects": transfer_weights_objects,
            "eyelashes_objects": eyelashes_objects,
            "secondary_bind_objects": secondary_bind_objects,
        }

    def _auto_weight_objects(self, auto_weight_objects, rig):
        '''Apply Automatic Weights to main geometry.'''
        auto_weight_problem = False
        all_warnings = []
        # Disable bones for auto weighting
        no_auto_weight = [
            "DEF-teeth.B",
            "DEF-teeth.T",
            "DEF_eye.R",
            "DEF-eye.R",
            "DEF_eye.L",
            "DEF-eye.L",
        ]
        no_auto_weight.extend([b.name for b in rig.data.bones if "DEF-tongue" in b.name])
        for b in no_auto_weight:
            bone = rig.data.bones.get(b)
            if bone:
                bone.use_deform = False
        warning = "Warning: Bone Heat Weighting: failed to find solution for one or more bones"
        for obj in auto_weight_objects:
            if not obj:
                continue
            futils.clear_object_selection()
            obj.select_set(state=True)
            futils.set_active_object(rig.name)
            _stdout_warning = ""
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                bpy.ops.object.parent_set(
                    type='ARMATURE_AUTO', keep_transform=True)
            stdout.seek(0)
            _stdout_warning = stdout.read()
            del stdout
            if warning in _stdout_warning:
                all_warnings.append(
                    warning + " for object {}".format(obj.name))
                auto_weight_problem = True
        # Reenable Auto weight for bones
        for b in no_auto_weight:
            bone = rig.data.bones.get(b)
            if bone:
                bone.use_deform = True
        return auto_weight_problem, all_warnings

    def _apply_smart_weighting(self, context, objects, rig, lm_obj, smooth_weights=True):
        '''Remove weights outside of the facial region (landmarks).'''
        # Create the facial hull object encompassing the facial geometry.
        bpy.ops.object.mode_set(mode='OBJECT')
        deform_groups = vg_utils.get_deform_bones_from_armature(rig)
        face_hull = bind_utils.create_facial_hull(context, lm_obj)
        for obj in objects:
            if any(grp in obj.vertex_groups for grp in deform_groups):
                bind_utils.select_vertices_outside_face_hull(obj, face_hull)
            else:
                print(
                    f"found no auto weights on object {obj.name}. Skipping smart weights")
                continue
            futils.clear_object_selection()
            rig.select_set(state=True)
            futils.set_active_object(obj.name)
            # Make Def-face the active vertex group before normalizing
            face_grp_idx = obj.vertex_groups.find("DEF-face")
            if face_grp_idx != -1:
                obj.vertex_groups.active_index = face_grp_idx
            use_mask = obj.data.use_paint_mask_vertex
            obj.data.use_paint_mask_vertex = False
            bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
            if smooth_weights:
                # ------------------------- SMOOTH BORDER WEIGHTS -------------------------------
                if face_grp_idx != -1:
                    bpy.ops.object.vertex_group_smooth(group_select_mode='ACTIVE',
                                                       factor=self.main_smooth_factor,
                                                       repeat=self.main_smooth_steps,
                                                       expand=self.main_smooth_expand,
                                                       )
                obj.data.use_paint_mask_vertex = use_mask
            # ------------------------- NORMALIZE WEIGHTS -------------------------------
            # lock and normalize - so the facial influences get restricted
            if len(obj.vertex_groups) > 0 and face_grp_idx != -1:
                bpy.ops.object.vertex_group_normalize_all(lock_active=True)
            # bpy.ops.object.vertex_group_clean(group_select_mode='ALL')
            bpy.ops.object.mode_set()
        bpy.data.objects.remove(face_hull)

    def smooth_selected_weights(
            self, objects, rig, filter_bone_names=None, filter_vertex_group=None, factor=.5, steps=2, expand=1.5):
        '''Smooth weights for a specific selection. Choose from specific bones and/or vertices.'''
        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set()
        group_select_mode = 'BONE_DEFORM'
        if filter_bone_names is not None:
            group_select_mode = 'BONE_SELECT'
            futils.clear_object_selection()
            futils.set_active_object(rig.name)
            bpy.ops.object.mode_set(mode='POSE')
            bpy.ops.pose.select_all(action='DESELECT')
            any_selected = False
            for bone in filter_bone_names:
                pb = rig.pose.bones.get(bone)
                if pb:
                    if bpy.app.version < (5, 0, 0):
                        pb.bone.select = True
                    else:
                        pb.select = True
                    any_selected = True
            if not any_selected:
                print("Can't find the specified bones.")
                return
        bpy.ops.object.mode_set(mode='OBJECT')
        for obj in objects:
            if filter_bone_names is not None or filter_vertex_group is not None:
                add_mianling_armature_modifier(obj, rig)
            futils.clear_object_selection()
            rig.select_set(state=True)
            futils.set_active_object(obj.name)
            use_mask = obj.data.use_paint_mask_vertex
            if filter_vertex_group is not None:
                vs = vg_utils.get_verts_in_vgroup(obj, filter_vertex_group)
                if not vs:
                    continue
                mesh_utils.select_vertices(
                    obj, [v.index for v in vs], deselect_others=True)
                obj.data.use_paint_mask_vertex = True
            else:
                obj.data.use_paint_mask_vertex = False
            bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
            bpy.ops.object.vertex_group_smooth(
                group_select_mode=group_select_mode,
                factor=factor,
                repeat=steps,
                expand=expand
            )
            obj.data.use_paint_mask_vertex = use_mask
            bpy.ops.object.mode_set(mode='OBJECT')

    def _transfer_weights(self, transfer_from_objects, transfer_to_objects):
        if transfer_to_objects and transfer_from_objects:
            if self.debug:
                print(
                    f"\n[DEBUG] Transferring weights to {len(transfer_to_objects)} objects from {len(transfer_from_objects)} source objects")
            for from_obj in transfer_from_objects:
                futils.clear_object_selection()
                for obj in transfer_to_objects:
                    mianling_groups_per_obj = set(vg_utils.get_mianling_vertex_grps(obj))
                    # get objects that were not bound and are registered in faceit objects
                    bind_utils.data_transfer_vertex_groups(
                        obj_from=from_obj, obj_to=obj, debug=self.debug, method='NEAREST')
                    # remove all faceit groups that were transferred from the auto bind objects. These will messup re-binding.
                    for grp in set(vg_utils.get_mianling_vertex_grps(obj)) - mianling_groups_per_obj:
                        false_assigned_mianling_group = obj.vertex_groups.get(
                            grp)
                        obj.vertex_groups.remove(false_assigned_mianling_group)
                        if self.debug:
                            print(f"[DEBUG] Removed transferred faceit group '{grp}' from {obj.name}")

    def _auto_weight_selection_to_bones(
            self, auto_weight_objects, rig, bones, mianling_group="mianling_tongue"):
        '''Bind a vertex selection to specific bones'''
        if not auto_weight_objects:
            return

        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set()
        futils.clear_object_selection()
        futils.set_active_object(rig.name)
        bpy.ops.object.mode_set(mode='POSE')
        bpy.ops.pose.select_all(action='DESELECT')
        any_selected = False
        for bone in bones:
            pb = rig.pose.bones.get(bone)
            if pb:
                if bpy.app.version < (5, 0, 0):
                    pb.bone.select = True
                else:
                    pb.select = True
                any_selected = True
            else:
                continue
        if not any_selected:
            # self.report({'WARNING'}, f"{mianling_group} bones do not exist. Regenerate the rig.")
            return
        bpy.ops.object.mode_set(mode='OBJECT')
        for obj in auto_weight_objects or []:
            futils.clear_object_selection()
            futils.set_active_object(rig.name)
            futils.set_active_object(obj.name)

            vs = vg_utils.get_verts_in_vgroup(obj, mianling_group)
            if not vs:
                continue
            # Add MianLing_Armature mod
            add_mianling_armature_modifier(obj, rig)
            # remove all weights of other bones that got weighted in autoweighting process
            vg_utils.remove_vgroups_from_verts(
                obj, vs=vs, filter_keep=mianling_group)
            if vg_utils.vertex_group_sanity_check(obj):
                vg_utils.remove_zero_weights_from_verts(obj)
                vg_utils.remove_unused_vertex_groups(obj)

            # select all verts in tongue grp
            mesh_utils.select_vertices(
                obj, [v.index for v in vs], deselect_others=True)

            # go weightpaint
            bpy.ops.object.mode_set(mode='WEIGHT_PAINT')
            use_mask = obj.data.use_paint_mask_vertex
            obj.data.use_paint_mask_vertex = True
            bpy.ops.paint.weight_from_bones(type='AUTOMATIC')
            # smooth deform
            bpy.ops.object.vertex_group_smooth(
                group_select_mode='BONE_SELECT', factor=.5, repeat=2, expand=1.5)
            # reset settings
            obj.data.use_paint_mask_vertex = use_mask
            bpy.ops.object.mode_set(mode='OBJECT')

    def overwrite_mianling_group(self, objects, mianling_vertex_group, new_grp=""):
        """
        bind user defined vertices to respective bones with constant weight of 1 on all vertices
        @objects - the bind objects
        @mianling_vertex_group - the user defined groups holding all vertices that should be assigned to new group
        @new_grp - the name of the new vertex group
        """
        # get all vertices in the faceit group
        objects_with_vgroup = vg_utils.get_objects_with_vertex_group(
            mianling_vertex_group, objects=objects, get_all=True) or []
        for obj in objects_with_vgroup:
            vs = vg_utils.get_verts_in_vgroup(obj, mianling_vertex_group)
            if not vs:
                continue
            vg_utils.remove_all_weight(obj, vs)
            if new_grp:
                vg_utils.assign_vertex_grp(obj, [v.index for v in vs], new_grp, mode='ADD')


class MIANLING_OT_PairArmature(bpy.types.Operator):
    '''Pair the MianLingRig to the facial objects without generating weights'''
    bl_idname = "mianling.pair_armature"
    bl_label = "配对电枢"
    bl_options = {'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):

        mianling_objects = futils.get_mianling_objects_list()
        mianling_rig = futils.get_mianling_armature(force_original=True)
        if not mianling_rig:
            return {'CANCELLED'}

        for obj in mianling_objects:
            add_mianling_armature_modifier(obj, mianling_rig)

        context.scene.mianling_weights_restorable = False

        return {'FINISHED'}


class MIANLING_OT_UnbindFacial(bpy.types.Operator):
    '''Unbind the MianLingRig from the facial objects'''
    bl_idname = "mianling.unbind_facial"
    bl_label = "解除绑定"
    bl_options = {'UNDO', 'INTERNAL'}

    remove_deform_groups: bpy.props.BoolProperty(
        name="Remove Binding Groups",
        default=True,
    )

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        rig = futils.get_mianling_armature()
        mianling_objects = futils.get_mianling_objects_list()
        for obj in mianling_objects:
            a_mod = get_mianling_armature_modifier(obj)
            if a_mod:
                obj.modifiers.remove(a_mod)
            if self.remove_deform_groups:
                if rig:
                    vg_utils.remove_deform_vertex_grps(
                        obj, armature=rig)
        return {'FINISHED'}


class MIANLING_OT_CorrectiveSmooth(bpy.types.Operator):
    '''Add corrective smooth modifier to the active object'''

    bl_idname = "mianling.smooth_correct"
    bl_label = "平滑修正修改器"
    bl_options = {'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        obj = context.object
        if obj is not None:
            if context.mode == 'OBJECT' and obj.type == 'MESH':
                if not obj.modifiers.get("MianLing_CorrectiveSmooth"):
                    return True

    def execute(self, context):
        obj = context.object
        mod = obj.modifiers.new(name="MianLing_CorrectiveSmooth", type="CORRECTIVE_SMOOTH")
        mod.smooth_type = "LENGTH_WEIGHTED"
        mod.iterations = 4
        mod.use_pin_boundary = True
        arm_mod = get_mianling_armature_modifier(obj)
        if arm_mod and mod:
            new_index = obj.modifiers.find(arm_mod.name) + 1
            if bpy.app.version < (3, 6, 0):
                override = {'object': obj, 'active_object': obj}
                bpy.ops.object.modifier_move_to_index(
                    override,
                    modifier=mod.name,
                    index=new_index
                )
            else:
                index = obj.modifiers.find(mod.name)
                obj.modifiers.move(index, new_index)
        set_bake_modifier_item(mod, set_bake=True, is_mianling_mod=True)
        return {'FINISHED'}
