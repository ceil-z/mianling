"""3.2.11 regression tests for the P2 refinements (pure Python, no Blender):
- multi-jaw tongue corridor solver
- smile crease guard + idempotent chin cap
- safe weight cleanup helpers
- diagnostics report helpers
- generic offline fallback palette (no hard-coded character names)
"""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

import numpy as np

pkg = types.ModuleType("ml_p2_test")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "core")]
sys.modules[pkg.__name__] = pkg

from ml_p2_test.tongue_corridor import (
    JAW_SAMPLES,
    LinearTongueCorridor,
    corridor_violations,
    solve_multi_jaw_to_dz,
)
from ml_p2_test.smile_guard import FoldMetric, cap_chin_delta, damp_new_folds
from ml_p2_test.weight_safety import (
    is_mianling_residual_name,
    nonbone_digest,
    weight_stats,
)
from ml_p2_test.diagnostics import (
    SCHEMA,
    build_report,
    parse_json_maybe,
    plugin_version,
    resolve_report_path,
    write_report,
)
from ml_p2_test.ai_planner import build_fallback_plan


def make_corridor(**over):
    params = dict(
        mouth_width=0.05,
        lip_outer_fwd=0.10,
        ut_bite_z=0.008,
        lt_bite_rest=0.0,
        lt_bite_jaw=-0.030,
        lt_back_rest=0.085,
        lt_back_jaw=0.083,
        lt_front_rest=0.100,
        lt_front_jaw=0.100,
        tg_len=0.090,
        up_lip_at=lambda w: 0.012,
        lo_lip_at=lambda w: -0.002 + w * (-0.030),
    )
    params.update(over)
    return LinearTongueCorridor(**params)


class TongueCorridorTests(unittest.TestCase):
    def test_bounds_consistent_and_teeth_drop_with_jaw(self):
        c = make_corridor()
        fwd = np.array([0.095, 0.105, 0.110])
        f_lo, c_lo, over_lo = c.bounds(0.35, fwd)
        f_hi, c_hi, over_hi = c.bounds(1.0, fwd)
        self.assertTrue(np.all(c_hi >= f_hi + 0.0018 - 1e-12))
        self.assertTrue(np.all(c_lo >= f_lo + 0.0018 - 1e-12))
        # The lower-teeth floor drops as the jaw opens; the ceiling stays put.
        self.assertTrue(np.all(f_hi < f_lo))
        self.assertTrue(np.allclose(c_lo, c_hi))
        # Blade positions past the teeth ramp are constrained (over_w > 0.25).
        self.assertTrue(np.all(over_hi > 0.25))

    def test_multi_jaw_trim_fixes_low_and_high_jaw(self):
        c = make_corridor()
        n = 6
        basis_z = np.full(n, 0.004)
        # tongue follows jaw at 0.9x the lower-teeth drop; a 6mm half-thickness blade fills the
        # corridor at low jawOpen, so a target solved only at w_ref=0.65 pierces the ceiling at 0.35.
        jaw_dz = np.full(n, -0.027)
        new_fwd = np.linspace(0.099, 0.112, n)
        half = np.full(n, 0.006)
        floor_r, ceil_r, _ = c.bounds(0.65, new_fwd)
        z_ref = 0.5 * (floor_r + ceil_r)
        to_target = z_ref - (basis_z + 0.65 * jaw_dz)
        before = corridor_violations(
            basis_z=basis_z, jaw_dz=jaw_dz, to_dz=to_target, new_fwd=new_fwd,
            cur_half_h=half, corridor=c,
        )
        self.assertGreater(before[0.35]["over"], 0)
        self.assertGreater(before[0.35]["over"], 0)
        to_trim, info = solve_multi_jaw_to_dz(
            basis_z=basis_z, jaw_dz=jaw_dz, to_dz_target=to_target, new_fwd=new_fwd,
            cur_half_h=half, corridor=c,
        )
        self.assertGreater(info["trimmed"], 0)
        self.assertGreater(info["max_trim_mm"], 0.0)
        after = corridor_violations(
            basis_z=basis_z, jaw_dz=jaw_dz, to_dz=to_trim, new_fwd=new_fwd,
            cur_half_h=half, corridor=c,
        )
        for w in JAW_SAMPLES:
            self.assertEqual(after[w]["over"], 0, (w, after[w]))
            self.assertEqual(after[w]["under"], 0, (w, after[w]))
        # Idempotent: solving again from the trimmed target changes nothing.
        to_trim2, info2 = solve_multi_jaw_to_dz(
            basis_z=basis_z, jaw_dz=jaw_dz, to_dz_target=to_trim, new_fwd=new_fwd,
            cur_half_h=half, corridor=c,
        )
        self.assertTrue(np.allclose(to_trim2, to_trim, atol=1e-12))
        self.assertEqual(info2["trimmed"], 0)

    def test_root_vertices_behind_teeth_are_not_moved(self):
        c = make_corridor()
        basis_z = np.array([0.005, 0.004])
        jaw_dz = np.array([-0.004, -0.027])
        new_fwd = np.array([0.060, 0.108])   # first is the root behind the teeth ramp (ramp starts 0.063)
        half = np.array([0.004, 0.008])
        target = np.array([0.0, 0.03])        # deliberately wild targets
        trimmed, info = solve_multi_jaw_to_dz(
            basis_z=basis_z, jaw_dz=jaw_dz, to_dz_target=target, new_fwd=new_fwd,
            cur_half_h=half, corridor=c,
        )
        self.assertAlmostEqual(trimmed[0], target[0], places=12)
        self.assertGreater(abs(trimmed[1] - target[1]), 1e-3)
        self.assertGreaterEqual(info["trimmed"], 1)
        after = corridor_violations(
            basis_z=basis_z, jaw_dz=jaw_dz, to_dz=trimmed, new_fwd=new_fwd,
            cur_half_h=half, corridor=c,
        )
        for w in JAW_SAMPLES:
            self.assertEqual(after[w]["over"] + after[w]["under"], 0, (w, after[w]))


