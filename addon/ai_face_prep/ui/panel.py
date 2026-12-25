# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
"""3D Viewport N-Panel UI for AI Face Prep for Faceit."""

from __future__ import annotations

import json
import bpy


class AIFACEPREP_PT_MainPanel(bpy.types.Panel):
    bl_label = "AI 面部修复与动画绑定"
    bl_idname = "AIFACEPREP_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "面灵"
    bl_order = -10

    def draw(self, context):
        layout = self.layout
        props = context.scene.ai_face_prep
        layout.label(text="面灵 · 3.2.11", icon="INFO")
        from ..mianling.core.mianling_data import missing_binding_resources
        missing_assets = missing_binding_resources(context)
        if missing_assets:
            warning = layout.box()
            warning.alert = True
            warning.label(text="绑定资源未齐全；可先独立修复。", icon="ERROR")
            warning.label(text="在插件偏好设置中指定资源目录。")

        # Target & character prompt box
        box = layout.box()
        box.label(text="目标模型与角色风格", icon="OUTLINER_OB_MESH")
        box.prop(props, "target_mesh")
        box.prop(props, "character_prompt")
        box.label(text="局部特征描述（选填，留空自动）", icon="INFO")
        box.prop(props, "iris_description")
        box.prop(props, "teeth_description")
        box.prop(props, "tongue_description")
        box.prop(props, "model_style")
        box.prop(props, "eyelash_mode")

        # One-click full pipeline button
        col = layout.column(align=True)
        col.scale_y = 1.45
        full = col.row()
        full.enabled = not missing_assets
        op = full.operator("aifaceprep.one_click_all", text="一键修复 + 绑定 + 烘焙", icon="PLAY")
        op.run_faceit = True
        op.run_demo_anim = props.create_demo_anim
        if missing_assets:
            op = col.operator("aifaceprep.one_click_all", text="仅一键面部修复（不绑定）", icon="MODIFIER")
            op.run_faceit = False
            op.run_demo_anim = False

        # Options box
        opt = layout.box()
        opt.label(text="修复与绑定参数", icon="PREFERENCES")
        row = opt.row(align=True)
        row.prop(props, "override_lip_parting")
        sub = row.row()
        sub.enabled = props.override_lip_parting
        sub.prop(props, "lip_parting_mm")
        opt.prop(props, "bake_arkit_shapekeys")
        opt.prop(props, "keep_mianling_rig_active")
        opt.prop(props, "create_demo_anim")

        # Step-by-step buttons
        steps = layout.box()
        steps.label(text="分步可控操作", icon="MODIFIER")
        steps.operator("aifaceprep.analyze_and_plan", icon="VIEWZOOM")
        target = props.target_mesh or context.active_object
        if target and target.type == "MESH" and (target.get("afp_mouth_repaired") or target.get("afp_eyes_repaired")):
            steps.operator("aifaceprep.repair_eyes", text="2. 精修已绑定眼球材质（不改绑定）", icon="HIDE_OFF")
        else:
            steps.operator("aifaceprep.repair_eyes", icon="HIDE_OFF")
        steps.operator("aifaceprep.repair_mouth", icon="MESH_TORUS")
        if target and target.type == "MESH" and target.get("afp_mouth_repaired"):
            steps.operator("aifaceprep.inspect_oral_fragments", icon="VIEWZOOM")
        steps.operator("aifaceprep.setup_mianling", icon="ARMATURE_DATA")
        if target and target.type == "MESH" and target.get("afp_mouth_repaired") and target.data.shape_keys:
            steps.operator("aifaceprep.refine_bound_mouth", text="精修已绑定口部（微笑/闭嘴/吐舌，不重绑）", icon="SHAPEKEY_DATA")
        steps.operator("aifaceprep.create_demo_anim", icon="ACTION")

        # Diagnostics & maintenance box
        diag = layout.box()
        diag.label(text="诊断与维护", icon="INFO")
        diag.prop(props, "report_json_path")
        diag.prop(props, "auto_export_report")
        diag.operator("aifaceprep.export_diagnostics", text="导出诊断报告 JSON", icon="EXPORT")
        diag.operator("aifaceprep.clean_weights_safe", text="安全清理权重（仅变形骨组）", icon="MODIFIER")

        # Zero-conflict Additive Head & Neck Mocap Control Box
        mocap_box = layout.box()
        mocap_box.label(text="面捕头颈叠加控制 (不与身体冲突)", icon="CON_ROTLIKE")
        tgt_obj = bpy.data.objects.get("AI_Mocap_Head_Target")
        if tgt_obj is not None:
            head_bn = str(tgt_obj.get("ai_mocap_head_bone", "Head"))
            neck_bn = str(tgt_obj.get("ai_mocap_neck_bone", ""))
            bind_txt = f"驱动: {head_bn}" + (f" + {neck_bn}" if neck_bn else "")
            mocap_box.label(text=bind_txt, icon="CHECKMARK")
            row_m = mocap_box.row(align=True)
            row_m.prop(props, "mocap_head_mode", expand=True)
            sub_inf = mocap_box.row(align=True)
            sub_inf.enabled = props.mocap_head_mode != "OFF"
            sub_inf.prop(props, "mocap_head_influence", slider=True)
            if neck_bn:
                sub_inf.prop(props, "mocap_neck_influence", slider=True)
            row_act = mocap_box.row(align=True)
            row_act.operator("aifaceprep.reset_mocap_head", text="归零头部", icon="LOOP_BACK")
            row_act.operator("aifaceprep.setup_mocap_head_rig", text="重建控制", icon="FILE_REFRESH")
        else:
            mocap_box.operator("aifaceprep.setup_mocap_head_rig", icon="ADD")

        # Live diagnosis & status display
        if props.analysis_json or props.status_message:
            info = layout.box()
            info.label(text="AI 诊断与状态", icon="INFO")
            if props.ai_summary:
                self._draw_wrapped_text(info, f"AI 方案: {props.ai_summary}")
            if props.analysis_json:
                try:
                    data = json.loads(props.analysis_json)
                    skin_hex = data.get("appearance", {}).get("skin_hex", "")
                    body_arm = data.get("body_armature") or "无"
                    eye_l = data["eyes"]["L"]["mode"]
                    eye_r = data["eyes"]["R"]["mode"]
                    mouth_m = data["mouth"]["mode"]
                    info.label(text=f"身体骨架: {body_arm} | 采样肤色: {skin_hex}")
                    mode_names = {"painted_sealed": "贴图眼裂开口", "separate_eye_island": "独立眼球",
                                  "sealed_mesh": "封闭估算", "tripo_hemisphere_welded": "半球眼(粘连)",
                                  "tripo_hemisphere_detached": "半球眼(分离)"}
                    mouth_names = {"sealed_mesh": "封闭嘴唇", "tripo_cavity_fused_teeth": "闭合唇+内腔",
                                   "open_cavity_needs_assets": "开放口腔"}
                    info.label(text=f"眼部: L={mode_names.get(eye_l, eye_l)}, R={mode_names.get(eye_r, eye_r)}")
                    info.label(text=f"口部: {mouth_names.get(mouth_m, mouth_m)}")
                    pf = data.get("painted_features") or {}
                    if pf.get("available"):
                        style = {"realistic": "写实", "stylized": "卡通"}.get(data.get("style_class"), "未定")
                        info.label(text="风格: %s | 贴图眼裂 %s(%.0f%%) | 贴图唇线 %s(%.0f%%)" % (
                            style, "已用" if pf.get("eyes_used") else "未用", 100 * pf.get("eyes_confidence", 0),
                            "已用" if pf.get("mouth_used") else "未用", 100 * pf.get("mouth_confidence", 0)))
                    for issue in data.get("issues_detected", [])[:4]:
                        self._draw_wrapped_text(info, f"• {issue}")
                except Exception:
                    pass
            if props.plan_json:
                try:
                    plan = json.loads(props.plan_json)
                    ft = plan.get("features", {})
                    teeth_names = {"toothless":"无牙齿（牙龈）","default":"默认牙列","upper_fangs":"上犬齿獠牙","lower_fangs":"下犬齿獠牙","both_fangs":"上下犬齿獠牙","pointed":"尖齿"}
                    tongue_names = {"absent":"无舌头","default":"默认圆舌","tapered":"细尖舌","broad":"宽舌"}
                    eye_names = {"round":"圆瞳","vertical_slit":"竖瞳","horizontal_slit":"横瞳"}
                    info.label(text="方案：%s / %s / %s" % (eye_names.get(ft.get("pupil_shape"),"圆瞳"),teeth_names.get(ft.get("teeth_style"),"默认牙列"),tongue_names.get(ft.get("tongue_style"),"默认圆舌")))
                    if target and target.get("afp_mouth_repaired"):
                        info.label(text="实际口腔：%s / %s" % (
                            "无牙齿（仅牙龈）" if target.get("afp_toothless") else "有牙齿",
                            "无舌头" if target.get("afp_no_tongue") else "有舌头"))
                    for warning in plan.get("feature_warnings", [])[:3]:
                        self._draw_wrapped_text(info, warning)
                    if target and target.get("afp_custom_oral_profiles"):
                        oral = json.loads(target["afp_custom_oral_profiles"])
                        if oral.get("applied") or oral.get("rejected"):
                            self._draw_wrapped_text(info, "牙舌候选：通过 %d 项，保留默认 %d 项" % (len(oral.get("applied",{})),len(oral.get("rejected",{}))))
                except Exception:
                    pass
            if props.status_message:
                self._draw_wrapped_text(info, f"状态: {props.status_message}")

    @staticmethod
    def _draw_wrapped_text(layout, text: str, width: int = 34):
        if not text:
            return
        line = ""
        for ch in text:
            line += ch
            if len(line) >= width:
                layout.label(text=line)
                line = ""
        if line:
            layout.label(text=line)


def register():
    bpy.utils.register_class(AIFACEPREP_PT_MainPanel)


def unregister():
    bpy.utils.unregister_class(AIFACEPREP_PT_MainPanel)
