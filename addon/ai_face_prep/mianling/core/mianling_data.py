# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
import os
import pathlib

import addon_utils
import bpy

from . import arkit_shapes as shapes
from .. import ADDON_PACKAGE

RIG_FILE = 'resources/FaceitRig.blend'
CONTROL_RIG_FILE = 'resources/FaceitControlRig.blend'
LANDMARKS_FILE = 'resources/FaceitLandmarks.blend'
RETARGET_PRESETS = 'resources/retarget_presets/'
EXPRESSION_PRESETS = 'resources/expressions/'
EXPRESSION_PRESETS_RIGIFY_NEW = 'resources/expressions/new_rigify_rig/'
ARKIT_REFERENCE_MODEL = 'resources/apple_shapes_reference.blend'

MIANLING_VERTEX_GROUPS = [
    'mianling_right_eyeball',
    'mianling_left_eyeball',
    'mianling_left_eyes_other',
    'mianling_right_eyes_other',
    'mianling_upper_teeth',
    'mianling_lower_teeth',
    'mianling_tongue',
    'mianling_eyelashes',
    'mianling_rigid',
    'mianling_main',
    'mianling_facial_hair',
]

GROUP_COLORS_LIGHT = {
    'mianling_right_eyeball': (1.0, 0.0, 0.0, 1.0),     # Red
    'mianling_left_eyeball': (0.0, 1.0, 0.0, 1.0),     # Green
    'mianling_left_eyes_other': (0.0, 0.0, 1.0, 1.0),     # Blue
    'mianling_right_eyes_other': (1.0, 1.0, 0.0, 1.0),     # Yellow
    'mianling_upper_teeth': (0.5, 0.0, 0.5, 1.0),     # Purple
    'mianling_lower_teeth': (1.0, 0.5, 0.0, 1.0),     # Orange
    'mianling_tongue': (0.0, 1.0, 1.0, 1.0),     # Cyan
    'mianling_eyelashes': (1.0, 0.0, 1.0, 1.0),     # Magenta
    'mianling_rigid': (0.0, 0.5, 0.5, 1.0),     # Teal
    'mianling_main': (1.0, 0.5, 0.5, 1.0),     # Pink
    'mianling_facial_hair': (0.5, 1.0, 0.0, 1.0)      # Lime
}
GROUP_COLORS_DARK = {
    'mianling_right_eyeball': (0.5, 0.0, 0.0, 1.0),     # Dark Red
    'mianling_left_eyeball': (0.0, 0.5, 0.0, 1.0),     # Dark Green
    'mianling_left_eyes_other': (0.0, 0.0, 0.5, 1.0),     # Dark Blue
    'mianling_right_eyes_other': (0.5, 0.5, 0.0, 1.0),     # Dark Yellow
    'mianling_upper_teeth': (0.25, 0.0, 0.25, 1.0),   # Dark Purple
    'mianling_lower_teeth': (0.5, 0.25, 0.0, 1.0),    # Dark Orange
    'mianling_tongue': (0.0, 0.5, 0.5, 1.0),     # Dark Cyan
    'mianling_eyelashes': (0.5, 0.0, 0.5, 1.0),     # Dark Magenta
    'mianling_rigid': (0.0, 0.25, 0.25, 1.0),   # Dark Teal
    'mianling_main': (0.5, 0.25, 0.25, 1.0),   # Dark Pink
    'mianling_facial_hair': (0.25, 0.5, 0.0, 1.0)     # Dark Lime
}


def get_addon_dir():
    return pathlib.Path(os.path.dirname(__file__)).parent.resolve()


def get_resource_dir(context=None):
    """Return the chosen resource folder (not an external addon package)."""
    ctx = context or bpy.context
    try:
        addon = ctx.preferences.addons.get(ADDON_PACKAGE)
        selected = addon.preferences.asset_directory if addon and addon.preferences else ""
    except (AttributeError, KeyError):
        selected = ""
    if selected:
        return pathlib.Path(bpy.path.abspath(selected)).expanduser().resolve()
    return get_addon_dir() / "resources"


