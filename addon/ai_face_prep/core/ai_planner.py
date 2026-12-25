"""DeepSeek / OpenAI-compatible AI planner for facial repair, PBR textures, and test expressions.

Uses only Python standard library (`urllib.request`, `json`) for zero third-party dependencies.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple
from .feature_controls import descriptions, scopes, merge_features, apply_explicit, detect_toothless_species


DEFAULT_SYSTEM_PROMPT = """You are a senior 3D character rigger, facial anatomy specialist, and PBR lookdev artist for Blender + Faceit (ARKit 52 blendshapes).
You receive a 3D mesh diagnostic report of an AI-generated character (e.g. from Tripo AI / Meshy) including sampled face skin sRGB color, head bounds, eye topology, mouth/teeth/tongue topology, and an optional character description from the user.

Return STRICT JSON ONLY (no markdown fences) matching this exact schema:
{
  "character_summary": "Brief 1-sentence Chinese summary of the character look & defects",
  "repair_notes": ["Short actionable repair note 1", "Short actionable repair note 2"],
  "anatomy": {
    "eye_radius_scale": 1.0,
    "iris_diameter_ratio": 0.44,
    "pupil_ratio": 0.34,
    "lip_parting_mm": 1.8,
    "jaw_arch_squareness": 0.55,
    "teeth_width_scale": 0.88,
    "teeth_height_scale": 1.0,
    "teeth_count_per_arch": 12,
    "tongue_width_scale": 0.72,
    "tongue_length_scale": 0.82
  },
  "palette": {
    "iris_primary_rgb": [0.18, 0.42, 0.68],
    "iris_secondary_rgb": [0.38, 0.64, 0.85],
    "iris_collarette_rgb": [0.58, 0.50, 0.32],
    "limbal_ring_rgb": [0.05, 0.08, 0.14],
    "sclera_rgb": [0.89, 0.86, 0.84],
    "sclera_vein_rgb": [0.58, 0.24, 0.28],
    "eye_emission_strength": 0.0,
    "enamel_base_rgb": [0.86, 0.83, 0.75],
    "enamel_root_rgb": [0.74, 0.66, 0.54],
    "gum_rgb": [0.46, 0.22, 0.28],
    "gum_dark_rgb": [0.24, 0.10, 0.15],
    "tongue_base_rgb": [0.52, 0.26, 0.33],
    "tongue_tip_rgb": [0.60, 0.33, 0.40],
    "cavity_mucosa_rgb": [0.18, 0.08, 0.12],
    "tooth_roughness": 0.18,
    "gum_roughness": 0.24,
    "tongue_roughness": 0.26
  },
  "demo_sequence": [
    {
      "frame": 1,
      "label": "Neutral",
      "shapes": {},
      "head_rot_deg": [0.0, 0.0, 0.0]
    }
  ]
}

