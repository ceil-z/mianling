# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
"""面灵 MianLing · AI Face Prep，单一 Blender 4.2+ 扩展入口。"""

bl_info = {
    "name": "面灵 · AI 面部修复与动画",
    "author": "AI Modeling Studio; Fynn Braren (Faceit 原作者)",
    "version": (3, 2, 11),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar (N) > 面灵",
    "description": "使用 AI 与几何拓扑修复技术自动修复 Tripo 等 AI 建模人物的眼皮/眼球与嘴唇/口腔/舌头粘连，生成配套 PBR 贴图并一键完成内置面部绑定、形态键烘焙与测试动作",
    "category": "Rigging",
}

try:
    import bpy
    from bpy.props import (
        BoolProperty,
        EnumProperty,
        FloatProperty,
        PointerProperty,
        StringProperty,
    )
except ImportError:  # Allow importing pure-Python core modules outside Blender (e.g. unit tests)
    bpy = None

if bpy is not None:
    from . import preferences
    from .operators import ops
    from .ui import panel

    def _poll_mesh(self, obj):
        return obj is not None and obj.type == "MESH"

    def _on_mocap_head_props_update(self, context):
        from .core.mianling_bridge import update_additive_mocap_head_neck_rig
        if context and context.scene:
            update_additive_mocap_head_neck_rig(context.scene)

    class AIFACEPREP_SceneProperties(bpy.types.PropertyGroup):
        target_mesh: PointerProperty(
            name="人物网格",
            type=bpy.types.Object,
            poll=_poll_mesh,
            description="需要修复面部并进行面部绑定的角色主网格（留空则自动识别当前选中对象）",
        )

        character_prompt: StringProperty(
            name="角色描述",
            default="",
            description="选填：角色物种、风格与面部特征，例如兽人、拟人狐狸、卡通少年。可写虹膜、牙齿、舌头要求；独立描述优先",
        )

        iris_description: StringProperty(
            name="虹膜/瞳孔", default="",
            description="选填，覆盖角色描述中的眼部要求，例如：冰蓝色虹膜，较大虹膜，竖瞳。留空为自动方案",
        )
        teeth_description: StringProperty(
            name="牙齿", default="",
            description="选填：人类牙齿、圆润牙齿、无牙齿、上排两颗短獠牙；无牙齿仅保留牙龈，留空默认",
        )
        tongue_description: StringProperty(
            name="舌头", default="",
            description="选填：稍厚舌头、较厚舌头、无舌头、细长尖舌、深红色、薄一些。留空默认生成舌头",
        )

        eyelash_mode: EnumProperty(
            name="睫毛处理",
            items=[
                ("AUTO","自动（按角色风格）","明确卡通人物优先保留原始睫毛，其他沿用旧版修复"),
                ("PRESERVE","保留原始睫毛","跳过专门的睫毛删除、重建和眼睑UV清理；常规眼球修复仍执行"),
                ("REBUILD","沿用睫毛重建","沿用3.1.3已检测的睫毛修复和深色生成材质"),
            ],
            default="AUTO",
        )

        model_style: EnumProperty(
            name="模型类型",
            items=[
                ("AUTO","自动识别","按贴图眼裂/比例自动判断写实或卡通（推荐）"),
                ("REALISTIC","写实真人","强制写实路线：真实眼球比例、不放大虹膜、人类牙齿"),
                ("STYLIZED","卡通风格","强制卡通路线：大虹膜、圆润牙齿"),
            ],
            default="AUTO",
            description="修改后请重新执行第1步诊断",
        )

        override_lip_parting: BoolProperty(
            name="手动指定唇缝微分离",
            default=False,
            description="手动覆盖 AI 推荐的上下唇微分离间距（有助于 面部自动权重彻底分离上下唇）",
        )

        lip_parting_mm: FloatProperty(
            name="唇缝间距 (mm)",
            default=1.8,
            min=0.8,
            max=4.0,
            step=10,
            precision=2,
        )

        bake_arkit_shapekeys: BoolProperty(
            name="烘焙 52 个 ARKit 形态键",
            default=True,
            description="将 内置表情烘焙为标准 52 个 ARKit 形态键，直接支持面捕（LiveLink/FaceCap/iFacialMocap）且与身体骨架完美共存",
        )

        keep_mianling_rig_active: BoolProperty(
            name="烘焙后保留面部骨架激活",
            default=False,
            description="默认关闭以避免与烘焙形态键双重变形；如需直接手动编辑面部骨骼可开启",
        )

        create_demo_anim: BoolProperty(
            name="自动生成测试动作",
            default=False,
            description="烘焙完成后自动在时间轴生成眨眼、转眼、皱眉、张嘴露齿、吐舌、微笑等演示动画",
        )

        mocap_head_mode: EnumProperty(
            name="头颈混合模式",
            items=(
                ("ADD", "叠加身体动作", "将面捕头颈转动无损叠加到身体骨架原有动画之上（推荐，完全不冲突）"),
                ("REPLACE", "覆盖身体头部", "用面捕头颈转动覆盖身体动画的头部K帧（仍自动跟随身体脊柱朝向）"),
                ("OFF", "仅用身体头部", "关闭面捕头部驱动，仅使用身体骨架的头部动画（仍保留52个面部表情捕捉）"),
            ),
            default="ADD",
            update=_on_mocap_head_props_update,
        )

        mocap_head_influence: FloatProperty(
            name="头部权重",
            default=0.65,
            min=0.0,
            max=1.0,
            subtype="FACTOR",
            precision=2,
            description="面捕头部转动分配给 Head 骨骼的比例（建议 0.65，与脖子 0.35 合计 100% 真实转角）",
            update=_on_mocap_head_props_update,
        )

        mocap_neck_influence: FloatProperty(
            name="脖子权重",
            default=0.35,
            min=0.0,
            max=1.0,
            subtype="FACTOR",
            precision=2,
            description="面捕头部转动分摊给 Neck 骨骼的比例（让脖子自然联动扭转，告别僵硬直脖）",
            update=_on_mocap_head_props_update,
        )

        analysis_json: StringProperty(name="Analysis JSON", default="", options={"HIDDEN"})
        plan_json: StringProperty(name="Plan JSON", default="", options={"HIDDEN"})
        ai_summary: StringProperty(name="AI Summary", default="")
        status_message: StringProperty(name="Status", default="")

        report_json_path: StringProperty(
            name="诊断报告路径",
            default="//mianling_diagnostics.json",
            subtype="FILE_PATH",
            description="导出诊断报告的 JSON 文件路径（// 表示当前 .blend 所在目录；未保存文件时写入当前工作目录）",
        )
        auto_export_report: BoolProperty(
            name="一键流程后自动导出诊断报告",
            default=False,
            description="运行一键修复后，自动把分析/方案/afp_* 属性与形态键信息写入上面的诊断报告 JSON",
        )

    _root_cleanups = []

    def _register_scene():
        bpy.utils.register_class(AIFACEPREP_SceneProperties)
        try:
            bpy.types.Scene.ai_face_prep = PointerProperty(type=AIFACEPREP_SceneProperties)
        except Exception:
            bpy.utils.unregister_class(AIFACEPREP_SceneProperties)
            raise

    def _unregister_scene():
        if hasattr(bpy.types.Scene, "ai_face_prep"):
            del bpy.types.Scene.ai_face_prep
        bpy.utils.unregister_class(AIFACEPREP_SceneProperties)

    def _cleanup():
        errors = []
        while _root_cleanups:
            cleanup = _root_cleanups.pop()
            try:
                cleanup()
            except Exception as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError("插件清理未完成，请重启 Blender：" + "; ".join(errors))

    def register():
        if _root_cleanups:
            return
        # Only protect our own registered identifiers; Faceit may remain enabled.
        if hasattr(bpy.types.Scene, "mianling_face_objects") or hasattr(bpy.types.Scene, "ai_face_prep"):
            raise RuntimeError("检测到旧 AI Face Prep 或面灵 3.1 接口；请禁用重复的本插件版本并重启 Blender。原版 Faceit 可保持启用。")
        from . import mianling
        stages = (
            (preferences.register, preferences.unregister),
            (mianling.register, mianling.unregister),
            (_register_scene, _unregister_scene),
            (ops.register, ops.unregister),
            (panel.register, panel.unregister),
        )
        try:
            for start, stop in stages:
                start()
                _root_cleanups.append(stop)
        except Exception:
            try:
                _cleanup()
            except Exception:
                import traceback
                traceback.print_exc()
            raise

    def unregister():
        _cleanup()

    if __name__ == "__main__":
        register()
