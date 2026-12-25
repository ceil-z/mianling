# Modified 2026-12-06 for the integrated MianLing / AI Face Prep GPL project.
"""Blender Operators for AI Face Prep for Faceit."""

from __future__ import annotations

import json
import hashlib
import uuid
import traceback
import bpy
from bpy.props import BoolProperty

from ..preferences import get_preferences, resolve_api_key
from ..core.face_analyzer import analyze_face_mesh
from ..core.ai_planner import (
    build_fallback_plan,
    request_ai_repair_plan,
    test_api_connection,
)
from ..core.texture_generator import (
    generate_all_facial_materials,
    synthesize_eye_material,
    synthesize_oral_mucosa_material,
    synthesize_teeth_material,
    synthesize_tongue_material,
)
from ..core.eye_repair import repair_eyes_and_generate_eyeballs
from ..core.eye_optics import prepare_eye_plan
from ..core.feature_controls import DEFAULT, descriptions
from ..core.plan_context import context_key, same_identity, preserve_completed
from ..core.eye_refresh import refresh_existing_eyes
from ..core.mouth_repair import repair_mouth_and_generate_oral_assets
from ..core.mianling_bridge import (
    create_demo_facial_animation,
    ensure_mianling_available,
    reset_mocap_head_target,
    run_mianling_rig_bind_and_bake,
    setup_additive_mocap_head_neck_rig,
)


def _resolve_target_mesh(context: bpy.types.Context):
    props = context.scene.ai_face_prep
    if props.target_mesh and props.target_mesh.type == "MESH":
        return props.target_mesh
    obj = context.active_object
    if obj and obj.type == "MESH":
        props.target_mesh = obj
        return obj
    # If user selected the body Armature, auto-find its rigged child mesh!
    if obj and obj.type == "ARMATURE":
        for o in context.scene.objects:
            if o.type == "MESH" and (
                o.parent == obj or any(m.type == "ARMATURE" and m.object == obj for m in o.modifiers)
            ):
                props.target_mesh = o
                return o
    return None


def _descriptions(props):
    return descriptions(props.character_prompt, {
        "iris": props.iris_description, "teeth": props.teeth_description,
        "tongue": props.tongue_description})

def _saved_json(raw):
    try:
        q=json.loads(raw) if raw else {}
        return q if isinstance(q,dict) else {}
    except (ValueError,TypeError):return {}

def _stage_flags(context, mesh_obj):
    props=context.scene.ai_face_prep
    mouth=bool(mesh_obj.get("afp_mouth_repaired"))
    eyes=bool(mesh_obj.get("afp_eyes_repaired")) or (
        mouth and all(context.scene.objects.get("AI_Eye_"+k) is not None for k in ("L","R")))
    # Adopt a legacy partially processed mesh only with its original analysis
    # and the original per-eye rim groups; names alone are not enough.
    if not eyes:
        analysis=_saved_json(props.analysis_json)
        eyes=(analysis.get("mesh_name")==mesh_obj.name
              and all(mesh_obj.vertex_groups.get("ai_eyelid_rim_"+k) is not None for k in ("L","R"))
              and all(context.scene.objects.get("AI_Eye_"+k) is not None for k in ("L","R")))
        if eyes:mesh_obj["afp_eyes_repaired"]=True
    return bool(eyes),mouth

def _token(mesh_obj):
    token=mesh_obj.get("afp_plan_token")
    if not isinstance(token,str) or not token:
        token=uuid.uuid4().hex
        mesh_obj["afp_plan_token"]=token
    return token

def _ensure_scope(context,mesh_obj):
    eyes,mouth=_stage_flags(context,mesh_obj)
    for o in context.scene.objects:
        if o!=mesh_obj and o.type=="MESH" and (o.get("afp_eyes_repaired") or o.get("afp_mouth_repaired")):
            raise ValueError("此场景已包含另一已处理角色；请在独立工程处理新角色，防止同名面部部件被替换。")
    token=mesh_obj.get("afp_plan_token")
    for name in ("AI_Eye_L","AI_Eye_R","AI_Upper_Teeth","AI_Lower_Teeth","AI_Tongue",
                 "AI_Eyelid_L","AI_Eyelid_R","AI_Eyelash_L","AI_Eyelash_R",
                 "AI_Eyelid_Pivot_L","AI_Eyelid_Pivot_R"):
        obj=bpy.data.objects.get(name)
        if obj is None:continue
        owner=obj.get("afp_owner_token")
        oral=name in ("AI_Upper_Teeth","AI_Lower_Teeth","AI_Tongue")
        valid_stage=mouth if oral else eyes
        if not valid_stage or (owner and owner!=token) or context.scene.objects.get(name)!=obj:
            raise ValueError("检测到非本角色的已有面部部件："+name+"；请使用独立工程。")
    return eyes,mouth

def _load_or_run_analysis(context: bpy.types.Context, mesh_obj: bpy.types.Object, force: bool = False):
    props=context.scene.ai_face_prep
    eyes,mouth=_ensure_scope(context,mesh_obj)
    token=_token(mesh_obj)
    saved=_saved_json(props.analysis_json)
    matching=(saved.get("mesh_name")==mesh_obj.name and
              saved.get("afp_plan_token",token)==token)
    if eyes or mouth or mesh_obj.data.shape_keys is not None:
        # The original analyzer may weld vertices or change transforms.
        # On any processed/baked mesh only use the original saved analysis.
        if not matching or not saved.get("head_bounds"):
            raise ValueError("已处理模型缺少匹配的原始分析记录；为保护网格和绑定，不重新分析。")
        saved["afp_plan_token"]=token
        props.analysis_json=json.dumps(saved,ensure_ascii=False)
        return saved
    if not force and matching and saved.get("afp_plan_token")==token:
        return saved
    if not matching or saved.get("afp_plan_token")!=token:
        props.plan_json=""
    data=analyze_face_mesh(mesh_obj)
    from ..core.model_adaptation import apply_style_override
    apply_style_override(data,getattr(props,"model_style","AUTO"),props.character_prompt)
    data["afp_plan_token"]=token
    props.analysis_json=json.dumps(data,ensure_ascii=False)
    return data

