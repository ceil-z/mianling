"""Cloud permissions regression; no network calls."""
import sys,types,unittest
from pathlib import Path
from unittest.mock import patch
pkg=types.ModuleType("ml_release_test")
pkg.__path__=[str(Path(__file__).resolve().parents[1]/"core")]
sys.modules[pkg.__name__]=pkg
from ml_release_test import ai_planner

class OnlineTests(unittest.TestCase):
    def test_disabled_fallback(self):
        bpy=types.SimpleNamespace(app=types.SimpleNamespace(online_access=False))
        with patch.dict(sys.modules,{"bpy":bpy}), patch.object(ai_planner.urllib.request,"urlopen") as call:
            p,msg=ai_planner.request_ai_repair_plan({},api_key="dummy",use_api=True)
            self.assertIn("禁止在线访问",msg)
            self.assertIn("anatomy",p)
            call.assert_not_called()
    def test_disabled_ping(self):
        bpy=types.SimpleNamespace(app=types.SimpleNamespace(online_access=False))
        with patch.dict(sys.modules,{"bpy":bpy}), patch.object(ai_planner.urllib.request,"urlopen") as call:
            ok,msg=ai_planner.test_api_connection("dummy")
            self.assertFalse(ok)
            self.assertIn("禁止在线访问",msg)
            call.assert_not_called()
    def test_outside_blender(self):
        with patch.dict(sys.modules,{"bpy":None}):
            self.assertTrue(ai_planner._blender_online_allowed())

if __name__=="__main__":unittest.main(verbosity=2)