def grid_mesh(rows=5, cols=5):
    """Flat grid in the XZ plane (y = 0), quads indexed row-major."""
    verts = []
    for r in range(rows):
        for c in range(cols):
            verts.append([float(c), 0.0, float(r)])
    polys = []
    for r in range(rows - 1):
        for c in range(cols - 1):
            i = r * cols + c
            polys.append([i, i + 1, i + cols + 1, i + cols])
    return np.asarray(verts, dtype=float), polys


class SmileGuardTests(unittest.TestCase):
    def test_fold_metric_matches_crease_formula(self):
        basis, polys = grid_mesh(3, 3)
        metric = FoldMetric(polys)
        rest = metric.report(basis, basis)
        self.assertEqual(rest["fold_new"], 0)
        flat = metric.report(basis, basis + np.array([0, 0, 0.01]))
        self.assertEqual(flat["fold_new"], 0)
        # Fold the top-right quad over its left edge (verts 2 and 5 cross past x=0 -> normal flips).
        pose = basis.copy()
        pose[2, 0] -= 1.5
        pose[5, 0] -= 1.5
        rep = metric.report(basis, pose)
        self.assertGreater(rep["fold_new"], 0)
        self.assertGreater(rep["fold_gt140"], 0)

    def test_damp_new_folds_clears_folds_and_is_idempotent(self):
        basis, polys = grid_mesh(5, 5)
        metric = FoldMetric(polys)
        delta = np.zeros_like(basis)
        # Smooth smile-like motion on the whole grid + a fold on the quad [15,16,21,20].
        delta[:, 0] = 0.02 * (basis[:, 0] / 4.0)
        delta[:, 2] = 0.01
        delta[16, 0] -= 1.5   # verts 16 & 21 (x=1) cross past the quad's left edge (x=0)
        delta[21, 0] -= 1.5
        before = metric.report(basis, basis + delta)
        self.assertGreater(before["fold_new"], 0)
        d1, info = damp_new_folds(basis, delta, metric, target=0)
        self.assertEqual(info["fold_new_after"], 0)
        self.assertGreater(info["iters"], 0)
        after = metric.report(basis, basis + d1)
        self.assertEqual(after["fold_new"], 0)
        # Folded vertices moved less than before; the far corner keeps its delta untouched.
        self.assertLess(np.linalg.norm(d1[16]), np.linalg.norm(delta[16]))
        self.assertTrue(np.allclose(d1[24], delta[24]))
        # Second run is a no-op.
        d2, info2 = damp_new_folds(basis, d1, metric, target=0)
        self.assertEqual(info2["iters"], 0)
        self.assertTrue(np.allclose(d2, d1))

    def test_chin_cap_is_idempotent_and_bounded(self):
        zs = np.linspace(0.0, 0.30, 61)
        head_h = 0.30
        z_chin = 0.0
        delta = np.zeros((len(zs), 3))
        # Natural smile above the chin (large amplitude reference) + oversized pulls on the chin.
        delta[zs >= 0.20, 2] = 0.020
        delta[:, 2] += 0.004
        delta[:, 0] = 0.010
        d1, info = cap_chin_delta(zs, delta, z_chin, head_h)
        chin_hi = z_chin + 0.165 * head_h
        below = zs < chin_hi
        self.assertTrue(below.any())
        # Every chin vertex is within its cap.
        from ml_p2_test.smile_guard import chin_keep_factors
        keep, _ = chin_keep_factors(zs, z_chin, head_h)
        cap = info["d_ref"] * keep
        mag = np.linalg.norm(d1, axis=1)
        self.assertTrue(np.all(mag[below] <= cap[below] + 1e-9))
        # Vertices above the chin are untouched.
        self.assertTrue(np.allclose(d1[~below], delta[~below]))
        # Idempotent: a second pass changes nothing.
        d2, info2 = cap_chin_delta(zs, d1, z_chin, head_h)
        self.assertTrue(np.allclose(d2, d1, atol=1e-12))
        self.assertEqual(info2["capped"], 0)


