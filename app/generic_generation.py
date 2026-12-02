"""Prepare a generic owned request without dispatching a model POST.

The existing PRIVATE binding remains responsible for evidence and approval.
An explicit Studio execution action creates only the request-bound verifier
input already used by the V11 path; this module never reuses a prior value.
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
from app.generic_run_import import read_generic_json_object

MAX_BOUNDS = dict(width=128, height=96, depth=128)
MODEL = 'qwen3:14b'
ENDPOINT = 'http://127.0.0.1:11435/v1/chat/completions'
SHA = re.compile(r'[a-f0-9]{64}\Z')
HEAD = re.compile(r'[a-f0-9]{40}\Z')
PRIVATE_APPROVAL_ENV = 'MAB_R125_STUDIO_NEW_APPROVAL'


def generic_studio_approval(request):
    """Bind an explicit Studio execution action to this exact request."""
    if (not isinstance(request, dict) or
            request.get('schema') != 'mab-generic-review-request-v1' or
            request.get('purpose') != 'GENERIC_B143_REVIEW' or
            request.get('mode') not in ('creation', 'revision') or
            request.get('model') != MODEL or request.get('endpoint') != ENDPOINT or
            request.get('maxOutputTokens') != 4096 or
            type(request.get('modelPostCount')) is not int or request['modelPostCount'] != 0 or
            not isinstance(request.get('headSha'), str) or not HEAD.fullmatch(request['headSha']) or
            not isinstance(request.get('requestSha256'), str) or not SHA.fullmatch(request['requestSha256']) or
            not isinstance(request.get('briefSha256'), str) or not SHA.fullmatch(request['briefSha256'])):
        raise ValueError('GENERIC_STUDIO_APPROVAL_REQUEST_MISMATCH')
    if request['mode'] == 'revision' and any(
            not isinstance(request.get(key), str) or not SHA.fullmatch(request[key])
            for key in ('previousSourceSha256', 'previousGeometrySha256')):
        raise ValueError('GENERIC_STUDIO_APPROVAL_REVISION_MISMATCH')
    return (f'APPROVE ONE R125 QWEN3:14B STUDIO NEW POST '
            f"{request['requestSha256']} ON HEAD {request['headSha']}")


def _preparation_environment(environ):
    """Do not carry an approval from an earlier request into preparation."""
    env = dict(environ)
    for key in tuple(env):
        if isinstance(key, str) and key.upper() == PRIVATE_APPROVAL_ENV:
            env.pop(key, None)
    return env


def generic_studio_approval_environment(environ, request):
    """Create an ephemeral child environment after the explicit UI action."""
    env = _preparation_environment(environ)
    env[PRIVATE_APPROVAL_ENV] = generic_studio_approval(request)
    return env


def _has_exact_private_approval(environ, request):
    values = [value for key, value in environ.items()
              if isinstance(key, str) and key.upper() == PRIVATE_APPROVAL_ENV]
    return values == [generic_studio_approval(request)]


def normalize_xyz(x, y, z):
    values = {}
    for axis, value in zip(MAX_BOUNDS, (x, y, z)):
        if type(value) is int:
            number = value
        elif isinstance(value, str) and re.fullmatch(r'[0-9]{1,16}', value.strip()):
            number = int(value.strip())
        else:
            raise ValueError('XYZ must be integers')
        if not 8 <= number <= 9007199254740991:
            raise ValueError('XYZ must be 8..9007199254740991')
        values[axis] = number
    return values


def validate_generic_brief(prompt):
    if not isinstance(prompt, str) or '\x00' in prompt:
        raise ValueError('生成指示に使用できない文字が含まれています')
    try:
        length = len(prompt.encode('utf-16-le')) // 2
    except UnicodeError as exc:
        raise ValueError('生成指示の文字コードが不正です') from exc
    if not 8 <= length <= 8000 or not prompt.strip():
        raise ValueError('生成指示は追加制約を含めて8〜8000 UTF-16文字に収めてください')
    return prompt


def format_generic_brief(instruction, *, revision=False):
    """Allow a short Japanese request without inventing any design requirements."""
    if not isinstance(instruction, str) or not instruction.strip():
        raise ValueError('作りたい作品または修正指示を入力してください')
    prompt = instruction.strip()
    if '\x00' in prompt:
        raise ValueError('生成指示に使用できない文字が含まれています')
    try:
        length = len(prompt.encode('utf-16-le')) // 2
    except UnicodeError as exc:
        raise ValueError('生成指示の文字コードが不正です') from exc
    if length < 8:
        prompt = ('現在の作品への修正指示：' if revision else '作りたい作品：') + prompt
    return validate_generic_brief(prompt)


def build_args(prompt, model, bounds, out_dir, *, previous_source=None):
    validate_generic_brief(prompt)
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
    if any(type(value) is not int for value in prepared['effectiveBoundsLimit'].values()):
        raise ValueError('Generic preparation XYZ must be integers')
    for key in ('requestSha256', 'resourceEvidenceSha256'):
        if not isinstance(prepared.get(key), str) or not SHA.fullmatch(prepared[key]):
            raise ValueError('Generic preparation SHA invalid: ' + key)
    tokens = prepared.get('inputTokenUpperBound')
    if type(tokens) is not int or not 0 < tokens <= 12288:
        raise ValueError('Generic token evidence invalid')
    if not isinstance(prepared.get('outDir'), str) or Path(prepared['outDir']).resolve() != out_dir.resolve():
        raise ValueError('Generic output directory mismatch')
    return prepared


def _runtime_environment(environ):
    env = dict(environ)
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
    # Same direct executables and shared-lock checkout as the existing owner.
    # Do not substitute the architecture PRIVATE binding for the generic one.
    local = env.get('LOCALAPPDATA')
    python_value = env.get('MAB_PYTHON_EXE') or (
        str(Path(local) / 'Programs' / 'Python' / 'Python313' / 'python.exe') if local else '')
    shared_values = [env[k] for k in ('MAB_SHAREDLOCK_REPO', 'MAB_STRATA_SHAREDLOCK_REPO')
                     if env.get(k)]
    if not shared_values and local:
        shared_values = [str(Path(local) / 'StrataP' / 'SharedLocks-77214370')]
    if not python_value or not shared_values:
        raise ValueError('Generic Python/shared-lock runtime not configured')
    try:
        python = Path(python_value)
        shared_paths = [Path(value) for value in shared_values]
        if not python.is_absolute() or not all(p.is_absolute() for p in shared_paths):
            raise ValueError('Generic Python/shared-lock paths must be absolute')
        python = python.resolve(strict=True)
        shared_paths = [p.resolve(strict=True) for p in shared_paths]
    except OSError:
        raise ValueError('Generic Python/shared-lock runtime missing') from None
    shared = shared_paths[0]
    if any(p != shared for p in shared_paths):
        raise ValueError('Generic shared-lock configuration conflicts')
    if (not python.is_file() or not shared.is_dir() or
            not (shared / 'research' / 'p_owned_queue_native_owner.py').is_file()):
        raise ValueError('Generic Python/shared-lock runtime missing')
    def git(*args):
        return subprocess.run(['git', '-C', str(repo), *args], check=True,
                              capture_output=True, text=True, timeout=10).stdout.strip()
    if (git('rev-parse', 'HEAD') != head or not git('branch', '--show-current') or
            git('status', '--porcelain=v1', '--untracked-files=normal')):
        raise ValueError('Generic candidate must be on a clean branch and match configured SHA')
    script = repo / 'scripts' / 'r125-local-architecture-plan-owned.mjs'
    if not script.is_file():
        raise ValueError('Generic owned runner missing')
    env.update(MAB_HEAD=head, MAB_V7_PRIVATE_HOST_MODULE=str(binding),
               MAB_OLLAMA_EXE=str(ollama), MAB_PYTHON_EXE=str(python),
               MAB_SHAREDLOCK_REPO=str(shared), MAB_STRATA_SHAREDLOCK_REPO=str(shared))
    return repo, script, head, env


_HOLD_MESSAGES = {
    'GENERIC_PRIVATE_RUNTIME_BINDING_REQUIRED': '汎用実行用PRIVATE接続が設定されていません',
    'GENERIC_BOUNDED_PRIVATE_BINDING_REQUIRED': '汎用実行の資源検証用PRIVATE接続がありません',
    'GENERIC_PRIVATE_APPROVAL_BINDING_REQUIRED': '汎用実行の既存PRIVATE承認検証関数がありません',
    'EXISTING_PROJECT_MODEL_LOCK_BINDING_REQUIRED': '既存の共有モデルロック関数がありません',
    'BOUNDED_PRIVATE_BINDING_REQUIRED': '既存の承認・資源検証接続が不足しています',
    'BOUNDED_PRIVATE_EVIDENCE_HOLD': '資源検証の証拠が不足または不一致です',
    'GENERIC_INPUT_TOKEN_BOUND_INVALID': '入力トークン上限の検証に失敗しました',
    'GENERIC_APPROVAL_DENIED': '今回の正確な要求に対する承認が確認できません',
    'GENERIC_APPROVAL_REQUEST_MISMATCH': '承認した要求と実際の送信内容が一致しません',
    'GENERIC_APPROVAL_VERIFIER_ERROR': '既存の承認検証機構が正常に応答しませんでした',
    'BOUNDED_COMPETING_MODEL_HOLD': '別のローカルモデルが使用中です',
    'BOUNDED_RESOURCE_HOLD': '現在の資源条件では実行できません',
    'BOUNDED_PRE_POST_BUDGET_OR_MONITOR_HOLD': '送信直前の資源または監視条件を満たしません',
    'BOUNDED_FINAL_PRE_POST_HOLD': '最終資源確認に合格しませんでした',
    'PROJECT_MODEL_LOCK_BINDING_REQUIRED': '既存の共有ロック接続がありません',
    'PROJECT_MODEL_LOCK_NOT_ACQUIRED': '共有モデル枠を確保できません',
    'PROJECT_LEASE_LOST': '共有モデル枠の保持を確認できません',
    'PROJECT_LOCK_RELEASE_UNCONFIRMED': '共有モデル枠の解放を確認できません',
    'OWNED_SERVICE_STOP_UNCONFIRMED': '専用モデルサービスの停止を確認できません',
    'PINNED_CLEAN_RESEARCH_HEAD_REQUIRED': '候補のGit HEADまたは作業状態が一致しません',
    'STUDIO_REQUEST_SHA_MISMATCH': '準備時の要求SHAと一致しません',
}

# Only these reviewed B143/compiler codes may add detail to a generic HOLD.
# Never display raw PRIVATE diagnostics or model-authored error text.
_SOURCE_FAILURE_MESSAGES = {
    'B143_BOX_COORD': '箱の原点または寸法がB143の形式に合いません',
    'B143_ELLIPSOID_COORD': '楕円体の中心または半径がB143の形式に合いません',
    'B143_CYLINDER_COORD': '円柱の軸、原点、半径または長さがB143の形式に合いません',
    'B143_TORUS_COORD': 'トーラスの軸、中心または半径がB143の形式に合いません',
    'B143_BEAM_COORD': '梁の端点または厚さがB143の形式に合いません',
    'B143_OUTSIDE_LOCAL_BOUNDS': '形状の占有範囲が指定されたXYZ boundsを越えています',
    'B143_SHELL_TOO_THICK': '形状に対してシェル厚が大きすぎます',
    'B143_MATERIAL': '素材または追加・切除モードがB143の形式に合いません',
    'B143_EMPTY_GEOMETRY': 'コンパイル後に表示できる形状が残りませんでした',
    'B198G_LOCAL_B143_BOUNDS_LIMIT_EXCEEDED': '要求されたXYZ上限を越える形状が含まれています',
}


def generic_hold_message(receipt):
    """Display only known codes, not arbitrary PRIVATE strings or logs."""
    value = receipt if isinstance(receipt, dict) else {}
    reason = value.get('reason')
    known = isinstance(reason, str) and reason in _HOLD_MESSAGES
    message = (_HOLD_MESSAGES[reason] + '（' + reason + '）' if known else
               '既存ownerの診断を確認してください（詳細は非表示）')
    source_code = value.get('sourceFailureCode')
    if (reason == 'ARCHITECTURE_PLAN_RUN_FAILED' and
            isinstance(source_code, str) and source_code in _SOURCE_FAILURE_MESSAGES):
        message = (_SOURCE_FAILURE_MESSAGES[source_code] +
                   '（' + source_code + '）。原回答を確認し、必要なら内容を直して新しい要求として準備してください')
    posts = value.get('modelPostCount')
    count = str(posts) if type(posts) is int and posts in (0, 1) else '不明'
    return f'汎用実行HOLD: {message}。報告POST数: {count}。自動再試行なし。'


def prepare_generic(*, node_exe, prompt, model, bounds, environ=None,
                    previous_design=None, previous_identity=None):
    if (previous_design is None) != (previous_identity is None):
        raise ValueError('Generic revision needs original and identity')
    # Invalid user input must fail before probing the provisioned runtime.
    build_args(prompt, model, bounds, Path('unused-preflight'))
    env = _preparation_environment(os.environ if environ is None else environ)
    repo, script, head, env = _runtime_environment(env)
    out_dir = private_run_parent() / (uuid.uuid4().hex + '-generic')
    if out_dir.exists():
        raise ValueError('Generic output already exists')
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
    try:
        prepared = read_generic_json_object(lines[-1].encode('utf-8')) if lines else None
    except (ValueError, TypeError):
        prepared = None
    if result.returncode or not isinstance(prepared, dict):
        raise ValueError('汎用要求の準備に失敗しました。' + generic_hold_message(prepared))
    prepared = validate_prepared(prepared, prompt=prompt, model=model, bounds=bounds,
                                 out_dir=out_dir, head=head, previous_identity=previous_identity)
    # The source is retained outside the new run directory so the later owned
    # execution can rebuild the exact request. It is not an approval.
    if previous_source is not None:
        prepared['studioPreviousSourcePath'] = str(previous_source)
        prepared['studioPreviousFileSha256'] = hashlib.sha256(raw).hexdigest()
    return prepared


def run_prepared_generic(*, node_exe, prepared, prompt, approved_environ,
                         approved_request_sha, cancel_event=None):
    """Delegate one explicit, externally approved request to the existing owner.

    No approval is issued here. The caller must supply the actual environment
    required by the installed PRIVATE verifier, not a guessed phrase or
    inherited approval from another request. The owner remains authoritative.
    This bridge is deliberately not bound to a GUI button until that contract
    is verified on Windows.
    """
    if not isinstance(prepared, dict) or not isinstance(approved_environ, dict):
        raise ValueError('Generic execution needs prepared request and external approval environment')
    if (not isinstance(approved_request_sha, str) or not SHA.fullmatch(approved_request_sha)
            or approved_request_sha != prepared.get('requestSha256')):
        raise ValueError('Generic execution approval request mismatch')
    if not _has_exact_private_approval(approved_environ, prepared):
        raise ValueError('Generic execution needs a fresh, exact Studio approval')
    if cancel_event is not None and cancel_event.is_set():
        raise ValueError('Generic execution cancelled before owner launch')
    repo, script, head, env = _runtime_environment(approved_environ)
    python = Path(env.get('MAB_PYTHON_EXE', ''))
    if not python.is_absolute() or not python.is_file():
        raise ValueError('Generic owned Python runtime missing')
    parent = private_run_parent().resolve(strict=True)
    out_dir = Path(prepared['outDir'])
    if (not out_dir.is_absolute() or out_dir.parent.resolve() != parent or
            out_dir.exists() or out_dir.is_symlink()):
        raise ValueError('Generic execution needs unused PRIVATE output')
    bounds = prepared['effectiveBoundsLimit']
    previous_source = None
    identity = None
    if prepared.get('mode') == 'revision':
        identity = {k: prepared.get(k) for k in ('previousSourceSha256', 'previousGeometrySha256')}
        previous_source = Path(prepared['studioPreviousSourcePath'])
        if (not previous_source.is_absolute() or previous_source.parent.resolve() != parent or
                previous_source != out_dir.with_name(out_dir.name + '-previous.json') or
                previous_source.is_symlink() or not previous_source.is_file()):
            raise ValueError('Generic execution previous SOURCE path mismatch')
        with previous_source.open('rb') as stream:
            raw = stream.read(1024 * 1024 + 1)
        if (len(raw) > 1024 * 1024 or hashlib.sha256(raw).hexdigest() !=
                prepared.get('studioPreviousFileSha256')):
            raise ValueError('Generic execution previous SOURCE changed')
    validate_prepared(prepared, prompt=prompt, model=MODEL, bounds=bounds,
                      out_dir=out_dir, head=head, previous_identity=identity)
    args = build_args(prompt, MODEL, bounds, out_dir, previous_source=previous_source)
    if cancel_event is not None and cancel_event.is_set():
        raise ValueError('Generic execution cancelled before owner launch')
    # Do not impose a second Python subprocess timeout or kill the owner on
    # cancel after launch. The existing owner must settle its managed lifecycle.
    result = subprocess.run([node_exe, str(script), '--generic-review',
                             approved_request_sha, *args], cwd=str(repo), env=env,
                            capture_output=True, text=True, encoding='utf-8',
                            errors='strict', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        raise ValueError('Generic owner returned no receipt; do not retry')
    receipt = read_generic_json_object(lines[-1].encode('utf-8'))
    if result.returncode or receipt.get('status') != 'SOURCE_READY_REVIEW_ONLY':
        # Return the actual HOLD receipt. Never infer that cleanup succeeded.
        return receipt, None
    expected = dict(schema='r125-studio-owned-result-v1',
                    mode='generic-revision' if identity else 'generic-review',
                    status='SOURCE_READY_REVIEW_ONLY', headSha=head, model=MODEL,
                    requestSha256=approved_request_sha, briefSha256=prepared['briefSha256'],
                    modelPostCount=1, automaticRetries=0, sourceVerified=True,
                    loadedModelObserved=True, unloadConfirmed=True,
                    ownedServiceStopConfirmed=True, monitorStopConfirmed=True,
                    projectLockReleased=True, worldContacts=0, worldWrites=0,
                    constructionApproved=False, executionAllowed=False,
                    artStatus='NOT_REVIEWED', BuildPlan={'operations': []},
                    gates=['BLOCKED'] * 9)
    if identity:
        expected.update(identity)
    if (any(type(receipt.get(k)) is not type(v) or receipt[k] != v for k,v in expected.items())
            or receipt.get('reason') is not None
            or (identity is None and any(k in receipt for k in
                ('previousSourceSha256', 'previousGeometrySha256')))):
        raise ValueError('Generic owner settled receipt mismatch; do not retry')
    receipt_file = out_dir / 'BOUNDED_OWNED_RESULT.json'
    if (Path(receipt.get('runPath', '')).resolve() != out_dir.resolve() or
            out_dir.is_symlink() or receipt_file.is_symlink() or not receipt_file.is_file()):
        raise ValueError('Generic owner persisted receipt missing; do not retry')
    with receipt_file.open('rb') as stream:
        raw = stream.read(300001)
    if len(raw) > 300000:
        raise ValueError('Generic owner persisted receipt mismatch; do not retry')
    persisted = read_generic_json_object(raw)
    # Python's dict equality aliases 1, 1.0 and True. Compare canonical
    # serialized JSON instead; key order and indentation are immaterial here.
    if json.dumps(persisted, sort_keys=True, allow_nan=False) != json.dumps(
            receipt, sort_keys=True, allow_nan=False):
        raise ValueError('Generic owner persisted receipt mismatch; do not retry')
    # Caller still uses read_generic_run for full original/SOURCE/B143 checks.
    return receipt, out_dir
