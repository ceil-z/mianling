"""Pure geometry regression tests, no Blender required.
Run: python tests/test_oral_depth_cleanup.py
"""
from pathlib import Path
import importlib.util
import sys
import types
import unittest
import numpy as np

core = Path(__file__).resolve().parents[1] / "core"
package = types.ModuleType("ml_depth_test")
package.__path__ = [str(core)]
sys.modules[package.__name__] = package
from ml_depth_test.oral_depth_cleanup import build_oral_reference, select_recessed_oral_sheets
from ml_depth_test.oral_fragment_review import find_review_fragments
from ml_depth_test.oral_island_cleanup import select_oral_fragments


class Geometry:
    def __init__(self):
        # Continuous original face plane; choose measured inner lip rectangle.
        self.p=[]
        self.f=[]
        for z in np.linspace(.005,.105,15):
            for x in np.linspace(-.08,.08,17):
                self.p.append((float(x),.10,float(z)))
        for j in range(14):
            for i in range(16):
                a=j*17+i
                self.f.extend([(a,a+1,a+17),(a+1,a+18,a+17)])
        def idx(x,z):
            return min(range(len(self.p)),key=lambda i:abs(self.p[i][0]-x)+abs(self.p[i][2]-z))
        self.rim=[idx(-.03,.05),idx(0,.05),idx(.03,.05),
                  idx(.03,.06),idx(0,.06),idx(-.03,.06)]
    def add(self,p,f):
        start=len(self.p)
        self.p.extend(p)
        self.f.extend(tuple(start+i for i in a) for a in f)
        return set(range(start,len(self.p)))
    def edges(self):
        return list({tuple(sorted((a,b))) for f in self.f for a,b in zip(f,f[1:]+f[:1])})
    def reference(self,rim=None):
        return build_oral_reference(self.p,self.edges(),self.f,
             self.rim if rim is None else rim,0.,.055,.06,.10,.20,.18,0.)
    def select(self,reference=None,protect=(),original=True):
        ref=self.reference() if reference is None else reference
        groups,report=select_recessed_oral_sheets(self.p,self.edges(),self.f,
                              self.rim,protect,ref,original)
        return {v for g in groups for v in g},report


class Tests(unittest.TestCase):
    def test_lower_sheet_outside_previous_narrow_region(self):
        m=Geometry()
        a=m.add([(-.02,.08,.035),(.02,.08,.035),(0,.085,.047)],[(0,1,2)])
        old,_=select_oral_fragments(m.p,m.edges(),m.f,m.rim,m.rim,.20,.18,0.)
        self.assertFalse(old)
        self.assertEqual(m.select()[0],a)

    def test_front_and_outside_fragments_preserved(self):
        m=Geometry()
        m.add([(-.01,.102,.04),(.01,.102,.04),(0,.102,.045)],[(0,1,2)])
        m.add([(-.055,.08,.04),(-.045,.08,.04),(-.05,.08,.05)],[(0,1,2)])
        m.add([(-.01,.08,.09),(.01,.08,.09),(0,.08,.095)],[(0,1,2)])
        self.assertEqual(m.select()[0],set())

    def test_closed_component_preserved(self):
        m=Geometry()
        m.add([(0,.08,.04),(.01,.08,.04),(0,.08,.045),(0,.07,.04)],
              [(0,1,2),(0,3,1),(1,3,2),(2,3,0)])
        self.assertEqual(m.select()[0],set())

    def test_protected_fragment(self):
        m=Geometry()
        a=m.add([(0,.08,.04),(.01,.08,.04),(0,.08,.045)],[(0,1,2)])
        self.assertEqual(m.select(protect=[next(iter(a))])[0],set())

    def test_connected_shell_preserved(self):
        m=Geometry()
        start=len(m.p);m.p.append((0,.08,.04))
        m.f.append((m.rim[0],m.rim[1],start))
        self.assertEqual(m.select()[0],set())

    def test_original_reference_reused_after_cut(self):
        m=Geometry()
        ref=m.reference()
        a=m.add([(-.01,.075,.04),(.01,.075,.04),(0,.08,.045)],[(0,1,2)])
        self.assertEqual(m.select(ref,original=False)[0],a)

    def test_estimated_reference_when_no_rim(self):
        m=Geometry()
        a=m.add([(-.01,.08,.04),(.01,.08,.04),(0,.08,.045)],[(0,1,2)])
        ref=m.reference([])
        self.assertFalse(ref["used_measured_rim"])
        self.assertEqual(m.select(ref)[0],a)

    def test_review_only_identifies_unconfirmed_front_fragment(self):
        m=Geometry()
        m.add([(-.01,.102,.04),(.01,.102,.04),(0,.102,.045)],[(0,1,2)])
        self.assertEqual(m.select()[0],set())
        ref=m.reference()
        faces,n=find_review_fragments(m.p,m.edges(),m.f,ref["bounds"],m.rim)
        self.assertEqual((faces,n),([len(m.f)-1],1))

    def test_no_reference_no_delete(self):
        m=Geometry()
        m.add([(-.01,.08,.04),(.01,.08,.04),(0,.08,.045)],[(0,1,2)])
        self.assertEqual(select_recessed_oral_sheets(
            m.p,m.edges(),m.f,m.rim,(),None)[0],[])


if __name__ == "__main__":
    unittest.main()
