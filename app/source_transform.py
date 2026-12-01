"""Exact horizontal SOURCE transforms, checked by the existing compiler."""
from copy import deepcopy

from app.core import StudioError
from app.revisions import _cells


def transform_source(design, rotation, mirror, compile_design):
    """Rotate about Y in quarter turns, then optionally reflect output X.

    Transform the entire local canvas, not just occupied cells. No resampling,
    clipping, change of material, or Minecraft world access is permitted.
    """
    if type(rotation) is not int or rotation not in (0, 90, 180, 270) or type(mirror) is not bool:
        raise StudioError('回転は0/90/180/270度、反転は0/1で指定してください')
    original = compile_design(design)
    if rotation == 0 and not mirror:
        return deepcopy(design), original
    w, h, d = (design['bounds'][k] for k in ('width', 'height', 'depth'))
    dims = [w, h, d]
    perm, signs = {
        0: ([0, 1, 2], [1, 1, 1]),
        90: ([2, 1, 0], [-1, 1, 1]),
        180: ([0, 1, 2], [-1, 1, -1]),
        270: ([2, 1, 0], [1, 1, -1]),
    }[rotation]
    if mirror:
        signs[0] *= -1
    out_dims = [dims[i] for i in perm]

    def vector(v):
        return [v[i] * s for i, s in zip(perm, signs)]

    def point(p):
        return [v + (n - 1 if s < 0 else 0)
                for v, n, s in zip(vector(p), out_dims, signs)]

    def axis(name):
        return perm.index('xyz'.index(name))

    result = deepcopy(design)
    result['bounds'] = dict(zip(('width', 'height', 'depth'), out_dims))
    for e in result['elements']:
        shape = e['shape']
        for key in ('origin', 'center', 'start', 'end'):
            if key in e:
                e[key] = point(e[key])
        if shape == 'box':
            e['size'] = [e['size'][i] for i in perm]
            e['origin'] = [v - (n - 1 if s < 0 else 0)
                           for v, n, s in zip(e['origin'], e['size'], signs)]
        elif shape == 'ellipsoid':
            e['radii'] = [e['radii'][i] for i in perm]
        elif shape in ('cylinder', 'torus', 'staircase'):
            along = axis(e['axis'])
            e['axis'] = 'xyz'[along]
            if shape == 'cylinder' and signs[along] < 0:
                e['origin'][along] -= e['length'] - 1
            if shape == 'staircase':
                e['direction'] *= signs[along]
                across = 2 if along == 0 else 0
                if signs[across] < 0:
                    e['origin'][across] -= e['width'] - 1
        if 'repeat' in e:
            e['repeat']['offset'] = vector(e['repeat']['offset'])
    scene = compile_design(result)
    expected = {tuple(point(p)): m for p, m in _cells(original).items()}
    if _cells(scene) != expected:
        raise StudioError('変換後の形状・材質が元作品と一致しません')
    return result, scene
