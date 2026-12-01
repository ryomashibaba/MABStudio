"""Compose independent conceptual SOURCEs using the existing B143 compiler."""
from copy import deepcopy
from uuid import uuid4

from app.core import StudioError
from app.revisions import _cells
from app.source_transform import transform_source
from app.source_compact import compact_elements


def compose_sources(base, addition, offset, bounds, compile_design, *, rotation=0, mirror=False):
    """Keep both compiled components exactly; reject cross-component cuts.

    offset is the translation of the added SOURCE origin, not a world position.
    bounds is the user-selected canvas cap. Rotation and reflection act on the
    added SOURCE's local canvas before translation. No geometry is clipped or rescaled.
    """
    if (not isinstance(offset, tuple) or len(offset) != 3 or
            any(type(v) is not int or abs(v) > 128 for v in offset)):
        raise StudioError('追加作品の相対XYZは-128..128の整数で指定してください')
    axes = ('width', 'height', 'depth')
    if (not isinstance(bounds, dict) or set(bounds) != set(axes) or
            any(type(bounds[k]) is not int or not 8 <= bounds[k] <= n
                for k, n in zip(axes, (128, 96, 128))) or
            bounds['width'] * bounds['height'] * bounds['depth'] > 500000):
        raise StudioError('合成範囲が現行B143の上限を超えています')
    first = compile_design(base)
    addition, second = transform_source(addition, rotation, mirror, compile_design)
    expected = _cells(first)
    for pos, material in _cells(second).items():
        target = tuple(pos[i] + offset[i] for i in range(3))
        if target in expected and expected[target] != material:
            raise StudioError('異なる材質の作品セルが重複しています。追加位置を変更してください')
        expected[target] = material
    if len(expected) > 160000:
        raise StudioError('合成後のセル数が現行B143の上限を超えています')
    result = deepcopy(base)
    result.update(id='composition-' + uuid4().hex, title='複合作品',
                  brief='独立したSOURCEを相対位置で合成した未施工作品。', bounds=dict(bounds))
    for index, element in enumerate(result['elements']):
        element['id'] = f'base_{index}'
    for index, element in enumerate(deepcopy(addition['elements'])):
        element['id'] = f'part_{index}'
        for key in ('origin', 'center', 'start', 'end'):
            if key in element:
                element[key] = [v + offset[i] for i, v in enumerate(element[key])]
        result['elements'].append(element)
    # This is a NEW offline composition, not a rewrite of either input.
    result['elements'] = compact_elements(result['elements'])
    if len(result['elements']) > 160:
        raise StudioError('合成後の要素数が現行B143の上限を超えています')
    # Source-level cuts are ordered globally. The independently compiled
    # union must equal the real combined result, including material identity.
    scene = compile_design(result)
    if _cells(scene) != expected:
        raise StudioError('合成で元の形状または材質が変化します。追加位置を変更してください')
    return result, scene
