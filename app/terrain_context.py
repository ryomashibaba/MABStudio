"""Compact, read-only terrain evidence for every generic authoring category."""
from app.core import StudioError
from app.terrain import MAX_SAMPLE_VOLUME, _validate_sample_coverage


def terrain_context(terrain, anchor):
    if (not isinstance(terrain, dict) or terrain.get('schema') != 'mab-studio-terrain-snapshot-v1'
            or terrain.get('source') != 'EXPORTED_MCWORLD_TEMP_COPY'
            or type(terrain.get('worldWrites')) is not int or terrain['worldWrites'] != 0):
        raise StudioError('地形データの出所が不明です')
    if (not isinstance(anchor, tuple) or len(anchor) != 3
            or any(type(v) is not int for v in anchor)
            or terrain.get('plannedAnchor', terrain.get('center')) != list(anchor)):
        raise StudioError('地形の予定位置が変わりました。再読取してください')
    unknown = terrain.get('unknown')
    if type(unknown) is not int or unknown < 0 or terrain.get('complete') is not (unknown == 0):
        raise StudioError('地形の未読取情報が不正です')
    raw = terrain.get('cells')
    if not isinstance(raw, list) or len(raw) > MAX_SAMPLE_VOLUME:
        raise StudioError('地形セルが不正です')
    solids = {}
    for p in raw:
        if (not isinstance(p, list) or len(p) != 4 or any(type(v) is not int for v in p[:3])
                or not isinstance(p[3], str) or tuple(p[:3]) in solids):
            raise StudioError('地形セルの形式または重複が不正です')
        solids[tuple(p[:3])] = p[3]
    air, missing, box = _validate_sample_coverage(terrain, solids)
    if box is None or not (solids or air):
        raise StudioError('位置付きの既知地形がありません。再読取してください')
    origin, size = box
    ox, oy, oz = origin
    sx, sy, sz = size
    step = (max(sx, sz) + 7) // 8
    rows = []
    for z0 in range(oz, oz + sz, step):
        row = []
        for x0 in range(ox, ox + sx, step):
            tops = []
            u = w = l = c = 0
            for z in range(z0, min(z0 + step, oz + sz)):
                for x in range(x0, min(x0 + step, ox + sx)):
                    column = [(x, y, z) for y in range(oy, oy + sy)]
                    present = [p for p in column if p in solids]
                    u += any(p in missing for p in column)
                    w += any(solids[p] in ('minecraft:water', 'minecraft:flowing_water', 'minecraft:bubble_column') for p in present)
                    l += any(solids[p] in ('minecraft:lava', 'minecraft:flowing_lava') for p in present)
                    if present:
                        top = present[-1][1]
                        tops.append(top - anchor[1])
                        c += any(p in air and p[1] < top for p in column)
            heights = f'{min(tops)}:{max(tops)}' if tops else '-:-'
            row.append(f'{heights}:{u}:{w}:{l}:{c}')
        rows.append(' '.join(row))
    rel = tuple(origin[i] - anchor[i] for i in range(3))
    return ('\n\n[Read-only terrain evidence; block offsets from planned anchor]\n'
            f'origin={rel}; size={size}; tile={step}x{step}; '
            f'nonair={len(solids)} air={len(air)} unknown={len(missing)}\n'
            'Rows run +Z, columns +X. Each tile: observed top min:max Y, then counts of columns '
            'with unreadable cells:water:lava:observed air below top. -:- means no observed nonair. '
            'Heights include fluids and other nonair, not guaranteed ground. Air below top can be '
            'a cavity or overhang; this is a lossy summary, not an exact map. Unknown and outside '
            'sample are NOT known air.\n' + '\n'.join(rows) + '\n'
            'Use this evidence only when relevant to the user request, for any type of work. '
            'Placement aligns actual occupied X/Z midpoint (floor) and minimum Y to anchor; '
            'do not treat SOURCE origin or canvas size as that anchor. Respect XYZ limits and '
            'edit scope. Preserve existing terrain unless the request explicitly calls for changes. '
            'Output remains a new design/revision for review; no world edit or safe-placement claim.\n')


def add_terrain_context(prompt, terrain, anchor):
    if not isinstance(prompt, str):
        raise ValueError('Generic prompt must be text')
    combined = prompt + terrain_context(terrain, anchor)
    if len(combined.encode('utf-16-le')) // 2 > 8000:
        raise ValueError('地形情報込みの指示が8000文字相当を超えます。指示を短くしてください')
    return combined
