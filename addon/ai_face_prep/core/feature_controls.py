"""Bounded feature planning shared by API and offline mode."""
from copy import deepcopy
import math,re,colorsys
from .model_adaptation import human_teeth_request, requested_tongue_thickness
REVISION="3.2.11"
PARTS=("iris","teeth","tongue")
DEFAULT={"teeth_style":"default","fang_strength":.65,"tongue_style":"default",
         "tongue_thickness_scale":1.0,"tongue_width_custom":False,
         "pupil_shape":"round","iris_size":"default"}
ENUM={"teeth_style":{"default","human","rounded_human","upper_fangs","lower_fangs","both_fangs","pointed","toothless"},
      "tongue_style":{"default","tapered","broad","absent"},
      "pupil_shape":{"round","vertical_slit","horizontal_slit"},
      "iris_size":{"default","small","large"}}
COLORS={
 "blue":([.12,.30,.54],[.33,.57,.80],[.46,.55,.64]),
 "ice":([.28,.47,.65],[.55,.72,.88],[.42,.63,.78]),
 "green":([.18,.34,.16],[.42,.63,.27],[.48,.53,.22]),
 "amber":([.39,.20,.055],[.72,.44,.105],[.64,.35,.09]),
 "brown":([.26,.13,.065],[.49,.27,.12],[.49,.30,.14]),
 "black":([.045,.035,.028],[.13,.10,.075],[.10,.065,.04]),
 "red":([.42,.055,.06],[.75,.17,.13],[.64,.23,.09]),
 "purple":([.28,.13,.42],[.55,.34,.74],[.46,.26,.54]),
 "silver":([.31,.35,.39],[.61,.67,.73],[.55,.59,.62]),
 "pink":([.48,.19,.30],[.78,.39,.52],[.70,.30,.40])}
def num(x,lo,hi,default):
    try:
        v=float(x)
        return max(lo,min(hi,v)) if math.isfinite(v) else default
    except (ValueError,TypeError):return default

def descriptions(general="",extras=None):
    extras=extras or {}
    return {"general":str(general or "").strip()[:1600],
            **{k:str(extras.get(k) or "").strip()[:500] for k in PARTS}}

def has(t,*words):
    return any((bool(re.search(r"(?<![a-z])"+re.escape(w)+r"(?![a-z])",t))
                if w.isascii() and w.isalpha() else w in t) for w in words)

def scopes(desc):
    general=desc.get("general","").lower()
    clauses=re.split(r"[，,。；;！!？?\n]+",general)
    terms={
        "iris":("虹膜","瞳孔","瞳色","眼睛","眼球","猫瞳","竖瞳","横瞳","iris","pupil","eyes","eye color"),
        "teeth":("牙齿","牙列","无牙","没牙","獠牙","尖牙","犬齿","虎牙","龅牙","牙釉","toothless","teeth","tooth","fang","fangs","tusk","tusks","canine","canines"),
        "tongue":("舌头","无舌","没舌","舌尖","长舌","短舌","宽舌","细舌","厚舌","薄舌","分叉舌","蛇舌","舌色","tongue")}
    return {k:("；".join(c for c in clauses if has(c,*terms[k])),
                desc.get(k,"").strip().lower()) for k in PARTS}

