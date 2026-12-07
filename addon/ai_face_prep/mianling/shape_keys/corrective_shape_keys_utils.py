
import bpy

from ..animate.anim_utils import get_action_fcurves
from ..core.mianling_utils import get_mianling_objects_list
from ..core.shape_key_utils import has_shape_keys

CORRECTIVE_SK_ACTION_NAME = 'mianling_corrective_shape_keys'


def reevaluate_corrective_shape_keys(expression_list=None, objects=None):
    ''' Re-evaluate the keyframes and properties (in @expression_list) in correspondence to the found corrective shape keys (on @objects). '''
    if not expression_list:
        expression_list = bpy.context.scene.mianling_expression_list
    if not objects:
        objects = get_mianling_objects_list()

    for obj in objects:
        if has_shape_keys(obj):
            found_corrective_shapes = False
            for exp_item in expression_list:
                corr_sk = obj.data.shape_keys.key_blocks.get('mianling_cc_' + exp_item.name)
                if corr_sk:
                    corr_sk.mute = False
                    exp_item.corr_shape_key = True
                    keyframe_corrective_sk_action(exp_item)
                    found_corrective_shapes = True
            if found_corrective_shapes:
                a = get_corrective_sk_action()
                if not getattr(obj.data.shape_keys, 'animation_data'):
                    obj.data.shape_keys.animation_data_create()
                obj.data.shape_keys.animation_data.action = a


def mute_corrective_shape_keys(expression_list=None, objects=None):
    '''Mute all corrective shape keys'''
    if not expression_list:
        expression_list = bpy.context.scene.mianling_expression_list
    if not objects:
        objects = get_mianling_objects_list()

    for obj in objects:
        if has_shape_keys(obj):
            found_corrective_shapes = False
            for exp_item in expression_list:
                corr_sk = obj.data.shape_keys.key_blocks.get('mianling_cc_' + exp_item.name)
                if corr_sk:
                    corr_sk.mute = True
                    found_corrective_shapes = True
            if found_corrective_shapes:
                if obj.data.shape_keys.animation_data:
                    if obj.data.shape_keys.animation_data.action == get_corrective_sk_action():
                        obj.data.shape_keys.animation_data.action = None


def get_corrective_sk_action(clear_invalid_fcurves=True, create=True):
    '''Return the corrective shape key action. 
        @clear_invalid_fcurves: If True, remove all fcurves that are not corrective shape keys.
        @create: create the action if it doesn't exist.
    '''
    action = bpy.data.actions.get(CORRECTIVE_SK_ACTION_NAME)
    if not action:
        if create:
            action = bpy.data.actions.new(CORRECTIVE_SK_ACTION_NAME)
            action.use_fake_user = True
    elif clear_invalid_fcurves:
        fcurves = get_action_fcurves(action, id_type='KEY', ensure=False)
        # Purge old data-paths not valid — collect first to avoid skipping during iteration
        invalid_fcs = [fc for fc in fcurves if not fc.data_path.startswith('key_blocks["mianling_cc_') or not fc.is_valid]
        for fc in reversed(invalid_fcs):
            fcurves.remove(fc)
    return action


def assign_corrective_sk_action(obj):

    action = get_corrective_sk_action()

    if has_shape_keys(obj):
        sk_id = obj.data.shape_keys
        adt = sk_id.animation_data
        if not adt:
            adt = sk_id.animation_data_create()
        adt.action = action
        if bpy.app.version >= (4, 4, 0):
            if len(adt.action_suitable_slots) > 0:
                adt.action_slot = adt.action_suitable_slots[0]


def keyframe_corrective_sk_action(expression_item):
    ''' Add the keyframes (0,1,0) for the corrective shape key corresponding to @expression_item. '''

    action = get_corrective_sk_action()

    frame = expression_item.frame

    data_path = 'key_blocks["mianling_cc_{}"].value'.format(expression_item.name)

    fcurves = get_action_fcurves(action, id_type='KEY', ensure=True)
    fc = fcurves.find(data_path)
    if fc:
        fcurves.remove(fc)

    fc = fcurves.new(data_path=data_path)

    fc.keyframe_points.insert(frame=frame - 9, value=0, options={'FAST'})
    fc.keyframe_points.insert(frame=frame, value=1, options={'FAST'})
    fc.keyframe_points.insert(frame=frame + 1, value=0, options={'FAST'})


def clear_all_corrective_shape_keys(objects, expression_list=None):

    for obj in objects:
        if has_shape_keys(obj):
            # Collect first, then remove in reverse to avoid index shifts
            keys_to_remove = [sk for sk in obj.data.shape_keys.key_blocks if sk.name.startswith('mianling_cc_')]
            for sk in reversed(keys_to_remove):
                obj.shape_key_remove(sk)
        else:
            continue

        if has_shape_keys(obj):
            if len(obj.data.shape_keys.key_blocks) == 1:
                obj.shape_key_clear()

    if expression_list:
        for exp_item in expression_list:
            exp_item.corr_shape_key = False

    a = get_corrective_sk_action(clear_invalid_fcurves=False, create=False)
    if a:
        bpy.data.actions.remove(a)


def remove_corrective_shape_key(expression_list, objects, expression_name=''):
    '''Removes a corrective shape key for a given @expression_name from all @objects'''

    expression_item = expression_list.get(expression_name)
    if not expression_item:
        print(f'couldnt find the expression {expression_name}')
        return

    corr_sk_name = 'mianling_cc_' + expression_name
    sk_found = False
    for obj in objects:
        print(obj.name)
        if has_shape_keys(obj):
            corr_sk = obj.data.shape_keys.key_blocks.get(corr_sk_name)
            if corr_sk:
                sk_found = True
                obj.shape_key_remove(corr_sk)
                if len(obj.data.shape_keys.key_blocks) == 1:
                    obj.shape_key_clear()
    if not sk_found:
        return False

    # check if a corrective shape key is still found on any of the other faceit objects
    corrective_sk_cleared = True
    for obj in get_mianling_objects_list():
        if has_shape_keys(obj):
            corr_sk = obj.data.shape_keys.key_blocks.get(corr_sk_name)
            if corr_sk:
                corrective_sk_cleared = False
                break

    if corrective_sk_cleared:
        expression_item.corr_shape_key = False
        a = bpy.data.actions.get(CORRECTIVE_SK_ACTION_NAME)
        if a:
            fcurves = get_action_fcurves(a, id_type='KEY', ensure=False)
            if fcurves:
                fc = fcurves.find(f'key_blocks["mianling_cc_{expression_name}"].value')
                if fc:
                    fcurves.remove(fc)
    return True


def get_objects_with_corrective_shape_key_for_expression(expression_name=''):
    '''Return list of objects that hold a corrective sk for the given expression.'''
    found_sk_objects = []
    objects = get_mianling_objects_list()
    for obj in objects:
        if has_shape_keys(obj):
            if 'mianling_cc_' + expression_name in obj.data.shape_keys.key_blocks:
                found_sk_objects.append(obj)
    return found_sk_objects
