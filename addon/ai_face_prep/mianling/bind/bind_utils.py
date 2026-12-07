import bmesh
import bpy
from bpy.types import Object
from mathutils import Matrix, Vector

from ..core.mianling_utils import clear_object_selection, set_active_object
from ..core.mesh_utils import (SelectionIslands, grow_selection_bmesh,
                               is_inside_dot, select_vertices,
                               shrink_selection_bmesh)
from ..core.modifier_utils import (get_armature_modifier,
                                   reorder_armature_in_modifier_stack)
from ..core.vgroup_utils import (assign_vertex_grp,
                                 remove_unused_vertex_groups,
                                 remove_zero_weights_from_verts,
                                 vertex_group_sanity_check)


def select_vertices_outside_face_hull(obj: Object, face_hull: Object) -> None:
    """
    Removes all weights outside of the facial area on the main face object.
    Args:
        face_obj (bpy.types.Object): the object
        face_hull (bpy.types.Object): the convex hull that encompasses the face
    """
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    # deselect all verts:
    for f in bm.faces:
        f.select = False
    bm.select_flush(False)
    # select all verts that are inside the facial hull
    # false positives included due to rounding errors
    for v in bm.verts:
        pt = obj.matrix_world @ v.co
        if is_inside_dot(pt, face_hull):
            v.select = True
    if any(v.select for v in bm.verts):
        # SelectionIslands finds and stores selected and non-selected islands
        selection_islands = SelectionIslands(bm.verts, selection_state=True)
        _selected_islands = selection_islands.get_islands()

        def _keep_only_biggest_island(islands, select_value):
            """
            Keep only the biggest island, all smaller should be added to/ removed from selection/non-selection
            Args
                islands (list) : list of list of vertices
                select_value (bool) : add to selection or remove from selection
            """
            if len(islands) > 1:
                biggest = max(islands, key=lambda x: len(x))
                for i in islands:
                    if len(i) < len(biggest):
                        for v in i:
                            v.select_set(select_value)
        # keep only the biggest island, the rest should be removed from selection
        _keep_only_biggest_island(_selected_islands, select_value=False)
        bm.select_flush(True)
        bm.select_flush(False)
        # Clean stray selected verts via erode + dilate (replaces EDIT mode select_less/more)
        shrink_selection_bmesh(bm)
        grow_selection_bmesh(bm)
        bm.to_mesh(obj.data)
        bm.free()
        # assign all vertices outside of the hull to the DEF-face vertex group
        v_face_inv = [v.index for v in obj.data.vertices if not v.select]
    else:
        bm.free()
        v_face_inv = [v.index for v in obj.data.vertices]
    assign_vertex_grp(obj, v_face_inv, 'DEF-face', overwrite=True)
    select_vertices(obj)


def scale_bind_objects(factor, objects, reverse=False):
    '''Scale objects relative to the world origin.'''
    s = factor if not reverse else (1.0 / factor)
    scale_matrix = Matrix.Scale(s, 4)
    for obj in objects:
        obj.matrix_world = scale_matrix @ obj.matrix_world


def data_transfer_vertex_groups(obj_from: Object, obj_to: Object, method='EDGE_NEAREST', cleanup: bool = True, debug: bool = False) -> None:
    """Legacy weight transfer using bpy.ops.object.data_transfer (EDGE_NEAREST)."""
    if not obj_from or not obj_to or obj_from == obj_to:
        if debug:
            print(f"[DATA_TRANSFER] Skipped: Invalid objects or same object")
        return
    if obj_from.type != 'MESH' or obj_to.type != 'MESH':
        if debug:
            print(f"[DATA_TRANSFER] Skipped: Non-mesh objects")
        return
    if not obj_from.vertex_groups:
        if debug:
            print(f"[DATA_TRANSFER] Skipped: No vertex groups on source")
        return
    if debug:
        vgroups_to_before = [g.name for g in obj_to.vertex_groups]

    active_obj = bpy.context.active_object
    if active_obj and bpy.context.mode != 'OBJECT':
        try:
            bpy.ops.object.mode_set(mode='OBJECT')
        except RuntimeError:
            pass

    # data_transfer transfers from active (source) to selected (destination)
    clear_object_selection()
    obj_to.select_set(state=True)
    set_active_object(obj_from.name)

    bpy.ops.object.data_transfer(
        data_type='VGROUP_WEIGHTS',
        use_create=True,
        vert_mapping=method,
        layers_select_src='ALL',
        layers_select_dst='NAME',
        mix_mode='ADD',
    )

    if debug:
        vgroups_to_after = [g.name for g in obj_to.vertex_groups]
        new_groups = set(vgroups_to_after) - set(vgroups_to_before)
        print(f"  Target vertex groups after ({len(vgroups_to_after)}): {vgroups_to_after}")
        if new_groups:
            print(f"  New vertex groups created: {list(new_groups)}")

    if cleanup:
        if vertex_group_sanity_check(obj_to):
            remove_zero_weights_from_verts(obj_to)


