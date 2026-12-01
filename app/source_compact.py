"""Compact consecutive translated SOURCE elements without reordering operations."""
from copy import deepcopy
import json

_POSITIONS = ('origin', 'center', 'start', 'end')


def _size(elements):
    return len(json.dumps(elements, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


def _signature(element):
    return {k: v for k, v in element.items() if k not in ('id', *_POSITIONS)}


def _translation(first, other):
    if 'repeat' in first or 'repeat' in other or _signature(first) != _signature(other):
        return None
    keys = [k for k in _POSITIONS if k in first]
    if not keys or keys != [k for k in _POSITIONS if k in other]:
        return None
    key = keys[0]
    delta = [b-a for a,b in zip(first[key], other[key])]
    if len(delta) != 3 or not any(delta) or any(abs(v) > 128 for v in delta):
        return None
    if any([b-a for a,b in zip(first[k],other[k])] != delta for k in keys):
        return None
    return delta


def compact_elements(elements):
    """Only compact adjacent identical translations; never cross ADD/CUT order.

    Callers supply elements validated by the pinned compiler or constructed
    from validated SOURCEs, then compile the result and compare all cells.
    Existing repeats and unique parts are kept; no nested repetitions.
    The first element's ID is retained and the other IDs in that run disappear.
    """
    result = []
    i = 0
    while i < len(elements):
        first = elements[i]
        delta = _translation(first, elements[i+1]) if i+1 < len(elements) else None
        count = 1
        if delta is not None:
            count = 2
            while count < 32 and i+count < len(elements):
                other = elements[i+count]
                if _translation(elements[i+count-1], other) != delta:
                    break
                count += 1
        candidate = deepcopy(first)
        if count > 1:
            candidate['repeat'] = dict(count=count, offset=delta)
            if _size([candidate]) >= _size(elements[i:i+count]):
                count = 1
                candidate = deepcopy(first)
        result.append(candidate)
        i += count
    return result
