"""Safe in-place material refresh for an existing AFP-generated eye pair."""
import json
import hashlib
from .eye_optics import prepare_eye_plan, REVISION
from .texture_generator import synthesize_eye_material

def _single_generated_material(obj):
    if obj.type!="MESH" or obj.library or obj.data.library or obj.data.users!=1:
        raise ValueError("眼球网格为链接或共享数据，已停止材质更新。")
    if not obj.data.uv_layers.active or len(obj.data.materials)!=1 or len(obj.material_slots)!=1:
        raise ValueError("眼球UV或材质槽并非标准AFP结构。")
    slot=obj.material_slots[0]
    mat=slot.material
    if slot.link!="DATA" or mat is None or mat!=obj.data.materials[0]:
        raise ValueError("眼球使用对象级材质覆盖，已保留现有材质。")
    if not mat.name.startswith(("AI_Eye_Mat","AFP_Detail_Eye_Mat")):
        raise ValueError("检测到非AFP程序眼材质，已保留。")
    if not mat.use_nodes or mat.node_tree is None:
        raise ValueError("无法识别程序眼材质节点。")
    nodes=list(mat.node_tree.nodes)
    allowed={"OUTPUT_MATERIAL","BSDF_PRINCIPLED","TEX_IMAGE","BUMP"}
    if any(n.type not in allowed for n in nodes):
        raise ValueError("眼材质包含额外自定义节点，已保留。")
    if sum(n.type=="BSDF_PRINCIPLED" for n in nodes)!=1 or sum(n.type=="OUTPUT_MATERIAL" for n in nodes)!=1:
        raise ValueError("眼材质节点结构不明确，已保留。")
    images=[n.image for n in nodes if n.type=="TEX_IMAGE"]
    if not (2<=len(images)<=3) or any(im is None for im in images):
        raise ValueError("程序眼贴图不完整。")
    if not any(im.name.startswith(("AI_Eye_Albedo","AFP_Detail_Eye_Albedo")) for im in images):
        raise ValueError("未识别出AFP眼球颜色贴图。")
    if not all(im.name.startswith(("AI_Eye_","AFP_Detail_Eye_")) for im in images):
        raise ValueError("发现自定义眼部贴图，已保留。")
    return mat

def refresh_existing_eyes(scene, main_mesh, analysis, saved_plan, resolution=1024, pack=True):
    # Do not run face_analyzer on repaired geometry: its cleanup may mutate it.
    if not (main_mesh.get("afp_mouth_repaired") or main_mesh.get("afp_eyes_repaired")):
        raise ValueError("仅对已确认AFP眼部修复的角色执行无损材质更新。")
    mains=[o for o in scene.objects if o.type=="MESH" and (o.get("afp_mouth_repaired") or o.get("afp_eyes_repaired"))]
    if len(mains)!=1 or mains[0]!=main_mesh or analysis.get("mesh_name")!=main_mesh.name:
        raise ValueError("无法将已保存的修复方案与当前唯一角色对应。请检查目标模型。")
    eyes=[];old=[]
    body_name=analysis.get("body_armature")
    body=scene.objects.get(body_name) if body_name else None
    if body_name and (body is None or body.type!="ARMATURE"):
        raise ValueError("原身体骨架身份无法确认，已停止材质更新。")
    for side,group in (("L","mianling_left_eyeball"),("R","mianling_right_eyeball")):
        eye=scene.objects.get("AI_Eye_"+side)
        if eye is None or eye.type!="MESH" or eye.vertex_groups.get(group) is None:
            raise ValueError("未找到已注册的AFP左右眼球。")
        owner=eye.get("afp_owner_token")
        if owner and owner!=main_mesh.get("afp_plan_token"):
            raise ValueError("眼球属于其他AFP角色，已停止材质更新。")
        if body is not None and not any(m.type=="ARMATURE" and m.object==body for m in eye.modifiers):
            raise ValueError("眼球未关联原身体骨架，已停止材质更新。")
        eyes.append(eye);old.append(_single_generated_material(eye))
    plan=prepare_eye_plan(saved_plan,analysis)
    signature=hashlib.sha256(json.dumps({
        "revision":REVISION,"palette":plan["palette"],
        "optics":plan["eye_optics"],"resolution":int(resolution),"pack":bool(pack)
    },sort_keys=True,ensure_ascii=False).encode("utf-8")).hexdigest()
    if all(m.get("afp_eye_optics_signature")==signature for m in old):
        return plan,False
    # Generate and pack before making ANY slot assignment. Do not unlink or
    # modify old images/materials. Roll both assignments back on error.
    new=synthesize_eye_material(plan["palette"],plan["anatomy"],resolution=resolution,pack=pack)
    new["afp_eye_optics_signature"]=signature
    try:
        for eye in eyes:eye.data.materials[0]=new
    except Exception:
        for eye,mat in zip(eyes,old):eye.data.materials[0]=mat
        raise
    return plan,True