def _resource_path(relative_path, require=True, context=None):
    # The original constants begin with resources/. Keep filenames intact.
    relative = pathlib.PurePosixPath(relative_path)
    if not relative.parts or relative.parts[0] != "resources":
        raise ValueError("无效的内部资源路径")
    path = get_resource_dir(context).joinpath(*relative.parts[1:])
    if require and not path.exists():
        raise FileNotFoundError(
            f"面灵资源缺失：{path}。请在插件偏好设置中指定合法取得的 resources 文件夹。"
        )
    return str(path)


def missing_core_resources(context=None):
    paths = [
        RIG_FILE, CONTROL_RIG_FILE, LANDMARKS_FILE, ARKIT_REFERENCE_MODEL,
        EXPRESSION_PRESETS + "arkit_expressions.face",
        EXPRESSION_PRESETS + "a2f_46_expressions.face",
        EXPRESSION_PRESETS + "phoneme_expressions.face",
        EXPRESSION_PRESETS + "tongue_expressions.face",
    ]
    return [name for name in paths
            if not pathlib.Path(_resource_path(name, require=False, context=context)).is_file()]


def missing_binding_resources(context=None):
    paths = (RIG_FILE, LANDMARKS_FILE, EXPRESSION_PRESETS + "arkit_expressions.face")
    return [name for name in paths
            if not pathlib.Path(_resource_path(name, require=False, context=context)).is_file()]


def get_retargeting_presets():
    return _resource_path(RETARGET_PRESETS, require=False)


def get_expression_presets(rig_type='FACEIT'):
    if rig_type == 'RIGIFY_NEW':
        return _resource_path(EXPRESSION_PRESETS_RIGIFY_NEW)
    return _resource_path(EXPRESSION_PRESETS)


def get_rig_file():
    return _resource_path(RIG_FILE)


def get_control_rig_file():
    return _resource_path(CONTROL_RIG_FILE)


def get_landmarks_file():
    return _resource_path(LANDMARKS_FILE)


def get_arkit_reference():
    return _resource_path(ARKIT_REFERENCE_MODEL)


LIVE_MOCAP_DEFAULT_SETTINGS = {
    'FACECAP': {
        'address': '0.0.0.0',
        'port': 19001,
        'rotation_units': 'DEG',
        'can_animate_head_rotation': True,
        'can_animate_head_location': True,
        'can_animate_eye_rotation': True,
    },
    'EPIC': {
        'address': '0.0.0.0',
        'port': 21111,
        'rotation_units': 'RAD',
        'can_animate_head_rotation': True,
        'can_animate_head_location': False,
        'can_animate_eye_rotation': True,
    },
    'IFACIALMOCAP': {
        'address': '0.0.0.0',
        'port': 49984,
        'rotation_units': 'DEG',
        'can_animate_head_rotation': True,
        'can_animate_head_location': True,
        'can_animate_eye_rotation': True,
        'head_location_multiplier': 100,
    },
    'A2F': {
        'can_animate_head_rotation': False,
        'can_animate_head_location': False,
        'can_animate_eye_rotation': False,
    },
}


def get_engine_settings(engine):
    scene = bpy.context.scene
    engine_settings = scene.mianling_live_mocap_settings.get(engine)
    return engine_settings


def get_arkit_shape_data():
    '''Returns list of the original arkit expression names'''
    return shapes.ARKIT['Data']


def get_face_cap_shape_data():
    '''Returns list of the original arkit expression names'''
    return shapes.FACECAP['Data']


def get_epic_shape_data():
    '''Returns list of the original arkit expression names'''
    return shapes.EPIC['Data']


def get_a2f_shape_data():
    '''Returns list of the original arkit expression names'''
    return shapes.A2F['Data']


def get_tongue_shape_data():
    '''Returns list of the original arkit expression names'''
    return shapes.TONGUE['Data']


def get_phonemes_shape_data():
    '''Returns list of the original arkit expression names'''
    return shapes.PHONEMES['Data']


