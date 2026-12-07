"""Mock collision routing only; does not replace Blender BVH tests."""
import sys,types,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
pkg=types.ModuleType("ml_fallback_test")
pkg.__path__=[str(Path(__file__).resolve().parents[1]/"core")]
sys.modules[pkg.__name__]=pkg
from ml_fallback_test.oral_profiles import apply_guarded_profiles
class Matrix:
    def __array__(self,dtype=None,copy=None):return np.eye(4,dtype=dtype)
    def __matmul__(self,v):return np.asarray(v)
class Tree:
    def __init__(self,pts):self.pts=np.array(pts)
    @classmethod
    def FromPolygons(cls,pts,tris,**kwargs):return cls(pts)
    def overlap(self,other):
        # Synthetic forbidden Z zone, to test fallback branch selection.
        return [(0,0)] if self.pts[:,2].max()>.30 else []
def obj(name,q):
    d=types.SimpleNamespace(vertices=[types.SimpleNamespace(co=np.array(x)) for x in q],
        loop_triangles=[types.SimpleNamespace(vertices=(0,1,2),material_index=0)],
        calc_loop_triangles=lambda:None,update=lambda:None,
        attributes={"afp_jaw_weight":types.SimpleNamespace(data=[types.SimpleNamespace(value=0.) for x in q])})
    return types.SimpleNamespace(name=name,data=d,matrix_world=Matrix())
class FallbackTests(unittest.TestCase):
    def run_case(self,primary,fallback=None):
        q=np.array([[0,0,0],[.1,0,0],[0,.1,0]],float)
        main=obj("main",q);tongue=obj("AI_Tongue",q)
        mu=types.ModuleType("mathutils");mu.Vector=np.array
        bvh=types.ModuleType("mathutils.bvhtree");bvh.BVHTree=Tree
        a=np.tile([0,0,primary],(3,1))
        f={} if fallback is None else {"AI_Tongue":(q,np.tile([0,0,fallback],(3,1)))}
        with patch.dict(sys.modules,{"mathutils":mu,"mathutils.bvhtree":bvh}):
            result=apply_guarded_profiles(main,[tongue],{"AI_Tongue":(q,a)},1,
                    (0,0,0),0.,1.,.2,fallback_proposals=f)
        actual=np.array([v.co for v in tongue.data.vertices])
        return result,actual
    def test_primary_passes(self):
        r,q=self.run_case(.1,.2)
        self.assertEqual(r["selected_profile"]["AI_Tongue"],"primary")
        np.testing.assert_allclose(q[:,2],.1)
    def test_fallback_commits_its_own_delta(self):
        r,q=self.run_case(2.,.1)
        self.assertEqual(r["selected_profile"]["AI_Tongue"],"legacy_fallback")
        np.testing.assert_allclose(q[:,2],.1)
    def test_all_rejected_leave_base(self):
        r,q=self.run_case(2.,2.)
        self.assertFalse(r["applied"])
        self.assertIn("AI_Tongue",r["rejected"])
        np.testing.assert_allclose(q[:,2],0.)
if __name__=="__main__":unittest.main(verbosity=2)
