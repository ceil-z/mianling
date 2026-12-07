"""Run with: python tests/test_oral_island_cleanup.py (no Blender needed)."""
from pathlib import Path
import importlib.util
import unittest

path = Path(__file__).resolve().parents[1] / "core" / "oral_island_cleanup.py"
spec = importlib.util.spec_from_file_location("oral_island_cleanup", path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class Model:
    def __init__(self):
        # Mouth rim (x, forward, z); exterior skin connected to it.
        self.p = [(-.04, .1, .04), (.04, .1, .04),
                  (.04, .1, .06), (-.04, .1, .06)]
        self.f = []
        self.rim = [0, 1, 2, 3]
        outer = [(-.08,.10,.01),(.08,.10,.01),
                 (.08,.10,.11),(-.08,.10,.11)]
        self.p += outer
        self.f += [(i, (i+1)%4, (i+1)%4+4, i+4) for i in range(4)]
        # Extend the outer shell away from the mouth; it must be larger than
        # the synthetic 39-vertex fragment and remain connected to the rim.
        previous = list(range(4, 8))
        for j in range(35):
            start = len(self.p)
            self.p += [(x, f-.005*(j+1), z) for x,f,z in outer]
            current = list(range(start,start+4))
            self.f += [(previous[i],previous[(i+1)%4],
                        current[(i+1)%4],current[i]) for i in range(4)]
            previous = current

    def island(self, points, faces):
        start = len(self.p)
        self.p.extend(points)
        self.f.extend(tuple(start+i for i in f) for f in faces)
        return set(range(start, len(self.p)))

    def check(self, protect=()):
        edges = {tuple(sorted((a,b))) for f in self.f
                 for a,b in zip(f, f[1:]+f[:1])}
        groups, report = mod.select_oral_fragments(
            self.p, list(edges), self.f, self.rim, protect, .24, .18, .0)
        return {v for g in groups for v in g}, report


class Tests(unittest.TestCase):
    def test_tiny_tri_and_quad(self):
        m=Model()
        a=m.island([(-.012,.089,.043),(.012,.089,.043),(0,.085,.049)],[(0,1,2)])
        b=m.island([(-.018,.093,.033),(.018,.093,.033),
                    (.018,.092,.045),(-.018,.092,.045)],[(0,1,2,3)])
        selected,report=m.check()
        self.assertEqual(selected,a|b)
        self.assertEqual((report["islands"],report["vertices"],report["faces"]),(2,7,2))

    def test_39_vertex_open_sheet(self):
        m=Model()
        points=[(-.035+i*.005, .077, .036+j*.006)
                for j in range(3) for i in range(13)]
        faces=[]
        for j in range(2):
            for i in range(12):
                a=j*13+i
                faces.extend([(a,a+1,a+13),(a+1,a+14,a+13)])
        expected=m.island(points,faces)
        selected,report=m.check()
        self.assertEqual(selected,expected)
        self.assertEqual((report["vertices"],report["faces"]),(39,48))

    def test_outside_mouth_and_large_crossing_sheet(self):
        m=Model()
        m.island([(0,.1,.15),(.01,.1,.15),(0,.1,.16)],[(0,1,2)])
        m.island([(-.06,.1,.04),(.01,.09,.04),(0,.08,.05)],[(0,1,2)])
        m.island([(0,.13,.05),(.01,.13,.05),(0,.13,.06)],[(0,1,2)])
        m.island([(0,-.05,.05),(.01,-.05,.05),(0,-.05,.06)],[(0,1,2)])
        self.assertEqual(m.check()[0],set())

    def test_connected_cavity_preserved(self):
        m=Model()
        # Add a new inner ring and cap attached to the genuine rim.
        start = len(m.p)
        m.p += [(-.03,.07,.035),(.03,.07,.035),(.03,.07,.065),(-.03,.07,.065)]
        m.f += [(i,(i+1)%4,(i+1)%4+start,i+start) for i in range(4)]
        m.f.append(tuple(range(start,start+4)))
        self.assertEqual(m.check()[0],set())

    def test_split_skin_seam(self):
        m=Model()
        # Duplicate a real mouth-rim edge and attach an open surface to it.
        m.island([m.p[0],m.p[1],(0,.094,.033)],[(0,1,2)])
        selected,report=m.check()
        self.assertEqual(selected,set())
        self.assertEqual(report["seam_protected"],1)

    def test_split_skin_seam_after_cavity_extrusion(self):
        m=Model()
        m.island([m.p[0],m.p[1],(0,.094,.033)],[(0,1,2)])
        start=len(m.p)
        m.p += [(-.03,.07,.035),(.03,.07,.035),(.03,.07,.065),(-.03,.07,.065)]
        m.f += [(i,(i+1)%4,(i+1)%4+start,i+start) for i in range(4)]
        m.f.append(tuple(range(start,start+4)))
        selected,report=m.check()
        self.assertEqual(selected,set())
        self.assertEqual(report["seam_protected"],1)

    def test_closed_component_preserved(self):
        m=Model()
        m.island([(0,.085,.043),(.006,.085,.043),
                  (0,.085,.05),(0,.08,.043)],
                 [(0,1,2),(0,3,1),(1,3,2),(2,3,0)])
        selected,report=m.check()
        self.assertEqual(selected,set())
        self.assertEqual(report["closed_protected"],1)

    def test_protected_offset_component(self):
        m=Model()
        a=m.island([(0,.085,.043),(.01,.085,.043),(0,.085,.05)],[(0,1,2)])
        self.assertEqual(m.check([next(iter(a))])[0],set())

    def test_repeat_no_fragments(self):
        m=Model()
        self.assertEqual(m.check()[0],set())

    def test_oversized_component_preserved(self):
        m=Model()
        points=[(-.03+i*.004,.08,.03+j*.002)
                for j in range(9) for i in range(15)]
        faces=[]
        for j in range(8):
            for i in range(14):
                a=j*15+i
                faces.extend([(a,a+1,a+15),(a+1,a+16,a+15)])
        m.island(points,faces)
        self.assertEqual(m.check()[0],set())

    def test_scaled_character(self):
        m=Model()
        expected=m.island([(0,.085,.043),(.01,.085,.043),(0,.085,.05)],[(0,1,2)])
        edges={tuple(sorted((a,b))) for f in m.f
               for a,b in zip(f,f[1:]+f[:1])}
        for scale in (.1, 10.0):
            p=[tuple(x*scale for x in q) for q in m.p]
            result,_=mod.select_oral_fragments(p,list(edges),m.f,m.rim,(),
                                               .24*scale,.18*scale,0.)
            self.assertEqual({v for g in result for v in g},expected)

    def test_invalid_rim_fail_closed(self):
        m=Model()
        m.rim=[0,1]
        m.island([(0,.085,.043),(.01,.085,.043),(0,.085,.05)],[(0,1,2)])
        self.assertEqual(m.check()[0],set())


if __name__ == "__main__":
    unittest.main()
