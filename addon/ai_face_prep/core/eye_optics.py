"""Conservative optical enhancement, separate from globe/eyelid fitting.

No bpy dependency. Never changes iris_diameter_ratio or pupil_ratio in the
original geometry plan. Repeated application uses the same baseline.
"""
from copy import deepcopy
import math

REVISION = "2.2.0-optics"

def _finite(x):
    try:
        v=float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None

def _valid(x, lo, hi):
    x=_finite(x)
    return x if x is not None and lo<=x<=hi else None

def prepare_eye_plan(plan, analysis):
    out=deepcopy(plan)
    anatomy=out["anatomy"]
    old=_valid(anatomy.get("iris_diameter_ratio"), .15,.75)
    pupil=_valid(anatomy.get("pupil_ratio",.34),.15,.65)
    if old is None or pupil is None:
        raise ValueError("Invalid saved iris/pupil baseline")
    stylized=bool(analysis.get("is_stylized_proportions",False))
    # B-like proportional gain; taper naturally for already-large irises.
    features=out.get("features", {})
    size=features.get("iris_size","default")
    offline=out.get("source")=="local_fallback"
    gain=(1.30 if stylized else 1.21) if offline else (1.25 if stylized else 1.16)
    # 3.2.0: a realistic eye whose iris was measured from the painted texture already has
    # the right anatomical size; enlarging it makes realistic faces look doll-like.
    painted=all(((analysis.get("eyes") or {}).get(s_) or {}).get("mode")=="painted_sealed" for s_ in ("L","R"))
    if painted and not stylized:
        gain=1.0
    elif analysis.get("style_class")=="realistic":
        gain=min(gain,1.06)
    requested=old*gain
    if size=="large": requested=old*(1.40 if stylized else 1.32)
    elif size=="small": requested=old*.82
    requested=_valid(features.get("optical_iris_target"),.15,.75) or requested
    limit=.73
    # Aperture width limits the increase, not the original fit. Height is
    # deliberately not a hard limit: normal irises may be covered by lids.
    # Apply both eyes when reliable geometry measurements are available.
    caps={}
    for side in ("L","R"):
        info=(analysis.get("eyes") or {}).get(side) or {}
        ap=info.get("eyelid_aperture") or {}
        rad=_finite(info.get("radius"))
        xmin=_finite(ap.get("x_min"));xmax=_finite(ap.get("x_max"))
        scale=_valid(anatomy.get("eye_radius_scale",1.),.5,2.)
        if rad is None or rad<=0 or xmin is None or xmax is None or xmax<=xmin or scale is None:
            continue
        aperture=(xmax-xmin)/(2*rad*scale)
        if .25<=aperture<=1.4:
            cap=.94*aperture
            caps[side]=round(cap,5)
            limit=min(limit,cap)
    iris=(max(.15,min(requested,old)) if size=="small"
          else max(old,min(requested,limit)))
    # Preserve sampled/explicit large pupils; only gently lift small ones.
    sampled=_valid((analysis.get("appearance") or {}).get("sampled_pupil_ratio"),.15,.65)
    target=.43 if stylized else .37
    if sampled is not None:
        target=max(target,min(.48,sampled))
    p=max(pupil,min(target,pupil+.07))
    pupil_override=_valid(features.get("optical_pupil_target"),.15,.65)
    if pupil_override is not None:p=pupil_override
    anatomy["optical_pupil_shape"]=features.get("pupil_shape","round")
    if anatomy["optical_pupil_shape"] not in ("round","vertical_slit","horizontal_slit"):
        anatomy["optical_pupil_shape"]="round"
    anatomy["optical_iris_diameter_ratio"]=round(iris,5)
    anatomy["optical_pupil_ratio"]=round(p,5)
    out["eye_optics"]={"revision":REVISION,"stylized":stylized,
        "geometry_iris_ratio":old,"optical_iris_ratio":round(iris,5),
        "original_pupil_ratio":pupil,"optical_pupil_ratio":round(p,5),
        "pupil_shape":anatomy["optical_pupil_shape"],
        "aperture_width_caps":caps,
        "projected_iris_disk_area_change_pct":round(100*((iris/old)**2-1),3)}
    return out

def palette_rgb(palette,key):
    """Keep the planned hue. Mild tone adaptation prevents washed-out or
    excessively dark irises without forcing a different eye color."""
    v=palette[key]
    if not isinstance(v,(tuple,list)) or len(v)!=3:
        raise ValueError("Invalid eye color: "+key)
    c=[_valid(x,0.,1.) for x in v]
    if any(x is None for x in c):raise ValueError("Invalid eye color: "+key)
    return c

def iris_colors(palette):
    primary=palette_rgb(palette,"iris_primary_rgb")
    secondary=palette_rgb(palette,"iris_secondary_rgb")
    collarette=palette_rgb(palette,"iris_collarette_rgb")
    limbal=palette_rgb(palette,"limbal_ring_rgb")
    # Hue-preserving common multiplier, small and tied to the saved palette.
    luma=sum(a*b for a,b in zip(primary,(.2126,.7152,.0722)))
    gain=max(.86,min(1.08,1.-.32*max(0.,luma-.42)+.32*max(0.,.22-luma)))
    def scaled(c):return [min(1.,max(0.,x*gain)) for x in c]
    return tuple(scaled(c) for c in (primary,secondary,collarette,limbal))