Rules:
- All RGB values are sRGB floats in [0.0, 1.0]. Under studio lighting in Blender, bright sRGB floats wash out quickly: for brown/amber/hazel/dark irises use rich deeper sRGB values (e.g. warm chestnut-amber brown primary [0.38, 0.18, 0.06], secondary [0.58, 0.30, 0.10], dark espresso limbal ring [0.09, 0.04, 0.02], NEVER pale tan > 0.65).
- For eyes, if `appearance.sampled_iris_srgb` / `sampled_iris_hex` is provided and the user did not request a different eye color, stay faithful to that sampled authentic iris hue (deepened slightly by 10-20% for studio lighting richness). Otherwise choose iconic character-accurate realistic iris colors (e.g. purple-skinned alien/warrior -> intense icy-blue/steel-blue iris).
- For stylized/Pixar/cartoon/mascot characters (`is_stylized_proportions: true`), use expressive larger pupils (`pupil_ratio` around 0.40–0.52, respecting `sampled_pupil_ratio` if given) and clean rich irises.
- Match gums, tongue, and oral cavity mucosa hue naturally to the character's skin_srgb (e.g., purple/alien/titan skin -> muted plum-rose gums and deep burgundy-plum mucosa; realistic human skin -> healthy pink-coral gums; green orc -> muted olive-plum gums).
- Teeth should be realistic natural ivory/bone, slightly weathered for warriors/villains, NEVER neon white [1,1,1].
- For eyes, choose iconic movie/character-accurate realistic iris colors with rich radial detail (e.g. purple-skinned alien/warrior -> intense piercing icy-blue/steel-blue iris with faint violet/gold fleck and dark slate limbal ring).
- Keep `lip_parting_mm` between 1.2 and 2.8 so Faceit bone heat weighting separates upper and lower lips cleanly without distorting neutral expression.
- `demo_sequence` should have 7 to 10 keyframes spanning frame 1 to 180 using valid ARKit shape key names (eyeBlinkLeft, eyeBlinkRight, eyeLookInLeft, eyeLookOutRight, eyeLookOutLeft, eyeLookInRight, eyeSquintLeft, eyeSquintRight, browDownLeft, browDownRight, browInnerUp, jawOpen, mouthSmileLeft, mouthSmileRight, mouthFrownLeft, mouthFrownRight, mouthFunnel, mouthPucker, noseSneerLeft, noseSneerRight, cheekSquintLeft, cheekSquintRight, tongueOut) and subtle `head_rot_deg` [pitch, roll, yaw] within [-12, 12] degrees.
"""


CUSTOM_FEATURE_PROMPT = """
Additional feature controls for explicit user requests only. The independent
iris/teeth/tongue descriptions take precedence over the general description;
empty fields use general instructions if relevant, otherwise normal automatic
anatomy. An independent field saying default means no special feature for it.
Keep ordinary successful human/cartoon/animal geometry unchanged unless requested.
Include this optional JSON object in addition to the original schema:
"features": {
  "teeth_style": "default",
  "fang_strength": 0.65,
  "tongue_style": "default",
  "tongue_thickness_scale": 1.0,
  "tongue_width_custom": false,
  "pupil_shape": "round",
  "iris_size": "default"
}
Allowed teeth_style: default, human, rounded_human, upper_fangs, lower_fangs, both_fangs, pointed, toothless.
Explicit human teeth (人类牙齿) must use human or rounded_human, never fangs unless explicitly requested.
Use rounded_human for stylized human teeth only; do not infer species from eye size.
"toothless" means omit ALL tooth crowns, keep upper/lower gums and oral cavity.
Use it only for an explicit whole-teeth absence request (e.g. 无牙齿, 不生成牙齿,
no teeth), never infer it from character species, small teeth, or no fangs.
Other tooth profiles are short rooted crowns, not external elephant tusks or extra teeth.
Allowed tongue_style: default, tapered, broad, absent. "absent" means do not
generate a tongue mesh; only use when explicitly requested (e.g. 无舌头, no tongue).
A blank description never means omission. Set tongue_width_custom true
when explicit width changes are requested. Thickness scale 0.65..1.45; slightly thick (稍厚舌头) = 1.30, thick = 1.42, subject to collision screening.
Tongue length scale is rest geometry, not arbitrary extrusion during mocap.
No forked/multiple tongue, beak, or new bones. Omit tongueOut from demo when explicitly tongueless.
Pupil_shape: round, vertical_slit, horizontal_slit.
Iris_size: default, small, large. Pupil shape is an optical texture.
Use palette fields to express requested colors. Use anatomical parameters
for size/length, and preserve original sampled colors when no color is requested.
Do not invent special structures from appearance alone. Do not claim support
for one/many eyes, multiple mouths, beaks, eyeless models, extreme snouts,
or asymmetrical special anatomy unsupported by a two-eye Faceit rig.
Never return Python code. Output only the JSON object.
"""


def _clamp(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(val)
        if v != v:  # NaN
            return default
        return max(lo, min(hi, v))
    except (TypeError, ValueError):
        return default


def _clamp_rgb(val: Any, default: List[float]) -> List[float]:
    if not isinstance(val, (list, tuple)) or len(val) < 3:
        return list(default)
    return [
        round(_clamp(val[0], 0.0, 1.0, default[0]), 4),
        round(_clamp(val[1], 0.0, 1.0, default[1]), 4),
        round(_clamp(val[2], 0.0, 1.0, default[2]), 4),
    ]


def build_fallback_plan(
    analysis: Dict[str, Any],
    character_prompt: str = "",
) -> Dict[str, Any]:
    """Deterministic skin-aware fallback plan when offline or API fails."""
    skin = analysis.get("appearance", {}).get("skin_srgb", [0.76, 0.58, 0.50])
    r, g, b = skin[0], skin[1], skin[2]
    prompt_low = (character_prompt or "").lower()

    # 3.2.11: generic purple-skin rule (sampled RGB first, color descriptors second) instead of
    # hard-coded character names; any purple/violet-skinned character gets the same palette.
    is_purple_skin = (b > g * 1.08 and r > g * 1.02) or any(
        k in prompt_low for k in ("purple", "violet", "紫皮肤", "紫色皮肤", "紫调", "紫色调")
    )
    is_green = g > r * 1.12 and g > b * 1.12

    if is_purple_skin:
        palette = {
            "iris_primary_rgb": [0.16, 0.42, 0.72],
            "iris_secondary_rgb": [0.42, 0.68, 0.90],
            "iris_collarette_rgb": [0.56, 0.52, 0.36],
            "limbal_ring_rgb": [0.05, 0.09, 0.16],
            "sclera_rgb": [0.87, 0.85, 0.86],
            "sclera_vein_rgb": [0.52, 0.24, 0.34],
            "eye_emission_strength": 0.0,
            "enamel_base_rgb": [0.85, 0.82, 0.74],
            "enamel_root_rgb": [0.70, 0.62, 0.50],
            "gum_rgb": [0.44, 0.21, 0.30],
            "gum_dark_rgb": [0.22, 0.09, 0.15],
            "tongue_base_rgb": [0.50, 0.25, 0.35],
            "tongue_tip_rgb": [0.58, 0.32, 0.42],
            "cavity_mucosa_rgb": [0.16, 0.07, 0.12],
            "tooth_roughness": 0.18,
            "gum_roughness": 0.24,
            "tongue_roughness": 0.26,
        }
        squareness = 0.72
        summary = "检测到紫调肤色（红蓝高于绿），适配冰蓝写实虹膜、微旧象牙色牙釉质与梅紫调口腔粘膜。"
    elif is_green:
        palette = {
            "iris_primary_rgb": [0.52, 0.36, 0.12],
            "iris_secondary_rgb": [0.76, 0.56, 0.18],
            "iris_collarette_rgb": [0.34, 0.22, 0.08],
            "limbal_ring_rgb": [0.08, 0.06, 0.04],
            "sclera_rgb": [0.86, 0.85, 0.78],
            "sclera_vein_rgb": [0.54, 0.26, 0.22],
            "eye_emission_strength": 0.0,
            "enamel_base_rgb": [0.82, 0.78, 0.66],
            "enamel_root_rgb": [0.64, 0.56, 0.40],
            "gum_rgb": [0.40, 0.24, 0.24],
            "gum_dark_rgb": [0.20, 0.11, 0.12],
            "tongue_base_rgb": [0.48, 0.27, 0.28],
            "tongue_tip_rgb": [0.56, 0.34, 0.34],
            "cavity_mucosa_rgb": [0.15, 0.08, 0.09],
            "tooth_roughness": 0.22,
            "gum_roughness": 0.26,
            "tongue_roughness": 0.28,
        }
        squareness = 0.65
        summary = "检测到绿调肌理角色，适配琥珀写实虹膜与偏暗写实牙龈粘膜。"
    else:
        palette = {
            "iris_primary_rgb": [0.26, 0.18, 0.12],
            "iris_secondary_rgb": [0.46, 0.32, 0.18],
            "iris_collarette_rgb": [0.58, 0.44, 0.22],
            "limbal_ring_rgb": [0.07, 0.05, 0.04],
            "sclera_rgb": [0.90, 0.88, 0.86],
            "sclera_vein_rgb": [0.64, 0.26, 0.26],
            "eye_emission_strength": 0.0,
            "enamel_base_rgb": [0.89, 0.86, 0.80],
            "enamel_root_rgb": [0.76, 0.69, 0.58],
            "gum_rgb": [0.64, 0.34, 0.36],
            "gum_dark_rgb": [0.36, 0.16, 0.18],
            "tongue_base_rgb": [0.66, 0.35, 0.38],
            "tongue_tip_rgb": [0.74, 0.44, 0.46],
            "cavity_mucosa_rgb": [0.24, 0.10, 0.12],
            "tooth_roughness": 0.16,
            "gum_roughness": 0.22,
            "tongue_roughness": 0.25,
        }
        squareness = 0.45
        summary = "标准写实人像肤色，适配自然棕琥珀虹膜、写实牙釉质与润泽口腔粘膜。"

    is_stylized = bool(analysis.get("is_stylized_proportions", False))
    suggested_iris = analysis.get("eyes", {}).get("L", {}).get("suggested_iris_ratio")
    default_iris = _clamp(suggested_iris, 0.22, 0.73, 0.58 if is_stylized else 0.50)
    # Raster measurement of the original eyeball texture (island eyes): the iris share of
    # the visible eyeball is authoritative when it is larger than the eyelid-based guess.
    sampled_iris_ratio = analysis.get("appearance", {}).get("sampled_iris_ratio")
    if sampled_iris_ratio is not None:
        base = _clamp(suggested_iris, 0.22, 0.73, 0.50)
        default_iris = _clamp(max(base, float(sampled_iris_ratio)), 0.22, 0.73, base)

    # Respect authentic sampled iris color from the original model texture when available!
    sampled_iris = analysis.get("appearance", {}).get("sampled_iris_srgb")
    if (
        isinstance(sampled_iris, (list, tuple))
        and len(sampled_iris) >= 3
        and not is_purple_skin
        and not any(k in prompt_low for k in ("蓝", "blue", "紫", "purple", "红", "red"))
    ):
        sr, sg, sb = float(sampled_iris[0]), float(sampled_iris[1]), float(sampled_iris[2])
        # Build harmonious rich iris gradient anchored on the sampled original eye color
        palette["iris_primary_rgb"] = [round(max(0.05, sr * 0.85), 4), round(max(0.05, sg * 0.85), 4), round(max(0.05, sb * 0.85), 4)]
        palette["iris_secondary_rgb"] = [round(min(0.92, sr * 1.12), 4), round(min(0.92, sg * 1.12), 4), round(min(0.92, sb * 1.12), 4)]
        palette["iris_collarette_rgb"] = [round(min(0.90, sr * 0.95 + 0.06), 4), round(min(0.90, sg * 0.95 + 0.05), 4), round(min(0.85, sb * 0.88 + 0.03), 4)]
        palette["limbal_ring_rgb"] = [round(max(0.03, sr * 0.25), 4), round(max(0.03, sg * 0.25), 4), round(max(0.03, sb * 0.25), 4)]

    sampled_sclera = analysis.get("appearance", {}).get("sampled_sclera_srgb")
    if isinstance(sampled_sclera, (list, tuple)) and len(sampled_sclera) >= 3:
        # Mascots paint the sclera (pale green/cream); keep that instead of pure white
        # so the generated eyeball does not read as a googly white ball.
        palette["sclera_rgb"] = [round(_clamp(float(sampled_sclera[i]), 0.0, 1.0,
                                               palette["sclera_rgb"][i]), 4) for i in range(3)]
        pal_s = palette["sclera_rgb"]
        palette["sclera_vein_rgb"] = [round(min(0.85, pal_s[0] * 0.66), 4),
                                      round(min(0.55, pal_s[1] * 0.34), 4),
                                      round(min(0.55, pal_s[2] * 0.34), 4)]

    sampled_pupil = analysis.get("appearance", {}).get("sampled_pupil_ratio")
    default_pupil = float(sampled_pupil) if sampled_pupil else (0.42 if is_stylized else 0.33)
    return {
        "source": "local_fallback",
        "character_summary": summary,
        "repair_notes": list(analysis.get("issues_detected", [])),
        "anatomy": {
            "eye_radius_scale": 1.0,
            "iris_diameter_ratio": round(default_iris, 3),
            "pupil_ratio": round(max(0.24, min(0.58 if is_stylized else 0.54, default_pupil)), 3),
            "lip_parting_mm": 1.8,
            "jaw_arch_squareness": 0.35 if is_stylized else squareness,
            "teeth_width_scale": 0.88,
            "teeth_height_scale": 1.0,
            "teeth_count_per_arch": 12,
            "tongue_width_scale": 0.72,
            "tongue_length_scale": 0.82,
        },
        "palette": palette,
        "demo_sequence": _default_demo_sequence(),
    }


def _default_demo_sequence() -> List[Dict[str, Any]]:
    """Rich 180-frame ARKit + head-motion test sequence to verify eyes, lids, lips, teeth & tongue."""
    return [
        {"frame": 1, "label": "Neutral", "shapes": {}, "head_rot_deg": [0.0, 0.0, 0.0]},
        {
            "frame": 16,
            "label": "Blink",
            "shapes": {"eyeBlinkLeft": 1.0, "eyeBlinkRight": 1.0},
            "head_rot_deg": [1.5, 0.0, 0.0],
        },
        {"frame": 24, "label": "Open", "shapes": {}, "head_rot_deg": [0.0, 0.0, 0.0]},
        {
            "frame": 42,
            "label": "LookLeft",
            "shapes": {"eyeLookOutLeft": 0.85, "eyeLookInRight": 0.85, "browInnerUp": 0.25},
            "head_rot_deg": [0.0, 0.0, 7.0],
        },
        {
            "frame": 62,
            "label": "LookRight",
            "shapes": {"eyeLookInLeft": 0.85, "eyeLookOutRight": 0.85, "browDownLeft": 0.35, "browDownRight": 0.35},
            "head_rot_deg": [0.0, 0.0, -7.0],
        },
        {
            "frame": 84,
            "label": "FrownScowl",
            "shapes": {
                "browDownLeft": 0.9,
                "browDownRight": 0.9,
                "eyeSquintLeft": 0.55,
                "eyeSquintRight": 0.55,
                "noseSneerLeft": 0.5,
                "noseSneerRight": 0.5,
                "mouthFrownLeft": 0.5,
                "mouthFrownRight": 0.5,
            },
            "head_rot_deg": [5.0, 0.0, 0.0],
        },
        {
            "frame": 112,
            "label": "JawOpenRoar",
            "shapes": {
                "jawOpen": 0.88,
                "mouthUpperUpLeft": 0.45,
                "mouthUpperUpRight": 0.45,
                "mouthLowerDownLeft": 0.4,
                "mouthLowerDownRight": 0.4,
                "browDownLeft": 0.7,
                "browDownRight": 0.7,
                "eyeWideLeft": 0.35,
                "eyeWideRight": 0.35,
            },
            "head_rot_deg": [-6.0, 0.0, 0.0],
        },
        {
            "frame": 136,
            "label": "TongueOut",
            "shapes": {
                "jawOpen": 0.78,
                "tongueOut": 0.95,
                "mouthLowerDownLeft": 0.28,
                "mouthLowerDownRight": 0.28,
            },
            "head_rot_deg": [2.0, 2.0, 3.0],
        },
        {
            "frame": 158,
            "label": "ConfidentSmirk",
            "shapes": {
                "mouthSmileLeft": 0.85,
                "mouthSmileRight": 0.45,
                "cheekSquintLeft": 0.55,
                "cheekSquintRight": 0.3,
                "browOuterUpLeft": 0.45,
            },
            "head_rot_deg": [-2.0, -3.0, -5.0],
        },
        {"frame": 180, "label": "ReturnNeutral", "shapes": {}, "head_rot_deg": [0.0, 0.0, 0.0]},
    ]


def validate_and_merge_plan(
    raw: Dict[str, Any],
    fallback: Dict[str, Any],
    source: str = "deepseek_api",
    analysis: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Safely validate & clamp LLM output against fallback defaults."""
    analysis = analysis or {}
    merged = json.loads(json.dumps(fallback))
    merged["source"] = source

    if isinstance(raw.get("character_summary"), str) and raw["character_summary"].strip():
        merged["character_summary"] = raw["character_summary"].strip()[:240]
    if isinstance(raw.get("repair_notes"), list) and raw["repair_notes"]:
        merged["repair_notes"] = [str(x).strip()[:200] for x in raw["repair_notes"][:8] if str(x).strip()]

    is_stylized = bool(analysis.get("is_stylized_proportions", False))
    suggested_iris = analysis.get("eyes", {}).get("L", {}).get("suggested_iris_ratio")
    anat_raw = raw.get("anatomy") if isinstance(raw.get("anatomy"), dict) else {}
    anat = merged["anatomy"]
    anat["eye_radius_scale"] = round(_clamp(anat_raw.get("eye_radius_scale"), 0.92, 1.08, 1.0), 3)
    sampled_iris_ratio = analysis.get("appearance", {}).get("sampled_iris_ratio")
    if suggested_iris is not None or sampled_iris_ratio is not None:
        # When an exact LSQ sphere fit + eyelid aperture exists (e.g. giant Pixar eyeball),
        # keep iris_diameter_ratio locked tightly around the true geometric eyelid-to-sphere angle!
        # The original eyeball texture measurement can be larger: cartoon irises cover most
        # of the visible eyeball.
        hi_cap = 0.70 if is_stylized else 0.62
        cand = max(float(suggested_iris or 0.0), float(sampled_iris_ratio or 0.0))
        measured = _clamp(cand, 0.22, hi_cap, 0.50)
        lo_i = max(0.22, measured * 0.88)
        hi_i = min(hi_cap, measured * 1.15)
        anat["iris_diameter_ratio"] = round(_clamp(anat_raw.get("iris_diameter_ratio"), lo_i, hi_i, measured), 3)
    elif is_stylized:
        anat["iris_diameter_ratio"] = round(_clamp(anat_raw.get("iris_diameter_ratio"), 0.48, 0.64, 0.56), 3)
    else:
        anat["iris_diameter_ratio"] = round(_clamp(anat_raw.get("iris_diameter_ratio"), 0.44, 0.58, 0.50), 3)
    anat["pupil_ratio"] = round(_clamp(anat_raw.get("pupil_ratio"), 0.20,
                                      0.58 if is_stylized else 0.52, anat["pupil_ratio"]), 3)
    anat["lip_parting_mm"] = round(_clamp(anat_raw.get("lip_parting_mm"), 1.0, 3.2, anat["lip_parting_mm"]), 2)
    anat["jaw_arch_squareness"] = round(_clamp(anat_raw.get("jaw_arch_squareness"), 0.20, 0.90, anat["jaw_arch_squareness"]), 3)
    anat["teeth_width_scale"] = round(_clamp(anat_raw.get("teeth_width_scale"), 0.72, 1.02, anat["teeth_width_scale"]), 3)
    anat["teeth_height_scale"] = round(_clamp(anat_raw.get("teeth_height_scale"), 0.75, 1.25, anat["teeth_height_scale"]), 3)
    anat["teeth_count_per_arch"] = int(_clamp(anat_raw.get("teeth_count_per_arch"), 10, 14, anat["teeth_count_per_arch"]))
    if anat["teeth_count_per_arch"] % 2 != 0:
        anat["teeth_count_per_arch"] += 1
    anat["tongue_width_scale"] = round(_clamp(anat_raw.get("tongue_width_scale"), 0.55, 0.88, anat["tongue_width_scale"]), 3)
    anat["tongue_length_scale"] = round(_clamp(anat_raw.get("tongue_length_scale"), 0.65, 0.95, anat["tongue_length_scale"]), 3)

    pal_raw = raw.get("palette") if isinstance(raw.get("palette"), dict) else {}
    pal = merged["palette"]
    rgb_keys = [
        "iris_primary_rgb",
        "iris_secondary_rgb",
        "iris_collarette_rgb",
        "limbal_ring_rgb",
        "sclera_rgb",
        "sclera_vein_rgb",
        "enamel_base_rgb",
        "enamel_root_rgb",
        "gum_rgb",
        "gum_dark_rgb",
        "tongue_base_rgb",
        "tongue_tip_rgb",
        "cavity_mucosa_rgb",
    ]
    for k in rgb_keys:
        if k in pal_raw:
            pal[k] = _clamp_rgb(pal_raw[k], pal[k])
    pal["eye_emission_strength"] = round(_clamp(pal_raw.get("eye_emission_strength"), 0.0, 2.0, pal["eye_emission_strength"]), 3)
    pal["tooth_roughness"] = round(_clamp(pal_raw.get("tooth_roughness"), 0.08, 0.45, pal["tooth_roughness"]), 3)
    pal["gum_roughness"] = round(_clamp(pal_raw.get("gum_roughness"), 0.10, 0.50, pal["gum_roughness"]), 3)
    pal["tongue_roughness"] = round(_clamp(pal_raw.get("tongue_roughness"), 0.12, 0.55, pal["tongue_roughness"]), 3)

    # Validate demo sequence
    seq_raw = raw.get("demo_sequence")
    if isinstance(seq_raw, list) and len(seq_raw) >= 4:
        clean_seq = []
        for item in seq_raw[:14]:
            if not isinstance(item, dict):
                continue
            fr = int(_clamp(item.get("frame"), 1, 300, 1))
            label = str(item.get("label", f"Key_{fr}"))[:32]
            shapes_in = item.get("shapes") if isinstance(item.get("shapes"), dict) else {}
            shapes_clean = {}
            for sk, sv in shapes_in.items():
                if isinstance(sk, str) and sk:
                    shapes_clean[sk] = round(_clamp(sv, 0.0, 1.0, 0.0), 3)
            rot_in = item.get("head_rot_deg")
            if isinstance(rot_in, (list, tuple)) and len(rot_in) >= 3:
                rot_clean = [round(_clamp(rot_in[i], -15.0, 15.0, 0.0), 2) for i in range(3)]
            else:
                rot_clean = [0.0, 0.0, 0.0]
            clean_seq.append({"frame": fr, "label": label, "shapes": shapes_clean, "head_rot_deg": rot_clean})
        if len(clean_seq) >= 4:
            clean_seq.sort(key=lambda x: x["frame"])
            merged["demo_sequence"] = clean_seq

    return merged