def get_rigify_bone_from_old_name(bone_name):
    RIGIFY_OLD_TO_NEW = {
        'lips.L': 'lip_end.L.001',
        'lips.R': 'lip_end.R.001',
        'tongue_master': 'tongue',
        'tongue': 'tweak_tongue',
        'tongue.001': 'tweak_tongue.001',
        'tongue.002': 'tweak_tongue.002',
        'tongue.003': 'tweak_tongue.003',
        'nose.005': 'nose_end.004',
        'chin.002': 'chin_end.001',
        'eyes': 'eye_common',
    }
    return RIGIFY_OLD_TO_NEW.get(bone_name, bone_name)


def get_shape_data_for_mocap_engine(mocap_engine=None):
    '''Takes the original expression name and returns the new index for the specified mocap engine
    @arkit_name: must be in ARKIT['Names']
    @mocap_engine: value in [ARKIT, FACECAP, EPIC]
    '''
    if not mocap_engine:
        return
    if mocap_engine == 'ARKIT':
        return get_arkit_shape_data()
    elif mocap_engine in 'FACECAP':
        return get_face_cap_shape_data()
    elif mocap_engine == 'EPIC':
        return get_epic_shape_data()
    elif mocap_engine == 'A2F':
        return get_a2f_shape_data()
    elif mocap_engine == 'IFACIALMOCAP':
        return get_face_cap_shape_data()


def get_list_mianling_groups():
    ''' Returns the faceit vertex group names. '''
    return MIANLING_VERTEX_GROUPS.copy()


def get_face_region_items(self, context):
    ''' Returns the regions dictionary keys as enum items '''
    region_items = []
    for r in FACE_REGIONS_BASE.keys():
        region_items.append((r, r, r))
    return region_items


def get_regions_dict():
    ''' Returns a dictionary with the shape names as keys and the region as value '''
    region_dict = {}
    for region, shapes in FACE_REGIONS_BASE.items():
        for shape in shapes:
            region_dict[shape] = region
    return region_dict


FACE_REGIONS_BASE = {
    'Eyes': [
        'eyeLookDownLeft',
        'eyeLookInLeft',
        'eyeLookOutLeft',
        'eyeLookUpLeft',
        'eyeLookDownRight',
        'eyeLookInRight',
        'eyeLookOutRight',
        'eyeLookUpRight',
        'eyesLookLeft',
        'eyesLookRight',
        'eyesLookUp',
        'eyesLookDown',
    ],
    'Eyelids': [
        'eyeBlinkLeft',
        'eyeBlinkRight',
        'eyeSquintLeft',
        'eyeWideLeft',
        'eyeSquintRight',
        'eyeWideRight',
        'eyesCloseL',
        'eyesCloseR',
        'eyesUpperLidRaiserL',
        'eyesUpperLidRaiserR',
        'squintL',
        'squintR',
    ],
    'Brows': [
        'browDownLeft',
        'browDownRight',
        'browInnerUp',
        'browOuterUpLeft',
        'browOuterUpRight',
        'browLowerL',
        'browLowerR',
        'innerBrowRaiserL',
        'innerBrowRaiserR',
        'outerBrowRaiserL',
        'outerBrowRaiserR',
    ],
    'Cheeks': [
        'cheekPuff',
        'cheekSquintLeft',
        'cheekSquintRight',
        'cheekRaiserL',
        'cheekRaiserR',
        'cheekPuffL',
        'cheekPuffR',
    ],
    'Nose': [
        'noseSneerLeft',
        'noseSneerRight',
        'noseWrinklerL',
        'noseWrinklerR',
    ],
    'Mouth': [
        'jawForward',
        'jawLeft',
        'jawRight',
        'jawOpen',
        'mouthClose',
        'mouthFunnel',
        'mouthPucker',
        'mouthRight',
        'mouthLeft',
        'mouthSmileLeft',
        'mouthSmileRight',
        'mouthFrownRight',
        'mouthFrownLeft',
        'mouthDimpleLeft',
        'mouthDimpleRight',
        'mouthStretchLeft',
        'mouthStretchRight',
        'mouthRollLower',
        'mouthRollUpper',
        'mouthShrugLower',
        'mouthShrugUpper',
        'mouthPressLeft',
        'mouthPressRight',
        'mouthLowerDownLeft',
        'mouthLowerDownRight',
        'mouthUpperUpLeft',
        'mouthUpperUpRight',
        'aa_ah_ax_01',
        'aa_02',
        'ao_03',
        'ey_eh_uh_04',
        'er_05',
        'y_iy_ih_ix_06',
        'w_uw_07',
        'ow_08',
        'aw_09',
        'oy_10',
        'ay_11',
        'h_12',
        'r_13',
        'l_14',
        's_z_15',
        'sh_ch_jh_zh_16',
        'th_dh_17',
        'f_v_18',
        'd_t_n_19',
        'k_g_ng_20',
        'p_b_m_21',
        'jawDrop',
        'jawDropLipTowards',
        'jawThrust',
        'jawSlideLeft',
        'jawSlideRight',
        'mouthSlideLeft',
        'mouthSlideRight',
        'dimplerL',
        'dimplerR',
        'lipCornerPullerL',
        'lipCornerPullerR',
        'lipCornerDepressorL',
        'lipCornerDepressorR',
        'lipStretcherL',
        'lipStretcherR',
        'upperLipRaiserL',
        'upperLipRaiserR',
        'lowerLipDepressorL',
        'lowerLipDepressorR',
        'chinRaiser',
        'lipPressor',
        'pucker',
        'funneler',
        'lipSuck',

    ],
    'Tongue': [
        'tongueOut',
        'tongueBack',
        'tongueTwistLeft',
        'tongueTwistRight',
        'tongueLeft',
        'tongueRight',
        'tongueWide',
        'tongueThin',
        'tongueCurlUp',
        'tongueCurlUp',
        'tongueCurlUp',
        'tongueCurlDown',
    ],
    'Other': [
    ]
}

