"""
Camada Win32 nativa via ctypes — consumo mínimo de CPU (<0.2%) e RAM.
Permite leitura instantânea de CPU, RAM, energia/bateria, janela em foco
e ajuste seguro de prioridade/afinidade e working set de processos.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path
from typing import Any

# Constantes Win32 de prioridade de processo
IDLE_PRIORITY_CLASS = 0x00000040
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
NORMAL_PRIORITY_CLASS = 0x00000020
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
HIGH_PRIORITY_CLASS = 0x00000080

PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_SET_QUOTA = 0x0100


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", wintypes.DWORD),
        ("BatteryFullLifeTime", wintypes.DWORD),
    ]


kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
psapi = ctypes.windll.psapi


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _ft_to_int(ft: FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


class NativeCpuTracker:
    def __init__(self) -> None:
        self._prev_idle = 0
        self._prev_kernel = 0
        self._prev_user = 0
        self._initialized = False

    def sample_percent(self) -> float:
        idle = FILETIME()
        kernel = FILETIME()
        user = FILETIME()
        if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return 0.0

        idle_i = _ft_to_int(idle)
        kernel_i = _ft_to_int(kernel)
        user_i = _ft_to_int(user)

        if not self._initialized:
            self._prev_idle = idle_i
            self._prev_kernel = kernel_i
            self._prev_user = user_i
            self._initialized = True
            return 0.0

        d_idle = idle_i - self._prev_idle
        d_kernel = kernel_i - self._prev_kernel
        d_user = user_i - self._prev_user

        self._prev_idle = idle_i
        self._prev_kernel = kernel_i
        self._prev_user = user_i

        total = d_kernel + d_user
        if total <= 0:
            return 0.0
        busy = max(0, total - d_idle)
        return round(min(100.0, (busy / total) * 100.0), 1)


def get_memory_info() -> dict[str, Any]:
    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        return {
            "used_pct": 0.0,
            "total_mb": 0.0,
            "avail_mb": 0.0,
            "used_mb": 0.0,
            "commit_gb": 0.0,
            "commit_limit_gb": 0.0,
        }
    total_mb = mem.ullTotalPhys / (1024 * 1024)
    avail_mb = mem.ullAvailPhys / (1024 * 1024)
    used_mb = total_mb - avail_mb
    commit_limit_gb = mem.ullTotalPageFile / (1024 ** 3)
    commit_used_gb = (mem.ullTotalPageFile - mem.ullAvailPageFile) / (1024 ** 3)
    return {
        "used_pct": round(float(mem.dwMemoryLoad), 1),
        "total_mb": round(total_mb, 1),
        "avail_mb": round(avail_mb, 1),
        "used_mb": round(used_mb, 1),
        "commit_gb": round(commit_used_gb, 2),
        "commit_limit_gb": round(commit_limit_gb, 2),
    }


def get_power_status() -> dict[str, Any]:
    sps = SYSTEM_POWER_STATUS()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
        return {
            "on_ac": True,
            "battery_pct": None,
            "battery_saver": False,
            "life_seconds": None,
        }
    on_ac = sps.ACLineStatus == 1
    pct = None if sps.BatteryLifePercent == 255 else int(sps.BatteryLifePercent)
    life = None if sps.BatteryLifeTime == 0xFFFFFFFF else int(sps.BatteryLifeTime)
    return {
        "on_ac": on_ac,
        "battery_pct": pct,
        "battery_saver": bool(sps.SystemStatusFlag == 1),
        "life_seconds": life,
    }


def get_process_image_name(pid: int) -> str | None:
    if pid <= 4:
        return "System"
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buf_size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_size)):
            return Path(buf.value).name
        return None
    finally:
        kernel32.CloseHandle(handle)


def get_foreground_app() -> dict[str, Any]:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return {"pid": 0, "process_name": "desktop", "window_title": ""}

    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

    title_len = user32.GetWindowTextLengthW(hwnd)
    title = ""
    if title_len > 0:
        buf = ctypes.create_unicode_buffer(min(title_len + 1, 256))
        user32.GetWindowTextW(hwnd, buf, len(buf))
        title = buf.value.strip()

    proc_name = get_process_image_name(pid.value) or f"pid_{pid.value}"
    return {
        "pid": int(pid.value),
        "process_name": proc_name,
        "window_title": title,
    }


def set_process_priority(pid: int, priority_class: int) -> tuple[bool, str]:
    if pid <= 4 or pid == os.getpid():
        return False, "PID protegido"
    handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False, f"Sem permissão para abrir PID {pid} (erro Win32 {kernel32.GetLastError()})"
    try:
        ok = bool(kernel32.SetPriorityClass(handle, priority_class))
        if not ok:
            return False, f"Falha SetPriorityClass (erro Win32 {kernel32.GetLastError()})"
        return True, "Prioridade ajustada"
    finally:
        kernel32.CloseHandle(handle)


def set_process_affinity(pid: int, mask: int) -> tuple[bool, str]:
    if pid <= 4 or pid == os.getpid() or mask <= 0:
        return False, "PID ou máscara inválida"
    handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False, f"Sem permissão para afinidade no PID {pid}"
    try:
        ok = bool(kernel32.SetProcessAffinityMask(handle, ctypes.c_size_t(mask)))
        if not ok:
            return False, f"Falha SetProcessAffinityMask (erro Win32 {kernel32.GetLastError()})"
        return True, f"Afinidade definida para máscara 0x{mask:X}"
    finally:
        kernel32.CloseHandle(handle)


def trim_process_working_set(pid: int) -> tuple[bool, str]:
    """Solicita ao Windows compactar/liberar páginas ociosas de RAM de um processo em segundo plano."""
    if pid <= 4 or pid == os.getpid():
        return False, "PID protegido"
    handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False, "Acesso negado"
    try:
        ok = bool(psapi.EmptyWorkingSet(handle))
        return (True, "Working set otimizado") if ok else (False, "Falha EmptyWorkingSet")
    finally:
        kernel32.CloseHandle(handle)