def _extract_json_from_text(text: str) -> Dict[str, Any]:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if m:
            return json.loads(m.group(0))
        raise



def _describe_net_error(exc, proxies=None) -> str:
    """Readable Chinese diagnosis for common Windows/network failures."""
    text = str(getattr(exc, "reason", exc))
    low = text.lower()
    if "10061" in text or "refused" in low or "积极拒绝" in text:
        hint = "目标拒绝连接"
        if proxies:
            hint += "：系统代理（%s）已设置但未运行或不可用；请启动代理软件、关闭系统代理，或在偏好设置里保持“自动”网络方式" % ", ".join(sorted(set(proxies.values())))[:120]
        else:
            hint += "：可能被防火墙/安全软件拦截 Blender 联网，或 API 地址/端口填写错误"
        return hint
    if "timed out" in low or "timeout" in low or "10060" in text:
        return "连接超时：网络不通或需要代理访问该地址"
    if "certificate" in low or "ssl" in low:
        return "SSL 证书校验失败：系统时间不正确或被网络中间设备拦截"
    if "getaddrinfo" in low or "11001" in text or "name or service" in low:
        return "域名解析失败：请检查网络或 API Base URL"
    return text


def _open_url(req, timeout):
    """urlopen with automatic fallback when the Windows system proxy is dead.

    urllib uses the system proxy from the registry. A proxy entry left behind by a closed
    proxy tool makes every request fail with WinError 10061 even though a direct connection
    works. HTTP errors (401/402/429...) are real API answers and are re-raised unchanged.
    Returns (response, route) where route is "system" or "direct".
    """
    try:
        return urllib.request.urlopen(req, timeout=timeout), "system"
    except urllib.error.HTTPError:
        raise
    except Exception as first:
        proxies = {k: v for k, v in urllib.request.getproxies().items() if k in ("http", "https")}
        if not proxies:
            raise ConnectionError(_describe_net_error(first)) from first
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        # The proxy attempt rewrites req.host in place; send a fresh copy directly.
        fresh = urllib.request.Request(req.full_url, data=req.data, headers=dict(req.headers),
                                       method=req.get_method())
        try:
            return opener.open(fresh, timeout=timeout), "direct"
        except urllib.error.HTTPError:
            raise
        except Exception as second:
            raise ConnectionError(_describe_net_error(first, proxies) + "；直连也失败：" +
                                  _describe_net_error(second)) from second