MIANLING_BONES = [
    'MCH-eyes_parent', 'eyes', 'eye.L', 'eye.R', 'DEF-face', 'DEF-forehead.L', 'DEF-forehead.R', 'DEF-forehead.L.001',
    'DEF-forehead.R.001', 'DEF-forehead.L.002', 'DEF-forehead.R.002', 'DEF-temple.L', 'DEF-temple.R', 'master_eye.L',
    'brow.B.L', 'DEF-brow.B.L', 'brow.B.L.001', 'DEF-brow.B.L.001', 'brow.B.L.002', 'DEF-brow.B.L.002', 'brow.B.L.003',
    'DEF-brow.B.L.003', 'brow.B.L.004', 'lid.B.L', 'lid.B.L.001', 'lid.B.L.002', 'lid.B.L.003', 'lid.T.L',
    'lid.T.L.001', 'lid.T.L.002', 'lid.T.L.003', 'MCH-eye.L', 'DEF_eye.L', 'MCH-eye.L.001', 'MCH-lid.B.L',
    'DEF-lid.B.L', 'MCH-lid.B.L.001', 'DEF-lid.B.L.001', 'MCH-lid.B.L.002', 'DEF-lid.B.L.002', 'MCH-lid.B.L.003',
    'DEF-lid.B.L.003', 'MCH-lid.T.L', 'DEF-lid.T.L', 'MCH-lid.T.L.001', 'DEF-lid.T.L.001', 'MCH-lid.T.L.002',
    'DEF-lid.T.L.002', 'MCH-lid.T.L.003', 'DEF-lid.T.L.003', 'master_eye.R', 'brow.B.R', 'DEF-brow.B.R', 'brow.B.R.001',
    'DEF-brow.B.R.001', 'brow.B.R.002', 'DEF-brow.B.R.002', 'brow.B.R.003', 'DEF-brow.B.R.003', 'brow.B.R.004',
    'lid.B.R', 'lid.B.R.001', 'lid.B.R.002', 'lid.B.R.003', 'lid.T.R', 'lid.T.R.001', 'lid.T.R.002', 'lid.T.R.003',
    'MCH-eye.R', 'DEF_eye.R', 'MCH-eye.R.001', 'MCH-lid.B.R', 'DEF-lid.B.R', 'MCH-lid.B.R.001', 'DEF-lid.B.R.001',
    'MCH-lid.B.R.002', 'DEF-lid.B.R.002', 'MCH-lid.B.R.003', 'DEF-lid.B.R.003', 'MCH-lid.T.R', 'DEF-lid.T.R',
    'MCH-lid.T.R.001', 'DEF-lid.T.R.001', 'MCH-lid.T.R.002', 'DEF-lid.T.R.002', 'MCH-lid.T.R.003', 'DEF-lid.T.R.003',
    'jaw_master', 'chin', 'DEF-chin', 'chin.001', 'DEF-chin.001', 'chin.L', 'DEF-chin.L', 'chin.R', 'DEF-chin.R', 'jaw',
    'DEF-jaw', 'jaw.L.001', 'DEF-jaw.L.001', 'jaw.R.001', 'DEF-jaw.R.001', 'MCH-tongue.001', 'tongue.001',
    'DEF-tongue.001', 'MCH-tongue.002', 'tongue.002', 'DEF-tongue.002', 'tongue_master', 'tongue', 'DEF-tongue',
    'tongue.003', 'teeth.B', 'DEF-teeth.B', 'brow.T.L', 'DEF-cheek.T.L', 'DEF-brow.T.L', 'brow.T.L.001',
    'DEF-brow.T.L.001', 'brow.T.L.002', 'DEF-brow.T.L.002', 'brow.T.L.003', 'DEF-brow.T.L.003', 'brow.T.R',
    'DEF-cheek.T.R', 'DEF-brow.T.R', 'brow.T.R.001', 'DEF-brow.T.R.001', 'brow.T.R.002', 'DEF-brow.T.R.002',
    'brow.T.R.003', 'DEF-brow.T.R.003', 'jaw.L', 'DEF-jaw.L', 'jaw.R', 'DEF-jaw.R', 'nose', 'DEF-nose', 'nose.L',
    'DEF-nose.L', 'nose.R', 'DEF-nose.R', 'MCH-mouth_lock', 'MCH-jaw_master', 'lip.B', 'DEF-lip.B.L', 'DEF-lip.B.R',
    'chin.002', 'MCH-jaw_master.001', 'lip.B.L.001', 'DEF-lip.B.L.001', 'lip.B.R.001', 'DEF-lip.B.R.001',
    'MCH-jaw_master.002', 'cheek.B.L.001', 'DEF-cheek.B.L.001', 'cheek.B.R.001', 'DEF-cheek.B.R.001', 'lips.L',
    'DEF-cheek.B.L', 'lips.R', 'DEF-cheek.B.R', 'MCH-jaw_master.003', 'lip.T.L.001', 'DEF-lip.T.L.001', 'lip.T.R.001',
    'DEF-lip.T.R.001', 'lip.T', 'DEF-lip.T.L', 'DEF-lip.T.R', 'nose.005', 'MCH-jaw_master.004', 'nose_master',
    'nose.002', 'DEF-nose.002', 'nose.003', 'DEF-nose.003', 'nose.001', 'DEF-nose.001', 'nose.004', 'DEF-nose.004',
    'nose.L.001', 'DEF-nose.L.001', 'nose.R.001', 'DEF-nose.R.001', 'cheek.T.L.001', 'DEF-cheek.T.L.001',
    'cheek.T.R.001', 'DEF-cheek.T.R.001', 'DEF_forhead_01.L', 'DEF_forhead_02.L', 'DEF_forhead_03.L',
    'DEF_forhead_04.L', 'DEF_forhead_01.R', 'DEF_forhead_02.R', 'DEF_forhead_03.R', 'DEF_forhead_04.R', 'teeth.T',
    'DEF-teeth.T']

