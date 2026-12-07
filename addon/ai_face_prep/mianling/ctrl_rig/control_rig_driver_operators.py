import bpy
from bpy.props import BoolProperty

from ..core import mianling_data as fdata
from ..core import mianling_utils as futils
from ..core import retarget_list_utils as rutils
from ..core import shape_key_utils
from ..core.fc_dr_utils import clear_invalid_drivers
from . import control_rig_data as ctrl_data
from . import control_rig_utils as ctrl_utils


class MIANLING_OT_SetupControlDrivers(bpy.types.Operator):
    '''Setup drivers to control the shape keys with control rig'''
    bl_idname = 'mianling.setup_control_drivers'
    bl_label = '连接控制装置'
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    debug: BoolProperty(
        default=True,
        options={'HIDDEN'}
    )

    @classmethod
    def poll(cls, context):
        if context.mode in ('OBJECT', 'POSE'):
            c_rig = futils.get_mianling_control_armature()
            if c_rig:
                return c_rig.mianling_crig_objects

    def execute(self, context):
        scene = context.scene
        c_rig = futils.get_mianling_control_armature()
        auto_key = scene.tool_settings.use_keyframe_insert_auto
        scene.tool_settings.use_keyframe_insert_auto = False
        futils.set_hide_obj(c_rig, False)
        bpy.ops.mianling.remove_control_drivers('EXEC_DEFAULT', remove_all=False)
        crig_targets = c_rig.mianling_crig_targets
        # crig_objects = []
        # for item in c_rig.mianling_crig_objects:
        #     obj = futils.get_object(item.name)
        #     if obj is not None:
        #         crig_objects.append(obj)
        crig_objects = ctrl_utils.get_crig_objects_list(c_rig)
        if not crig_targets:
            self.report({'ERROR'}, '找不到任何目标形状。请先更新控制装置。')
            return {'CANCELLED'}

        if not crig_objects:
            self.report({'ERROR'}, '找不到任何目标对象。请指定它们或先更新控制装置。')
            return {'CANCELLED'}
        connected_any = False
        for obj in crig_objects:
            missing_shapes = []
            shapekeys = obj.data.shape_keys
            if not shapekeys:
                self.report({'WARNING'}, '对象{}不包含形状键'.format(obj.name))
                continue
            if not hasattr(shapekeys, 'key_blocks'):
                self.report({'WARNING'}, '对象{}不包含形状键'.format(obj.name))
                continue
            jaw_open_name = 'jawOpen'
            jaw_open_item = crig_targets.get('jawOpen')
            if jaw_open_item:
                jaw_open_target = jaw_open_item.target_shapes[0]
                if jaw_open_target:
                    jaw_open_name = jaw_open_target.name

            for shape_item in crig_targets:
                shape_name = shape_item.name
                target_shape_list = [item.name for item in shape_item.target_shapes]
                for target_shape in target_shape_list:
                    result, _bone_name = ctrl_data.get_driver_from_retarget_dictionary_fixed_slider_range(
                        shape_name,
                        target_shape,
                        c_rig,
                        shapekeys,
                        custom_slider=shape_item.custom_slider,
                        jaw_open_shape=jaw_open_name
                    )
                    if result:
                        connected_any = True
                    else:
                        missing_shapes.append(target_shape)
        if connected_any:
            print('Connected')
            self.report({'INFO'}, '连接控制装置')
        # Load amplify values to custom props so the rig works without the add-on installed.
        ctrl_utils.load_amplify_values_as_custom_id_props(c_rig)

        if context.preferences.filepaths.use_scripts_auto_execute is False:
            self.report({'WARNING'}, '请允许自动执行 Python 脚本以使控制设备驱动程序正常工作！')
        scene.tool_settings.use_keyframe_insert_auto = auto_key
        return {'FINISHED'}


