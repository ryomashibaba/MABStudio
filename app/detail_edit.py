"""Exact, scoped SOURCE detailing without inference or world access."""
from copy import deepcopy

from app.core import StudioError
from app.revisions import _cells, normalize_edit_scope, assert_changes_within_scope
from app.source_compact import compact_elements

MATERIALS = ('stone', 'concrete', 'metal', 'glass', 'wood', 'glow', 'accent')


def _boxes(points):
    """Disjoint X runs, merge equal runs across Z, then equal rectangles across Y."""
    rows = {}
    for x, y, z in points:
        rows.setdefault((y, z), []).append(x)
    rectangles = []
    active = {}
    for (y, z), xs in sorted(rows.items()):
        xs.sort()
        runs = []
        for x in xs:
            if runs and x == runs[-1][1] + 1:
                runs[-1][1] = x
            else:
                runs.append([x, x])
        for a, b in runs:
            key = (y, a, b)
            previous = active.get(key)
            if previous is not None and previous[5] + 1 == z:
                previous[5] = z
            else:
                rect = [a, y, z, b, y, z]
                rectangles.append(rect)
                active[key] = rect
    boxes, active = [], {}
    for rect in rectangles:
        a, y, c, b, _, d = rect
        key = (a, b, c, d)
        previous = active.get(key)
        if previous is not None and previous[4] + 1 == y:
            previous[4] = y
        else:
            boxes.append(rect)
            active[key] = rect
    return boxes


def edit_detail(design, original, scope, operation, material, compile_design):
    """Append compact B143 box elements; prove the complete resulting voxel map."""
    scope = normalize_edit_scope(scope)
    if scope is None:
        raise StudioError('3D修正範囲を選択してください')
    if operation not in ('paint', 'carve', 'fill'):
        raise StudioError('未対応の細部編集です')
    if (operation == 'carve' and material is not None) or (operation != 'carve' and material not in MATERIALS):
        raise StudioError('細部編集の材質が不正です')
    before = compile_design(design)
    if (before['sourceSha256'] != original['sourceSha256'] or
            before['geometrySha256'] != original['geometrySha256'] or _cells(before) != _cells(original)):
        raise StudioError('編集元SOURCEが一致しません')
    cells = _cells(before)
    if tuple(before['layerNames']) != tuple('B143_' + m.upper() for m in MATERIALS):
        raise StudioError('固定B143の材質一覧が一致しません')
    dims = [design['bounds'][k] for k in ('width', 'height', 'depth')]
    lo = [max(0, x) for x in scope['min']]
    hi = [min(n - 1, x) for x, n in zip(scope['max'], dims)]
    if any(a > b for a, b in zip(lo, hi)):
        raise StudioError('選択範囲が作品のキャンバス外です')
    selected = {(x,y,z) for x in range(lo[0], hi[0]+1)
                for y in range(lo[1], hi[1]+1) for z in range(lo[2], hi[2]+1)}
    expected = dict(cells)
    if operation == 'carve':
        changed = selected & cells.keys()
        for p in changed:
            del expected[p]
    else:
        layer = 'B143_' + material.upper()
        targets = selected & cells.keys() if operation == 'paint' else selected
        changed = {p for p in targets if cells.get(p) != layer}
        for p in changed:
            expected[p] = layer
    if not changed:
        raise StudioError('変更対象のセルがありません')
    if not expected or len(expected) > 160000:
        raise StudioError('編集後のセル数が固定B143の上限または下限を超えます')
    boxes = _boxes(changed) if operation == 'paint' else [[*lo, *hi]]
    revised = deepcopy(design)
    used = {e['id'] for e in revised['elements']}
    number = 0
    additions = []
    for box in boxes:
        while f'detail_{number}' in used:
            number += 1
        name = f'detail_{number}'
        used.add(name)
        element = dict(id=name, shape='box', mode='cut' if operation == 'carve' else 'add',
                       origin=box[:3], size=[box[i+3]-box[i]+1 for i in range(3)])
        if operation != 'carve':
            element['material'] = material
        additions.append(element)
    revised['elements'].extend(compact_elements(additions))
    if len(revised['elements']) > 160:
        raise StudioError('細部編集に必要な要素数が固定B143の上限を超えます。選択範囲を小さくしてください')
    after = compile_design(revised)
    if _cells(after) != expected:
        raise StudioError('細部編集後のセル・材質が指定内容と一致しません')
    return revised, after, assert_changes_within_scope(before, after, scope)