def _load_or_build_plan(context: bpy.types.Context, analysis: dict, force_ai: bool = False):
    props=context.scene.ai_face_prep
    mesh=props.target_mesh
    if mesh is None or mesh.name!=analysis.get("mesh_name"):
        raise ValueError("当前角色与分析记录不匹配。")
    eyes,mouth=_stage_flags(context,mesh)
    desc=_descriptions(props)
    prefs=get_preferences(context)
    use_api=True if prefs is None else prefs.api_provider!="OFFLINE"
    api_key=resolve_api_key(context)
    base_url=prefs.api_base_url if prefs else "https://api.deepseek.com"
    model=prefs.api_model if prefs else "deepseek-chat"
    timeout=prefs.api_timeout if prefs else 30
    cloud=bool(use_api and api_key.strip())
    key=context_key(mesh.name,_token(mesh),desc,cloud,model,hashlib.sha256(base_url.encode("utf-8")).hexdigest())
    old=_saved_json(props.plan_json)
    valid=bool(old.get("anatomy") and old.get("palette"))
    if valid and old.get("afp_plan_context") and not same_identity(old,key):
        if eyes or mouth:raise ValueError("已生成部件与缓存方案的角色身份不符，停止更新。")
        old={};valid=False
    if (eyes or mouth) and not valid:
        raise ValueError("已处理角色缺少原始方案，无法安全保留已生成结构。")
    if not force_ai and valid and old.get("afp_plan_context")==key:
        plan=old;status=old.get("afp_plan_status","已沿用当前角色方案")
    elif (not force_ai and valid and (eyes or mouth) and not old.get("afp_plan_context")
          and not any(desc[k] for k in ("iris","teeth","tongue"))):
        # Existing 2.1.3 project has no prompt provenance. Preserve its good
        # plan on first material refresh, rather than guessing prior inputs.
        plan=old
        plan.setdefault("features",dict(DEFAULT))
        plan["afp_plan_context"]=key
        plan["feature_descriptions"]=desc
        status="已保留旧版已处理角色的原始方案；如需修改原角色描述，请点第1步重新规划"
    else:
        new,status=request_ai_repair_plan(
            analysis=analysis,character_prompt=desc["general"],api_key=api_key,
            base_url=base_url,model=model,timeout=timeout,use_api=use_api,
            feature_descriptions={k:desc[k] for k in ("iris","teeth","tongue")})
        plan=preserve_completed(new,old if valid else {},analysis,eyes,mouth,key)
    if props.override_lip_parting and not mouth:
        plan["anatomy"]["lip_parting_mm"]=float(props.lip_parting_mm)
    if not eyes:
        plan["eyelash_mode"]=getattr(props,"eyelash_mode","AUTO")
    plan["afp_plan_context"]=key
    plan["afp_plan_status"]=status
    props.plan_json=json.dumps(plan,ensure_ascii=False)
    props.ai_summary=plan.get("character_summary","")
    props.status_message=status
    return plan,status

def _mark_stage(context,mesh,plan,stage):
    token=_token(mesh)
    if stage=="eyes":
        mesh["afp_eyes_repaired"]=True
        names=("AI_Eye_L","AI_Eye_R","AI_Eyelid_L","AI_Eyelid_R",
               "AI_Eyelash_L","AI_Eyelash_R","AI_Eyelid_Pivot_L","AI_Eyelid_Pivot_R")
    else:
        names=("AI_Upper_Teeth","AI_Lower_Teeth","AI_Tongue")
    for name in names:
        o=context.scene.objects.get(name)
        if o is not None:o["afp_owner_token"]=token
    mesh["afp_"+stage+"_applied_context"]=json.dumps(plan.get("afp_plan_context",{}),ensure_ascii=False)

def _pending(context,mesh,plan,stage):
    applied=_saved_json(mesh.get("afp_"+stage+"_applied_context",""))
    if not applied:return False
    old=applied.get("descriptions",{})
    now=_descriptions(context.scene.ai_face_prep)
    fields=("general","iris") if stage=="eyes" else ("general","teeth","tongue")
    return any(old.get(k,"")!=now.get(k,"") for k in fields)

def _oral_status(stats):
    result=stats.get("custom_oral_profiles",{})
    oral=stats.get("oral_anatomy",{})
    msg=""
    islands=stats.get("oral_island_cleanup",{})
    if islands:
        msg += " | 口腔孤岛清理：%d片/%d面（切割前%d面）" % (
            islands.get("islands",0), islands.get("faces",0),
            islands.get("original_removed_faces",0))
        if islands.get("reference_ready") is False:
            msg += " | 深度参照不足，已保守清理"
    if oral.get("toothless"):msg += " | 无牙齿（仅牙龈）"
    if oral.get("has_tongue") is False:msg += " | 无舌头"
    effective=result.get("effective_teeth_profile")
    if effective in ("human","rounded_human"):
        msg += " | "+("圆润人类牙齿" if effective=="rounded_human" else "人类牙齿")
    if result.get("requested_tongue_contour")=="rounded_volume":
        if result.get("effective_tongue_contour")=="rounded_volume":
            msg += " | 圆润立体舌形已通过候选检查"
        else:
            msg += " | 圆润舌形未通过或空间不足，回退原舌形"
    thickness=result.get("requested_tongue_thickness",1.)
    if thickness>1.:
        strength=result.get("applied",{}).get("AI_Tongue",0.)
        msg += " | 舌头加厚候选目标 %.2f×，通过强度 %.0f%%" % (thickness,100*strength)
        if not strength: msg += "（未通过空间验证，保留原厚度）"
    if result.get("applied") or result.get("rejected"):
        msg += " | 特殊牙舌候选：通过%d项，保留默认%d项" % (
            len(result.get("applied",{})),len(result.get("rejected",{})))
    return msg


