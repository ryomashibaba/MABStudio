"""Startup activation of a reviewed compiler, preserving local SOURCE.

A moving research branch is not a release channel. The target must be selected
by the shipped Studio build from its reviewed compiler list. This module never
updates Studio's executable, loads a model, or modifies project data.
"""
from __future__ import annotations

from app.core import V11_ENGINE_SHA, PROJECT_ENGINE_SHAS, StudioError, run_bridge
from app.project_io import read_unapproved_draft

# The bundled reviewed V11 compiler is byte-identical to the generic owner.
# Its activation still requires the existing compatibility and draft checks.
REVIEWED_STARTUP_TARGET = V11_ENGINE_SHA


def startup_engine(manager, history, *, reviewed_target=REVIEWED_STARTUP_TARGET):
    if reviewed_target not in PROJECT_ENGINE_SHAS:
        raise StudioError('起動時更新先は審査済みB143ではありません')
    active = manager.active_sha
    order = tuple(PROJECT_ENGINE_SHAS)
    if manager.active_path and active in order and order.index(active) >= order.index(reviewed_target):
        return 'CURRENT'

    def verify_projects(engine, sha):
        head = history.head()
        if head is not None:
            scene = run_bridge(engine, head['design'])
            if (scene['sourceSha256'] != head['sourceSha256'] or
                    scene['geometrySha256'] != head['geometrySha256']):
                raise StudioError('保存済み作品を再現できないため切替を保留しました')
        head_id = head['revisionId'] if head else None
        head_digest = head['snapshotSha256'] if head else None
        folder = manager.root / 'unapproved-drafts'
        for path in folder.glob('*.json'):
            if path.is_symlink() or not path.is_file():
                continue
            # A damaged package cannot be classified as current or stale.
            # Leave it untouched and avoid a possibly incompatible switch.
            design, metadata = read_unapproved_draft(path)
            if (metadata.get('expectedHead') != head_id or
                    metadata.get('expectedHeadSnapshotSha256') != head_digest):
                continue
            if metadata['engineSha'] != sha:
                raise StudioError('保存済み未承認案のエンジンを維持するため切替を保留しました')
            scene = run_bridge(engine, design)
            if (scene['sourceSha256'] != metadata['sourceSha256'] or
                    scene['geometrySha256'] != metadata['geometrySha256']):
                raise StudioError('保存済み未承認案を再現できないため切替を保留しました')

    if manager.active_path:
        try:
            manager.install(reviewed_target, before_activate=verify_projects)
        except (StudioError, OSError, ValueError, TypeError, KeyError):
            return 'KEPT_CURRENT'
        return 'UPDATED'
    # If the active cache is damaged, prefer an already installed previous
    # compiler rather than overwriting a cache or silently changing SOURCE.
    if active is not None:
        try:
            manager.rollback(before_activate=verify_projects)
        except (StudioError, OSError, ValueError, TypeError, KeyError):
            return 'RECOVERY_HELD'
        return 'ROLLED_BACK'
    manager.install(reviewed_target, before_activate=verify_projects)
    return 'INSTALLED'