class WeightSafetyTests(unittest.TestCase):
    def test_residual_group_names(self):
        body = {"Head", "Neck", "DEF-face"}   # a body bone that happens to be named DEF-face
        self.assertTrue(is_mianling_residual_name("DEF-jaw.L.001", body))
        self.assertTrue(is_mianling_residual_name("mianling_main", body))
        self.assertTrue(is_mianling_residual_name("DEF_forhead_01.L", body))
        self.assertFalse(is_mianling_residual_name("DEF-face", body))
        self.assertFalse(is_mianling_residual_name("Head", body))
        self.assertFalse(is_mianling_residual_name("custom_group", body))

    def test_weight_stats_ignores_non_deform_and_zero(self):
        entries = [
            (0, "Head", 1.0), (0, "Neck", 0.5), (0, "mianling_main", 1.0),
            (1, "Head", 0.2), (1, "Neck", 0.2), (1, "Spine", 0.2), (1, "Arm", 0.2), (1, "Hand", 0.2),
            (2, "Head", 0.0), (2, "mianling_main", 1.0),
        ]
        deform = {"Head", "Neck", "Spine", "Arm", "Hand"}
        st = weight_stats(entries, deform)
        self.assertEqual(st["max_influences"], 5)
        self.assertEqual(st["verts_over_4"], 1)
        self.assertEqual(st["weighted_verts"], 2)
        self.assertEqual(st["deform_assigned"], 7)

    def test_nonbone_digest_order_independent(self):
        entries = [(0, "mianling_main", 1.0), (0, "DEF-jaw.L.001", 0.25), (1, "Head", 1.0)]
        nonbone = {"mianling_main", "DEF-jaw.L.001"}
        d1, n1 = nonbone_digest(entries, nonbone)
        d2, n2 = nonbone_digest(list(reversed(entries)), nonbone)
        self.assertEqual(d1, d2)
        self.assertEqual(n1, n2)
        self.assertEqual(n1, 2)
        changed = [(0, "mianling_main", 1.0), (0, "DEF-jaw.L.001", 0.26), (1, "Head", 1.0)]
        d3, _ = nonbone_digest(changed, nonbone)
        self.assertNotEqual(d1, d3)