def _painted_summary(analysis):
    pf=analysis.get("painted_features") or {}
    if not pf.get("available"):
        return ""
    style={"realistic":"写实","stylized":"卡通"}.get(analysis.get("style_class"),"自动")
    eyes="眼裂√" if pf.get("eyes_used") else "眼裂×"
    lips="唇线√" if pf.get("mouth_used") else "唇线×"
    return f" | 贴图特征：{eyes} {lips} | 风格：{style}"


def _get_tex_settings(context: bpy.types.Context):
    prefs = get_preferences(context)
    res = int(prefs.texture_resolution) if prefs else 1024
    pack = bool(prefs.auto_pack_textures) if prefs else True
    return res, pack


class AIFACEPREP_OT_TestAPI(bpy.types.Operator):
    bl_idname = "aifaceprep.test_api"
    bl_label = "测试 DeepSeek / AI API 连接"
    bl_description = "验证当前配置的 API Key 与 Base URL 是否可正常响应"

    def execute(self, context):
        prefs = get_preferences(context)
        api_key = resolve_api_key(context)
        base_url = prefs.api_base_url if prefs else "https://api.deepseek.com"
        model = prefs.api_model if prefs else "deepseek-chat"
        ok, msg = test_api_connection(api_key, base_url=base_url, model=model)
        self.report({"INFO"} if ok else {"ERROR"}, msg)
        return {"FINISHED"}


class AIFACEPREP_OT_AnalyzeAndPlan(bpy.types.Operator):
    bl_idname = "aifaceprep.analyze_and_plan"
    bl_label = "1. AI 诊断面部拓扑与配色"
    bl_description = "扫描所选角色头部拓扑（眼皮粘连/唇缝/口腔/舌头/肤色）并调用 DeepSeek 规划修复参数与 PBR 贴图方案"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None:
            self.report({"ERROR"}, "请先选择人物网格（或其身体骨架）。")
            return {"CANCELLED"}
        from ..core.coexistence import is_external_faceit_object
        if is_external_faceit_object(mesh_obj, context):
            self.report({"ERROR"}, "此角色由原版 Faceit 或旧共享引擎管理，请使用未绑定的角色副本。")
            return {"CANCELLED"}
        try:
            analysis = _load_or_run_analysis(context, mesh_obj, force=True)
            plan, status = _load_or_build_plan(context, analysis, force_ai=True)
            props = context.scene.ai_face_prep
            props.lip_parting_mm = float(plan["anatomy"]["lip_parting_mm"])
            status = status + _painted_summary(analysis)
            props.status_message = status
            self.report({"INFO"}, f"诊断完成：{status}")
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"诊断失败: {e}")
            return {"CANCELLED"}