def _http_error_text(e) -> str:
    hints = {401: "API Key 无效或已被撤销，请到 DeepSeek 平台重新生成",
             402: "账户余额不足", 404: "模型名称或 API 地址错误",
             429: "请求过于频繁或额度受限", 500: "服务端错误，请稍后再试", 503: "服务繁忙，请稍后再试"}
    return hints.get(getattr(e, "code", 0), "HTTP %s" % getattr(e, "code", "?"))

def _blender_online_allowed() -> bool:
    """Honor Blender's global online access switch when running inside Blender."""
    import sys
    bpy_module = sys.modules.get("bpy")
    return bool(getattr(getattr(bpy_module, "app", None), "online_access", True))


def request_ai_repair_plan(
    analysis: Dict[str, Any],
    character_prompt: str = "",
    api_key: str = "",
    base_url: str = "https://api.deepseek.com",
    model: str = "deepseek-chat",
    timeout: int = 30,
    use_api: bool = True,
    feature_descriptions: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, Any], str]:
    """Call DeepSeek / OpenAI-compatible API to generate repair & texture plan.

    Returns (plan_dict, status_message). Never raises on network failure; falls back gracefully.
    """
    desc = descriptions(character_prompt, feature_descriptions)
    _asset_names = analysis.get("asset_names") or []
    _species_term = detect_toothless_species(character_prompt, *_asset_names)
    auto_toothless = _species_term is not None
    fallback = apply_explicit(build_fallback_plan(analysis, desc["general"]), desc, offline=True,
                              auto_toothless=auto_toothless)
    if not use_api or not api_key.strip():
        return fallback, "已使用本地自适应方案（未启用云端 API）"
    if not _blender_online_allowed():
        return fallback, "Blender 已禁止在线访问；使用本地自适应方案"

    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        if endpoint.endswith("/v1"):
            endpoint = endpoint + "/chat/completions"
        else:
            endpoint = endpoint + "/chat/completions"

    compact_report = {
        "mesh_name": analysis.get("mesh_name"),
        "is_stylized_proportions": analysis.get("is_stylized_proportions", False),
        "head_bounds": analysis.get("head_bounds"),
        "eyes": {
            s: {
                "mode": analysis["eyes"][s]["mode"],
                "welded": analysis["eyes"][s]["welded_to_main"],
                "radius": analysis["eyes"][s]["radius"],
            }
            for s in ("L", "R")
        },
        "mouth": {
            "mode": analysis["mouth"]["mode"],
            "lip_gap_mm": round(analysis["mouth"]["lip_gap"] * 1000.0, 2),
            "broken_teeth_verts": analysis["mouth"]["broken_teeth_verts_count"],
            "detached_tongue_verts": analysis["mouth"]["detached_tongue_island_verts"],
        },
        "appearance": analysis.get("appearance"),
        "issues_detected": analysis.get("issues_detected"),
        "user_character_description": character_prompt.strip() or "(未提供，请根据肤色与头部比例推断)",
        "toothless_species_hint": _species_term,
    }

    system_prompt = DEFAULT_SYSTEM_PROMPT
    # Supply measurements previously used only by the local generator, so
    # cloud planning can distinguish broad eye openings and narrow muzzles.
    if any(desc.values()):
        compact_report["feature_descriptions"] = desc
        system_prompt += CUSTOM_FEATURE_PROMPT
    compact_report["geometry_context"] = {
            "prominent_nose": analysis.get("has_prominent_nose"),
            "mouth_width": (analysis.get("landmarks_summary") or {}).get("mouth_width"),
            "cavity_depth": (analysis.get("mouth") or {}).get("cavity_depth"),
            "eyes": {k: {n: (analysis.get("eyes", {}).get(k) or {}).get(n)
                          for n in ("suggested_iris_ratio", "eyelid_aperture", "radius", "mode")}
                     for k in ("L", "R")},
        }
    payload = {
        "model": model.strip() or "deepseek-chat",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(compact_report, ensure_ascii=False)},
        ],
        "temperature": 0.3,
        "max_tokens": 3000 if any(desc.values()) else 2400,
        "response_format": {"type": "json_object"},
    }

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key.strip()}",
        },
        method="POST",
    )

    try:
        resp, route = _open_url(req, timeout)
        with resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = body["choices"][0]["message"]["content"]
        parsed = _extract_json_from_text(content)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("anatomy"), dict) or not isinstance(parsed.get("palette"), dict):
            raise ValueError("AI reply missing structured anatomy/palette")
        plan = validate_and_merge_plan(parsed, fallback, source=f"api:{model}", analysis=analysis)
        plan["features"] = merge_features(parsed.get("features"), fallback.get("features", {}), desc)
        plan = apply_explicit(plan, desc, offline=False, auto_toothless=auto_toothless)
        return plan, f"DeepSeek AI ({model}) 诊断与贴图方案生成成功" + ("（系统代理不可用，已自动直连）" if route == "direct" else "")
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="ignore")[:180]
        except Exception:
            pass
        return fallback, f"AI API 返回 {_http_error_text(e)}，已回退本地智能方案 ({err_body})"
    except Exception as e:
        return fallback, f"AI API 连接失败（{_describe_net_error(e)}），已回退本地智能方案"


