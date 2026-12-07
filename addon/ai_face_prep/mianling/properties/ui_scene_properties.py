# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
# Modified 2026-12-06: MianLing GPL compatibility fork; see FORK_NOTICE.md.
from bpy.props import (BoolProperty, EnumProperty, PointerProperty,
                       StringProperty)
from bpy.types import PropertyGroup, Scene

workspace_tab_dict = {
    'ALL': (
        ('SETUP', '设置', '注册角色网格与顶点组'),
        ('CREATE', '绑定', '定位地标、生成骨架与绑定'),
        ('EXPRESSIONS', '表情', '生成和编辑表情'),
        ('BAKE', '烘焙', '将骨骼表情烘焙为形态键'),
        ('SHAPES', '形态键', '目标形态键与重定向设置'),
        ('CONTROL', '控制', '表情控制器'),
        ('MOCAP', '面捕', '面部动作捕捉'),
    ),
    'RIG': (
        ('SETUP', '设置', '注册角色网格与顶点组'),
        ('CREATE', '绑定', '定位地标、生成骨架与绑定'),
        ('EXPRESSIONS', '表情', '生成和编辑表情'),
        ('BAKE', '烘焙', '将骨骼表情烘焙为形态键'),
    ),
    'MOCAP': (
        ('SETUP', '设置', '注册角色网格与顶点组'),
        ('SHAPES', '形态键', '目标形态键与重定向设置'),
        ('CONTROL', '控制', '表情控制器'),
        ('MOCAP', '面捕', '面部动作捕捉'),
    )
}


def _get_tab_items_from_workspace(self, context):
    workspaces = workspace_tab_dict[self.workspace]
    if context.scene.mianling_use_existing_armature:
        # remove the create tab
        workspaces = [w for w in workspaces if w[0] != 'CREATE']
    return workspaces


def update_tab(self, context):
    if context is None:
        return
    if self.workspace == 'ALL':
        self.all_tab = self.active_tab
    elif self.workspace == 'RIG':
        self.rig_tab = self.active_tab
    elif self.workspace == 'MOCAP':
        self.mocap_tab = self.active_tab


def update_workspace(self, context):
    if self.workspace == 'ALL':
        self.active_tab = self.all_tab
    elif self.workspace == 'RIG':
        self.active_tab = self.rig_tab
    elif self.workspace == 'MOCAP':
        self.active_tab = self.mocap_tab


class ML_PinPanels(PropertyGroup):
    # Setup
    MIANLING_PT_SetupRegister: BoolProperty()
    MIANLING_PT_SetupVertexGroups: BoolProperty()
    MIANLING_PT_BodyRigSetup: BoolProperty()
    # Rigging
    MIANLING_PT_Rigging: BoolProperty()
    MIANLING_PT_Landmarks: BoolProperty()
    # Expressoins
    MIANLING_PT_Expressions: BoolProperty()
    MIANLING_PT_ExpressionOptions: BoolProperty()
    # Bake Panel (Utils)
    MIANLING_PT_BakeExpressions: BoolProperty()
    MIANLING_PT_ShapeKeyUtils: BoolProperty()
    MIANLING_PT_RigUtils: BoolProperty()
    MIANLING_PT_Other: BoolProperty()
    # ARKit Shapes
    MIANLING_PT_TargetShapeLists: BoolProperty()
    MIANLING_PT_RetargetShapesSetup: BoolProperty()
    # Control Rig
    MIANLING_PT_ControlRig: BoolProperty()
    MIANLING_PT_ControlRigSettings: BoolProperty()
    MIANLING_PT_ControlRigAnimation: BoolProperty()
    MIANLING_PT_ControlRigUtils: BoolProperty()
    MIANLING_PT_ControlRigTargetShapes: BoolProperty()
    MIANLING_PT_ControlRigTargetObjects: BoolProperty()
    # Mocap
    MIANLING_PT_MocapUtils: BoolProperty()
    MIANLING_PT_MocapImporters: BoolProperty()
    MIANLING_PT_MocapLive: BoolProperty()
    MIANLING_PT_MocapSetup: BoolProperty()
    MIANLING_PT_RetargetFBX: BoolProperty()

    def get_pin(self, panel_idname):
        return getattr(self, panel_idname, 0)


class MianLingWorkspace(PropertyGroup):
    name: StringProperty()
    workspace: EnumProperty(
        name='面部动画工作区',
        items=(
            ('ALL', '全部', '显示所有功能'),
            ('RIG', '绑定', '仅显示面部绑定和形态键生成功能'),
            ('MOCAP', '面捕', '使用已有形态键进行面部动作捕捉'),
        ),
        default='ALL',
        update=update_workspace,
    )
    active_tab: EnumProperty(
        items=_get_tab_items_from_workspace,
        update=update_tab,
    )
    all_tab: StringProperty(
        default='SETUP',
        description='ALL 工作区时的活动选项卡。'
    )
    rig_tab: StringProperty(
        default='SETUP',
        description='RIG 工作区时的活动选项卡。'
    )
    mocap_tab: StringProperty(
        default='SETUP',
        description='MOCAP 工作区中的活动选项卡',
    )
    expand_ui: BoolProperty()


# --------------- REGISTER/UNREGISTER --------------------
# |
# --------------------------------------------------------


def register():

    Scene.mianling_workspace = PointerProperty(
        type=MianLingWorkspace,
    )
    Scene.mianling_expression_init_expand_ui = BoolProperty(
        name='Initialize',
        default=True
    )
    Scene.mianling_pin_panels = PointerProperty(
        name='Pin Props',
        type=ML_PinPanels,
    )


def unregister():
    # Remove only the RNA names installed by this module.
    if hasattr(Scene, "mianling_pin_panels"):
        delattr(Scene, "mianling_pin_panels")
    if hasattr(Scene, "mianling_expression_init_expand_ui"):
        delattr(Scene, "mianling_expression_init_expand_ui")
    if hasattr(Scene, "mianling_workspace"):
        delattr(Scene, "mianling_workspace")