class AIFACEPREP_OT_RepairEyes(bpy.types.Operator):
    bl_idname = "aifaceprep.repair_eyes"
    bl_label = "2. 修复眼部并生成眼球与贴图"
    bl_description = "原始模型执行眼部修复；已完成AFP修复的角色仅更新眼球材质，不重建眼球、不重新绑定"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None:
            self.report({"ERROR"}, "请先选择人物网格。")
            return {"CANCELLED"}
        from ..core.coexistence import is_external_faceit_object
        if is_external_faceit_object(mesh_obj, context):
            self.report({"ERROR"}, "此角色由原版 Faceit 或旧共享引擎管理，请使用未绑定的角色副本。")
            return {"CANCELLED"}
        try:
            props = context.scene.ai_face_prep
            res, pack = _get_tex_settings(context)
            eyes_done, mouth_done = _ensure_scope(context, mesh_obj)
            analysis = _load_or_run_analysis(context, mesh_obj, force=False)
            if mesh_obj.data.shape_keys is not None or eyes_done or mouth_done:
                if not eyes_done:
                    raise ValueError("非AFP已绑定网格不能安全重建眼球。")
                saved_plan, _ = _load_or_build_plan(context, analysis, force_ai=False)
                plan, changed = refresh_existing_eyes(context.scene, mesh_obj, analysis, saved_plan,
                                                       resolution=res, pack=pack)
                props.plan_json = json.dumps(plan, ensure_ascii=False)
                _mark_stage(context, mesh_obj, plan, "eyes")
                opt = plan["eye_optics"]
                msg = ("眼材质精修完成" if changed else "眼材质已是当前方案") + (
                    f"：虹膜直径比 {opt['geometry_iris_ratio']:.3f}→{opt['optical_iris_ratio']:.3f}"
                    f"；{opt.get('pupil_shape','round')}；原网格、表情、绑定不变")
                # 3.2.2 repairs that are safe on baked projects (no topology change).
                from ..core.mianling_bridge import sanitize_eyeball_shape_keys
                from ..core.mouth_repair import clean_inner_lip_uvs
                eye_rep = sanitize_eyeball_shape_keys(analysis)
                if eye_rep:
                    n_fix = sum(int(r.get("neutralized", 0)) + int(r.get("rebuilt_gaze", 0)) for r in eye_rep.values())
                    off = max(float(r.get("max_removed_offset", 0.0)) for r in eye_rep.values())
                    msg += f" | 眼球形态键刚性校正：{n_fix} 项（最大移除位移 {off*1000:.1f}mm）"
                if mesh_obj.get("afp_mouth_repaired"):
                    n_uv = clean_inner_lip_uvs(mesh_obj, float(analysis.get("forward_sign", -1.0)))
                    if n_uv:
                        msg += f" | 内唇贴图修正 {n_uv} 角点"
                # 3.2.3: spherical blink + jaw tear check on already baked projects.
                if mesh_obj.data.shape_keys is not None:
                    from ..core.mianling_bridge import apply_spherical_blink, _restore_measured_jaw
                    blink = apply_spherical_blink(mesh_obj, analysis)
                    if blink:
                        msg += " | 球面眨眼已重建（%s）" % "/".join(sorted(blink))
                    if mesh_obj.get("afp_mouth_repaired") and mesh_obj.data.shape_keys.key_blocks.get("jawOpen"):
                        if "afp_prefer_measured_jaw" not in mesh_obj:
                            mesh_obj["afp_prefer_measured_jaw"] = bool(
                                analysis.get("style_class") == "realistic"
                                or (analysis.get("painted_features") or {}).get("mouth_used"))
                        parts = [mesh_obj] + [o for o in (context.scene.objects.get(n) for n in
                                 ("AI_Upper_Teeth", "AI_Lower_Teeth", "AI_Tongue")) if o is not None]
                        try:
                            _restore_measured_jaw(mesh_obj, parts, context.scene)
                            dmg = _saved_json(mesh_obj.get("afp_jaw_damage", ""))
                            if dmg.get("torn") or mesh_obj.get("afp_prefer_measured_jaw"):
                                msg += " | jawOpen 已改用实测下颌旋转（消除下唇撕裂）"
                        except Exception as exc:
                            msg += f" | jawOpen 保持原样（{exc}）"
                props.status_message = msg
                self.report({"INFO"}, msg)
                return {"FINISHED"}
            plan, _ = _load_or_build_plan(context, analysis, force_ai=False)
            plan = prepare_eye_plan(plan, analysis)
            props.plan_json = json.dumps(plan, ensure_ascii=False)
            eye_mat = synthesize_eye_material(plan["palette"], plan["anatomy"], resolution=res, pack=pack)
            result = repair_eyes_and_generate_eyeballs(mesh_obj, analysis, plan, eye_material=eye_mat)
            _mark_stage(context, mesh_obj, plan, "eyes")
            context.scene.ai_face_prep.analysis_json = json.dumps(analysis, ensure_ascii=False)
            st = result["stats"]
            msg = f"眼部修复完成：移除旧眼面 {st['deleted_faces']}，修复粘连点 {st['relaxed_verts']}，生成 AI_Eye_L/R"
            if st.get("painted_apertures"):
                msg += "（按贴图眼裂轮廓开口，保留原画睫毛线）"
            if st.get("painted_preserved"):
                msg += "（纯贴图彩绘眼按原样保留，眼球部件隐藏于头部内）"
            context.scene.ai_face_prep.status_message = msg
            self.report({"INFO"}, msg)
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"眼部修复失败: {e}")
            return {"CANCELLED"}