def test_api_connection(
    api_key: str,
    base_url: str = "https://api.deepseek.com",
    model: str = "deepseek-chat",
    timeout: int = 15,
) -> Tuple[bool, str]:
    """Quick connectivity ping for Addon Preferences."""
    if not api_key.strip():
        return False, "请先填写 API Key"
    if not _blender_online_allowed():
        return False, "Blender 已禁止在线访问；请在 Blender 偏好设置中允许后再测试"
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint = endpoint + "/chat/completions"

    payload = {
        "model": model.strip() or "deepseek-chat",
        "messages": [{"role": "user", "content": 'Reply with JSON: {"ok":true}'}],
        "max_tokens": 20,
        "response_format": {"type": "json_object"},
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key.strip()}",
        },
        method="POST",
    )
    try:
        resp, route = _open_url(req, timeout)
        with resp:
            status = resp.status
            body = json.loads(resp.read().decode("utf-8"))
            used_model = body.get("model", model)
            note = "；系统代理不可用，已自动改用直连" if route == "direct" else ""
            return True, f"连接成功 (HTTP {status}, model={used_model}){note}"
    except urllib.error.HTTPError as e:
        return False, f"连接失败: {_http_error_text(e)}"
    except Exception as e:
        return False, f"连接失败: {_describe_net_error(e)}"