MIANLING_CTRL_BONES = [
    'eyes', 'eye.L', 'eye.R', 'brow.B.L', 'brow.B.L.001', 'brow.B.L.002', 'brow.B.L.003', 'brow.B.L.004', 'lid.B.L',
    'lid.B.L.001', 'lid.B.L.002', 'lid.B.L.003', 'lid.T.L', 'lid.T.L.001', 'lid.T.L.002', 'lid.T.L.003', 'brow.B.R',
    'brow.B.R.001', 'brow.B.R.002', 'brow.B.R.003', 'brow.B.R.004', 'lid.B.R', 'lid.B.R.001', 'lid.B.R.002',
    'lid.B.R.003', 'lid.T.R', 'lid.T.R.001', 'lid.T.R.002', 'lid.T.R.003', 'jaw_master', 'chin', 'chin.001', 'chin.L',
    'chin.R', 'jaw', 'jaw.L.001', 'jaw.R.001', 'tongue.001', 'tongue.002', 'tongue_master', 'tongue', 'tongue.003',
    'teeth.B', 'brow.T.L', 'brow.T.L.001', 'brow.T.L.002', 'brow.T.L.003', 'brow.T.R', 'brow.T.R.001', 'brow.T.R.002',
    'brow.T.R.003', 'jaw.L', 'jaw.R', 'nose', 'nose.L', 'nose.R', 'lip.B', 'chin.002', 'lip.B.L.001', 'lip.B.R.001',
    'cheek.B.L.001', 'cheek.B.R.001', 'lips.L', 'lips.R', 'lip.T.L.001', 'lip.T.R.001', 'lip.T', 'nose.005',
    'nose_master', 'nose.002', 'nose.003', 'nose.001', 'nose.004', 'nose.L.001', 'nose.R.001', 'cheek.T.L.001',
    'cheek.T.R.001', 'teeth.T']

