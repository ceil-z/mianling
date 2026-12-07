"""AI-Parameterized Procedural High-Resolution PBR Texture & Material Synthesizer.

Zero third-party dependencies (pure NumPy + Blender bpy.data.images).
Synthesizes packed 1024x1024 / 2048x2048 Albedo, Roughness, and Bump maps for:
- Eyeballs (organic iris fibers, collarette, limbal ring, pupil, sclera & fine capillaries + wet cornea coat)
- Teeth & Gums (enamel root-to-tip gradient, interdental AO, gingival stippling)
- Tongue (filiform/fungiform papillae, median sulcus, wet saliva coat)
- Oral Cavity Mucosa (lip-to-throat depth darkening & moist shading)
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import bpy
import numpy as np

from .eye_optics import iris_colors
from .model_adaptation import safe_generated_lash_color


def _srgb_to_linear_np(arr: np.ndarray) -> np.ndarray:
    a = np.clip(arr, 0.0, 1.0)
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / max(edge1 - edge0, 1e-6), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _value_noise_2d(h: int, w: int, grid_y: int, grid_x: int, seed: int = 42) -> np.ndarray:
    """Fast smooth tileable-friendly bilinear/quintic 2D value noise in pure NumPy."""
    rng = np.random.default_rng(seed)
    grid = rng.random((grid_y + 1, grid_x + 1), dtype=np.float32)
    grid[-1, :] = grid[0, :]
    grid[:, -1] = grid[:, 0]

    ys = np.linspace(0.0, float(grid_y), h, endpoint=False, dtype=np.float32)
    xs = np.linspace(0.0, float(grid_x), w, endpoint=False, dtype=np.float32)
    yi = np.floor(ys).astype(np.int32)
    xi = np.floor(xs).astype(np.int32)
    fy = ys - yi
    fx = xs - xi
    # Quintic fade
    fy = fy * fy * fy * (fy * (fy * 6.0 - 15.0) + 10.0)
    fx = fx * fx * fx * (fx * (fx * 6.0 - 15.0) + 10.0)

    c00 = grid[yi[:, None], xi[None, :]]
    c10 = grid[yi[:, None], (xi + 1)[None, :]]
    c01 = grid[(yi + 1)[:, None], xi[None, :]]
    c11 = grid[(yi + 1)[:, None], (xi + 1)[None, :]]

    top = c00 * (1.0 - fx[None, :]) + c10 * fx[None, :]
    bot = c01 * (1.0 - fx[None, :]) + c11 * fx[None, :]
    return top * (1.0 - fy[:, None]) + bot * fy[:, None]


def _fbm_2d(h: int, w: int, base_grid: int = 8, octaves: int = 4, seed: int = 42) -> np.ndarray:
    acc = np.zeros((h, w), dtype=np.float32)
    amp = 0.5
    norm = 0.0
    for oc in range(octaves):
        g = max(2, base_grid * (2 ** oc))
        acc += amp * _value_noise_2d(h, w, g, g, seed=seed + oc * 131)
        norm += amp
        amp *= 0.5
    return acc / max(norm, 1e-6)


def _create_blender_image(
    name: str,
    rgba_float: np.ndarray,
    is_data: bool = False,
    pack: bool = True,
    fresh: bool = False,
) -> bpy.types.Image:
    """Create or overwrite a Blender Image from a (H, W, 4) float32 array in [0, 1]."""
    h, w, _ = rgba_float.shape
    old = bpy.data.images.get(name)
    if old is not None and not fresh:
        bpy.data.images.remove(old, do_unlink=True)

    img = bpy.data.images.new(name=name, width=w, height=h, alpha=True, float_buffer=False)
    img.colorspace_settings.name = "Non-Color" if is_data else "sRGB"
    flat = np.ascontiguousarray(np.clip(rgba_float, 0.0, 1.0), dtype=np.float32).ravel()
    img.pixels.foreach_set(flat)
    img.update()
    if pack:
        try:
            img.pack()
        except Exception:
            pass
    return img


def _set_input(node, name: str, val: Any) -> None:
    inp = node.inputs.get(name)
    if inp is not None:
        try:
            inp.default_value = val
        except Exception:
            pass


def _build_pbr_material(
    mat_name: str,
    albedo_img: bpy.types.Image,
    rough_img: Optional[bpy.types.Image] = None,
    bump_img: Optional[bpy.types.Image] = None,
    bump_strength: float = 0.12,
    bump_distance: float = 0.002,
    coat_weight: float = 0.0,
    coat_roughness: float = 0.05,
    coat_ior: float = 1.4,
    sss_weight: float = 0.0,
    sss_scale: float = 0.002,
    ior: float = 1.45,
    specular: float = 0.5,
    emission_strength: float = 0.0,
    fresh: bool = False,
) -> bpy.types.Material:
    mat = None if fresh else bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(name=mat_name)
    if hasattr(mat, "use_nodes"):
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (500, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (180, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    _set_input(bsdf, "IOR", ior)
    _set_input(bsdf, "Specular IOR Level", specular)
    _set_input(bsdf, "Coat Weight", coat_weight)
    _set_input(bsdf, "Coat Roughness", coat_roughness)
    _set_input(bsdf, "Coat IOR", coat_ior)
    _set_input(bsdf, "Subsurface Weight", sss_weight)
    _set_input(bsdf, "Subsurface Scale", sss_scale)

    # Albedo image
    tex_alb = nt.nodes.new("ShaderNodeTexImage")
    tex_alb.location = (-360, 260)
    tex_alb.image = albedo_img
    nt.links.new(tex_alb.outputs["Color"], bsdf.inputs["Base Color"])

    if emission_strength > 0.001 and bsdf.inputs.get("Emission Color") is not None:
        nt.links.new(tex_alb.outputs["Color"], bsdf.inputs["Emission Color"])
        _set_input(bsdf, "Emission Strength", emission_strength)

    # Roughness image
    if rough_img is not None:
        tex_r = nt.nodes.new("ShaderNodeTexImage")
        tex_r.location = (-360, -20)
        tex_r.image = rough_img
        nt.links.new(tex_r.outputs["Color"], bsdf.inputs["Roughness"])

    # Bump image
    if bump_img is not None:
        tex_b = nt.nodes.new("ShaderNodeTexImage")
        tex_b.location = (-360, -300)
        tex_b.image = bump_img
        bump = nt.nodes.new("ShaderNodeBump")
        bump.location = (-40, -260)
        bump.inputs["Strength"].default_value = bump_strength
        bump.inputs["Distance"].default_value = bump_distance
        nt.links.new(tex_b.outputs["Color"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    return mat


def synthesize_eye_material(
    palette: Dict[str, Any],
    anatomy: Dict[str, Any],
    resolution: int = 1024,
    pack: bool = True,
) -> bpy.types.Material:
    """Synthesize high-resolution realistic eyeball PBR textures (Albedo, Roughness, Bump) & material."""
    h = w = int(resolution)
    y_lin = np.linspace(0.0, 1.0, h, dtype=np.float32)
    x_lin = np.linspace(0.0, 1.0, w, dtype=np.float32)
    xx, yy = np.meshgrid(x_lin, y_lin)

    dx = xx - 0.5
    dy = yy - 0.5
    r = np.sqrt(dx * dx + dy * dy)
    ang = np.arctan2(dy, dx)  # [-pi, pi]

    # Exact UV radius of iris matching eye_repair.py's azimuthal UV projection!
    iris_ratio = float(anatomy.get("optical_iris_diameter_ratio", anatomy.get("iris_diameter_ratio", 0.44)))
    pupil_ratio = float(anatomy.get("optical_pupil_ratio", anatomy.get("pupil_ratio", 0.34)))
    iris_half_angle = math.asin(max(0.15, min(0.75, iris_ratio)))
    r_iris = (iris_half_angle / math.pi) * 0.49
    r_pupil = r_iris * pupil_ratio

    # Palette colors (sRGB)
    c_iris1, c_iris2, c_collat, c_limbal = (
        np.asarray(c, dtype=np.float32) for c in iris_colors(palette)
    )
    c_sclera = np.array(palette["sclera_rgb"], dtype=np.float32)
    c_vein = np.array(palette["sclera_vein_rgb"], dtype=np.float32)

    # Organic 2D fBM noise for warping radial fibers and sclera variation
    fbm_low = _fbm_2d(h, w, base_grid=6, octaves=4, seed=101)
    fbm_fine = _fbm_2d(h, w, base_grid=16, octaves=4, seed=202)

    # Normalized radial coordinate inside iris [0 at pupil .. 1 at limbus]
    u_iris = np.clip((r - r_pupil) / max(r_iris - r_pupil, 1e-5), 0.0, 1.0)

    # Multi-harmonic angular radial fibers warped slightly by fBM for natural iris stroma!
    ang_w = ang + 0.10 * (fbm_low - 0.5) + 0.045 * np.sin(u_iris * 8.0 + fbm_fine * 6.0)
    # Attenuate angular frequencies that would alias at the actual iris
    # pixel radius. Low-frequency fiber bundles remain visible at 1024px.
    circumference_px = 2.0 * math.pi * r * (w - 1)
    fibers = np.zeros_like(r)
    for freq, amp, phase in ((19, .34, 1.1), (37, .30, -.7), (61, .23, 2.3), (97, .13, .4)):
        band = _smoothstep(2.5 * freq, 5.0 * freq, circumference_px)
        fibers += amp * band * np.sin(ang_w * freq + phase + 1.4 * fbm_fine)
    fibers = 0.5 + 0.5 * np.clip(fibers, -1.0, 1.0)
    # Crypts / fibrous depth modulation
    crypt_mask = np.clip(fibers * (0.65 + 0.55 * fbm_fine), 0.0, 1.0)

    # Base iris blend: primary <-> secondary via fibers & radial gradient
    radial_grad = np.clip(0.35 + 0.65 * np.sin(u_iris * math.pi), 0.0, 1.0)
    iris_mix = np.clip(0.14 + 0.76 * crypt_mask * radial_grad, 0.0, 1.0)
    iris_col = c_iris1[None, None, :] * (1.0 - iris_mix[:, :, None]) + c_iris2[None, None, :] * iris_mix[:, :, None]

    # Collarette ring (jagged ring around u_iris ~ 0.34)
    coll_center = 0.34 + 0.06 * np.sin(ang * 11.0 + fbm_low * 5.0)
    coll_w = np.exp(-((u_iris - coll_center) / 0.13) ** 2) * (0.45 + 0.55 * fibers)
    iris_col = iris_col * (1.0 - 0.58 * coll_w[:, :, None]) + c_collat[None, None, :] * (0.58 * coll_w[:, :, None])

    # Dark inner ring next to pupil & dramatic dark limbal ring at outer edge of iris
    inner_dark = _smoothstep(0.0, 0.14, u_iris)
    limbal_w = _smoothstep(0.76, 0.99, u_iris)
    iris_col = iris_col * (0.55 + 0.45 * inner_dark[:, :, None])
    iris_col = iris_col * (1.0 - 0.85 * limbal_w[:, :, None]) + c_limbal[None, None, :] * (0.85 * limbal_w[:, :, None])

    # Subtle top-lid ambient occlusion shadow baked lightly into upper iris? Keep neutral so eyeball rotation stays clean!
    # Pupil mask (crisp dark black center)
    pupil_shape = anatomy.get("optical_pupil_shape", "round")
    if pupil_shape in ("vertical_slit", "horizontal_slit"):
        # Tall/narrow or horizontal pupils fit inside the same iris disc.
        major = min(r_iris * .88, r_pupil * 1.65)
        minor = max(r_iris * .045, major * .23)
        aa, bb = (minor, major) if pupil_shape == "vertical_slit" else (major, minor)
        ellipse = np.sqrt((dx / max(aa, 1e-8))**2 + (dy / max(bb, 1e-8))**2)
        aa_width = min(.28, max(.045, 1.0 / max(1., minor * (w-1))))
        pupil_mask = 1.0 - _smoothstep(1.0-aa_width, 1.0+aa_width, ellipse)
    else:
        pupil_mask = 1.0 - _smoothstep(r_pupil * 0.94, r_pupil * 1.05, r)
    pupil_col = np.array([0.012, 0.012, 0.015], dtype=np.float32)

    # Sclera color with realistic orbital socket ambient-occlusion shading & delicate capillaries
    # Natural eyes sit inside shadowed sockets, so sclera darkens gently away from iris center!
    sclera_t = _smoothstep(r_iris * 1.02, 0.34, r)
    sclera_base = c_sclera * 0.86
    sclera_edge_tint = sclera_base * np.array([0.76, 0.64, 0.68], dtype=np.float32)
    sclera_col = (
        sclera_base[None, None, :] * (1.0 - 0.65 * sclera_t[:, :, None])
        + sclera_edge_tint[None, None, :] * (0.65 * sclera_t[:, :, None])
    )
    sclera_col *= (0.93 + 0.10 * fbm_low[:, :, None])

    # Fine wavy capillaries in outer sclera
    vein_wave1 = np.abs(np.sin(ang * 14.0 + r * 36.0 + fbm_low * 9.0))
    vein_wave2 = np.abs(np.sin(ang * 23.0 - r * 28.0 + fbm_fine * 7.5))
    vein_ridge = np.maximum(
        np.clip(1.0 - vein_wave1 * 18.0, 0.0, 1.0),
        0.75 * np.clip(1.0 - vein_wave2 * 22.0, 0.0, 1.0),
    )
    vein_env = _smoothstep(r_iris * 1.38, r_iris * 2.5, r) * (0.35 + 0.65 * fbm_low)
    vein_alpha = np.clip(vein_ridge * vein_env * 0.42, 0.0, 0.55)
    sclera_col = sclera_col * (1.0 - vein_alpha[:, :, None]) + c_vein[None, None, :] * vein_alpha[:, :, None]

    # Composite sclera -> limbus -> iris -> pupil
    iris_mask = 1.0 - _smoothstep(r_iris * 0.96, r_iris * 1.05, r)
    rgb = sclera_col * (1.0 - iris_mask[:, :, None]) + iris_col * iris_mask[:, :, None]
    rgb = rgb * (1.0 - pupil_mask[:, :, None]) + pupil_col[None, None, :] * pupil_mask[:, :, None]

    alb_rgba = np.ones((h, w, 4), dtype=np.float32)
    alb_rgba[:, :, :3] = np.clip(rgb, 0.0, 1.0)

    # Controlled wet-eye reflection; texture detail lives under a smooth
    # optical surface rather than perturbing corneal normals.
    rough_val = 0.21 * (1.0 - iris_mask) + 0.17 * iris_mask + 0.022 * fbm_fine
    rough_rgba = np.ones((h, w, 4), dtype=np.float32)
    rough_rgba[:, :, :3] = np.clip(rough_val[:, :, None], 0.02, 0.30)

    # No exposed iris bump: anatomical microstructure is represented by
    # the albedo, not surface normal distortion of the wet cornea.
    # Never overwrite shared old material/image datablocks.
    alb_img = _create_blender_image("AI_Eye_Albedo_Optics", alb_rgba, is_data=False, pack=pack, fresh=True)
    rgh_img = _create_blender_image("AI_Eye_Roughness_Optics", rough_rgba, is_data=True, pack=pack, fresh=True)
    if pack and any(not img.packed_file for img in (alb_img, rgh_img)):
        raise RuntimeError("Eye texture packing failed")

    em_str = float(palette.get("eye_emission_strength", 0.0))
    mat = _build_pbr_material(
        mat_name="AI_Eye_Mat_Optics",
        albedo_img=alb_img,
        rough_img=rgh_img,
        bump_img=None,
        coat_weight=0.18,
        coat_roughness=0.12,
        coat_ior=1.38,
        sss_weight=0.012,
        sss_scale=0.001,
        ior=1.40,
        specular=0.28,
        emission_strength=em_str,
        fresh=True,
    )
    mat["afp_eye_optics_revision"] = "2.2.0-optics"
    mat["afp_pupil_shape"] = pupil_shape
    mat["afp_optical_iris_ratio"] = iris_ratio
    mat["afp_optical_pupil_ratio"] = pupil_ratio
    return mat


def synthesize_teeth_material(
    palette: Dict[str, Any],
    resolution: int = 1024,
    pack: bool = True,
) -> bpy.types.Material:
    """Synthesize Teeth & Gums PBR textures:
    - V in [0.0, 0.5]: Moist stippled gums (root darkening + gingival highlight)
    - V in [0.5, 1.0]: Realistic tooth enamel (warm root -> ivory crown -> slight incisal translucency)
    """
    h = w = int(resolution)
    y_lin = np.linspace(0.0, 1.0, h, dtype=np.float32)
    x_lin = np.linspace(0.0, 1.0, w, dtype=np.float32)
    xx, yy = np.meshgrid(x_lin, y_lin)

    c_enamel = np.array(palette["enamel_base_rgb"], dtype=np.float32)
    c_root = np.array(palette["enamel_root_rgb"], dtype=np.float32)
    c_gum = np.array(palette["gum_rgb"], dtype=np.float32)
    c_gum_dark = np.array(palette["gum_dark_rgb"], dtype=np.float32)

    fbm_m = _fbm_2d(h, w, base_grid=12, octaves=4, seed=303)
    fbm_hi = _fbm_2d(h, w, base_grid=40, octaves=3, seed=404)

    # Bottom half: gums (V in [0.0, 0.5])
    gum_t = np.clip(yy / 0.48, 0.0, 1.0)  # 0 deep root, 1 near tooth collar
    gum_col = (
        c_gum_dark[None, None, :] * (1.0 - gum_t[:, :, None])
        + c_gum[None, None, :] * gum_t[:, :, None]
    )
    # Subtle stippled variation
    gum_col *= (0.86 + 0.24 * fbm_m[:, :, None]) * (0.94 + 0.12 * fbm_hi[:, :, None])

    # Top half: tooth enamel (V in [0.52, 1.0])
    tooth_t = np.clip((yy - 0.53) / 0.44, 0.0, 1.0)  # 0 at gumline root, 1 at bite edge
    tooth_col = (
        c_root[None, None, :] * (1.0 - (tooth_t ** 0.72)[:, :, None])
        + c_enamel[None, None, :] * (tooth_t ** 0.72)[:, :, None]
    )
    # Soft organic interdental shading (NO harsh vertical corduroy stripes!) + smooth gumline transition
    side_ao = 1.0 - 0.14 * (np.abs(xx - 0.5) * 2.0) ** 3.2
    enamel_var = 0.97 + 0.05 * fbm_m
    # Gentle warm root-to-ivory gumline contact AO near V ~ 0.53..0.63
    root_ao = 0.84 + 0.16 * _smoothstep(0.53, 0.65, yy)
    tooth_col = tooth_col * side_ao[:, :, None] * enamel_var[:, :, None] * root_ao[:, :, None]

    is_tooth = _smoothstep(0.49, 0.51, yy)
    rgb = gum_col * (1.0 - is_tooth[:, :, None]) + tooth_col * is_tooth[:, :, None]

    alb_rgba = np.ones((h, w, 4), dtype=np.float32)
    alb_rgba[:, :, :3] = np.clip(rgb, 0.0, 1.0)

    # Natural satin ceramic enamel & soft moist gums (avoids harsh HDRI mirror glare in Material Preview!)
    r_tooth = max(0.24, float(palette.get("tooth_roughness", 0.26)))
    r_gum = max(0.38, float(palette.get("gum_roughness", 0.42)))
    rough = r_gum * (1.0 - is_tooth) + r_tooth * is_tooth + 0.04 * (fbm_hi - 0.5)
    rough_rgba = np.ones((h, w, 4), dtype=np.float32)
    rough_rgba[:, :, :3] = np.clip(rough[:, :, None], 0.22, 0.68)

    # Subtle micro-relief: soft gingival stippling on gums & ultra-smooth organic enamel on teeth
    bump_gum = 0.5 + 0.22 * (fbm_hi - 0.5)
    bump_tooth = 0.5 + 0.04 * (fbm_m - 0.5)
    bump = bump_gum * (1.0 - is_tooth) + bump_tooth * is_tooth
    bump_rgba = np.ones((h, w, 4), dtype=np.float32)
    bump_rgba[:, :, :3] = np.clip(bump[:, :, None], 0.0, 1.0)

    alb_img = _create_blender_image("AI_Teeth_Gums_Albedo", alb_rgba, is_data=False, pack=pack)
    rgh_img = _create_blender_image("AI_Teeth_Gums_Roughness", rough_rgba, is_data=True, pack=pack)
    bmp_img = _create_blender_image("AI_Teeth_Gums_Bump", bump_rgba, is_data=True, pack=pack)

    return _build_pbr_material(
        mat_name="AI_Teeth_Mat",
        albedo_img=alb_img,
        rough_img=rgh_img,
        bump_img=bmp_img,
        bump_strength=0.05,
        bump_distance=0.0008,
        coat_weight=0.16,
        coat_roughness=0.22,
        coat_ior=1.40,
        sss_weight=0.22,
        sss_scale=0.002,
        ior=1.45,
        specular=0.36,
    )


def synthesize_tongue_material(
    palette: Dict[str, Any],
    resolution: int = 1024,
    pack: bool = True,
) -> bpy.types.Material:
    """Synthesize realistic moist Tongue PBR textures (papillae micro-detail + median sulcus)."""
    h = w = int(resolution)
    y_lin = np.linspace(0.0, 1.0, h, dtype=np.float32)
    x_lin = np.linspace(0.0, 1.0, w, dtype=np.float32)
    xx, yy = np.meshgrid(x_lin, y_lin)

    c_base = np.array(palette["tongue_base_rgb"], dtype=np.float32)
    c_tip = np.array(palette["tongue_tip_rgb"], dtype=np.float32)

    fbm_m = _fbm_2d(h, w, base_grid=10, octaves=4, seed=505)
    papillae = _fbm_2d(h, w, base_grid=64, octaves=3, seed=606)

    # Color transition from deeper back root (V=0) to slightly warmer/brighter tip & edges (V=1)
    edge_t = np.clip(np.abs(xx - 0.5) * 2.0, 0.0, 1.0)
    tip_mix = np.clip(0.65 * yy + 0.35 * edge_t, 0.0, 1.0)
    rgb = c_base[None, None, :] * (1.0 - tip_mix[:, :, None]) + c_tip[None, None, :] * tip_mix[:, :, None]

    # Subtle darker dorsal median sulcus groove along U=0.5
    sulcus = np.exp(-(((xx - 0.5) / 0.075) ** 2)) * np.sin(np.clip(yy, 0.0, 1.0) * math.pi)
    rgb *= (1.0 - 0.24 * sulcus[:, :, None])
    # Organic papillae mottling
    rgb *= (0.86 + 0.20 * fbm_m[:, :, None]) * (0.90 + 0.18 * papillae[:, :, None])

    alb_rgba = np.ones((h, w, 4), dtype=np.float32)
    alb_rgba[:, :, :3] = np.clip(rgb, 0.0, 1.0)

    r_tongue = max(0.42, float(palette.get("tongue_roughness", 0.46)))
    rough = r_tongue + 0.08 * (papillae - 0.5) - 0.04 * yy
    rough_rgba = np.ones((h, w, 4), dtype=np.float32)
    rough_rgba[:, :, :3] = np.clip(rough[:, :, None], 0.36, 0.68)

    bump = 0.5 + 0.28 * (papillae - 0.5) - 0.14 * sulcus
    bump_rgba = np.ones((h, w, 4), dtype=np.float32)
    bump_rgba[:, :, :3] = np.clip(bump[:, :, None], 0.0, 1.0)

    alb_img = _create_blender_image("AI_Tongue_Albedo", alb_rgba, is_data=False, pack=pack)
    rgh_img = _create_blender_image("AI_Tongue_Roughness", rough_rgba, is_data=True, pack=pack)
    bmp_img = _create_blender_image("AI_Tongue_Bump", bump_rgba, is_data=True, pack=pack)

    return _build_pbr_material(
        mat_name="AI_Tongue_Mat",
        albedo_img=alb_img,
        rough_img=rgh_img,
        bump_img=bmp_img,
        bump_strength=0.10,
        bump_distance=0.001,
        coat_weight=0.14,
        coat_roughness=0.28,
        coat_ior=1.35,
        sss_weight=0.28,
        sss_scale=0.0025,
        ior=1.38,
        specular=0.28,
    )


def synthesize_oral_mucosa_material(
    palette: Dict[str, Any],
    resolution: int = 512,
    pack: bool = True,
) -> bpy.types.Material:
    """Synthesize velvety matte-satin Oral Cavity interior mucosa (zero HDRI chrome glare in LookDev!)."""
    h = w = int(resolution)
    y_lin = np.linspace(0.0, 1.0, h, dtype=np.float32)
    x_lin = np.linspace(0.0, 1.0, w, dtype=np.float32)
    xx, yy = np.meshgrid(x_lin, y_lin)

    c_cav = np.array(palette["cavity_mucosa_rgb"], dtype=np.float32)
    c_gum = np.array(palette["gum_rgb"], dtype=np.float32)
    fbm_m = _fbm_2d(h, w, base_grid=10, octaves=3, seed=707)

    # V=1 near inner lip transition (warm muted rose/gum mucosa), V=0 deep throat (soft natural shadow AO)
    front_t = _smoothstep(0.10, 0.94, yy)
    # Soft corner darkening along lateral edges U=0 / U=1 for natural oral depth
    lat_ao = 1.0 - 0.35 * (np.abs(xx - 0.5) * 2.0) ** 2.2
    front_col = 0.52 * c_cav + 0.48 * c_gum
    deep_col = c_cav * 0.22
    rgb = deep_col[None, None, :] * (1.0 - front_t[:, :, None]) + front_col[None, None, :] * front_t[:, :, None]
    rgb *= lat_ao[:, :, None] * (0.92 + 0.14 * fbm_m[:, :, None])

    alb_rgba = np.ones((h, w, 4), dtype=np.float32)
    alb_rgba[:, :, :3] = np.clip(rgb, 0.0, 1.0)

    # Matte-velvet interior roughness (0.64..0.86) + coat_weight=0.0 + low specular (0.10) completely
    # eliminates metallic/chrome HDRI reflections inside the mouth in Blender Material Preview!
    rough = 0.66 + 0.18 * (1.0 - front_t) + 0.05 * (fbm_m - 0.5)
    rough_rgba = np.ones((h, w, 4), dtype=np.float32)
    rough_rgba[:, :, :3] = np.clip(rough[:, :, None], 0.58, 0.90)

    bump = 0.5 + 0.12 * (fbm_m - 0.5)
    bump_rgba = np.ones((h, w, 4), dtype=np.float32)
    bump_rgba[:, :, :3] = np.clip(bump[:, :, None], 0.0, 1.0)

    alb_img = _create_blender_image("AI_Oral_Mucosa_Albedo", alb_rgba, is_data=False, pack=pack)
    rgh_img = _create_blender_image("AI_Oral_Mucosa_Roughness", rough_rgba, is_data=True, pack=pack)
    bmp_img = _create_blender_image("AI_Oral_Mucosa_Bump", bump_rgba, is_data=True, pack=pack)

    return _build_pbr_material(
        mat_name="AI_Oral_Mucosa_Mat",
        albedo_img=alb_img,
        rough_img=rgh_img,
        bump_img=bmp_img,
        bump_strength=0.05,
        bump_distance=0.001,
        coat_weight=0.0,
        coat_roughness=0.50,
        coat_ior=1.33,
        sss_weight=0.06,
        sss_scale=0.0015,
        ior=1.36,
        specular=0.10,
    )


def synthesize_eyelash_material(
    lash_rgb: Tuple[float, float, float] = (0.055, 0.040, 0.036),
) -> bpy.types.Material:
    """Create a sleek soft-matte dark hair/eyelash PBR material for procedural 3D eyelash ribbons."""
    # Never rewrite a material in use by another eyelash/object.
    mat_name = "AI_Eyelash_Mat"
    mat = bpy.data.materials.get(mat_name)
    if mat is None or mat.users > 0:
        mat = bpy.data.materials.new(name=mat_name)
    mat.use_nodes = True
    mat.use_backface_culling = False
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (320, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (40, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # Only generated ribbon materials are normalized, not source eyelashes.
    lash_rgb = safe_generated_lash_color(lash_rgb)
    lin = tuple(max(0.002, min(0.5, (c ** 2.2))) for c in lash_rgb)
    bsdf.inputs["Base Color"].default_value = (lin[0], lin[1], lin[2], 1.0)
    mat.diffuse_color = (*lin, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.44
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.24
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.0
    return mat


def eyelid_atlas_source(main_mesh, slot_index):
    """Accept only a simple opaque image-to-Principled source on a unique mesh.
    Complex/transparent shaders and multiple candidates are not edited.
    """
    if main_mesh.data.users != 1 or not (0 <= slot_index < len(main_mesh.data.materials)):
        return None
    mat = main_mesh.data.materials[slot_index]
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return None
    # Object-level overrides must not be silently replaced.
    if main_mesh.material_slots[slot_index].link != "DATA":
        return None
    nodes = mat.node_tree.nodes
    shaders = [node for node in nodes if node.type == "BSDF_PRINCIPLED"]
    outputs = [node for node in nodes if node.type=="OUTPUT_MATERIAL" and node.is_active_output]
    if len(shaders)!=1 or len(outputs)!=1:
        return None
    node=shaders[0]
    surface=outputs[0].inputs.get("Surface")
    if not surface or not surface.is_linked or surface.links[0].from_node!=node:
        return None
    alpha=node.inputs.get("Alpha")
    transmission=node.inputs.get("Transmission Weight")
    if alpha is None or alpha.is_linked or alpha.default_value < .999:
        return None
    if transmission is not None and (transmission.is_linked or transmission.default_value>1e-5):
        return None
    bc=node.inputs.get("Base Color")
    if bc is None or not bc.is_linked:
        return None
    src=bc.links[0].from_node
    if src.type!="TEX_IMAGE" or src.image is None or bc.links[0].from_socket.name!="Color":
        return None
    # UV triangles must refer to the image's actual UV coordinates. Skip
    # transformed UVs, alternate maps, UDIMs and animated image sources.
    if src.inputs["Vector"].is_linked or src.projection!="FLAT":
        return None
    img=src.image
    if img.source not in {"FILE","GENERATED"} or img.size[0]<=0 or img.size[1]<=0:
        return None
    return mat,src,img


def clean_painted_eyelid_texture_uvs(
    main_mesh: bpy.types.Object,
    upper_lid_tris: List[Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]],
    lower_lid_tris: List[Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float]]],
    clean_skin_uvs: List[Tuple[float, float]],
    skin_srgb: Tuple[float, float, float] = (0.75, 0.58, 0.50),
    *,
    source_slot: Optional[int] = None,
    protected_tris: Optional[List] = None,
) -> int:
    """Copy-on-write eyelid atlas cleanup. Require proven source and UV ownership."""
    if not upper_lid_tris or source_slot is None or protected_tris is None:
        return 0
    source=eyelid_atlas_source(main_mesh,source_slot)
    if source is None:
        return 0
    mat, src, img = source
    # Do not interpret wrapped UVs with a rasterizer that expects a single tile.
    for tri in upper_lid_tris + lower_lid_tris + protected_tris:
        if any(not math.isfinite(v) or not 0. <= v < 1. for uv in tri for v in uv):
            return 0
    # Require active UV layer to be the render UV layer used by implicit image UV.
    uv=main_mesh.data.uv_layers.active
    if uv is None or not uv.active_render:
        return 0

    w, h = int(img.size[0]), int(img.size[1])
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    px = buf.reshape((h, w, 4))
    # Source transparency may be meaningful even if the shader is opaque today.
    if not np.isfinite(px).all() or np.any(px[:,:,3] < .999):
        return 0

    # Sample exact local bare eyelid skin color from `clean_skin_uvs` (falls back to `skin_srgb`)
    sr, sg, sb = float(skin_srgb[0]), float(skin_srgb[1]), float(skin_srgb[2])
    skin_samples = []
    for u, v in clean_skin_uvs:
        ix = min(w - 1, max(0, int((u % 1.0) * w)))
        iy = min(h - 1, max(0, int((v % 1.0) * h)))
        r, g, b_c = float(px[iy, ix, 0]), float(px[iy, ix, 1]), float(px[iy, ix, 2])
        if math.sqrt((r - sr) ** 2 + (g - sg) ** 2 + (b_c - sb) ** 2) < 0.22:
            skin_samples.append((r, g, b_c))
    if skin_samples:
        arr_s = np.array(skin_samples, dtype=np.float32)
        target_rgb = np.median(arr_s, axis=0)
    else:
        target_rgb = np.array([sr, sg, sb], dtype=np.float32)

    target_lum = float(0.299 * target_rgb[0] + 0.587 * target_rgb[1] + 0.114 * target_rgb[2])
    target_chroma = float(np.max(target_rgb) - np.min(target_rgb))
    clean_white_sclera = (target_lum < 0.80 or target_chroma > 0.13)

    # Tight union bounding box of eyelid UV triangles so even 4K textures run in < 0.1s!
    all_pts = [pt for tri in (upper_lid_tris + lower_lid_tris) for pt in tri]
    all_x = [int((p[0] % 1.0) * (w - 1)) for p in all_pts]
    all_y = [int((p[1] % 1.0) * (h - 1)) for p in all_pts]
    pad = max(8, w // 256)
    bx0 = max(0, min(all_x) - pad)
    bx1 = min(w, max(all_x) + pad + 1)
    by0 = max(0, min(all_y) - pad)
    by1 = min(h, max(all_y) + pad + 1)
    bw = bx1 - bx0
    bh = by1 - by0
    if bw <= 0 or bh <= 0:
        return 0

    def _rasterize_tris(tris, dilate_px: int) -> np.ndarray:
        mask = np.zeros((bh, bw), dtype=bool)
        for (u0, v0), (u1, v1), (u2, v2) in tris:
            x0, y0 = (u0 % 1.0) * (w - 1) - bx0, (v0 % 1.0) * (h - 1) - by0
            x1, y1 = (u1 % 1.0) * (w - 1) - bx0, (v1 % 1.0) * (h - 1) - by0
            x2, y2 = (u2 % 1.0) * (w - 1) - bx0, (v2 % 1.0) * (h - 1) - by0
            tx0 = max(0, int(math.floor(min(x0, x1, x2))) - dilate_px)
            tx1 = min(bw, int(math.ceil(max(x0, x1, x2))) + dilate_px + 1)
            ty0 = max(0, int(math.floor(min(y0, y1, y2))) - dilate_px)
            ty1 = min(bh, int(math.ceil(max(y0, y1, y2))) + dilate_px + 1)
            if tx1 <= tx0 or ty1 <= ty0:
                continue
            xs = np.arange(tx0, tx1, dtype=np.float32)[None, :] + 0.5
            ys = np.arange(ty0, ty1, dtype=np.float32)[:, None] + 0.5
            # Signed edge functions with small pixel dilation tolerance for seamless mipmap borders!
            e0 = (x1 - x0) * (ys - y0) - (y1 - y0) * (xs - x0)
            e1 = (x2 - x1) * (ys - y1) - (y2 - y1) * (xs - x1)
            e2 = (x0 - x2) * (ys - y2) - (y0 - y2) * (xs - x2)
            l0 = max(math.hypot(x1 - x0, y1 - y0), 1e-4)
            l1 = max(math.hypot(x2 - x1, y2 - y1), 1e-4)
            l2 = max(math.hypot(x0 - x2, y0 - y2), 1e-4)
            area2 = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
            if abs(area2) < 1e-4:
                continue
            d_pad = float(dilate_px)
            if area2 > 0.0:
                inside = (e0 >= -d_pad * l0) & (e1 >= -d_pad * l1) & (e2 >= -d_pad * l2)
            else:
                inside = (e0 <= d_pad * l0) & (e1 <= d_pad * l1) & (e2 <= d_pad * l2)
            mask[ty0:ty1, tx0:tx1] |= inside
        return mask

    # 3px mipmap bleed pad on upper/lower lid UV islands prevents dark edge bleeding on EEVEE mipmaps!
    mip_pad = max(2, min(5, w // 512))
    upper_mask = _rasterize_tris(upper_lid_tris, mip_pad) if upper_lid_tris else np.zeros((bh, bw), dtype=bool)
    lower_mask = _rasterize_tris(lower_lid_tris, mip_pad) if lower_lid_tris else np.zeros((bh, bw), dtype=bool)

    sub = px[by0:by1, bx0:bx1, :3]
    lum = 0.299 * sub[:, :, 0] + 0.587 * sub[:, :, 1] + 0.114 * sub[:, :, 2]
    cdist = np.sqrt(np.sum((sub - target_rgb[None, None, :]) ** 2, axis=2))
    chroma = np.max(sub, axis=2) - np.min(sub, axis=2)

    # Tighten contaminated pixel test strictly to genuine baked dark eyelash smears (`lum < 0.74 * target_lum`)
    # and baked white sclera bleed (`lum > 0.72 & chroma < 0.12`) so normal warm/cool skin shading stays 100% untouched!
    bad_upper = upper_mask & ((lum < 0.74 * target_lum) | ((lum < 0.80 * target_lum) & (cdist > 0.15)))
    bad_white = np.zeros((bh, bw), dtype=bool)
    if clean_white_sclera:
        bad_white = (upper_mask | lower_mask) & (lum > 0.72) & (chroma < 0.12)
    # Protect every other face sharing this material, including actual 3D lashes.
    protected_mask = _rasterize_tris(protected_tris, mip_pad+2)
    dirty = (bad_upper | bad_white) & ~protected_mask
    n_dirty = int(np.count_nonzero(dirty))
    if n_dirty == 0:
        return 0

    # Dilate dirty mask by 2px strictly inside the eyelid UV triangles to catch anti-aliased dark fringe
    dirty_dil = dirty.copy()
    allowed = (upper_mask | lower_mask) & ~protected_mask
    for _ in range(2):
        pd = np.pad(dirty_dil, 1, mode="edge")
        dirty_dil = (
            pd[:-2, :-2] | pd[:-2, 1:-1] | pd[:-2, 2:]
            | pd[1:-1, :-2] | pd[1:-1, 1:-1] | pd[1:-1, 2:]
            | pd[2:, :-2] | pd[2:, 1:-1] | pd[2:, 2:]
        ) & allowed

    # Harmonic Laplace Diffusion Inpainting (pure NumPy): keeps ALL surrounding clean skin pixels fixed
    # as exact Dirichlet boundary conditions and smoothly diffuses local skin shading across the removed
    # lash/sclera band -> ZERO flat color patch, ZERO visible UV seam!
    work = sub.copy()
    work[dirty_dil] = target_rgb[None, :]
    m3 = dirty_dil[:, :, None]
    for _ in range(28):
        pw = np.pad(work, ((1, 1), (1, 1), (0, 0)), mode="edge")
        avg_nb = 0.25 * (pw[:-2, 1:-1] + pw[2:, 1:-1] + pw[1:-1, :-2] + pw[1:-1, 2:])
        work = np.where(m3, avg_nb, sub)

    px[by0:by1, bx0:bx1, :3] = np.clip(work, 0.0, 1.0)
    # Never rewrite a user's source image/material, even when shared by other objects.
    new_img = None
    new_mat = None
    try:
        new_img=img.copy()
        new_img.name=img.name+"_AFP_Lid313"
        new_img.pixels.foreach_set(px.ravel())
        new_img.update()
        new_img.pack()
        new_mat=mat.copy()
        new_mat.name=mat.name+"_AFP_Lid313"
        new_mat.node_tree.nodes[src.name].image=new_img
        main_mesh.data.materials[source_slot]=new_mat
    except Exception:
        if new_mat is not None and new_mat.users==0:
            bpy.data.materials.remove(new_mat)
        if new_img is not None and new_img.users==0:
            bpy.data.images.remove(new_img)
        return 0
    return n_dirty


def generate_all_facial_materials(
    plan: Dict[str, Any],
    resolution: int = 1024,
    pack: bool = True,
) -> Dict[str, bpy.types.Material]:
    """Generate the complete set of AI-parameterized PBR facial materials."""
    pal = plan["palette"]
    anat = plan["anatomy"]
    return {
        "eye": synthesize_eye_material(pal, anat, resolution=resolution, pack=pack),
        "teeth": synthesize_teeth_material(pal, resolution=resolution, pack=pack),
        "tongue": (None if plan.get("features", {}).get("tongue_style") == "absent"
                   else synthesize_tongue_material(pal, resolution=resolution, pack=pack)),
        "mucosa": synthesize_oral_mucosa_material(pal, resolution=max(512, resolution // 2), pack=pack),
    }