class AIFACEPREP_OT_RepairMouth(bpy.types.Operator):
    bl_idname = "aifaceprep.repair_mouth"
    bl_label = "3. 修复嘴唇/口腔并生成牙齿舌头与贴图"
    bl_description = "清理粘连牙齿片与残缺舌头、微分离上下唇并重建纯净口腔内腔、3D上下齿与闭合3D舌头及 PBR 贴图"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None:
            self.report({"ERROR"}, "请先选择人物网格。")
            return {"CANCELLED"}
        from ..core.coexistence import is_external_faceit_object
        if is_external_faceit_object(mesh_obj, context):
            self.report({"ERROR"}, "此角色由原版 Faceit 或旧共享引擎管理，请使用未绑定的角色副本。")
            return {"CANCELLED"}
        try:
            if mesh_obj.data.shape_keys is not None or mesh_obj.get("afp_mouth_repaired"):
                raise ValueError("牙舌与口腔已生成或已绑定；修改几何请在原始模型副本上处理。")
            analysis = _load_or_run_analysis(context, mesh_obj, force=False)
            plan, _ = _load_or_build_plan(context, analysis, force_ai=False)
            if context.scene.ai_face_prep.override_lip_parting:
                plan["anatomy"]["lip_parting_mm"] = float(context.scene.ai_face_prep.lip_parting_mm)
            res, pack = _get_tex_settings(context)
            teeth_mat = synthesize_teeth_material(plan["palette"], resolution=res, pack=pack)
            tongue_mat = (None if plan.get("features", {}).get("tongue_style") == "absent"
                          else synthesize_tongue_material(plan["palette"], resolution=res, pack=pack))
            mucosa_mat = synthesize_oral_mucosa_material(plan["palette"], resolution=max(512, res // 2), pack=pack)
            result = repair_mouth_and_generate_oral_assets(
                mesh_obj,
                analysis,
                plan,
                teeth_material=teeth_mat,
                tongue_material=tongue_mat,
                mucosa_material=mucosa_mat,
            )
            _mark_stage(context, mesh_obj, plan, "mouth")
            context.scene.ai_face_prep.plan_json = json.dumps(plan, ensure_ascii=False)
            context.scene.ai_face_prep.analysis_json = json.dumps(analysis, ensure_ascii=False)
            st = result["stats"]
            msg = (
                f"口部修复完成：清理旧内腔面 {st['removed_cavity_faces']}，新建口腔面 {st['extruded_cavity_faces']}，"
                f"唇缝微分离 {st['lip_parting_mm_applied']}mm，已按方案生成口腔部件"
            )
            msg += _oral_status(st)
            if _pending(context, mesh_obj, plan, "eyes"):
                msg += " | 虹膜新描述需再点第2步应用"
            context.scene.ai_face_prep.status_message = msg
            self.report({"INFO"}, msg)
            return {"FINISHED"}
        except Exception as e:
            traceback.print_exc()
            context.scene.ai_face_prep.status_message = f"口部修复失败: {e}"
            self.report({"ERROR"}, f"口部修复失败: {e}")
            return {"CANCELLED"}


class AIFACEPREP_OT_SetupFaceitBind(bpy.types.Operator):
    bl_idname = "aifaceprep.setup_mianling"
    bl_label = "4. 自动对齐地标并完成绑定与烘焙"
    bl_description = "自动注册修复后的模型与眼/牙/舌部件、分配零警告顶点组、对齐72 个面灵地标、生成骨骼并烘焙52个ARKit形态键"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if True:
            from ..mianling.core.mianling_data import missing_binding_resources
            missing = missing_binding_resources(context)
            if missing:
                self.report({"ERROR"}, "缺少绑定资源，请先配置合法资源目录：" + ", ".join(missing))
                return {"CANCELLED"}
            ok, message = ensure_mianling_available()
            if not ok:
                self.report({"ERROR"}, message)
                return {"CANCELLED"}
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None:
            self.report({"ERROR"}, "请先选择人物网格。")
            return {"CANCELLED"}
        from ..core.coexistence import is_external_faceit_object
        if is_external_faceit_object(mesh_obj, context):
            self.report({"ERROR"}, "此角色由原版 Faceit 或旧共享引擎管理，请使用未绑定的角色副本。")
            return {"CANCELLED"}
        ok, fmsg = ensure_mianling_available()
        if not ok:
            self.report({"ERROR"}, fmsg)
            return {"CANCELLED"}
        try:
            analysis = _load_or_run_analysis(context, mesh_obj, force=False)
            props = context.scene.ai_face_prep
            res = run_mianling_rig_bind_and_bake(
                context,
                mesh_obj,
                analysis,
                bake_arkit_shapekeys=props.bake_arkit_shapekeys,
                keep_mianling_rig_active=props.keep_mianling_rig_active,
            )
            msg = (
                f"面部绑定成功！注册物体 {len(res['registered_objects'])} 个，"
                f"烘焙 ARKit 形态键 {res['arkit_shapekeys_baked']} 个"
                + (f" | jawOpen 实际开口增量/头高 {res['jaw_validation']['gain']:.1%}" if res.get("jaw_validation") else "")
            )
            plan = _saved_json(props.plan_json)
            if _pending(context, mesh_obj, plan, "eyes"):
                msg += " | 新虹膜描述尚未应用，可点第2步"
            if _pending(context, mesh_obj, plan, "mouth"):
                msg += " | 保留已生成牙舌，未应用新几何描述"
            props.status_message = msg
            self.report({"INFO"}, msg)
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"面部自动绑定失败: {e}")
            return {"CANCELLED"}


class AIFACEPREP_OT_CreateDemoAnimation(bpy.types.Operator):
    bl_idname = "aifaceprep.create_demo_anim"
    bl_label = "5. 生成面部+头部演示测试动作"
    bl_description = "在已烘焙的 ARKit 形态键与身体头部骨骼上生成眨眼、转眼、皱眉、张嘴露齿、吐舌、微笑等完整测试动画"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None:
            self.report({"ERROR"}, "请先选择人物网格。")
            return {"CANCELLED"}
        from ..core.coexistence import is_external_faceit_object
        if is_external_faceit_object(mesh_obj, context):
            self.report({"ERROR"}, "此角色由原版 Faceit 或旧共享引擎管理，请使用未绑定的角色副本。")
            return {"CANCELLED"}
        try:
            analysis = _load_or_run_analysis(context, mesh_obj, force=False)
            plan = _saved_json(context.scene.ai_face_prep.plan_json)
            if not plan.get("demo_sequence"):
                plan = build_fallback_plan(analysis, "")
            res = create_demo_facial_animation(context, mesh_obj, plan)
            msg = f"已生成 {res['frame_end']} 帧测试动画（{res['keyframes']} 个关键表情，驱动 {len(res['objects_animated'])} 个面部部件）"
            context.scene.ai_face_prep.status_message = msg
            self.report({"INFO"}, msg)
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"生成测试动画失败: {e}")
            return {"CANCELLED"}