MOD_TYPE_ICON_DICT = {
    'DATA_TRANSFER': 'MOD_DATA_TRANSFER',
    'MESH_CACHE': 'MOD_MESHDEFORM',
    'MESH_SEQUENCE_CACHE': 'MOD_MESHDEFORM',
    'NORMAL_EDIT': 'MOD_NORMALEDIT',
    'WEIGHTED_NORMAL': 'MOD_NORMALEDIT',
    'UV_PROJECT': 'MOD_UVPROJECT',
    'UV_WARP': 'MOD_UVPROJECT',
    'VERTEX_WEIGHT_EDIT': 'MOD_VERTEX_WEIGHT',
    'VERTEX_WEIGHT_MIX': 'MOD_VERTEX_WEIGHT',
    'VERTEX_WEIGHT_PROXIMITY': 'MOD_VERTEX_WEIGHT',
    'ARRAY': 'MOD_ARRAY',
    'BEVEL': 'MOD_BEVEL',
    'BOOLEAN': 'MOD_BOOLEAN',
    'BUILD': 'MOD_BUILD',
    'DECIMATE': 'MOD_DECIM',
    'EDGE_SPLIT': 'MOD_EDGESPLIT',
    'NODES': 'GEOMETRY_NODES',
    'MASK': 'MOD_MASK',
    'MIRROR': 'MOD_MIRROR',
    'MESH_TO_VOLUME': 'VOLUME_DATA',
    'MULTIRES': 'MOD_MULTIRES',
    'REMESH': 'MOD_REMESH',
    'SCREW': 'MOD_SCREW',
    'SKIN': 'MOD_SKIN',
    'SOLIDIFY': 'MOD_SOLIDIFY',
    'SUBSURF': 'MOD_SUBSURF',
    'TRIANGULATE': 'MOD_TRIANGULATE',
    'VOLUME_TO_MESH': 'VOLUME_DATA',
    'WELD': 'AUTOMERGE_OFF',
    'WIREFRAME': 'MOD_WIREFRAME',
    'ARMATURE': 'MOD_ARMATURE',
    'CAST': 'MOD_CAST',
    'CURVE': 'MOD_CURVE',
    'DISPLACE': 'MOD_DISPLACE',
    'HOOK': 'HOOK',
    'LAPLACIANDEFORM': 'MOD_MESHDEFORM',
    'LATTICE': 'MOD_LATTICE',
    'MESH_DEFORM': 'MOD_MESHDEFORM',
    'SHRINKWRAP': 'MOD_SHRINKWRAP',
    'SIMPLE_DEFORM': 'MOD_SIMPLEDEFORM',
    'SMOOTH': 'MOD_SMOOTH',
    'CORRECTIVE_SMOOTH': 'MOD_SMOOTH',
    'LAPLACIANSMOOTH': 'MOD_SMOOTH',
    'SURFACE_DEFORM': 'MOD_MESHDEFORM',
    'WARP': 'MOD_WARP',
    'WAVE': 'MOD_WAVE',
    'VOLUME_DISPLACE': 'VOLUME_DATA',
    'CLOTH': 'MOD_CLOTH',
    'COLLISION': 'MOD_PHYSICS',
    'DYNAMIC_PAINT': 'MOD_DYNAMICPAINT',
    'EXPLODE': 'MOD_EXPLODE',
    'FLUID': 'MOD_FLUIDSIM',
    'OCEAN': 'MOD_OCEAN',
    'PARTICLE_INSTANCE': 'MOD_PARTICLE_INSTANCE',
    'PARTICLE_SYSTEM': 'MOD_PARTICLES',
    'SOFT_BODY': 'MOD_SOFT',
    'SURFACE': 'MODIFIER',
}