def absence_requested(t,part):
    """Explicit whole-part omission. Avoid treating 'no fangs', 'no
    tooth gaps', 'no tongue clipping', or 'not toothless' as absence."""
    t=str(t or "").lower().strip()
    # Coordinated omission of both structures in a single field.
    if re.search(r"(?:无|没有|不要|不需要|不生成|无需生成|省略|去掉)(?:任何)?(?:牙齿(?:和|与|及|、)舌头|舌头(?:和|与|及|、)牙齿)(?!\s*(?:穿模|穿插|问题|重叠))",t):
        return True
    if re.search(r"(?:牙齿(?:和|与|及|、)舌头|舌头(?:和|与|及|、)牙齿)(?:都|均|全部)?(?:不生成|不要|不需要|省略)",t):
        return True
    if re.search(r"\b(?:no|without|omit|skip)\s+(?:teeth\s+(?:and|or)\s+(?:a\s+)?tongue|(?:a\s+)?tongue\s+(?:and|or)\s+teeth)\b",t):
        return True
    if part=="teeth":
        # Removing only one arch or a single tooth is not implemented; do
        # not silently turn such a request into a fully toothless character.
        if re.search(r"(?:仅|只)?(?:上排|下排|上颌|下颌|一颗|部分)(?:牙齿)?(?:没有|无|没|不生成|不要|缺少)牙齿",t) and not has(t,"上下","全部","所有"):
            return False
        if re.search(r"\b(?:no|without|omit|skip)\s+(?:upper|lower|front|back)\s+teeth\b",t):
            return False
        if re.search(r"(?:不是|并非|不要|不希望)(?:完全)?(?:无牙齿|无牙|没牙)|\bnot\s+(?:completely\s+)?toothless\b",t):
            return False
        if re.search(r"(?:无|没有|不要|不需要|不生成|无需生成|取消生成|省略|移除|去掉|不添加|没)(?:任何|全部|所有|一颗)?牙齿(?!\s*(?:的?穿模|的?穿插|缝隙|问题|错位|重叠|瑕疵))",t):
            return True
        if re.search(r"(?<![上下半缺])(?:完全)?(?:无牙|没牙)(?=$|[\s，,。；;、！!]|但|且|只|保留|有舌)",t):
            return True
        if has(t,"只保留牙龈","只有牙龈","仅牙龈","only gums","gums only","toothless"):
            return True
        return bool(re.search(r"\b(?:no|without|omit|skip|do not generate|don't generate|remove)\s+(?:any\s+|all\s+)?teeth\b(?!\s*(?:clipping|overlap|gaps|issues|problems|intersections))",t))
    if re.search(r"(?:不是|并非|不要|不希望)(?:完全)?(?:无舌头|无舌|没舌)|\bnot\s+tongueless\b",t):
        return False
    if re.search(r"(?:无|没有|不要|不需要|不生成|无需生成|取消生成|省略|移除|去掉|不添加|没)(?:任何|全部|所有)?舌头(?!\s*(?:的?穿模|的?穿插|问题|错位|重叠|瑕疵))",t):
        return True
    if re.search(r"(?:完全)?(?:无舌|没舌)(?=$|[\s，,。；;、！!]|但|且|只|保留|有牙)",t):
        return True
    return has(t,"tongueless") or bool(re.search(r"\b(?:no|without|omit|skip|do not generate|don't generate|remove)\s+(?:a\s+|any\s+|the\s+)?tongue\b(?!\s*(?:clipping|overlap|issues|problems|intersections))",t))

def requested_absence(desc,part):
    # Specific own field overrides any shared or cross-field instruction.
    own=str(desc.get(part,"")).strip()
    if own:
        if own.lower() in ("无","没有","不生成","不要","none","absent","omit","skip"):return True
        return absence_requested(own,part)
    other="tongue" if part=="teeth" else "teeth"
    return absence_requested(desc.get("general",""),part) or absence_requested(desc.get(other,""),part)

def is_default(t):
    return t.strip() in ("默认","默认即可","普通","自然","default","normal","auto","自动")

def merge_features(raw,base,desc):
    """Only explicit feature descriptions can change structural features."""
    out=dict(DEFAULT);raw=raw if isinstance(raw,dict) else {}
    ss=scopes(desc)
    for part,keys in {
      "teeth":("teeth_style","fang_strength"),
      "tongue":("tongue_style","tongue_thickness_scale","tongue_width_custom"),
      "iris":("pupil_shape","iris_size")}.items():
        if not any(ss[part]):continue
        for k in keys:
            v=raw.get(k,base.get(k,DEFAULT[k]))
            if k in ENUM:out[k]=v if isinstance(v,str) and v in ENUM[k] else base.get(k,DEFAULT[k])
            elif k=="fang_strength":out[k]=num(v,0,1,.65)
            elif k=="tongue_thickness_scale":out[k]=num(v,.65,1.45,1.)
            elif k=="tongue_width_custom":out[k]=v is True
    return out


