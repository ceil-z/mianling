import bpy
from bpy.types import Action, FCurve, ID
from bpy_extras import anim_utils


def find_slot_by_handle(action: Action, handle: int, id_type: str = None):
    """
    Find a slot by its handle in the action.

    params:
        action: bpy.types.Action
        handle: int - the handle of the slot to find
        id_type: str - the type of ID to filter by (optional)

    returns:
        slot: bpy.types.ActionSlot - the slot with the given handle
    """
    for slot in action.slots:
        if slot.handle == handle:
            if id_type is None or slot.target_id_type == id_type:
                return slot
    return None


def get_active_animation_fcurves_from_id(id: ID = None) -> list[FCurve]:
    """
    Get the active animation fcurves from the ID, if there are any.

    params:
        id: bpy.types.ID - the ID to get the fcurves from

    returns:
        fcurves: list[bpy.types.FCurve] - the fcurves of the animation
    """
    if id is None:
        return []
    adt = id.animation_data
    if not adt:
        return []
    action = adt.action
    if not action:
        return []
    if bpy.app.version >= (4, 4, 0):
        slot = adt.action_slot
        # Slot can be None when action is assigned but no slot is active yet
        if slot is None:
            return []
        channelbag = anim_utils.action_get_channelbag_for_slot(action, slot)
        if not channelbag:
            channelbag = action_ensure_channelbag_for_slot(action, slot)
        fcurves = channelbag.fcurves
    else:
        fcurves = action.fcurves
    return fcurves


def get_slots_of_id_type(action: Action, target_id_type: str) -> list:
    """
    Get the slots of the given ID type from the action.

    params:
        action: bpy.types.Action
        id_type: str - the type of ID to get the slots from

    returns:
        slots: list[bpy.types.ActionSlot] - the slots of the given ID type
    """
    slots = []
    for slot in action.slots:
        if slot.target_id_type == target_id_type:
            slots.append(slot)
    return slots


def get_valid_slots_for_id(action: Action, target_id: ID) -> list:
    """
    Get the valid slots for the given ID from the action.

    params:
        action: bpy.types.Action
        target_id: bpy.types.ID - the ID to get the slots for

    returns:
        slots: list[bpy.types.ActionSlot] - the valid slots for the given ID
    """
    slots = []
    for slot in action.slots:
        if slot.target_id_type == target_id.id_type:
            slots.append(slot)
    return slots

def action_ensure_channelbag_for_slot(action: Action, slot):
    """ (wrapper for bpy_extras with versioning) Ensure a layer and a keyframe strip exists, then ensure that strip has a channelbag for the slot."""
    if bpy.app.version >= (5, 0, 0):
        return anim_utils.action_ensure_channelbag_for_slot(action, slot)
    else:
        return anim_utils._ensure_channelbag_exists(action, slot)

def action_get_first_suitable_slot(action: Action, target_id_type: str='OBJECT'):
    """Return the first Slot of the given Action that's suitable for the given ID type.

    Typically you should not need this function; when an Action is assigned to a
    data-block, just use the slot that was assigned along with it.
    """
    if bpy.app.version >= (5, 0, 0):
        return anim_utils.action_get_first_suitable_slot(action, target_id_type)
    else:
        if not action:
            return None
        slot_types = ('UNSPECIFIED', target_id_type)
        for slot in action.slots:
            if slot.target_id_type in slot_types:
                return slot
        return None

def get_action_fcurves(action: Action, slot=None, id:ID=None, id_type:str='OBJECT', ensure=False):
    """
    Wrapper for compatibility with 4.4 onwards.
    Get the fcurves from the given slot.

    params:
        action: bpy.types.Action
        slot: bpy.types.ActionSlot - the slot to get the fcurves from
        id: bpy.types.ID - the ID to get the slot for (if slot is None)
        id_type: str - the type of ID to get the slot for (if slot is None)

    returns:
        fcurves: list[bpy.types.FCurve] - the fcurves of the slot
    """
    if bpy.app.version >= (4, 4, 0):
        id_type = id.id_type if id is not None else id_type
        if slot is None:
            if (slot := action_get_first_suitable_slot(action, id_type)):
                pass
            elif ensure:
                slot = action.slots.new(id_type=id_type, name=id.name if id is not None else "DefaultSlot")
            else:
                return []
        channelbag = anim_utils.action_get_channelbag_for_slot(action, slot)
        if not channelbag:
            if ensure:
                channelbag = action_ensure_channelbag_for_slot(action, slot)
            else:
                return []
        fcurves = channelbag.fcurves
    else:
        fcurves = action.fcurves
    return fcurves

