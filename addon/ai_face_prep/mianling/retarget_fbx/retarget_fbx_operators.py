
import bpy
from bpy.props import BoolProperty, StringProperty
from bpy.types import Action, Object

from ..animate.anim_utils import action_get_first_suitable_slot, find_slot_by_handle, get_action_fcurves
from ..core import mianling_utils as futils
from ..ctrl_rig.control_rig_animation_operators import CRIG_ACTION_SUFFIX

class MIANLING_OT_RetargetFBXAction(bpy.types.Operator):
    '''Retarget the Source Action to the populated target Shapes '''
    bl_idname = 'mianling.retarget_fbx_action'
    bl_label = '初始化重定向'
    bl_options = {'UNDO', 'INTERNAL', 'REGISTER'}

    new_name: StringProperty(
        name='New Action Name',
        description='指定新操作的名称'
    )
    populate_faceit: BoolProperty(
        name='Populate to all Faceit Objects',
        description='在所有 Faceit 对象上激活重定向操作。',
        default=True,
    )
    keep_undetected_shapes: BoolProperty(
        name='Keep undetected Fcurves',
        default=False,
    )
    bake_to_control_rig: BoolProperty(
        name='Bake to Control Rig',
        default=False,
        description='将动作捕捉动作直接加载到控制装置上。使用 52 个形状键创建临时动作。',
    )
    show_advanced_settings: BoolProperty(
        name='Show Advanced Settings',
        default=False,
        description='混合该操作员的高级设置'
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.can_bake_to_control_rig = False

    @classmethod
    def poll(cls, context):
        retarget_fbx_props = context.scene.mianling_retarget_fbx_mapping
        return retarget_fbx_props.mapping_list

    def invoke(self, context, event):
        retarget_fbx_props = context.scene.mianling_retarget_fbx_mapping
        source_action = retarget_fbx_props.source_action
        if source_action is None:
            self.report({'You need to register a source action that contains shape key data.'})
            return {'CANCELLED'}
        handle = retarget_fbx_props.source_slot_handle
        source_slot = find_slot_by_handle(source_action, handle)
        fcurves = get_action_fcurves(source_action, source_slot)
        if not fcurves:
            self.report({'ERROR'}, '在源操作中未找到有效的 fcurve。')
            return {'CANCELLED'}
        if any(['key_block' in fc.data_path for fc in fcurves]):
            self.new_name = source_action.name + '_retargeted'
        else:
            self.report({f'The source action {source_action.name} contains no shape key data.'})
            return {'CANCELLED'}
        if retarget_fbx_props.mapping_target == 'CRIG':
            self.can_bake_to_control_rig = bool(futils.get_mianling_control_armature())
            if self.can_bake_to_control_rig:
                self.bake_to_control_rig = True

        wm = context.window_manager
        return wm.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        row = layout.row()
        row.prop(self, 'new_name', icon='ACTION')
        a = bpy.data.actions.get(self.new_name)
        if a:
            row = layout.row()
            row.label(text='具有此名称的现有操作将被覆盖！', icon='ERROR')
        if self.can_bake_to_control_rig:
            row = layout.row()
            row.prop(self, 'bake_to_control_rig', icon='CON_ARMATURE')
        if self.bake_to_control_rig:
            row = layout.row()
            row.label(text='仅适用于 ARKit 录音。', icon='INFO')
        else:
            # row = layout.row()
            row = layout.row(align=True)
            row.prop(self, 'show_advanced_settings', icon='COLLAPSEMENU')
            if self.show_advanced_settings:
                row = layout.row()
                row.prop(self, 'keep_undetected_shapes', icon='ACTION')

    def execute(self, context):
        scene = context.scene
        retarget_fbx_props = scene.mianling_retarget_fbx_mapping
        retarget_list = retarget_fbx_props.mapping_list
        source_action = retarget_fbx_props.source_action
        
        if not source_action:
            self.report(
                {'ERROR'},
                'No source Action found. choose a valid Shape Keys Action! ')
            return {'CANCELLED'}
        if self.bake_to_control_rig:
            c_rig = futils.get_mianling_control_armature()
            if not c_rig:
                self.report(
                    {'ERROR'},
                    'Can\'t find the active control rig. Please create/choose control rig first or import directly to the meshes.')
                return {'CANCELLED'}
        a_remove = bpy.data.actions.get('_mianling_temp_retargeting_result')
        if a_remove:
            bpy.data.actions.remove(a_remove, do_unlink=True)

        target_action = source_action.copy()
        target_action.name = '_mianling_temp_retargeting_result'
        source_slot = target_slot = None
        if bpy.app.version >= (4, 4, 0):
            handle = retarget_fbx_props.source_slot_handle
            source_slot = find_slot_by_handle(source_action, handle)
            if not source_slot:
                source_slot = action_get_first_suitable_slot(source_action, 'KEY')
            # target_action = bpy.data.actions.new(name='_mianling_temp_retargeting_result')
            # target_action.slots.new(id_type='KEY', name="KERetarget Results")
            for slot in target_action.slots[:]:
                if slot.handle == handle:
                    target_slot = slot
                    break
                else:
                    target_action.slots.remove(slot)
            else:
                target_slot = action_get_first_suitable_slot(target_action, 'KEY')
        source_fcurves = get_action_fcurves(source_action, slot=source_slot, id_type='KEY')
        all_fcurve_data_paths = [fc.data_path for fc in source_fcurves]
        retargeted_any = False
        target_fcurves = get_action_fcurves(target_action, slot=target_slot, id_type='KEY', ensure=True)
        for item in retarget_list:
            if item.use_animation is False:
                continue
            target_shapes = item.target_shapes
            target_shapes_list = [t.name for t in target_shapes]
            source_shape = item.name
            data_paths = [
                'key_blocks["{}"].value'.format(source_shape),
                'key_blocks["{}"].slider_min'.format(source_shape),
                'key_blocks["{}"].slider_max'.format(source_shape)
            ]

            for dp in data_paths:
                
                fc = target_fcurves.find(dp)
                if fc:
                    source_is_target_shape = False
                    for target_shape in target_shapes_list:
                        new_dp = dp.replace(source_shape, target_shape)
                        if new_dp != dp:
                            fc.data_path = new_dp
                        # fc_data_copy = fc_dr_utils.copy_fcurve_data(fc)
                        # Check if Source and Target Shape have the same data path
                        # if not source_is_target_shape:
                        #     source_is_target_shape = bool(dp != new_dp)
                        # fc_dr_utils.populate_stored_fcurve_data(
                        #     fc_data_copy, dp=new_dp, action=target_action, join_with_existing_data=False)
                        retargeted_any = True

                    # if source_is_target_shape:
                    #     target_fcurves.remove(fc)
                    all_fcurve_data_paths.remove(dp)

        if not retargeted_any:
            self.report(
                {'ERROR'},
                'The animation data could not be retargeted. Probably there is something wrong with the mapping or data.')
            bpy.data.actions.remove(target_action)
            return {'CANCELLED'}
        mapping_target = retarget_fbx_props.mapping_target

        if self.bake_to_control_rig:
            current_shape_action: Action = scene.mianling_mocap_action
            current_shape_slot = None
            target_action.name = self.new_name
            if bpy.app.version >= (4, 4, 0):
                current_shape_slot = find_slot_by_handle(target_action, scene.mianling_mocap_slot_handle)
                # new_slot = action_get_first_suitable_slot(target_action, 'KEY')
                scene.mianling_mocap_slot_handle = target_slot.handle
            scene.mianling_mocap_action = target_action
            try:
                bpy.ops.mianling.bake_shape_keys_to_control_rig(
                    'EXEC_DEFAULT',
                    overwrite_method='REPLACE',
                    new_action_name=self.new_name + CRIG_ACTION_SUFFIX,
                    compensate_amplify_values=True,
                )
            except RuntimeError as e:
                print(e)
                self.report({'ERROR'}, "无法烘焙形状关键帧来控制装备。")
            if current_shape_action:
                if current_shape_slot:
                    scene.mianling_mocap_slot_handle = current_shape_slot.handle
                scene.mianling_mocap_action = current_shape_action
            bpy.data.actions.remove(target_action, do_unlink=True)
        else:
            if a:= bpy.data.actions.get(self.new_name):
                bpy.data.actions.remove(a, do_unlink=True)
            if mapping_target == 'TARGET':
                obj: Object = retarget_fbx_props.target_obj
                adt = obj.data.shape_keys.animation_data
                if adt is None:
                    adt = obj.data.shape_keys.animation_data_create()
                adt.action = target_action
                if adt.action_suitable_slots:
                    adt.action_slot = adt.action_suitable_slots[0]
            else:
                # pass
                scene.mianling_mocap_action = target_action
        self.report({'INFO'}, "成功重定向动画数据。")
        for region in context.area.regions:
            region.tag_redraw()
        return {'FINISHED'}