TOOTHLESS_SPECIES_TERMS = (
    "企鹅", "penguin", "鹦鹉", "parrot", "鸟", "bird", "鸡", "chicken",
    "鸭", "duck", "鹅", "goose", "青蛙", "蟾蜍", "蝌蚪", "蛙", "frog", "toad", "tadpole",
    "乌龟", "海龟", "陆龟", "turtle", "tortoise",
)
TEETH_POSITIVE_TERMS = (
    "牙齿", "牙列", "牙釉", "獠牙", "尖牙", "犬齿", "虎牙", "龅牙",
    "teeth", "tooth", "fang", "fangs", "tusk", "tusks", "canine", "canines",
)


def detect_toothless_species(*texts):
    """Return the matched toothless-species term from prompt / asset names, or None."""
    t = " ".join(str(x or "") for x in texts).lower()
    for w in TOOTHLESS_SPECIES_TERMS:
        if w.isascii():
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t):
                return w
        elif w in t:
            return w
    return None


def positive_teeth_request(desc):
    """True when the user explicitly asks FOR teeth/fangs (not an absence request)."""
    if requested_absence(desc, "teeth"):
        return False
    ss = scopes(desc)
    text = (ss.get("teeth", ("", ""))[1] or ss.get("teeth", ("", ""))[0] or "").lower()
    if not text or is_default(text):
        return False
    return has(text, *TEETH_POSITIVE_TERMS)

def color_for(t, general=False,part="iris"):
    # In a general clause, require the color to be directly associated with
    # the feature. Separate feature fields can use plain color words.
    hexes=re.findall(r"(?<![0-9a-f])#([0-9a-f]{6})(?![0-9a-f])",t)
    if hexes and not general:
        c=[int(hexes[-1][i:i+2],16)/255 for i in (0,2,4)]
        return (c,[min(.98,x*1.18+.035) for x in c],[min(.98,x*.94+.045) for x in c])
    if general:
        targets={"iris":r"(?:虹膜|瞳孔|瞳色|眼睛|眼球|iris|pupils?|eyes?)",
                 "teeth":r"(?:牙齿|牙列|牙釉|teeth|tooth)",
                 "tongue":r"(?:舌头|舌尖|舌色|tongue)"}[part]
        colors=r"(?:冰蓝|蓝色|蓝|翠绿|绿色|绿|琥珀色|琥珀|金色|棕色|褐色|棕|褐|黑色|黑|红色|红|紫色|紫|银灰色|灰色|银色|粉红色|粉色|粉红|ice blue|blue|green|amber|gold|brown|black|red|purple|violet|silver|gray|pink)"
        matches=re.findall(f"({colors})\\s*(?:的\\s*)?{targets}|{targets}\\s*(?:为|是|呈|采用|使用|颜色为|颜色是|:|：|is|are|in)?\\s*({colors})",t)
        t=" ".join(a or b for a,b in matches)
    for key,words in [
        ("ice",("冰蓝","ice blue","icy blue")),("blue",("蓝","blue")),
        ("green",("绿","green")),("amber",("琥珀","金色","amber","gold")),
        ("brown",("棕","褐","brown")),("black",("黑","black")),
        ("pink",("粉","pink")),("red",("红","red")),("purple",("紫","purple","violet")),
        ("silver",("银","灰","silver","gray","grey"))]:
        if has(t,*words):return COLORS[key]
    return None

def needs_color_override(col,current,text,offline):
    if offline or re.search(r"#[0-9a-f]{6}",text):return True
    try:
        h,s,v=colorsys.rgb_to_hsv(*[float(x) for x in col[0]])
        a,b,c=colorsys.rgb_to_hsv(*[float(x) for x in current])
        if v<.16:return c>.24
        if s<.22:return b>.35
        return min(abs(h-a),1.-abs(h-a))>.13 or b<.14
    except (ValueError,TypeError):return True