class AIFACEPREP_OT_OneClickAll(bpy.types.Operator):
    bl_idname = "aifaceprep.one_click_all"
    bl_label = "一键 AI 修复眼口 + 生成贴图 + 面部绑定"
    bl_description = "全自动执行：AI诊断 -> 眼部修复与眼球生成 -> 口部修复与牙齿舌头生成 -> PBR贴图生成 -> 面灵绑定烘焙 -> 测试动画"
    bl_options = {"REGISTER", "UNDO"}

    run_faceit: BoolProperty(name="执行面部绑定", default=True)
    run_demo_anim: BoolProperty(name="生成演示动作", default=True)

    def execute(self, context):
        if self.run_faceit:
            from ..mianling.core.mianling_data import missing_binding_resources
            missing = missing_binding_resources(context)
            if missing:
                self.report({"ERROR"}, "缺少绑定资源，请先配置合法资源目录：" + ", ".join(missing))
                return {"CANCELLED"}
            ok, message = ensure_mianling_available()
            if not ok:
                self.report({"ERROR"}, message)
                return {"CANCELLED"}
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None:
            self.report({"ERROR"}, "请先选择人物网格（或其身体骨架）。")
            return {"CANCELLED"}
        from ..core.coexistence import is_external_faceit_object
        if is_external_faceit_object(mesh_obj, context):
            self.report({"ERROR"}, "此角色由原版 Faceit 或旧共享引擎管理，请使用未绑定的角色副本。")
            return {"CANCELLED"}
        props = context.scene.ai_face_prep
        try:
            if mesh_obj.data.shape_keys is not None or any(_stage_flags(context, mesh_obj)):
                raise ValueError("请使用未修复、未烘焙的原始角色，避免重复切割。")
            # 1. Analyze & AI Plan
            analysis = _load_or_run_analysis(context, mesh_obj, force=True)
            plan, ai_status = _load_or_build_plan(context, analysis, force_ai=True)
            ai_status = ai_status + _painted_summary(analysis)
            if props.override_lip_parting:
                plan["anatomy"]["lip_parting_mm"] = float(props.lip_parting_mm)
            else:
                props.lip_parting_mm = float(plan["anatomy"]["lip_parting_mm"])

            # 2. Synthesize all AI-parameterized PBR materials.
            # Optical iris enlargement does not alter the geometric fit ratio.
            plan = prepare_eye_plan(plan, analysis)
            props.plan_json = json.dumps(plan, ensure_ascii=False)
            res, pack = _get_tex_settings(context)
            mats = generate_all_facial_materials(plan, resolution=res, pack=pack)

            # 3. Repair Eyes & Mouth
            eye_res = repair_eyes_and_generate_eyeballs(mesh_obj, analysis, plan, eye_material=mats["eye"])
            _mark_stage(context, mesh_obj, plan, "eyes")
            # Persist the eye stage now: if the mouth stage stops, step 3 can be rerun alone.
            props.analysis_json = json.dumps(analysis, ensure_ascii=False)
            props.plan_json = json.dumps(plan, ensure_ascii=False)
            mouth_res = repair_mouth_and_generate_oral_assets(
                mesh_obj,
                analysis,
                plan,
                teeth_material=mats["teeth"],
                tongue_material=mats["tongue"],
                mucosa_material=mats["mucosa"],
            )

            _mark_stage(context, mesh_obj, plan, "mouth")
            props.analysis_json = json.dumps(analysis, ensure_ascii=False)
            props.plan_json = json.dumps(plan, ensure_ascii=False)
            # 4. Faceit Bind & ARKit Bake
            mianling_msg = ""
            if self.run_faceit:
                ok, fmsg = ensure_mianling_available()
                if ok:
                    f_res = run_mianling_rig_bind_and_bake(
                        context,
                        mesh_obj,
                        analysis,
                        bake_arkit_shapekeys=props.bake_arkit_shapekeys,
                        keep_mianling_rig_active=props.keep_mianling_rig_active,
                    )
                    mianling_msg = f" | 已绑定并烘焙{f_res['arkit_shapekeys_baked']}个ARKit形态键"
                    if f_res.get("jaw_validation"):
                        mianling_msg += f" | jawOpen 实际开口增量/头高 {f_res['jaw_validation']['gain']:.1%}"
                    if self.run_demo_anim and props.bake_arkit_shapekeys and props.create_demo_anim:
                        a_res = create_demo_facial_animation(context, mesh_obj, plan)
                        mianling_msg += f" | 已生成{a_res['frame_end']}帧测试动画"
                else:
                    mianling_msg = f" | 跳过面部绑定({fmsg})"

            summary = (
                f"全流程完成！{ai_status} | 眼部清理{eye_res['stats']['deleted_faces']}面 "
                f"| 口部重建{mouth_res['stats']['extruded_cavity_faces']}面{mianling_msg}"
            )
            summary += _oral_status(mouth_res["stats"])
            if props.auto_export_report:
                try:
                    from ..core.diagnostics import export_diagnostics_report
                    rpath, _rep = export_diagnostics_report(context, mesh_obj, props.report_json_path)
                    summary += f" | 诊断报告已导出：{rpath}"
                except Exception as exc:
                    summary += f" | 诊断报告导出失败：{exc}"
            props.status_message = summary
            self.report({"INFO"}, summary)
            return {"FINISHED"}
        except Exception as e:
            traceback.print_exc()
            if mesh_obj.get("afp_eyes_repaired") and not mesh_obj.get("afp_mouth_repaired"):
                msg = f"眼部已完成并保留；口部未修改。{e}　可检查后单独执行第3步，再执行第4步。"
            else:
                msg = f"一键全流程执行失败: {e}"
            props.status_message = msg
            self.report({"ERROR"}, msg)
            return {"CANCELLED"}


class AIFACEPREP_OT_SetupMocapHeadRig(bpy.types.Operator):
    bl_idname = "aifaceprep.setup_mocap_head_rig"
    bl_label = "一键启用/重建面捕头颈叠加控制"
    bl_description = "为身体骨架的 Head 与 Neck 骨骼创建无冲突叠加面捕控制空物体 AI_Mocap_Head_Target 并自动绑定到内置面捕引擎"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None:
            self.report({"ERROR"}, "请先选择人物网格（或其身体骨架）。")
            return {"CANCELLED"}
        from ..core.coexistence import is_external_faceit_object
        if is_external_faceit_object(mesh_obj, context):
            self.report({"ERROR"}, "此角色由原版 Faceit 或旧共享引擎管理，请使用未绑定的角色副本。")
            return {"CANCELLED"}
        try:
            analysis = _load_or_run_analysis(context, mesh_obj, force=False)
            res = setup_additive_mocap_head_neck_rig(context, mesh_obj, analysis)
            if not res.get("enabled"):
                self.report({"WARNING"}, "未检测到身体骨架或头部骨骼，无法创建头颈叠加控制。")
                return {"CANCELLED"}
            neck_str = f" + 脖子({res['neck_bone']})" if res.get("neck_bone") else ""
            msg = f"面捕头颈叠加已就绪：{res['target_object']} -> 头部({res['head_bone']}){neck_str}"
            context.scene.ai_face_prep.status_message = msg
            self.report({"INFO"}, msg)
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"创建面捕头颈叠加控制失败: {e}")
            return {"CANCELLED"}


