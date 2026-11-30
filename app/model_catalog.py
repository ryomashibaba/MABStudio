"""Read-only model catalog display; file size is not a RAM/VRAM estimate."""
from __future__ import annotations

from app.core import StudioError, _local_model_json, llm_models


def _name(value):
    return isinstance(value, str) and 0 < len(value) <= 180 and value.strip() == value and not any(ord(c) < 32 for c in value)


def _short(value):
    return value if isinstance(value, str) and 0 < len(value) <= 40 and value.isprintable() else None


def parse_ollama_catalog(payload):
    rows = payload.get('models') if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise StudioError('Ollamaのモデル一覧形式が不正です')
    catalog = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        name = item.get('name') or item.get('model')
        if not _name(name):
            continue
        details = item.get('details')
        details = details if isinstance(details, dict) else {}
        size = item.get('size')
        entry = dict(sizeBytes=size if type(size) is int and size > 0 else None,
                     parameters=_short(details.get('parameter_size')),
                     quantization=_short(details.get('quantization_level')))
        # A duplicate name with conflicting metadata is not reliable.
        if name in catalog and catalog[name] != entry:
            catalog[name] = dict(sizeBytes=None, parameters=None, quantization=None)
        else:
            catalog.setdefault(name, entry)
    return catalog


def read_model_catalog(provider):
    if provider == 'Ollama':
        return parse_ollama_catalog(_local_model_json('/api/tags', provider=provider, timeout=5))
    if provider == 'LM Studio':
        # Keep the existing compatible listing; do not treat the catalog
        # as loaded-model evidence or invent missing memory metadata.
        return {name: {} for name in llm_models(provider) if _name(name)}
    raise StudioError('ローカルAIの種類が不正です')


def describe_model(provider, name, catalog):
    if not name:
        return 'モデルを選択してください'
    info = catalog.get(name)
    fields = []
    if info is not None:
        if info.get('parameters'):
            fields.append(info['parameters'])
        if info.get('quantization'):
            fields.append(info['quantization'])
        if info.get('sizeBytes'):
            fields.append(f"ファイル {info['sizeBytes']/10**9:.1f} GB")
    summary = ' / '.join(fields) if fields else 'サイズ・量子化情報なし'
    if provider == 'Ollama' and name == 'qwen3:14b':
        route = '現在の汎用実行候補（実行条件は別途確認）'
    else:
        route = '汎用実行は未対応・未検証'
    return summary + '\n' + route
