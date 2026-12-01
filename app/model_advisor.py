"""Read-only PC observations and installed-model comparisons, not a run gate."""
from __future__ import annotations

import os
import re
import shutil
import subprocess

BASELINE = 'qwen3:14b'
GIB = 1024 ** 3
MIB = 1024 ** 2


def memory_snapshot():
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [('length', wintypes.DWORD), ('load', wintypes.DWORD)] + [
                (name, ctypes.c_ulonglong) for name in ('total', 'available',
                    'total_page', 'available_page', 'total_virtual',
                    'available_virtual', 'extended_virtual')]

        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None, None
        return int(status.total), int(status.available)
    try:
        return (os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE'),
                os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE'))
    except (AttributeError, OSError, ValueError):
        return None, None


def parse_nvidia_memory(text):
    devices = []
    for line in text.splitlines():
        fields = [v.strip() for v in line.split(',')]
        if len(fields) != 3 or not all(re.fullmatch(r'[0-9]{1,8}', v) for v in fields):
            continue
        index, total, free = map(int, fields)
        if not 0 < total or not 0 <= free <= total:
            continue
        devices.append(dict(index=index, totalBytes=total * MIB, freeBytes=free * MIB))
    if len({d['index'] for d in devices}) != len(devices):
        return []
    return sorted(devices, key=lambda d: d['index'])


def inspect_hardware():
    try:
        total, free = memory_snapshot()
    except (AttributeError, OSError, ValueError):
        total, free = None, None
    devices = []
    binary = shutil.which('nvidia-smi')
    if binary:
        try:
            proc = subprocess.run([binary, '--query-gpu=index,memory.total,memory.free',
                '--format=csv,noheader,nounits'], capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=4,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), check=False)
            if proc.returncode == 0:
                devices = parse_nvidia_memory(proc.stdout)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return dict(ramTotal=total, ramFree=free, nvidiaDevices=devices)


def default_installed_model(provider, names):
    """Do not silently choose an unverified model for the owned generic route."""
    return BASELINE if provider == 'Ollama' and BASELINE in names else ''


def compare_models(provider, catalog, hardware):
    """Compare disk bytes with observed memory only; never predict fit or quality."""
    devices = hardware.get('nvidiaDevices') or []
    max_total = max((d['totalBytes'] for d in devices), default=None)
    max_free = max((d['freeBytes'] for d in devices), default=None)
    rows = []
    for name, entry in catalog.items():
        size = entry.get('sizeBytes')
        if type(size) is not int or size <= 0:
            size = None
        baseline = provider == 'Ollama' and name == BASELINE
        if size is None or max_total is None:
            comparison = '比較不可'
        elif size > max_total:
            comparison = 'ファイル容量 > 単体GPU総VRAM'
        elif size > max_free:
            comparison = 'ファイル容量 > 現在の単体GPU空きVRAM'
        else:
            comparison = 'ファイル容量 ≤ 最大空きVRAM（動作未保証）'
        rows.append(dict(name=name, sizeBytes=size, parameters=entry.get('parameters'),
            quantization=entry.get('quantization'), baseline=baseline,
            route='現行実行候補（タグ一致のみ）' if baseline else '汎用実行未対応・品質未測定',
            comparison=comparison))
    return sorted(rows, key=lambda r: (not r['baseline'], r['sizeBytes'] is None,
                                      r['sizeBytes'] or 0, r['name']))


def hardware_text(hardware):
    def fmt(n):
        return f'{n/GIB:.1f} GiB' if type(n) is int and n >= 0 else '不明'
    lines = [f"物理RAM 総量 {fmt(hardware.get('ramTotal'))} / 空き {fmt(hardware.get('ramFree'))}"]
    devices = hardware.get('nvidiaDevices') or []
    for d in devices:
        lines.append(f"NVIDIA GPU {d['index']}: VRAM 総量 {fmt(d['totalBytes'])} / 空き {fmt(d['freeBytes'])}")
    if not devices:
        lines.append('NVIDIA VRAM情報なし（他社GPU・CPU動作の可否は不明）')
    lines.append('モデルファイル容量と必要メモリは別です。KVキャッシュ・実行時領域・CPUオフロード等は未測定。')
    lines.append('Qwen3:14Bを品質比較の基準とし、速度・品質は真正生成で比較します。モデルの自動ロードは行いません。')
    return '\n'.join(lines)
