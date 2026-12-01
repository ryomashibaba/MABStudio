"""Independent unit-face and material-border oracle, no Tk/VTK rendering."""
import copy
import random
import unittest
from collections import Counter

from app.native_viewer import (NativeViewerError, exposed_surfaces,
    material_boundary_segments, _surface_mesh_and_boundaries,
    native_mesh_scene, _native_mesh_with_boundaries)


def expected(voxels):
    cells = {tuple(p[:3]): p[3] for p in voxels}
    faces = {}
    for p, mat in cells.items():
        for axis in range(3):
            for sign in (-1, 1):
                q = list(p)
                q[axis] += sign
                if tuple(q) not in cells:
                    u, v = [p[i] for i in range(3) if i != axis]
                    faces[(axis, sign, p[axis]+(sign > 0), u, v)] = mat
    edges = []
    for (axis, sign, plane, u, v), mat in faces.items():
        for du, dv in ((1, 0), (0, 1)):
            if faces.get((axis, sign, plane, u+du, v+dv), mat) != mat:
                a, b = ([u+1,v],[u+1,v+1]) if du else ([u,v+1],[u+1,v+1])
                a.insert(axis,plane)
                b.insert(axis,plane)
                normal = tuple(sign if i == axis else 0 for i in range(3))
                edges.append((tuple(a),tuple(b),normal))
    return Counter((*k, m) for k,m in faces.items()), Counter(edges)


def expand(faces):
    result = Counter()
    for f in faces:
        axis = next(i for i,n in enumerate(f.normal) if n)
        sign = f.normal[axis]
        plane = f.corners[0][axis]
        a,b = [i for i in range(3) if i != axis]
        lo_u, hi_u = min(p[a] for p in f.corners), max(p[a] for p in f.corners)
        lo_v, hi_v = min(p[b] for p in f.corners), max(p[b] for p in f.corners)
        assert f.area == (hi_u-lo_u)*(hi_v-lo_v)
        for u in range(lo_u,hi_u):
            for v in range(lo_v,hi_v):
                result[(axis,sign,plane,u,v,f.material)] += 1
    return result


class SharedMeshTests(unittest.TestCase):
    def check(self, voxels):
        before = copy.deepcopy(voxels)
        faces, edges = _surface_mesh_and_boundaries(voxels)
        want_faces, want_edges = expected(voxels)
        self.assertEqual(expand(faces),want_faces)
        self.assertEqual(Counter(edges),want_edges)
        self.assertEqual(exposed_surfaces(voxels),faces)
        self.assertEqual(Counter(material_boundary_segments(voxels)),want_edges)
        self.assertEqual(voxels,before)

    def test_seeded_sparse_multimaterial(self):
        rng = random.Random(84)
        for i in range(100):
            voxels = [[x-4,y-3,z-2,rng.randrange(4)] for x in range(9)
                      for y in range(7) for z in range(5) if rng.random()<.5]
            rng.shuffle(voxels)
            with self.subTest(case=i): self.check(voxels)

    def test_cavity_and_partial_material_edges(self):
        self.check([[x,y,z,int(x==2 and z==3)] for x in range(7)
                    for y in range(5) for z in range(9)
                    if x in (0,6) or y in (0,4) or z in (0,8)])

    def test_large_solid(self):
        voxels=[[x,y,z,0] for x in range(80) for y in range(20) for z in range(80)]
        faces,edges=_surface_mesh_and_boundaries(voxels)
        self.assertEqual(len(faces),6)
        self.assertEqual(sum(f.area for f in faces),2*(80*20+80*80+20*80))
        self.assertEqual(edges,[])

    def test_sections_and_empty(self):
        scene={'primitives':[[x,y,z,(x+y)%3,0] for x in range(-2,3)
                              for y in range(4) for z in range(5)]}
        before=copy.deepcopy(scene)
        for axis in 'xyz':
            for side in ('low','high'):
                for level in (-1,0,1):
                    if axis=='x' and level<-3: continue
                    data,visible,faces,edges=_native_mesh_with_boundaries(scene,axis,level,side)
                    self.assertEqual(native_mesh_scene(scene,section_axis=axis,
                        section_level=level,section_side=side),(data,visible,faces))
                    self.assertEqual((expand(faces),Counter(edges)),expected(visible))
        self.assertEqual(scene,before)
        self.assertEqual(_surface_mesh_and_boundaries([]),([],[]))

    def test_duplicate_and_budget(self):
        for fn in (exposed_surfaces,material_boundary_segments,_surface_mesh_and_boundaries):
            with self.assertRaisesRegex(NativeViewerError,'DUPLICATE'):
                fn([[0,0,0,0],[0,0,0,1]])
        with self.assertRaisesRegex(NativeViewerError,'BUDGET'):
            _surface_mesh_and_boundaries([[0,0,0,0]],max_quads=5)
        with self.assertRaises(ValueError): _surface_mesh_and_boundaries([],max_quads=0)


if __name__=='__main__': unittest.main()
