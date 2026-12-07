# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
"""Unified AI Face Prep and MianLing addon preferences."""

import os
import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    StringProperty,
)


def get_addon_package() -> str:
    """Use the extension's real package ID, including a custom repository prefix."""
    return __package__


def get_preferences(context=None):
    ctx = context or bpy.context
    addon = ctx.preferences.addons.get(get_addon_package())
    return addon.preferences if addon is not None else None


def resolve_api_key(context=None) -> str:
    prefs = get_preferences(context)
    if prefs and prefs.deepseek_api_key.strip():
        return prefs.deepseek_api_key.strip()
    return os.environ.get("DEEPSEEK_API_KEY", "").strip()


def update_use_vertex_size_scaling(self, context):
    if self.use_vertex_size_scaling:
        lm_obj = context.scene.objects.get("mianling_landmarks")
        if lm_obj:
            if not (lm_obj.hide_get() or lm_obj.hide_viewport):
                context.preferences.themes[0].view_3d.vertex_size = self.landmarks_vertex_size
    else:
        context.preferences.themes[0].view_3d.vertex_size = self.default_vertex_size

def update_auto_lock_3d_view(self, context):
    if not self.auto_lock_3d_view:
        from .mianling.landmarks.landmarks_utils import unlock_3d_view
        unlock_3d_view()