class MIANLING_OT_RemoveControlDrivers(bpy.types.Operator):
    '''Remove all drivers for active control rig'''
    bl_idname = 'mianling.remove_control_drivers'
    bl_label = '断开控制装置'
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    remove_all: BoolProperty(
        name='Remove All Drivers',
        default=False,
        description='从形状键中删除找到的驱动程序。如果为 False，则尝试仅从 ARKit 形状中删除驱动程序。',
        options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        if context.mode in ('OBJECT', 'POSE'):
            c_rig = futils.get_mianling_control_armature()
            if c_rig:
                return True

    def execute(self, context):
        scene = context.scene
        auto_key = scene.tool_settings.use_keyframe_insert_auto
        scene.tool_settings.use_keyframe_insert_auto = False

        use_mianling_scene_settings_fallback = bool(len(futils.get_mianling_control_armatures()) <= 1)

        clear_any = False
        c_rig = futils.get_mianling_control_armature()
        if c_rig:
            mianling_objects = ctrl_utils.get_crig_objects_list(c_rig)
            all_target_shapes = rutils.get_all_set_target_shapes(c_rig.mianling_crig_targets)
            if not mianling_objects:
                self.report({'WARNING'}, '找不到任何目标对象。请更新控制装置。')
                if use_mianling_scene_settings_fallback:
                    mianling_objects = futils.get_mianling_objects_list()
            if not all_target_shapes:
                self.report({'WARNING'}, '找不到任何目标形状。请更新控制装置。')
                if use_mianling_scene_settings_fallback:
                    all_target_shapes = rutils.get_all_set_target_shapes(scene.mianling_arkit_retarget_shapes)

            for obj in mianling_objects:
                if shape_key_utils.has_shape_keys(obj):
                    shapekeys = obj.data.shape_keys
                else:
                    continue

                if not shapekeys.animation_data:
                    continue

                if self.remove_all:
                    for dr in shapekeys.animation_data.drivers:
                        shapekeys.driver_remove(dr.data_path, -1)
                    continue

                # Only remove drivers from ARKit target shape keys!!!
                for target_shape in all_target_shapes:
                    dp = 'key_blocks["{}"].value'.format(target_shape)
                    dr = shapekeys.animation_data.drivers.find(dp)
                    if dr:
                        shapekeys.animation_data.drivers.remove(dr)
                        shapekeys.key_blocks[target_shape].value = 0
                        clear_any = True

        if not clear_any:
            self.report({'INFO'}, "在设置的目标对象上未找到驱动程序。")
        else:
            if c_rig:
                self.report({'INFO'}, '断开控制装置{}'.format(c_rig.name))

        for region in context.area.regions:
            region.tag_redraw()

        clear_invalid_drivers()

        scene.frame_set(scene.frame_current)
        scene.tool_settings.use_keyframe_insert_auto = auto_key

        return {'FINISHED'}


class MIANLING_OT_ClearOldCtrlRigData(bpy.types.Operator):
    '''Find inactive control rigs, remove them and clear eventual drivers.'''
    bl_idname = 'mianling.clear_old_ctrl_rig_data'
    bl_label = '清除旧的控制设备和驱动程序'
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        scene = context.scene
        auto_key = scene.tool_settings.use_keyframe_insert_auto
        scene.tool_settings.use_keyframe_insert_auto = False

        # Check for control armatures that are not referenced in scene.
        old_control_rig_objects = []

        for obj in bpy.data.objects:
            if obj.users == 0:
                if obj.name not in context.scene.objects:
                    if 'mianling_ctrl_rig_id' in obj:
                        old_control_rig_objects.append(obj)
                        continue
                    else:
                        if 'MianLingControlRig' in obj.name:
                            old_control_rig_objects.append(obj)
        use_mianling_scene_settings_fallback = bool(len(futils.get_mianling_control_armatures()) <= 1)

        for c_rig in old_control_rig_objects:
            mianling_objects = ctrl_utils.get_crig_objects_list(c_rig)
            all_target_shapes = rutils.get_all_set_target_shapes(c_rig.mianling_crig_targets)
            if not mianling_objects:
                self.report({'WARNING'}, '找不到任何目标对象。请更新控制装置。')
                if use_mianling_scene_settings_fallback:
                    mianling_objects = futils.get_mianling_objects_list()
            if not all_target_shapes:
                self.report({'WARNING'}, '找不到任何目标形状。请更新控制装置。')
                if use_mianling_scene_settings_fallback:
                    all_target_shapes = rutils.get_all_set_target_shapes(scene.mianling_arkit_retarget_shapes)

            for obj in mianling_objects:
                if shape_key_utils.has_shape_keys(obj):
                    shapekeys = obj.data.shape_keys
                else:
                    continue

                if not shapekeys.animation_data:
                    continue

                # Only remove drivers from ARKit target shape keys!!!
                for target_shape in all_target_shapes:
                    dp = 'key_blocks["{}"].value'.format(target_shape)
                    dr = shapekeys.animation_data.drivers.find(dp)
                    if dr:
                        shapekeys.animation_data.drivers.remove(dr)
                        shapekeys.key_blocks[target_shape].value = 0
                        clear_any = True
            self.report({'INFO'}, '移除旧的控制装置 {}'.format(c_rig.name))
            c_rig_arma = c_rig.data
            bpy.data.objects.remove(c_rig)
            bpy.data.armatures.remove(c_rig_arma)

        if context.area:
            for region in context.area.regions:
                region.tag_redraw()

        clear_invalid_drivers()

        scene.frame_set(scene.frame_current)
        scene.tool_settings.use_keyframe_insert_auto = auto_key

        return {'FINISHED'}