class DiagnosticsTests(unittest.TestCase):
    def test_build_report_schema_and_sections(self):
        rep = build_report(
            plugin_version="3.2.11", blender_version="5.0.0", blend_file="//x.blend",
            scene_props={"ai_summary": "ok"}, mesh={"name": "Body"},
            parts={"AI_Tongue": {"verts": 3}}, mocap_rig={"target_object": None},
            extra={"armatures": []}, generated_at="2026-01-01T00:00:00Z",
        )
        self.assertEqual(rep["schema"], SCHEMA)
        self.assertEqual(rep["plugin_version"], "3.2.11")
        self.assertEqual(rep["generated_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(rep["mesh"]["name"], "Body")
        self.assertEqual(rep["armatures"], [])

    def test_parse_json_maybe(self):
        self.assertEqual(parse_json_maybe('{"a": 1}'), {"a": 1})
        self.assertEqual(parse_json_maybe("[1, 2]"), [1, 2])
        self.assertEqual(parse_json_maybe("plain text"), "plain text")
        self.assertEqual(parse_json_maybe("{bad json"), "{bad json")

    def test_resolve_report_path(self):
        root = Path(tempfile.gettempdir()) / "ml_report_paths"
        blend = str(root / "char.blend")
        cwd = str(root / "cwd")
        p = resolve_report_path("//mianling_diagnostics.json", blend_file=blend)
        self.assertEqual(Path(p), root / "mianling_diagnostics.json")
        p2 = resolve_report_path("mianling.json", blend_file=blend, cwd=cwd)
        self.assertEqual(Path(p2), Path(cwd) / "mianling.json")
        p3 = resolve_report_path("", blend_file="", cwd=cwd)
        self.assertEqual(Path(p3), Path(cwd) / "mianling_diagnostics.json")

    def test_plugin_version_from_manifest(self):
        self.assertEqual(plugin_version(str(Path(__file__).resolve().parents[1])), "3.2.11")
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "blender_manifest.toml").write_text('schema_version = "1.0.0"\nversion = "9.8.7"\n', encoding="utf-8")
            self.assertEqual(plugin_version(td), "9.8.7")

    def test_write_report_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "sub" / "rep.json"
            rep = {"schema": SCHEMA, "zh": "面灵"}
            write_report(rep, str(path))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), rep)


class OfflineFallbackTests(unittest.TestCase):
    PURPLE = [0.16, 0.42, 0.72]

    def test_purple_skin_by_rgb_without_names(self):
        analysis = {"appearance": {"skin_srgb": [0.55, 0.35, 0.72]}}
        plan = build_fallback_plan(analysis, "")
        self.assertEqual(plan["palette"]["iris_primary_rgb"], self.PURPLE)
        self.assertIn("紫调", plan["character_summary"])
        self.assertNotIn("灭霸", plan["character_summary"])

    def test_purple_prompt_descriptor(self):
        plan = build_fallback_plan({}, "一个紫色皮肤的宽颌反派")
        self.assertEqual(plan["palette"]["iris_primary_rgb"], self.PURPLE)

    def test_character_names_no_longer_special_cased(self):
        plan = build_fallback_plan({}, "Thanos-like titan")
        self.assertNotEqual(plan["palette"]["iris_primary_rgb"], self.PURPLE)
        self.assertNotIn("thanos", plan["character_summary"].lower())
        self.assertNotIn("titan", plan["character_summary"].lower())
        self.assertNotIn("灭霸", plan["character_summary"])

    def test_green_skin_still_green(self):
        plan = build_fallback_plan({"appearance": {"skin_srgb": [0.35, 0.62, 0.30]}}, "")
        self.assertNotEqual(plan["palette"]["iris_primary_rgb"], self.PURPLE)
        self.assertIn("绿调", plan["character_summary"])


if __name__ == "__main__":
    unittest.main()
