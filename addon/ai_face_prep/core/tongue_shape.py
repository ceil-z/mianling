"""3.1.4 opt-in human/cartoon tongue contour, without Blender dependencies.
All coordinates are in character space. Keep the baseline topology and root.
"""
import math
import re

def choose_tongue_profile(features, descriptions):
    """Do not infer a normal human tongue solely from eye or head proportions."""
    if features.get("tongue_style","default") not in ("default","broad"):
        return "baseline"
    d=descriptions or {}
    own=str(d.get("tongue","") or "").lower()
    general=str(d.get("general","") or "").lower()
    text=own or general
    if re.search(r"分叉|蛇舌|长舌|细长|尖舌|尖头|薄舌|薄一些|forked|bifid|pointed|narrow|thin tongue|long tongue",text):
        return "baseline"
    thickness=float(features.get("tongue_thickness_scale",1.0))
    rounded=bool(re.search(r"圆舌|圆润|圆头|圆钝|rounded|round tongue",text))
    if not (thickness>1.05 or rounded):
        return "baseline"
    if re.search(r"兽人|拟人动物|狐狸|狼|怪兽|怪物|蛇|蜥蜴|orc|anthropomorphic|monster|animal|reptile",general):
        return "baseline"
    human=features.get("teeth_style") in ("human","rounded_human") or bool(
        re.search(r"卡通人物|卡通少年|卡通女孩|卡通男孩|人类|写实人物|真人|human character|cartoon (?:boy|girl|human|person)",general))
    return "rounded_volume" if human or rounded else "baseline"

def smoothstep(x):
    t=max(0.,min(1.,float(x)))
    return t*t*(3.-2.*t)

def cap_factor(t, start):
    """Quarter-ellipse dome: C1 join at shoulder, no cone-shaped tip."""
    s=max(0.,min(1.,(t-start)/(1.-start)))
    return math.sqrt(max(0.,1.-s*s))

def rounded_tongue_point(t,phi,cx,root_y,tip_y,base_z,max_half_w,max_thick,
                         thickness=1.30,width_factor=1.0):
    """Full-volume dorsal/ventral section with common rounded front cap.

    The same longitudinal parameter controls both width and height, so the
    front is a rounded volume rather than a flat plate with a separate tip.
    """
    t=max(0.,min(1.,float(t)))
    th=max(.80,min(1.45,float(thickness)))
    cp,sp=math.cos(phi),math.sin(phi)
    span=abs(tip_y-root_y)
    # Shorten unusually slender blades, not every model.
    shortening=min(.10,max(0.,1.-6.0*max_thick*th/max(span,1e-9)))
    y=root_y+(tip_y-root_y)*(t-shortening*t*t)
    # Full-width shoulder; width and height contract together at the front.
    cap=cap_factor(t,.72)
    rear=.78+.22*smoothstep(t/.24)
    width_env=rear*(1.-.12*smoothstep((t-.26)/.46))*cap
    thick_env=(.72+.28*smoothstep(t/.22))*(1.-.12*smoothstep((t-.30)/.42))*cap
    hw=max_half_w*width_env*min(1.,max(.35,float(width_factor)))*.96
    ht=.5*max_thick*th*thick_env
    # Maintain a slightly curved tongue body with a lifted, centered tip.
    zc=base_z+max_thick*(.16*math.sin(math.pi*t)+.06*t-.10*(1.-t))
    # Rounded sides and a full underside; keep underside growth modest.
    dors=math.copysign(abs(sp)**.82,sp)
    zoff=ht*dors if sp>=0. else .82*ht*dors
    sulcus=0.
    if sp>.18:
        sulcus=-.065*ht*math.exp(-(cp/.28)**2)*math.sin(math.pi*t)*cap
    x=cx+hw*math.copysign(abs(cp)**.90,cp)
    return (x,y,zc+zoff+sulcus)

def blend_root(original,target,t):
    """Lock the posterior attachment and ease into the new shape."""
    w=smoothstep(float(t)/.24)
    return tuple(a+(b-a)*w for a,b in zip(original,target))

def choose_lash_policy(mode,general):
    """Preserve explicit source styling; leave other automatic routes intact."""
    if mode=="PRESERVE":return "preserve_source"
    if mode=="REBUILD":return "legacy_rebuild"
    # A named cartoon-human style is sufficient to prefer preservation;
    # geometry-only stylization is not a species or eyelash diagnosis.
    t=str(general or "").lower()
    if re.search(r"卡通人物|卡通少年|卡通男孩|卡通女孩|二次元人物|q版人物|cartoon (?:boy|girl|human|person)|anime character",t):
        return "preserve_source"
    return "legacy_rebuild"
