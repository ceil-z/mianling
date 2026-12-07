"""3.1.3 explicit feature regression; no Blender required."""
import sys
import types
import unittest
from pathlib import Path
pkg=types.ModuleType("ml_adapt_test")
pkg.__path__=[str(Path(__file__).resolve().parents[1]/"core")]
sys.modules[pkg.__name__]=pkg
from ml_adapt_test.model_adaptation import (
    human_teeth_request, choose_human_profile, human_canine_height,
    canine_bite_tip, requested_tongue_thickness, tongue_vertical_delta,
    safe_generated_lash_color)
from ml_adapt_test.ai_planner import build_fallback_plan, request_ai_repair_plan
from ml_adapt_test.feature_controls import apply_explicit, descriptions
from ml_adapt_test.oral_profiles import tooth_variant, tongue_factors

def offline(general="",teeth="",tongue="",stylized=False):
    analysis={"is_stylized_proportions":stylized}
    return request_ai_repair_plan(analysis,general,use_api=False,
                                  feature_descriptions={"teeth":teeth,"tongue":tongue})[0]

class AdaptiveTests(unittest.TestCase):
    def test_human_description(self):
        p=offline("卡通少年","人类牙齿","稍厚舌头",True)
        self.assertEqual(p["features"]["teeth_style"],"human")
        self.assertEqual(p["features"]["tongue_thickness_scale"],1.30)
        self.assertEqual(choose_human_profile("human",{"is_stylized_proportions":True}),"rounded_human")
    def test_api_conflict(self):
        p=build_fallback_plan({})
        p["features"]={"teeth_style":"upper_fangs"}
        p=apply_explicit(p,descriptions("",{"teeth":"人类牙齿"}))
        self.assertEqual(p["features"]["teeth_style"],"human")
    def test_human_no_spike_even_long_muzzle(self):
        for long_muzzle in (False,True):
            self.assertEqual(canine_bite_tip("rounded_human",long_muzzle),(.90,.56,0.))
            self.assertLessEqual(canine_bite_tip("human",long_muzzle)[2],.025)
        self.assertEqual(human_canine_height("rounded_human",1.28),.98)
    def test_ordinary_muzzle_preserved(self):
        self.assertEqual(canine_bite_tip("default",True),(.20,.18,.27))
        self.assertEqual(canine_bite_tip("default",False),(.84,.42,.12))
        self.assertEqual(human_canine_height("default",1.28),1.28)
    def test_fangs_remain_explicit(self):
        self.assertEqual(offline("兽人","上排两颗短獠牙")["features"]["teeth_style"],"upper_fangs")
        self.assertEqual(offline("吸血鬼","上下獠牙")["features"]["teeth_style"],"both_fangs")
        self.assertEqual(offline("动物","满口尖牙")["features"]["teeth_style"],"pointed")
        self.assertIsNotNone(tooth_variant([(0,.84,.42,.05),(1.12,.84,.86,-.05)],"upper_fangs",True,2,.65))
    def test_negated_fangs(self):
        self.assertEqual(offline("","人类牙齿，不要尖牙")["features"]["teeth_style"],"human")
    def test_no_organ(self):
        p=offline("","无牙齿","无舌头")
        self.assertEqual(p["features"]["teeth_style"],"toothless")
        self.assertEqual(p["features"]["tongue_style"],"absent")
    def test_realistic_overrides_eye_heuristic(self):
        self.assertEqual(choose_human_profile("human",{"is_stylized_proportions":True},"写实人物"),"human")
    def test_no_implicit_cartoon_teeth(self):
        self.assertEqual(choose_human_profile("default",{"is_stylized_proportions":True},"卡通动物"),"default")
        self.assertEqual(offline("卡通人物")["features"]["teeth_style"],"default")
    def test_unknown_model(self):
        self.assertEqual(choose_human_profile("default",{}),"default")
        self.assertIsNone(human_teeth_request("非人类牙齿"))
    def test_thick_tongue_preserves_floor(self):
        self.assertEqual(requested_tongue_thickness("稍厚舌头"),1.30)
        self.assertEqual(requested_tongue_thickness("较厚舌头"),1.42)
        self.assertGreater(tongue_vertical_delta(.5,1.,1.30),.30)
        self.assertAlmostEqual(tongue_vertical_delta(.5,-1.,1.30),-.105)
        self.assertEqual(tongue_vertical_delta(.5,1.,1.),0.)
    def test_thin_and_default_tongue(self):
        self.assertEqual(offline(tongue="薄舌")["features"]["tongue_thickness_scale"],.72)
        self.assertEqual(offline()["features"]["tongue_thickness_scale"],1.)
        self.assertAlmostEqual(tongue_vertical_delta(.5,-1.,.72),.28)
    def test_color_safety(self):
        self.assertEqual(safe_generated_lash_color((.055,.04,.036)),(.055,.04,.036))
        c=safe_generated_lash_color((.8,.6,.5))
        self.assertLessEqual(.299*c[0]+.587*c[1]+.114*c[2],.2200001)
        self.assertEqual(safe_generated_lash_color((float("nan"),0,0)),(.055,.04,.036))

if __name__=="__main__":unittest.main(verbosity=2)