class AIFACEPREP_Preferences(bpy.types.AddonPreferences):
    bl_idname = get_addon_package()

    api_provider: EnumProperty(
        name="AI 接口",
        items=[
            ("DEEPSEEK", "DeepSeek API (推荐)", "使用 DeepSeek Chat / Reasoner 进行面部诊断、解剖参数规划与贴图配色"),
            ("OPENAI_COMPAT", "自定义 OpenAI 兼容接口", "兼容 Qwen / GLM / SiliconFlow / OpenAI / Ollama 等接口"),
            ("OFFLINE", "纯本地离线模式", "不调用云端 API，仅使用内置几何分析与肤色自适应算法"),
        ],
        default="DEEPSEEK",
    )

    deepseek_api_key: StringProperty(
        name="DeepSeek / LLM API Key",
        description="用于调用 DeepSeek 或自定义 OpenAI 兼容 API（也可通过环境变量 DEEPSEEK_API_KEY 提供）",
        default="",
        subtype="PASSWORD",
    )

    api_base_url: StringProperty(
        name="API Base URL",
        description="OpenAI 兼容接口地址",
        default="https://api.deepseek.com",
    )

    api_model: StringProperty(
        name="模型名称",
        description="例如 deepseek-chat 或 deepseek-reasoner",
        default="deepseek-chat",
    )

    api_timeout: IntProperty(
        name="请求超时(秒)",
        default=30,
        min=5,
        max=120,
    )

    texture_resolution: EnumProperty(
        name="贴图分辨率",
        items=[
            ("512", "512 x 512 (快速)", "快速预览"),
            ("1024", "1024 x 1024 (推荐)", "清晰平衡，推荐用于面部特写"),
            ("2048", "2048 x 2048 (高清)", "电影级特写贴图"),
        ],
        default="1024",
    )

    auto_pack_textures: BoolProperty(
        name="自动打包贴图到 .blend",
        description="生成 PBR 贴图后自动打包进当前工程，避免移动文件后丢失贴图",
        default=True,
    )

    web_links: bpy.props.BoolProperty(
            name='显示文档链接',
            description='在 面灵界面 中显示文档链接',
            default=True,
        )

    use_vertex_size_scaling: bpy.props.BoolProperty(
            name='地标顶点缩放',
            description='地标编辑时，顶点大小会根据地标顶点大小进行缩放。应用或重置地标后，该值将重置为默认大小',
            default=True,
            update=update_use_vertex_size_scaling
        )

    default_vertex_size: bpy.props.IntProperty(
            name="默认顶点大小",
            description="主题设置中的顶点大小（3D 视图）。设置您首选的顶点大小。",
            default=3,
            min=1,
            max=10,
            subtype='PIXEL',
            update=update_use_vertex_size_scaling
        )

    landmarks_vertex_size: bpy.props.IntProperty(
            name="地标顶点大小",
            description="主题设置中的顶点大小（3D 视图）。设置您首选的顶点大小。",
            default=8,
            min=1,
            max=10,
            subtype='PIXEL',
            update=update_use_vertex_size_scaling
        )

    auto_lock_3d_view: bpy.props.BoolProperty(
            name="自动锁定三维视图",
            description="放置地标时自动锁定 3D 视图",
            default=True,
            update=update_auto_lock_3d_view
        )

    dynamic_shape_key_ranges: bpy.props.BoolProperty(
            name="动态形态键范围",
            description="根据动画数据自动调整形状关键点的 slider_min/max 范围",
            default=True,
        )

    asset_directory: StringProperty(
        name="面部动画资源目录（选填）",
        description="完整本地包无需设置；无资源源码包请选择已合法取得的 Faceit 2.3.73 resources 文件夹",
        subtype="DIR_PATH",
        default="",
    )

    def draw(self, context):
        layout = self.layout
        box = layout.box()
        box.label(text="AI 接口配置 (DeepSeek / OpenAI 兼容)", icon="WORLD")
        box.prop(self, "api_provider")
        if self.api_provider != "OFFLINE":
            box.prop(self, "deepseek_api_key")
            box.prop(self, "api_base_url")
            box.prop(self, "api_model")
            box.prop(self, "api_timeout")
            row = box.row()
            row.operator("aifaceprep.test_api", icon="CHECKMARK")

        box2 = layout.box()
        box2.label(text="贴图与材质设置", icon="TEXTURE")
        box2.prop(self, "texture_resolution")
        box2.prop(self, "auto_pack_textures")

        layout = self.layout.box()
        layout.label(text="面部动画与地标设置", icon="ARMATURE_DATA")
        col = layout.grid_flow(columns=2, align=False)
        col_left = col.column(align=True)
        row = col_left.row(align=True)
        row.label(text="常规设置")
        row = col_left.row(align=True)
        row.prop(self, 'web_links', icon='QUESTION')  # INFO
        row = col_left.row(align=True)
        row.label(text="动画设置")
        row = col_left.row(align=True)
        row.prop(self, "dynamic_shape_key_ranges", icon='SHAPEKEY_DATA')

        col_right = col.column(align=True)
        # col_right.use_property_split = True
        # col_right.use_property_decorate = False
        row = col_right.row(align=True)
        row.label(text="地标设置")
        row = col_right.row(align=True)
        row.prop(self, "use_vertex_size_scaling", icon='PROP_OFF')
        if self.use_vertex_size_scaling:
            row = col_right.row(align=True)
            row.prop(self, "default_vertex_size")
            row = col_right.row(align=True)
            row.prop(self, "landmarks_vertex_size")
        col.use_property_split = False
        col_right.separator()
        row = col_right.row()
        row.prop(self, "auto_lock_3d_view", icon='RESTRICT_VIEW_ON')

        assets = self.layout.box()
        assets.label(text="面部动画资源与授权", icon="FILE_FOLDER")
        assets.prop(self, "asset_directory")
        from .mianling.core.mianling_data import missing_core_resources
        missing = missing_core_resources(context)
        if missing:
            assets.label(text="缺少 %d 项核心资源；绑定及烘焙需要合法资源。" % len(missing), icon="ERROR")
        else:
            assets.label(text="核心资源已找到（仅检查文件存在）", icon="CHECKMARK")
        assets.label(text="GPL-3.0-or-later · 基于 Faceit 2.3.73")
        assets.label(text="原作者：Fynn Braren；AI 修复：AI Modeling Studio")



def register():
    bpy.utils.register_class(AIFACEPREP_Preferences)


def unregister():
    bpy.utils.unregister_class(AIFACEPREP_Preferences)
