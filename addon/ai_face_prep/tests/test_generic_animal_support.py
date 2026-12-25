"""3.2.9 regression tests for generic rig naming, wide mouths, and eyelid hinge axis."""
import sys, types, unittest
from pathlib import Path

pkg = types.ModuleType("ml_generic_test")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "core")]
sys.modules[pkg.__name__] = pkg
from ml_generic_test.generic_face_rules import (
    split_lr_side_name,
    pick_lr_bone_pair,
    mouth_loop_max_x_span,
    hinge_axis_should_use_gaze,
)


class LrNamingTests(unittest.TestCase):
    def test_dot_suffix(self):
        self.assertEqual(split_lr_side_name("shoulder.l"), (1, "shoulder"))
        self.assertEqual(split_lr_side_name("shoulder.r"), (-1, "shoulder"))
        self.assertEqual(split_lr_side_name("toes_01.L"), (1, "toes_01"))

    def test_underscore_and_prefix(self):
        self.assertEqual(split_lr_side_name("hand_R"), (-1, "hand"))
        self.assertEqual(split_lr_side_name("l_foot"), (1, "foot"))
        self.assertEqual(split_lr_side_name("r_foot"), (-1, "foot"))

    def test_left_right_words(self):
        self.assertEqual(split_lr_side_name("mixamorig:LeftArm"), (1, "mixamorig:arm"))
        self.assertEqual(split_lr_side_name("RightHand"), (-1, "hand"))

    def test_unsided(self):
        self.assertEqual(split_lr_side_name("spine")[0], 0)
        self.assertEqual(split_lr_side_name("root")[0], 0)

    def test_pick_penguin_pair_widest(self):
        bones = [
            ("spine", 0.0, 0.0),
            ("shoulder.l", 0.063, -0.032),
            ("shoulder.r", -0.063, -0.032),
            ("hand.l", 0.445, -0.05),
            ("hand.r", -0.445, -0.05),
            ("toes_01.l", 0.08, -0.06),
            ("toes_01.r", -0.08, -0.06),
        ]
        pick = pick_lr_bone_pair(bones)
        self.assertIsNotNone(pick)
        l, r, sep = pick
        self.assertEqual(l[0], "hand.l")
        self.assertEqual(r[0], "hand.r")
        self.assertGreater(sep, 0.8)

    def test_pick_single_pair_and_none(self):
        pick = pick_lr_bone_pair([("arm.L", 0.2, 0.0), ("arm.R", -0.2, 0.0)])
        self.assertEqual(pick[0][0], "arm.L")
        self.assertIsNone(pick_lr_bone_pair([("spine", 0.0, 0.0), ("head", 0.0, 0.1)]))


class WideMouthTests(unittest.TestCase):
    def test_human_rule_unchanged(self):
        self.assertAlmostEqual(mouth_loop_max_x_span(0.20, 0.05), 0.144)

    def test_wide_frog_mouth_accepted(self):
        # frog: head_w 0.2583, mouth_w 0.2466 (95% of head width)
        limit = mouth_loop_max_x_span(0.2583, 0.2466)
        self.assertGreater(limit, 0.276)
        self.assertGreaterEqual(limit, 0.2466)

    def test_missing_mouth_width_fallback(self):
        self.assertAlmostEqual(mouth_loop_max_x_span(0.20, None), 0.144)


class HingeAxisTests(unittest.TestCase):
    def test_face_forward_used_when_gaze_noisy(self):
        # frog rim centroid axis pointed sideways/backward (+0.84 Y with -Y forward)
        self.assertFalse(hinge_axis_should_use_gaze(0.84, -1.0))
        self.assertFalse(hinge_axis_should_use_gaze(-0.2, -1.0))

    def test_strong_forward_gaze_kept(self):
        self.assertTrue(hinge_axis_should_use_gaze(-0.95, -1.0))
        self.assertTrue(hinge_axis_should_use_gaze(0.9, 1.0))


class ToothlessSpeciesTests(unittest.TestCase):
    def test_detect_prompt_and_asset_names(self):
        from ml_generic_test.feature_controls import detect_toothless_species
        self.assertEqual(detect_toothless_species("企鹅"), "企鹅")
        self.assertEqual(detect_toothless_species("卡通人物 青蛙"), "青蛙")
        self.assertIn(detect_toothless_species("卡通人物", "有尾青蛙_basecolor.png"), ("青蛙", "蛙"))
        self.assertEqual(detect_toothless_species("human", "Meshy_basecolor"), None)

    def test_auto_toothless_and_explicit_override(self):
        from ml_generic_test.feature_controls import apply_explicit, descriptions
        from ml_generic_test.ai_planner import build_fallback_plan
        an = {"is_stylized_proportions": True, "appearance": {}}

        def plan_for(prompt, auto):
            desc = descriptions(prompt)
            return apply_explicit(build_fallback_plan(an, desc["general"]), desc,
                                  offline=True, auto_toothless=auto)

        p = plan_for("企鹅", True)
        self.assertEqual(p["features"]["teeth_style"], "toothless")
        p2 = plan_for("企鹅 有尖牙", True)
        self.assertNotEqual(p2["features"]["teeth_style"], "toothless")
        p3 = plan_for("普通人类", False)
        self.assertNotEqual(p3["features"]["teeth_style"], "toothless")
        p4 = plan_for("普通人类 无牙齿", False)
        self.assertEqual(p4["features"]["teeth_style"], "toothless")

    def test_request_ai_repair_plan_offline_auto_toothless(self):
        from ml_generic_test.ai_planner import request_ai_repair_plan
        an = {"is_stylized_proportions": True, "appearance": {},
              "asset_names": ["有尾青蛙_basecolor.png"]}
        plan, _ = request_ai_repair_plan(an, "卡通人物", use_api=False)
        self.assertEqual(plan["features"]["teeth_style"], "toothless")
        an2 = {"is_stylized_proportions": True, "appearance": {},
               "asset_names": ["Meshy_basecolor"]}
        plan2, _ = request_ai_repair_plan(an2, "写实人物", use_api=False)
        self.assertNotEqual(plan2["features"]["teeth_style"], "toothless")


if __name__ == "__main__":
    unittest.main()