BAKE_MOD_TYPES = [
    'ARMATURE', 'CAST', 'CURVE', 'DISPLACE', 'HOOK', 'LAPLACIANDEFORM', 'LATTICE', 'MESH_DEFORM', 'SHRINKWRAP',
    'SIMPLE_DEFORM', 'SMOOTH', 'CORRECTIVE_SMOOTH', 'LAPLACIANSMOOTH', 'SURFACE_DEFORM', 'WARP', 'WAVE',
    'VOLUME_DISPLACE', 'DATA_TRANSFER', 'MESH_CACHE', 'MESH_SEQUENCE_CACHE', 'VERTEX_WEIGHT_EDIT', 'VERTEX_WEIGHT_MIX',
    'VERTEX_WEIGHT_PROXIMITY', 'CLOTH', 'NODES']

# HIDE_MOD_TYPES = ['SURFACE_DEFORM']
GENERATORS = [
    'ARRAY',
    'BEVEL',
    'BOOLEAN',
    'BUILD',
    'DECIMATE',
    'EDGE_SPLIT',
    'MASK',
    'MIRROR',
    'MULTIRES',
    'REMESH',
    'SCREW',
    'SKIN',
    'SOLIDIFY',
    'SUBSURF',
    'TRIANGULATE',
    'WELD',
    'WIREFRAME',
    'NODES'
]

DEFORMERS = [
    'ARMATURE',
    'CAST',
    'CURVE',
    'DISPLACE',
    'HOOK',
    'LAPLACIANDEFORM',
    'LAPLACIANSMOOTH',
    'LATTICE',
    'MESH_DEFORM',
    'SHRINKWRAP',
    'SIMPLE_DEFORM',
    'SMOOTH',
    'WARP',
    'WAVE',
    'SURFACE_DEFORM',
    'CLOTH',
    'SOFT_BODY',
]


def append_template_object(filepath, source_name, object_type):
    """Append exactly one original template by its library name, not an
    existing scene object. Keep referenced mesh/rig widget IDs attached."""
    with bpy.data.libraries.load(filepath, link=False) as (source, target):
        if source_name in source.objects:
            selected = source_name
        else:
            # Some supplied control templates have a version suffix.
            matches = [name for name in source.objects
                       if name.startswith(source_name)]
            if len(matches) != 1:
                raise RuntimeError("面灵模板缺失或名称不唯一：" + source_name)
            selected = matches[0]
        target.objects = [selected]
    obj = target.objects[0] if target.objects else None
    if obj is None or obj.type != object_type:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
        raise RuntimeError("面灵模板类型不匹配：" + source_name)
    # Translate the source template's own identifying custom properties.
    # Only touch the newly appended object and its new, single-user data.
    for owner in (obj, getattr(obj, "data", None)):
        if owner is None or (owner is not obj and getattr(owner, "users", 1) > 1):
            continue
        for key in list(owner.keys()):
            if key.startswith("faceit_"):
                new_key = "mianling_" + key[len("faceit_"):]
            elif key in ("ctrl_rig_id", "ctrl_rig_version"):
                new_key = "mianling_" + key
            else:
                continue
            if new_key not in owner:
                value = owner[key]
                # Copy primitive identifiers. Other complex custom data is kept
                # untouched rather than making unsupported assumptions.
                if isinstance(value, (str, int, float, bool)):
                    owner[new_key] = value
                    del owner[key]
    return obj