class AIFACEPREP_OT_ResetMocapHead(bpy.types.Operator):
    bl_idname = "aifaceprep.reset_mocap_head"
    bl_label = "归零面捕头部旋转"
    bl_description = "将面捕头颈驱动空物体 AI_Mocap_Head_Target 归零回正，不影响身体骨架原有动画"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ok = reset_mocap_head_target(context.scene)
        if not ok:
            self.report({"WARNING"}, "当前场景尚未创建 AI_Mocap_Head_Target。")
            return {"CANCELLED"}
        self.report({"INFO"}, "已归零面捕头部旋转。")
        return {"FINISHED"}



class AIFACEPREP_OT_InspectOralFragments(bpy.types.Operator):
    bl_idname = "aifaceprep.inspect_oral_fragments"
    bl_label = "定位可疑口腔孤岛（仅选中）"
    bl_description = "在已修复主网格上选中口部范围内独立开放网格片，供人工确认；不会删除面或修改形态键"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        import math
        from mathutils import Matrix, Vector
        from ..core.coexistence import is_external_faceit_object
        from ..core.oral_fragment_review import find_review_fragments
        obj = _resolve_target_mesh(context)
        if obj is None or obj.type != "MESH" or not obj.get("afp_mouth_repaired"):
            self.report({"WARNING"}, "请选择已由面灵修复口部的人物主网格。")
            return {"CANCELLED"}
        if is_external_faceit_object(obj, context):
            self.report({"WARNING"}, "不检查其他插件拥有的角色。")
            return {"CANCELLED"}
        if context.mode != "OBJECT" or obj.name not in context.view_layer.objects or not obj.visible_get():
            self.report({"WARNING"}, "请在物体模式中显示并选择人物主网格。")
            return {"CANCELLED"}
        try:
            me = obj.data
            mat = obj.get("afp_jaw_matrix")
            mw = Matrix([list(mat[i:i+4]) for i in range(0,16,4)]) if mat is not None and len(mat)==16 else obj.matrix_world.copy()
            forward = float(obj.get("afp_mouth_forward", -1.0))
            if abs(abs(forward)-1.0) > .01:
                raise ValueError("原始嘴部方向记录无效。")
            basis = me.shape_keys.reference_key.data if me.shape_keys else me.vertices
            points=[]
            for v in basis:
                p=mw@v.co
                points.append((float(p.x),float(p.y)*forward,float(p.z)))
            rim=[]
            side=me.attributes.get("afp_lip_side")
            if side is not None and side.domain=="POINT" and len(side.data)==len(points):
                rim=[i for i,v in enumerate(side.data) if int(v.value)!=0]
            bounds=json.loads(obj.get("afp_oral_cleanup_bounds","null"))
            if not bounds:
                # Older releases have no saved review bounds. Use their
                # actual lip labels and matching analysis, not arbitrary vertices.
                analysis=json.loads(context.scene.ai_face_prep.analysis_json or "{}")
                if len(rim)<6 or analysis.get("mesh_name")!=obj.name:
                    raise ValueError("旧版角色缺少对应唇缘/诊断记录；请手动定位或用原始模型重新测试。")
                h=float(analysis["head_bounds"]["head_height"])
                d=float(analysis["head_bounds"]["head_depth"])
                chin=float(analysis["head_bounds"]["z_chin"])
                rp=[points[i] for i in rim]
                x,f,z=zip(*rp);w=max(x)-min(x)
                if min(h,d,w)<=0:
                    raise ValueError("旧版角色口部尺寸无效。")
                bounds=((min(x)-.14*w,max(x)+.14*w),
                        (max(f)-.55*d,max(f)+.07*d),
                        (max(chin+.025*h,min(z)-max(.105*h,.25*w)),
                         max(z)+max(.045*h,.10*w)))
            faces=[tuple(p.vertices) for p in me.polygons]
            edges=[tuple(e.vertices) for e in me.edges]
            ids,n=find_review_fragments(points,edges,faces,bounds,rim)
            if not ids:
                self.report({"INFO"}, "未发现符合当前范围的独立开放口腔面片。")
                return {"FINISHED"}
            # Only update selection flags. No mesh topology or shape coordinates.
            bpy.ops.object.select_all(action="DESELECT")
            obj.select_set(True)
            context.view_layer.objects.active=obj
            selected=set(ids)
            verts={v for i in ids for v in faces[i]}
            for v in me.vertices:v.select=v.index in verts
            for e in me.edges:e.select=all(i in verts for i in e.vertices)
            for p in me.polygons:p.select=p.index in selected
            context.tool_settings.mesh_select_mode=(False,False,True)
            bpy.ops.object.mode_set(mode="EDIT")
            msg=f"已选中 {n} 个可疑口腔孤岛 / {len(ids)} 面；未删除，确认后再手动处理。"
            context.scene.ai_face_prep.status_message=msg
            self.report({"INFO"},msg)
            return {"FINISHED"}
        except Exception as exc:
            self.report({"WARNING"},f"口腔孤岛定位失败：{exc}")
            return {"CANCELLED"}


