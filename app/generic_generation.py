"""Prepare a generic owned request without dispatching a model POST.

The existing PRIVATE binding remains responsible for evidence and approval.
This module does not grant, reuse or synthesize execution approval.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

from app.v11_studio_generation import private_run_parent

MAX_BOUNDS = dict(width=128, height=96, depth=128)
MODEL = 'qwen3:14b'
ENDPOINT = 'http://127.0.0.1:11435/v1/chat/completions'
SHA = re.compile(r'[a-f0-9]{64}\Z')
HEAD = re.compile(r'[a-f0-9]{40}\Z')


def normalize_xyz(x, y, z):
    values = {}
    for axis, value in zip(MAX_BOUNDS, (x, y, z)):
        if type(value) is int:
            number = value
        elif isinstance(value, str) and re.fullmatch(r'[0-9]{1,15}', value.strip()):
            number = int(value.strip())
        else:
            raise ValueError('XYZ must be integers')
        if not 8 <= number <= 9007199254740991:
            raise ValueError('XYZ must be at least 8')
        values[axis] = number
    return values


def build_args(prompt, model, bounds, out_dir, *, previous_source=None):
    if not isinstance(prompt, str) or not 8 <= len(prompt.encode('utf-16-le')) // 2 <= 8000:
        raise ValueError('Generic prompt must contain 8..8000 UTF-16 code units')
    if model != MODEL:
        raise ValueError('Current owned generic runner supports qwen3:14b only')
    if set(bounds) != set(MAX_BOUNDS):
        raise ValueError('XYZ axes missing')
    bounds = normalize_xyz(*(bounds[k] for k in MAX_BOUNDS))
    return ['--model', model, '--prompt', prompt, '--out', str(out_dir),
            '--bounds', ','.join(str(bounds[k]) for k in MAX_BOUNDS)] + (
                ['--previous-source', str(previous_source)] if previous_source is not None else [])


def validate_prepared(prepared, *, prompt, model, bounds, out_dir, head,
                      previous_identity=None):
    effective = {key: min(bounds[key], limit) for key, limit in MAX_BOUNDS.items()}
    expected = dict(schema='mab-generic-review-request-v1', mode='creation',
                    purpose='GENERIC_B143_REVIEW', headSha=head, model=model,
                    endpoint=ENDPOINT, maxOutputTokens=4096, modelPostCount=0,
                    briefSha256=hashlib.sha256(prompt.encode('utf-8')).hexdigest(),
                    effectiveBoundsLimit=effective)
    if previous_identity is not None:
        if set(previous_identity) != {'previousSourceSha256', 'previousGeometrySha256'} or any(
                not isinstance(v, str) or not SHA.fullmatch(v) for v in previous_identity.values()):
            raise ValueError('Generic previous identity invalid')
        expected.update(previous_identity, mode='revision')
    elif isinstance(prepared, dict) and any(k in prepared for k in ('previousSourceSha256', 'previousGeometrySha256')):
        raise ValueError('Unexpected generic revision identity')
    if not isinstance(prepared, dict) or any(
            type(prepared.get(k)) is not type(v) or prepared[k] != v
            for k, v in expected.items()):
        raise ValueError('Generic preparation contract mismatch')
    for key in ('requestSha256', 'resourceEvidenceSha256'):
        if not isinstance(prepared.get(key), str) or not SHA.fullmatch(prepared[key]):
            raise ValueError('Generic preparation SHA invalid: ' + key)
    tokens = prepared.get('inputTokenUpperBound')
    if type(tokens) is not int or not 0 < tokens <= 12288:
        raise ValueError('Generic token evidence invalid')
    if not isinstance(prepared.get('outDir'), str) or Path(prepared['outDir']).resolve() != out_dir.resolve():
        raise ValueError('Generic output directory mismatch')
    return prepared


def prepare_generic(*, node_exe, prompt, model, bounds, environ=None,
                    previous_design=None, previous_identity=None):
    if (previous_design is None) != (previous_identity is None):
        raise ValueError('Generic revision needs original and identity')
    env = dict(os.environ if environ is None else environ)
    # Explicit provisioned candidate, not a hardcoded research branch or a
    # silent lookup of the user's dirty development checkout.
    required = ('MAB_GENERIC_REPO', 'MAB_GENERIC_HEAD',
                'MAB_GENERIC_PRIVATE_MODULE', 'MAB_OLLAMA_EXE')
    if any(not env.get(k) for k in required):
        raise ValueError('Generic runtime not configured: ' + ', '.join(required))
    head = env['MAB_GENERIC_HEAD']
    if not HEAD.fullmatch(head):
        raise ValueError('Generic candidate SHA invalid')
    repo = Path(env['MAB_GENERIC_REPO']).resolve(strict=True)
    binding = Path(env['MAB_GENERIC_PRIVATE_MODULE']).resolve(strict=True)
    ollama = Path(env['MAB_OLLAMA_EXE']).resolve(strict=True)
    if not repo.is_dir() or not binding.is_file() or not ollama.is_file() or repo in binding.parents:
        raise ValueError('Generic runtime paths invalid')
    def git(*args):
        return subprocess.run(['git', '-C', str(repo), *args], check=True,
                              capture_output=True, text=True, timeout=10).stdout.strip()
    if git('rev-parse', 'HEAD') != head or git('status', '--porcelain=v1', '--untracked-files=normal'):
        raise ValueError('Generic candidate must be clean and match configured SHA')
    script = repo / 'scripts' / 'r125-local-architecture-plan-owned.mjs'
    if not script.is_file():
        raise ValueError('Generic owned runner missing')
    out_dir = private_run_parent() / (uuid.uuid4().hex + '-generic')
    if out_dir.exists():
        raise ValueError('Generic output already exists')
    env.update(MAB_HEAD=head, MAB_V7_PRIVATE_HOST_MODULE=str(binding),
               MAB_OLLAMA_EXE=str(ollama))
    previous_source = None
    if previous_design is not None:
        raw = json.dumps(previous_design, ensure_ascii=False, allow_nan=False).encode('utf-8')
        if len(raw) > 1024 * 1024:
            raise ValueError('Generic previous SOURCE too large')
        previous_source = out_dir.with_name(out_dir.name + '-previous.json')
    args = build_args(prompt, model, bounds, out_dir, previous_source=previous_source)
    if previous_source is not None:
        with previous_source.open('xb') as stream:
            stream.write(raw)
    result = subprocess.run([node_exe, str(script), '--prepare-generic-review', *args],
                            cwd=str(repo), env=env, capture_output=True, text=True,
                            encoding='utf-8', errors='strict', timeout=45,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if result.returncode or not lines:
        raise ValueError('Generic POST-free preparation failed')
    prepared = json.loads(lines[-1])
    prepared = validate_prepared(prepared, prompt=prompt, model=model, bounds=bounds,
                                 out_dir=out_dir, head=head, previous_identity=previous_identity)
    # The source is retained outside the new run directory so the later owned
    # execution can rebuild the exact request. It is not an approval.
    if previous_source is not None:
        prepared['studioPreviousSourcePath'] = str(previous_source)
    return prepared