def update_eye_groups(obj):
    '''
    Update the eye groups on obj to match the current naming scheme.
    This is used when loading old rigs that used the old naming scheme.
    Args:
        @obj : the object
    '''
    if len(obj.vertex_groups) <= 0:
        return
    OLD_EYE_GRPS = (
        'mianling_right_eyeball',
        'mianling_left_eyeball',
    )
    for grp in obj.vertex_groups:
        if grp.name in OLD_EYE_GRPS:
            # merge into new groups
            if grp.name == 'mianling_right_eyeball':
                target_name = 'mianling_right_eyes_other'
            else:
                target_name = 'mianling_left_eyes_other'
            target_grp = obj.vertex_groups.get(target_name)
            if target_grp is None:
                target_grp = obj.vertex_groups.new(name=target_name)
            # add all vertices from old group to new group
            for v in obj.data.vertices:
                for g in v.groups:
                    if g.group == grp.index:
                        target_grp.add([v.index], 1.0, 'ADD')


def split_by_mianling_groups(obj):
    '''Split the object into parts by assigned faceit vertex groups'''

    clear_object_selection()
    set_active_object(obj.name)

    def _get_group_vertex_indices_from_edit_mesh(mesh_obj, group_index, only_single_group=False):
        bm = bmesh.from_edit_mesh(mesh_obj.data)
        bm.verts.ensure_lookup_table()
        deform_layer = bm.verts.layers.deform.active
        if deform_layer is None:
            return []

        vids = []
        for vert in bm.verts:
            dvert = vert[deform_layer]
            weight = dvert.get(group_index, 0.0)
            if weight <= 0.0:
                continue
            if only_single_group:
                non_zero_group_count = sum(1 for w in dvert.values() if w > 0.0)
                if non_zero_group_count != 1:
                    continue
            vids.append(vert.index)
        return vids

    groups_to_remove = []
    mianling_group_names = [grp.name for grp in list(obj.vertex_groups) if grp.name.startswith('mianling_')]

    if mianling_group_names:
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            for grp_name in mianling_group_names:
                grp = obj.vertex_groups.get(grp_name)
                if not grp:
                    continue

                vs = _get_group_vertex_indices_from_edit_mesh(
                    obj,
                    grp.index,
                    only_single_group=(grp_name == 'mianling_main'),
                )
                if not vs:
                    groups_to_remove.append(grp_name)
                    continue

                bm = bmesh.from_edit_mesh(obj.data)
                if len(vs) == len(bm.verts):
                    # No need to split, the object is already separated
                    break

                select_vertices(obj, vs, deselect_others=True)
                bpy.ops.mesh.separate(type='SELECTED')
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')

    for grp_name in groups_to_remove:
        grp = obj.vertex_groups.get(grp_name)
        if grp:
            obj.vertex_groups.remove(grp)

    split_objects = [split_obj for split_obj in bpy.context.selected_objects if split_obj.type == 'MESH']
    for s_obj in split_objects:
        if vertex_group_sanity_check(s_obj):
            remove_zero_weights_from_verts(s_obj)
            remove_unused_vertex_groups(s_obj)
    return split_objects


def create_facial_hull(context, lm_obj):
    '''Duplicates Landmarks mesh and creates a convex hull object from it. Encompasses the face.'''
    # Create an evaluated mesh from the landmarks (applies Mirror modifier etc.)
    dg = context.evaluated_depsgraph_get()
    new_mesh = bpy.data.meshes.new_from_object(lm_obj.evaluated_get(dg))
    face_hull = bpy.data.objects.new(lm_obj.name + "_hull", new_mesh)
    face_hull.matrix_world = lm_obj.matrix_world.copy()
    context.collection.objects.link(face_hull)
    # Build convex hull and scale in bmesh
    bm = bmesh.new()
    bm.from_mesh(face_hull.data)
    bmesh.ops.convex_hull(bm, input=bm.verts)
    # Scale relative to median point to include the whole deform area
    if bm.verts:
        bm.verts.ensure_lookup_table()
        median = sum((v.co for v in bm.verts), Vector()) / len(bm.verts)
        for v in bm.verts:
            offset = v.co - median
            v.co = median + Vector((offset.x * 2, offset.y * 1.1, offset.z * 1.2))
    bm.to_mesh(face_hull.data)
    bm.free()
    return face_hull


def add_mianling_armature_modifier(obj, rig):
    '''add mianling_ARMATURE modifier. Set the rig object as target. reorder and setup. return mod'''
    if obj is None:
        return
    mod = get_armature_modifier(obj, rig)
    if mod:
        obj.modifiers.remove(mod)
    mod = obj.modifiers.new(name='MianLing_Armature', type='ARMATURE')
    mod.object = rig
    reorder_armature_in_modifier_stack(obj, mod)
    mod.show_on_cage = True
    mod.show_in_editmode = True
    mod.show_viewport = True
    mod.show_render = True
    # set_bake_modifier_item(mod, set_bake=True, is_mianling_mod=True)
    return mod
