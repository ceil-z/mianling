"""Regression tests for 3.1.4 tongue contour and source-lash policy."""
import sys, types, unittest, math
from pathlib import Path
import numpy as np
pkg=types.ModuleType("ml_tongue_test")
pkg.__path__=[str(Path(__file__).resolve().parents[1]/"core")]
sys.modules[pkg.__name__]=pkg
from ml_tongue_test.tongue_shape import (choose_tongue_profile,rounded_tongue_point,
    blend_root,cap_factor,choose_lash_policy)
from ml_tongue_test.ai_planner import request_ai_repair_plan
from ml_tongue_test.model_adaptation import choose_human_profile

STATIONS=[.04,.11,.19,.27,.36,.45,.54,.63,.71,.78,.84,.895,.935,.965,.984,.994,.9985]
def point(t,a,sign=1,span=.045,th=1.30):
    return np.array(rounded_tongue_point(t,a,0.,0.,sign*span,0.,.012,.006,th))
def features(teeth="human",style="default",th=1.30):
    return {"teeth_style":teeth,"tongue_style":style,"tongue_thickness_scale":th}
def section(t):
    p=np.array([point(t,2*math.pi*k/20) for k in range(20)])
    return np.ptp(p,axis=0)
class ContourTests(unittest.TestCase):
    def test_actual_prompt_path(self):
        p,_=request_ai_repair_plan({"is_stylized_proportions":True},"卡通人物",use_api=False,
                    feature_descriptions={"teeth":"人类牙齿","tongue":"稍厚舌头"})
        f=p["features"]
        f["teeth_style"]=choose_human_profile(f["teeth_style"],{"is_stylized_proportions":True},"卡通人物")
        self.assertEqual(choose_tongue_profile(f,p["feature_descriptions"]),"rounded_volume")
    def test_default_unchanged(self):
        self.assertEqual(choose_tongue_profile(features(th=1.),{"general":"卡通人物"}),"baseline")
    def test_unknown_unchanged(self):
        self.assertEqual(choose_tongue_profile(features(teeth="default"),{}),"baseline")
    def test_special_anatomy(self):
        for s in ("兽人","拟人动物","狐狸","怪兽","reptile","animal character"):
            self.assertEqual(choose_tongue_profile(features(),{"general":s,"tongue":"稍厚舌头"}),"baseline")
    def test_thin_tapered_absent(self):
        for style in ("tapered","absent"):
            self.assertEqual(choose_tongue_profile(features(style=style),{"tongue":"稍厚舌头"}),"baseline")
        for s in ("细长舌头","分叉舌","长舌","薄舌"):
            self.assertEqual(choose_tongue_profile(features(),{"tongue":s}),"baseline")
    def test_explicit_rounded(self):
        self.assertEqual(choose_tongue_profile(features(teeth="default",th=1.),{"tongue":"圆润舌头"}),"rounded_volume")
    def test_dome(self):
        self.assertEqual(cap_factor(.72,.72),1.)
        self.assertEqual(cap_factor(1.,.72),0.)
        self.assertGreater(cap_factor(.86,.72),.80)
    def test_volume_not_flat_sheet(self):
        for t in (.45,.63,.71,.78,.84,.895):
            w,_,h=section(t)
            self.assertGreater(h/w,.20)
            self.assertGreater(h,.003)
    def test_tip_continuity(self):
        pole=point(1.,0.)
        for a in np.linspace(0,2*math.pi,20):
            self.assertLess(np.linalg.norm(point(1.,a)-pole),1e-10)
            self.assertLess(np.linalg.norm(point(.999999,a)-pole),.0001)
    def test_monotonic_axis_both_directions(self):
        for sign in (-1,1):
            yy=[point(t,0.,sign=sign,span=.10)[1]*sign for t in [0]+STATIONS+[1]]
            self.assertTrue(all(b>a for a,b in zip(yy,yy[1:])))
            self.assertGreaterEqual(yy[-1],.09-1e-10)
            self.assertLessEqual(yy[-1],.10)
    def test_root_lock(self):
        a=(1,2,3);b=(4,5,6)
        self.assertEqual(blend_root(a,b,0.),a)
        self.assertEqual(blend_root(a,b,.24),b)
        self.assertEqual(blend_root(a,b,.12),(2.5,3.5,4.5))
    def test_mesh_topology_and_nondegenerate_triangles(self):
        # Same ring count / cap topology used by mouth_repair BMesh construction.
        pts=[point(t,2*math.pi*k/20) for t in STATIONS for k in range(20)]
        root=len(pts);pts.append(point(0.,0.))
        # root fan pole must be centered rather than on the lateral rim
        pts[root][0]=0.
        tip=len(pts);pts.append(point(1.,0.))
        faces=[]
        for k in range(20):
            j=(k+1)%20;faces.append((root,j,k))
            for i in range(len(STATIONS)-1):
                a=i*20+k;b=i*20+j;c=(i+1)*20+j;d=(i+1)*20+k
                faces.extend([(a,b,c),(a,c,d)])
            faces.append((tip,(len(STATIONS)-1)*20+k,(len(STATIONS)-1)*20+j))
        p=np.array(pts);tri=np.array(faces)
        areas=np.linalg.norm(np.cross(p[tri[:,1]]-p[tri[:,0]],p[tri[:,2]]-p[tri[:,0]]),axis=1)
        self.assertTrue(np.isfinite(areas).all())
        self.assertGreater(areas.min(),1e-12)
        from collections import Counter
        edges=Counter(tuple(sorted((a,b))) for f in faces for a,b in zip(f,f[1:]+f[:1]))
        self.assertTrue(all(v==2 for v in edges.values()))
    def test_lash_auto_cartoon(self):
        for s in ("卡通人物","卡通少年","二次元人物","Q版人物","cartoon boy"):
            self.assertEqual(choose_lash_policy("AUTO",s),"preserve_source")
    def test_lash_other_models(self):
        for s in ("写实人物","兽人","怪兽",""):
            self.assertEqual(choose_lash_policy("AUTO",s),"legacy_rebuild")
    def test_lash_override(self):
        self.assertEqual(choose_lash_policy("PRESERVE","写实人物"),"preserve_source")
        self.assertEqual(choose_lash_policy("REBUILD","卡通人物"),"legacy_rebuild")
if __name__=="__main__":unittest.main(verbosity=2)
