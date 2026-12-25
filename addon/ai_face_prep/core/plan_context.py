"""Stage-aware plan snapshots; no Blender dependency or stored credentials."""
from copy import deepcopy
from .feature_controls import DEFAULT, descriptions
from .eye_optics import prepare_eye_plan

SCHEMA="3.2.11"
EYE_ANATOMY=("eye_radius_scale","iris_diameter_ratio","pupil_ratio")
ORAL_ANATOMY=("lip_parting_mm","jaw_arch_squareness","teeth_width_scale","teeth_height_scale",
             "teeth_count_per_arch","tongue_width_scale","tongue_length_scale")
EYE_FEATURES=("pupil_shape","iris_size","optical_iris_target","optical_pupil_target")
ORAL_FEATURES=("teeth_style","fang_strength","tongue_style","tongue_thickness_scale","tongue_width_custom")
def eye_palette(k):
    return k.startswith(("iris_","limbal_","sclera_","eye_emission"))
def context_key(mesh_name,token,desc,cloud,model,endpoint):
    return {"schema":SCHEMA,"mesh_name":str(mesh_name),"token":str(token),
            "descriptions":dict(desc),"mode":"api" if cloud else "offline",
            "model":str(model) if cloud else "",
            # Never store an endpoint (it may contain a credential). Caller
            # supplies only a one-way digest, not the original URL or API key.
            "endpoint_digest":str(endpoint) if cloud else ""}
def same_identity(plan,key):
    c=plan.get("afp_plan_context")
    return isinstance(c,dict) and c.get("mesh_name")==key["mesh_name"] and c.get("token")==key["token"]
def scoped_changed(old,key,parts):
    if not isinstance(old,dict):return True
    a=old.get("descriptions",{});b=key.get("descriptions",{})
    return any(a.get(k,"")!=b.get(k,"") for k in ("general",*parts)) or any(
        old.get(k)!=key.get(k) for k in ("mode","model","endpoint_digest"))
def preserve_completed(new,old,analysis,eyes_done,mouth_done,key):
    """Keep built geometry parameters. Replan only not-yet-built anatomy and
    permitted optical appearance. Never mutate a previous plan in memory."""
    result=deepcopy(new)
    if not old or not (eyes_done or mouth_done):return result
    prev_context=old.get("afp_plan_context")
    features=result.setdefault("features",dict(DEFAULT))
    prev_features=old.get("features",{})
    warnings=result.setdefault("feature_warnings",[])
    def copy_values(dest,src,keys):
        for k in keys:
            if k in src:dest[k]=deepcopy(src[k])
            else:dest.pop(k,None)
    if eyes_done:
        eye_changed=(scoped_changed(prev_context,key,("iris",)) or
                     str(new.get("source","")).startswith("api:")!=str(old.get("source","")).startswith("api:"))
        # A changed API choice/iris description can affect the optical map,
        # but not the old geometric sphere, radius, or corneal profile.
        if eye_changed:
            desired=prepare_eye_plan(result,analysis)
            features["optical_iris_target"]=desired["anatomy"]["optical_iris_diameter_ratio"]
            features["optical_pupil_target"]=desired["anatomy"]["optical_pupil_ratio"]
            warnings.append("已生成眼球：新虹膜方案仅在执行第2步材质精修后应用，不重建眼球")
        else:
            copy_values(features,prev_features,EYE_FEATURES)
            copy_values(result["palette"],old["palette"],
                        {k for k in set(result["palette"])|set(old["palette"]) if eye_palette(k)})
            # Preserve the prior optical target even if API changes elsewhere.
            desired=prepare_eye_plan(old,analysis)
            features["optical_iris_target"]=desired["anatomy"]["optical_iris_diameter_ratio"]
            features["optical_pupil_target"]=desired["anatomy"]["optical_pupil_ratio"]
        copy_values(result["anatomy"],old["anatomy"],EYE_ANATOMY)
    if mouth_done:
        copy_values(result["anatomy"],old["anatomy"],ORAL_ANATOMY)
        copy_values(features,prev_features,ORAL_FEATURES)
        copy_values(result["palette"],old["palette"],
                    {k for k in set(result["palette"])|set(old["palette"]) if not eye_palette(k)})
        if scoped_changed(prev_context,key,("teeth","tongue")):
            warnings.append("牙齿/舌头已生成：保持已有几何和配色；新牙舌造型需在原始模型上处理")
        if old.get("demo_sequence"):result["demo_sequence"]=deepcopy(old["demo_sequence"])
    return result