class AIFACEPREP_OT_RefineBoundMouth(bpy.types.Operator):
    bl_idname = "aifaceprep.refine_bound_mouth"
    bl_label = "精修已绑定口部（微笑/闭嘴/吐舌，不重绑）"
    bl_description = "在已烘焙的面灵主网格上，用保存的分析记录幂等重跑微笑防折、mouthClose 重建与多 jaw 舌走廊精修；不改拓扑、不重新绑定"
    bl_options = {"REGISTER", "UNDO"}

    do_smile: BoolProperty(name="微笑防折与限幅", default=True)
    do_mouth_close: BoolProperty(name="重建 mouthClose（仅撕裂/未闭合时）", default=True)
    do_tongue: BoolProperty(name="多 jaw 舌走廊与舌根落位", default=True)

    def execute(self, context):
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None or mesh_obj.type != "MESH":
            self.report({"ERROR"}, "请先选择人物主网格。")
            return {"CANCELLED"}
        from ..core.coexistence import is_external_faceit_object
        if is_external_faceit_object(mesh_obj, context):
            self.report({"ERROR"}, "此角色由原版 Faceit 或旧共享引擎管理，请使用未绑定的角色副本。")
            return {"CANCELLED"}
        from ..core.mianling_bridge import refine_bound_mouth
        try:
            res = refine_bound_mouth(context, mesh_obj, do_smile=bool(self.do_smile),
                                     do_mouth_close=bool(self.do_mouth_close),
                                     do_tongue=bool(self.do_tongue))
        except Exception as e:
            traceback.print_exc()
            self.report({"ERROR"}, f"精修已绑定口部失败: {e}")
            return {"CANCELLED"}
        msg = res["message"]
        context.scene.ai_face_prep.status_message = msg
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class AIFACEPREP_OT_CleanWeightsSafe(bpy.types.Operator):
    bl_idname = "aifaceprep.clean_weights_safe"
    bl_label = "面灵安全清理权重（仅变形骨）"
    bl_description = "只对变形骨顶点组执行 clean(0.01)→limit_total(4)→normalize_all（BONE_DEFORM 模式），不触碰 mianling_main/DEF-* 等非骨骼组；必须在删除 MianLingRig 之后执行"
    bl_options = {"REGISTER", "UNDO"}

    purge_mianling_groups: BoolProperty(
        name="同时清理残留面灵组",
        description="删除不属于身体骨架的残留 DEF-* / mianling* 顶点组（锁定组跳过）",
        default=False,
    )

    def execute(self, context):
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None or mesh_obj.type != "MESH":
            self.report({"ERROR"}, "请先选择人物主网格。")
            return {"CANCELLED"}
        from ..core.coexistence import is_external_faceit_object
        if is_external_faceit_object(mesh_obj, context):
            self.report({"ERROR"}, "此角色由原版 Faceit 或旧共享引擎管理，请使用未绑定的角色副本。")
            return {"CANCELLED"}
        from ..core.weight_safety import clean_weights_safe
        try:
            rep = clean_weights_safe(context, mesh_obj, purge_mianling_groups=bool(self.purge_mianling_groups))
        except Exception as e:
            self.report({"ERROR"}, f"安全清理权重失败: {e}")
            return {"CANCELLED"}
        if not rep.get("applied"):
            self.report({"WARNING"}, rep.get("reason", "未执行安全清理。"))
            return {"CANCELLED"}
        mesh_obj["afp_weight_clean_safe"] = json.dumps(rep, ensure_ascii=False)
        b, a = rep["before"], rep["after"]
        msg = (f"安全清理完成（仅 BONE_DEFORM）：变形骨组 {rep['deform_groups']} 个，"
               f"权重修改 {rep['changed_weights']} 项，最大影响数 {b['max_influences']}→{a['max_influences']}，"
               f"非骨骼组 {rep['nonbone_groups_after']} 个已保留（校验 {'通过' if rep['nonbone_preserved'] else '未通过'}）")
        if rep.get("purged_groups"):
            msg += f"，清理残留组 {len(rep['purged_groups'])} 个"
        if rep.get("locked_skipped"):
            msg += f"，跳过锁定组 {len(rep['locked_skipped'])} 个"
        context.scene.ai_face_prep.status_message = msg
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class AIFACEPREP_OT_ExportDiagnostics(bpy.types.Operator):
    bl_idname = "aifaceprep.export_diagnostics"
    bl_label = "导出诊断报告 JSON"
    bl_description = "把 Scene.ai_face_prep 的分析/方案/状态、主网格 afp_* 属性、面部部件形态键与驱动、骨架与面捕控制导出为 JSON 诊断报告"
    bl_options = {"REGISTER"}

    def execute(self, context):
        mesh_obj = _resolve_target_mesh(context)
        if mesh_obj is None or mesh_obj.type != "MESH":
            self.report({"ERROR"}, "请先选择人物主网格。")
            return {"CANCELLED"}
        from ..core.diagnostics import export_diagnostics_report
        try:
            path, _report = export_diagnostics_report(context, mesh_obj)
        except Exception as e:
            self.report({"ERROR"}, f"导出诊断报告失败: {e}")
            return {"CANCELLED"}
        mesh_obj["afp_report_last"] = path
        msg = f"诊断报告已导出：{path}"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


CLASSES = (
    AIFACEPREP_OT_InspectOralFragments,
    AIFACEPREP_OT_RefineBoundMouth,
    AIFACEPREP_OT_CleanWeightsSafe,
    AIFACEPREP_OT_ExportDiagnostics,
    AIFACEPREP_OT_TestAPI,
    AIFACEPREP_OT_AnalyzeAndPlan,
    AIFACEPREP_OT_RepairEyes,
    AIFACEPREP_OT_RepairMouth,
    AIFACEPREP_OT_SetupFaceitBind,
    AIFACEPREP_OT_CreateDemoAnimation,
    AIFACEPREP_OT_OneClickAll,
    AIFACEPREP_OT_SetupMocapHeadRig,
    AIFACEPREP_OT_ResetMocapHead,
)


_registered_classes = []


def register():
    try:
        for cls in CLASSES:
            bpy.utils.register_class(cls)
            _registered_classes.append(cls)
    except Exception:
        try:
            unregister()
        except Exception:
            traceback.print_exc()
        raise


def unregister():
    errors = []
    while _registered_classes:
        cls = _registered_classes.pop()
        try:
            bpy.utils.unregister_class(cls)
        except Exception as exc:
            errors.append(str(exc))
    if errors:
        raise RuntimeError("; ".join(errors))
