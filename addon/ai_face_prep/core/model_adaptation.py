"""Conservative, explicit feature policies for 3.1.3 (pure Python).
Do not infer species from eye size or muzzle length alone.
"""
import math
import re

HUMAN_PROFILES = frozenset(("human", "rounded_human"))

def human_teeth_request(text):
    """Return an explicit normal human profile, or None for the old route.
    A positive special-tooth request may override normal human teeth.
    """
    t = str(text or "").lower().strip()
    neg = re.search(r"(?:不要|不需要|没有|无|禁止|避免|取消|去掉|拒绝|不是|非)\s*(?:任何|明显|过长|夸张|尖锐的?)?\s*(?:獠牙|尖牙|虎牙|犬齿)|\b(?:no|without|avoid)\s+(?:sharp\s+)?(?:fangs?|tusks?|pointed teeth)\b",t)
    special = re.sub(r"(?:不要|不需要|没有|无|禁止|避免|取消|去掉|拒绝|不是|非)\s*(?:任何|明显|过长|夸张|尖锐的?)?\s*(?:獠牙|尖牙|虎牙|犬齿)|\b(?:no|without|avoid)\s+(?:sharp\s+)?(?:fangs?|tusks?|pointed teeth)\b","",t)
    # Negated species and explicit positive fantasy features stay outside the human branch.
    if re.search(r"(?:非|不是|不要)\s*(?:正常)?(?:人类|人形|人)(?:的)?牙齿|\b(?:non[- ]human|not human)\b",t):
        return None
    if re.search(r"獠牙|尖牙|吸血鬼|鲨鱼牙|象牙|\b(?:fangs?|tusks?|vampire|shark teeth|pointed teeth)\b",special):
        return None
    if re.search(r"动物牙齿|兽类牙齿|\banimal teeth\b",special):
        return None
    rounded=bool(re.search(r"圆润|圆钝|钝圆|卡通牙齿|\b(?:rounded|blunt|cartoon teeth)\b",special))
    human=bool(re.search(r"(?:人类|人形|正常人|人)(?:的)?牙齿|(?:人类|人形)牙列|正常牙齿|普通牙齿|\b(?:human|normal human|normal)\s+teeth\b",special))
    if rounded:
        return "rounded_human"
    if human or neg:
        return "human"
    return None

def choose_human_profile(style, analysis, general=""):
    if style not in HUMAN_PROFILES:
        return style
    if style=="rounded_human":
        return style
    # A style hint only refines an explicitly human tooth request.
    # It does not change the arch fit, anatomical species, or unspecified teeth.
    t=str(general or "").lower()
    if re.search(r"写实|真人|\brealistic\b",t):
        return "human"
    if (analysis.get("is_stylized_proportions") is True or
        re.search(r"卡通|二次元|q版|动画角色|\b(?:cartoon|anime|chibi|stylized)\b",t)):
        return "rounded_human"
    return "human"

def human_canine_height(profile, original):
    if profile=="rounded_human": return min(original,0.98)
    if profile=="human": return min(original,1.03)
    return original

def canine_bite_tip(profile, long_muzzle):
    """Tip width fraction, thickness fraction and protrusion fraction."""
    if profile=="rounded_human": return (.90,.56,0.0)
    if profile=="human": return (.84,.44,.025)
    return (.20,.18,.27) if long_muzzle else (.84,.42,.12)

def requested_tongue_thickness(text):
    t=str(text or "").lower()
    if re.search(r"稍厚|略厚|偏厚|厚一点|厚一些|\b(?:slightly|a little|somewhat)\s+thick(?:er)?\b",t):
        return 1.30
    if re.search(r"较厚|很厚|加厚|厚舌|厚|\bthick(?:er)?\b",t):
        return 1.42
    return None

def tongue_vertical_delta(t, offset, thickness_factor):
    """Apply guarded volume expansion with a stable floor and rounded tip.
    For thinning, retain the original symmetric scaling.
    """
    gain=thickness_factor-1.
    if gain<=0.: return offset*gain
    # Make the front blade fuller while tapering into the existing tip pole.
    # Ventral growth is reduced to avoid pushing through the oral floor.
    blade=1.+.16*math.sin(math.pi*max(0.,min(1.,t)))**2
    return offset*gain*(blade if offset>=0 else .35)

def safe_generated_lash_color(rgb):
    """Only for new procedural solid ribbons, never original materials."""
    fallback=(.055,.040,.036)
    try:
        vals=tuple(float(v) for v in rgb)
        if len(vals)!=3 or not all(math.isfinite(v) and 0.<=v<=1. for v in vals):
            return fallback
        lum=.299*vals[0]+.587*vals[1]+.114*vals[2]
        # Retain sampled hue while disallowing skin-like brightness.
        scale=min(1.,.22/max(lum,1e-8),.36/max(max(vals),1e-8))
        return tuple(v*scale for v in vals)
    except (TypeError,ValueError,OverflowError):
        return fallback


STYLE_MODES = ("AUTO", "REALISTIC", "STYLIZED")

def apply_style_override(analysis, mode="AUTO", general=""):
    """3.2.0: let the user (or an explicit description) decide realistic vs stylized.

    AUTO keeps the measured proportions unless the description explicitly says
    realistic/真人/写实 or cartoon/卡通/二次元. Returns the effective style class.
    """
    if not isinstance(analysis, dict):
        return "unknown"
    mode = mode if mode in STYLE_MODES else "AUTO"
    t = str(general or "").lower()
    if mode == "AUTO":
        if re.search(r"写实|真人|真实人物|\brealistic\b|\bphotoreal", t):
            mode = "REALISTIC"
        elif re.search(r"卡通|二次元|q版|动漫|\b(?:cartoon|anime|chibi|stylized)\b", t):
            mode = "STYLIZED"
    if mode == "REALISTIC":
        analysis["is_stylized_proportions"] = False
        analysis["style_class"] = "realistic"
    elif mode == "STYLIZED":
        analysis["is_stylized_proportions"] = True
        analysis["style_class"] = "stylized"
    analysis["style_source"] = "user" if mode != "AUTO" else "measured"
    return analysis.get("style_class", "unknown")
