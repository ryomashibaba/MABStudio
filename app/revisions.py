"""Source-only, append-only project revisions and exact conceptual voxel differences.

No world placement coordinates, Minecraft command generation, or world writes.
Only MAB's compiled scene primitives are compared; this is NOT an execution plan.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
from uuid import uuid4

from app.core import StudioError, atomic_json, json_read, SCHEMA

PROJECT_SCHEMA = 'mab-studio-local-revisions-v1'
HEX64 = re.compile(r'[0-9a-f]{64}\Z')
HEX32 = re.compile(r'[0-9a-f]{32}\Z')
MAX_CELLS = 160000
GENERIC_AUTHORING_MODE = 'generic-owned-review'
_UNCHECKED_HEAD = object()  # Legacy callers do not require an active-head lease.


def _digest(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')).hexdigest()


def _cells(scene: dict) -> dict[tuple[int, int, int], str]:
    if not isinstance(scene, dict) or scene.get('designOnly') is not True or scene.get('readiness') != 'NOT_PREPARED':
        raise StudioError('施工不可のMAB SOURCEモデル以外は扱えません')
    if (scene.get('worldCoordinates') is not None or scene.get('worldContacts') != 0
            or scene.get('BuildPlan', {}).get('operations') != []
            or scene.get('stats', {}).get('constructionApproved') is not False):
        raise StudioError('MABの施工禁止条件が一致しません')
    palette = scene.get('layerNames')
    raw = scene.get('primitives')
    if not isinstance(palette, list) or not palette or len(set(palette)) != len(palette) or not all(isinstance(p, str) for p in palette):
        raise StudioError('MABのマテリアル一覧が不正です')
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_CELLS:
        raise StudioError('MABのセル数が不正です')
    result = {}
    for p in raw:
        if (not isinstance(p, list) or len(p) != 5 or
                not all(type(x) is int for x in p) or not 0 <= p[3] < len(palette)):
            raise StudioError('MABのプリミティブ形式が不正です')
        xyz = tuple(p[:3])
        if xyz in result:
            raise StudioError('MABの重複セルを検出しました')
        result[xyz] = palette[p[3]]
    if scene.get('stats', {}).get('voxels') != len(raw):
        raise StudioError('MABのセル数がレポートと一致しません')
    if not all(isinstance(scene.get(name), str) and HEX64.fullmatch(scene[name]) for name in ('sourceSha256', 'geometrySha256')):
        raise StudioError('SOURCEのダイジェストが不正です')
    return result


def compare_scenes(old: dict, new: dict) -> dict:
    """Return a bounded in-memory design delta. No placement, no world coordinates."""
    previous, current = _cells(old), _cells(new)
    added = []
    removed = []
    replaced = []
    for pos in sorted(previous.keys() | current.keys()):
        before, after = previous.get(pos), current.get(pos)
        if before is None:
            added.append([*pos, after])
        elif after is None:
            removed.append([*pos, before])
        elif before != after:
            replaced.append([*pos, before, after])
    unchanged = len(current) - len(added) - len(replaced)
    assert unchanged >= 0
    return {
        'schema': 'mab-studio-concept-diff-v1',
        'sourceOnly': True, 'worldWriteAllowed': False, 'worldCoordinates': None,
        'oldGeometrySha256': old['geometrySha256'], 'newGeometrySha256': new['geometrySha256'],
        'counts': {'added': len(added), 'removed': len(removed), 'replaced': len(replaced),
                   'unchanged': unchanged},
        'added': added, 'removed': removed, 'replaced': replaced,
    }


def normalize_edit_scope(scope: dict | None) -> dict | None:
    """Validate a small, voxel-aligned editing cube selected in the 3D view."""
    if scope is None:
        return None
    if not isinstance(scope, dict):
        raise StudioError('3D修正範囲の形式が不正です')
    center, radius = scope.get('selected'), scope.get('radius')
    low, high = scope.get('min'), scope.get('max')
    if (not isinstance(center, list) or len(center) != 3
            or any(type(v) is not int or abs(v) > 1_000_000 for v in center)
            or type(radius) is not int or not 0 <= radius <= 8
            or not isinstance(low, list) or len(low) != 3
            or not isinstance(high, list) or len(high) != 3
            or any(type(v) is not int for v in low + high)):
        raise StudioError('3D修正範囲の形式が不正です')
    expected_low = [v-radius for v in center]
    expected_high = [v+radius for v in center]
    if low != expected_low or high != expected_high:
        raise StudioError('3D修正範囲の座標が選択セルと一致しません')
    return {'selected': list(center), 'radius': radius,
            'min': list(low), 'max': list(high)}


def assert_prepared_edit_scope(prepared: dict, current_scope: dict | None) -> None:
    """A prepared revision is valid only for its original 3D selection."""
    if prepared.get('mode') != 'revision':
        return
    if ('studioEditScope' not in prepared or
            normalize_edit_scope(prepared['studioEditScope']) != normalize_edit_scope(current_scope)):
        raise StudioError('要求準備時から3D修正範囲が変わりました。元の範囲に戻すか、要求を準備し直してください。')


def assert_changes_within_scope(old: dict, new: dict,
                                scope: dict | None) -> dict:
    """Reject a draft if any B143 cell outside the selected cube changed."""
    checked_scope = normalize_edit_scope(scope)
    delta = compare_scenes(old, new)
    if checked_scope is None:
        return delta
    low, high = checked_scope['min'], checked_scope['max']
    changed = delta['added'] + delta['removed'] + delta['replaced']
    outside = [cell[:3] for cell in changed
               if any(cell[axis] < low[axis] or cell[axis] > high[axis]
                      for axis in range(3))]
    if outside:
        sample = ', '.join(str(tuple(point)) for point in outside[:4])
        raise StudioError('選択範囲外のSOURCEセル変更を検出しました。修正案をHOLD: ' + sample)
    return delta


def describe_design_changes(old: dict, new: dict, *, max_items: int = 3) -> str:
    """A small, factual, human-readable review aid for SOURCE-verified drafts.

    This compares the model's design declarations, NOT architectural fitness
    or compiled geometry. `compare_scenes` remains the SOURCE delta authority.
    """
    if not 1 <= max_items <= 20:
        raise ValueError('max_items must be between 1 and 20')
    before = {e['id']: e for e in old['elements']}
    after = {e['id']: e for e in new['elements']}
    notes = []
    names = {'material': '材質', 'origin': '位置', 'size': '大きさ',
             'mode': '追加・切抜', 'shape': '形', 'shell': '厚み'}
    for element_id in sorted(before.keys() | after.keys()):
        # A generated id is untrusted text: cap it before showing in the GUI.
        label = str(element_id).replace('\n', ' ')[:32]
        if element_id not in before:
            notes.append(f'{label}を追加')
        elif element_id not in after:
            notes.append(f'{label}を削除')
        elif before[element_id] != after[element_id]:
            old_part, new_part = before[element_id], after[element_id]
            keys = sorted(k for k in old_part.keys() | new_part.keys()
                          if k != 'id' and old_part.get(k) != new_part.get(k))
            if keys == ['material']:
                material_before = str(old_part.get('material', 'なし'))[:20]
                material_after = str(new_part.get('material', 'なし'))[:20]
                notes.append(f'{label}の材質 {material_before}→{material_after}')
            else:
                changed = '・'.join(names.get(k, str(k)[:16]) for k in keys[:3])
                if len(keys) > 3:
                    changed += 'など'
                notes.append(f'{label}の{changed}を変更')
    if not notes:
        if old.get('bounds') != new.get('bounds'):
            return '作品の範囲を変更（設計要素は同じ）'
        return '設計要素は変更なし（タイトル・説明などの変更を含む場合があります）'
    result = '、'.join(notes[:max_items])
    if len(notes) > max_items:
        result += f'、ほか{len(notes)-max_items}件'
    if old.get('bounds') != new.get('bounds'):
        result += '、作品の範囲も変更'
    return result


def diff_preview_scene(delta: dict, context_scene: dict | None = None) -> dict | None:
    """Visually overlay changes on an optional muted source model, never a BuildPlan."""
    changed = {(p[0],p[1],p[2]):0 for p in delta['added']}
    changed.update({(p[0],p[1],p[2]):1 for p in delta['removed']})
    changed.update({(p[0],p[1],p[2]):2 for p in delta['replaced']})
    if not changed:
        return None
    positions = {}
    if context_scene is not None:
        _cells(context_scene)
        positions.update({tuple(p[:3]):3 for p in context_scene['primitives']})
    positions.update(changed)
    pts = [[*pos,mat,0] for pos,mat in positions.items()]
    cols = list(zip(*(p[:3] for p in pts)))
    return {'primitives': pts, 'bounds': dict(zip(('minX', 'minY', 'minZ'), (min(c) for c in cols))) |
            dict(zip(('maxX', 'maxY', 'maxZ'), (max(c) for c in cols))),
            'previewPalette': ['#42d88b', '#ef6768', '#f8bf54', '#3a5767'],
            'priorityPositions': [list(p) for p in changed],
            'previewLabel': f'未施工の変更候補  +{delta["counts"]["added"]} / -{delta["counts"]["removed"]} / 交換{delta["counts"]["replaced"]}',
            'previewOnly': True}


class RevisionStore:
    """Write-once version snapshots with SHA-256 checked, atomic head pointer.

    A rollback creates a NEW revision. It never deletes history or changes a world.
    """
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.index = self.folder / 'project.json'

    def _read_index(self) -> dict | None:
        info = json_read(self.index)
        if info is None:
            return None
        if (not isinstance(info, dict) or info.get('schema') != PROJECT_SCHEMA
                or not isinstance(info.get('project'), str) or not HEX32.fullmatch(info['project'])
                or not isinstance(info.get('head'), str) or not HEX32.fullmatch(info['head'])):
            raise StudioError('プロジェクトの履歴インデックスが不正です')
        return info

    def read_revision(self, revision_id: str) -> dict:
        if not isinstance(revision_id, str) or not HEX32.fullmatch(revision_id):
            raise StudioError('履歴IDが不正です')
        data = json_read(self.folder / 'revisions' / (revision_id + '.json'))
        if not isinstance(data, dict) or data.get('schema') != PROJECT_SCHEMA or data.get('revisionId') != revision_id:
            raise StudioError('履歴データが存在しないか不正です')
        expected = data.get('snapshotSha256')
        payload = {k: v for k, v in data.items() if k != 'snapshotSha256'}
        if expected != _digest(payload):
            raise StudioError('履歴データの改変を検出しました')
        if not isinstance(data.get('design'), dict) or data['design'].get('schema') != SCHEMA:
            raise StudioError('保存した設計形式が不正です')
        if 'authoringMode' in data and data['authoringMode'] != GENERIC_AUTHORING_MODE:
            raise StudioError('保存した生成経路が不正です')
        _cells(data.get('scene'))
        if data['scene']['sourceSha256'] != data.get('sourceSha256'):
            raise StudioError('保存したSOURCE SHAが一致しません')
        return data

    def head(self) -> dict | None:
        info = self._read_index()
        if info is None:
            return None
        item = self.read_revision(info['head'])
        if item['projectId'] != info['project']:
            raise StudioError('プロジェクト履歴の紐付けが不正です')
        return item

    def list_saved(self, limit: int = 100) -> list[dict]:
        """Browse prior immutable revisions, including older *projects*.

        A new design starts a different project in this legacy store. Earlier
        snapshots remain available but the old UI exposed only the last head.
        This read-only view does not trust directory names or record metadata
        without checking their content SHA and SOURCE safety invariants.
        """
        if type(limit) is not int or not 1 <= limit <= 200:
            raise StudioError('履歴一覧の表示上限が不正です')
        directory = self.folder / 'revisions'
        if not directory.is_dir():
            return []
        paths = [p for p in directory.glob('*.json')
                 if p.is_file() and not p.is_symlink() and HEX32.fullmatch(p.stem)]
        paths.sort(key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)
        current = self._read_index()
        results=[]
        for path in paths[:limit]:
            # A damaged record must not be offered as a selectable candidate.
            # Show other valid projects without changing damaged files.
            try:
                item = self.read_revision(path.stem)
            except (StudioError, OSError, ValueError, TypeError, KeyError):
                continue
            results.append({
                'revisionId': item['revisionId'], 'projectId': item['projectId'],
                'title': item['design']['title'], 'operation': item['operation'],
                'geometrySha256': item['geometrySha256'],
                'isCurrent': bool(current and current.get('head') == item['revisionId']),
            })
        return results

    def open_saved(self, revision_id: str, *, verify=None, expected_head_id: str | None = None) -> dict:
        """Switch local design pointer only after re-compilation by real MAB.

        SOURCE undo / project selection is NOT Minecraft world rollback.
        """
        if verify is None:
            raise StudioError('保存済み設計の再検証が必要です')
        current=self._read_index()
        head_id=current['head'] if current is not None else None
        if head_id != expected_head_id:
            raise StudioError('履歴の更新競合を検出しました')
        target = self.read_revision(revision_id)
        scene = verify(target['design'])
        if (scene['sourceSha256'] != target['sourceSha256'] or
                scene['geometrySha256'] != target['geometrySha256']):
            raise StudioError('旧設計のSOURCEが保存時と一致しないため、切替を中止しました')
        # Retain every immutable revision; only active project/head pointer moves.
        atomic_json(self.index, {'schema': PROJECT_SCHEMA,
                                 'project': target['projectId'], 'head': revision_id})
        return target

    def commit(self, design: dict, scene: dict, *, engine_commit: str,
               operation: str = 'new', previous_id: str | None = None,
               expected_head_id: str | None | object = _UNCHECKED_HEAD,
               authoring_mode: str | None = None) -> dict:
        _cells(scene)
        if not isinstance(design, dict) or design.get('schema') != SCHEMA:
            raise StudioError('設計形式が不正です')
        if not isinstance(engine_commit, str) or not re.fullmatch('[a-f0-9]{40}', engine_commit):
            raise StudioError('エンジンのコミットが不正です')
        if operation not in ('new', 'revision', 'restore'):
            raise StudioError('不正な履歴操作です')
        if authoring_mode not in (None, GENERIC_AUTHORING_MODE):
            raise StudioError('生成経路が不正です')
        old = self.head()
        # An in-flight AI request may finish after another Studio has switched
        # projects. Never silently replace the newer active selection.
        if expected_head_id is not _UNCHECKED_HEAD and (
                (old['revisionId'] if old else None) != expected_head_id):
            raise StudioError('生成中に別のStudioが履歴を更新しました。新しい履歴を保護して保存を中止しました')
        if operation == 'new':
            project_id = uuid4().hex
            parent = None
            prev_scene = None
        else:
            if old is None or old['revisionId'] != previous_id:
                raise StudioError('履歴の更新競合を検出しました')
            project_id = old['projectId']
            parent = old['revisionId']
            prev_scene = old['scene']
            if operation == 'revision' and old.get('authoringMode') == GENERIC_AUTHORING_MODE:
                authoring_mode = GENERIC_AUTHORING_MODE
        delta_counts = None if prev_scene is None else compare_scenes(prev_scene, scene)['counts']
        revision_id = uuid4().hex
        data = dict(schema=PROJECT_SCHEMA, projectId=project_id, revisionId=revision_id,
                    parentId=parent, operation=operation, engineCommit=engine_commit,
                    sourceSha256=scene['sourceSha256'], geometrySha256=scene['geometrySha256'],
                    design=design, scene=scene, diffCounts=delta_counts,
                    constructionApproved=False, worldWrites=0, worldCoordinates=None)
        if authoring_mode is not None:
            data['authoringMode'] = authoring_mode
        data['snapshotSha256'] = _digest(data)
        revisions = self.folder / 'revisions'
        revisions.mkdir(parents=True, exist_ok=True)
        # Immutable snapshots; index is updated only after the snapshot exists.
        dest = revisions / (revision_id + '.json')
        with dest.open('x', encoding='utf-8') as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.write('\n')
            file.flush()
        atomic_json(self.index, {'schema': PROJECT_SCHEMA, 'project': project_id, 'head': revision_id})
        return data

    def restore_previous(self, *, engine_commit: str, verify=None) -> dict:
        current = self.head()
        if current is None or current['parentId'] is None:
            raise StudioError('戻せる前の設計がありません')
        previous = self.read_revision(current['parentId'])
        if previous['projectId'] != current['projectId']:
            raise StudioError('異なるプロジェクトの履歴を復元できません')
        if verify is None:
            raise StudioError('復元時には真正MABでの再検証が必要です')
        scene = verify(previous['design'])
        if (scene['geometrySha256'] != previous['geometrySha256']
                or scene['sourceSha256'] != previous['sourceSha256']):
            raise StudioError('保存時と復元時のMAB出力が一致しません')
        return self.commit(previous['design'], scene, engine_commit=engine_commit,
                           operation='restore', previous_id=current['revisionId'],
                           authoring_mode=previous.get('authoringMode'))