def apply_explicit(plan,desc,offline=False,auto_toothless=False):
    out=deepcopy(plan);a=out["anatomy"];p=out["palette"];f=dict(DEFAULT)
    f.update(out.get("features",{}));warnings=[]
    ss=scopes(desc)
    # Specific fields override the general description, including "default".
    for part,(g,d) in ss.items():
        t=d or g
        if not t:continue
        default=is_default(t)
        if part=="teeth":
            human_profile=human_teeth_request(t)
            if default:
                f["teeth_style"]="default"
            elif human_profile is not None:
                f["teeth_style"]=human_profile
            elif has(t,"上下獠牙","上下犬齿","双排獠牙","上下尖牙","both fangs","upper and lower fangs") or re.search(r"(?:上下|上下排|上下颌|双排)[^，,。；;]{0,8}(?:獠牙|尖牙|犬齿)",t):
                f["teeth_style"]="both_fangs"
            elif has(t,"下獠牙","下排獠牙","下犬齿","下颌獠牙","lower fang","lower fangs","lower tusk","lower tusks","tusk","tusks") or re.search(r"(?:下排|下颌)[^，,。；;]{0,8}(?:獠牙|尖牙|犬齿)",t):
                f["teeth_style"]="lower_fangs"
            elif has(t,"满口尖牙","全尖牙","鲨鱼牙","锯齿牙","all pointed","shark teeth","pointed teeth"):
                f["teeth_style"]="pointed"
            elif has(t,"獠牙","尖牙","犬齿","虎牙","fang","fangs","canine","canines","vampire"):
                f["teeth_style"]="upper_fangs"
            if has(t,"短獠牙","小獠牙","轻微","subtle","short fang"):f["fang_strength"]=.35
            elif has(t,"长獠牙","大獠牙","长尖牙","long fang","large fang"):f["fang_strength"]=.95
            if has(t,"外露长象牙","elephant tusk") and not requested_absence(desc,"teeth"):
                warnings.append("外露巨型长牙暂不支持，保留标准牙列")
                f["teeth_style"]="default"
            if has(t,"洁白","白牙","白色牙","white teeth","white"):
                p["enamel_base_rgb"]=[.94,.92,.87];p["enamel_root_rgb"]=[.82,.77,.68]
            elif has(t,"泛黄","黄牙","旧牙","象牙色","yellow","aged","ivory"):
                p["enamel_base_rgb"]=[.85,.77,.60];p["enamel_root_rgb"]=[.65,.55,.39]
            elif d and not default:
                col=color_for(d,part="teeth")
                if col and needs_color_override(col,p["enamel_base_rgb"],t,offline):
                    p["enamel_base_rgb"]=list(col[1]);p["enamel_root_rgb"]=[x*.78 for x in col[0]]
        elif part=="tongue":
            if default:f.update(tongue_style="default",tongue_thickness_scale=1.,tongue_width_custom=False)
            elif has(t,"圆舌","圆头","圆润","rounded","round tongue"):f["tongue_style"]="default"
            elif has(t,"尖舌","尖头","细舌","细长","狭长","taper","pointed","narrow"):
                f["tongue_style"]="tapered";a["tongue_width_scale"]=.58;f["tongue_width_custom"]=True
            elif has(t,"宽舌","宽厚","宽大","宽扁","broad","wide"):
                f["tongue_style"]="broad";a["tongue_width_scale"]=.86;f["tongue_width_custom"]=True
            if has(t,"长舌","细长","长而","long"):a["tongue_length_scale"]=.94
            elif has(t,"短舌","短而","short"):a["tongue_length_scale"]=.66
            if has(t,"薄舌","薄","thin","flat tongue"):f["tongue_thickness_scale"]=.72
            else:
                thickness=requested_tongue_thickness(t)
                if thickness is not None:f["tongue_thickness_scale"]=thickness
            if has(t,"分叉","蛇舌","forked","bifid","split tongue") and not requested_absence(desc,"tongue"):
                warnings.append("分叉舌需要独立舌部绑定算法；本版保留单一舌体")
                f["tongue_style"]="default"
            col=color_for(t,general=not bool(d),part="tongue")
            if col and needs_color_override(col,p["tongue_base_rgb"],t,offline):
                p["tongue_base_rgb"]=list(col[0]);p["tongue_tip_rgb"]=list(col[1])
        else:
            if default:f.update(pupil_shape="round",iris_size="default")
            elif has(t,"圆瞳","圆形瞳孔","圆形的瞳孔","round pupil","circular pupil","不要竖瞳","no slit"):
                f["pupil_shape"]="round"
            elif has(t,"横瞳","横向瞳孔","水平瞳孔","山羊瞳","horizontal slit","horizontal pupil"):
                f["pupil_shape"]="horizontal_slit"
            elif has(t,"竖瞳","竖直瞳孔","纵向瞳孔","猫瞳","蛇瞳","vertical slit","cat pupil","slit pupil"):
                f["pupil_shape"]="vertical_slit"
            if has(t,"大虹膜","较大虹膜","较大的虹膜","虹膜大","虹膜较大","虹膜更大","增大虹膜","虹膜面积大","large iris","bigger iris"):
                f["iris_size"]="large"
            elif has(t,"小虹膜","较小虹膜","较小的虹膜","虹膜小","虹膜较小","缩小虹膜","small iris"):
                f["iris_size"]="small"
            if has(t,"大瞳孔","瞳孔较大","large pupil"):f["optical_pupil_target"]=.48
            elif has(t,"小瞳孔","小圆瞳","small pupil"):f["optical_pupil_target"]=.25
            col=color_for(t,general=not bool(d))
            # Preserve nuanced AI palettes, but explicit simple/hex color is deterministic.
            if col and needs_color_override(col,p["iris_primary_rgb"],t,offline):
                p["iris_primary_rgb"],p["iris_secondary_rgb"],p["iris_collarette_rgb"]=[list(c) for c in col]
                p["limbal_ring_rgb"]=[max(.018,x*.28) for x in col[0]]
            if has(t,"异色瞳","左右不同","heterochromia","无瞳孔","no pupil","多瞳"):
                warnings.append("左右异色/多瞳/无瞳孔暂未实现，使用双眼统一虹膜")
    # Explicit omission is deterministic, independent of API availability.
    # Conversely, never remove an entire organ solely on an unsolicited AI guess.
    if requested_absence(desc,"teeth"):
        f["teeth_style"]="toothless"
    elif auto_toothless and not positive_teeth_request(desc):
        # 3.2.9: species-aware default (penguin/bird/frog/turtle etc. have no teeth).
        # Explicit teeth/fang wording overrides this; explicit "无牙齿" handled above.
        if f.get("teeth_style") != "toothless":
            warnings.append("检测到无齿物种特征（企鹅/鸟类/蛙类等），已自动按无牙齿（仅牙龈）处理；如需牙齿请在提示词中明确写出牙齿/尖牙")
        f["teeth_style"]="toothless"
    elif f.get("teeth_style")=="toothless":
        f["teeth_style"]="default"
    if requested_absence(desc,"tongue"):
        f.update(tongue_style="absent",tongue_thickness_scale=1.,tongue_width_custom=False)
    elif f.get("tongue_style")=="absent":
        f["tongue_style"]="default"
    if f["teeth_style"] not in ENUM["teeth_style"]:f["teeth_style"]="default"
    if f["tongue_style"] not in ENUM["tongue_style"]:f["tongue_style"]="default"
    out["features"]=f
    out["feature_descriptions"]=dict(desc)
    out["feature_warnings"]=warnings
    # Report when offline cannot understand an independent free-text field.
    if offline:
        for part,(g,d) in ss.items():
            if d and not is_default(d) and not (part in ("teeth","tongue") and (
                    requested_absence(desc,part) or absence_requested(d,"teeth") or absence_requested(d,"tongue"))):
                known={"iris":("虹膜","瞳","蓝","绿","红","紫","黑","棕","褐","灰","金","琥珀","粉","#","iris","pupil","blue","green","red","black","brown","purple","amber","silver","pink","slit"),
                       "teeth":("牙","齿","fang","tusk","canine","teeth","tooth","white","yellow","ivory","#"),
                       "tongue":("舌","tongue","long","short","narrow","wide","thin","thick","broad","pointed","forked","#")}[part]
                if not has(d,*known):warnings.append(part+" 离线描述无法明确识别，保留默认参数")
    return out

def geometry_features(plan):
    f=dict(DEFAULT);f.update(plan.get("features",{}))
    return f
