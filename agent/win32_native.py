"""Integração direta com APIs Win32 (ctypes) e execução controlada de comandos Windows."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .config import (
    POWERCFG_PERFBOOSTMODE,
    POWERCFG_PROCTHROTTLEMAX,
    POWERCFG_PROCTHROTTLEMIN,
    POWERCFG_SUB_PROCESSOR,
)

log = logging.getLogger(__name__)

BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
NORMAL_PRIORITY_CLASS = 0x00000020
ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000

PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_SET_QUOTA = 0x0100
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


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
    except (AttributeError, OSError):
        return False


def hidden_subprocess_flags(extra_flags: int = 0) -> int:
    """Retorna creationflags com CREATE_NO_WINDOW no Windows para evitar piscar janelas de console."""
    flags = int(extra_flags or 0)
    if os.name != "nt":
        return flags
    return flags | int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def run_command(args: list[str], timeout: int = 10) -> tuple[bool, str, str]:
    """Executa um comando sem shell e devolve (sucesso, stdout, stderr)."""
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=hidden_subprocess_flags(),
        )
        return proc.returncode == 0, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("Falha ao executar %s: %s", args[0] if args else "", exc)
        return False, "", str(exc)


def run_powershell(script: str, timeout: int = 12) -> tuple[bool, str, str]:
    """Roda um bloco PowerShell em UTF-8 sem carregar perfil do usuário."""
    cmd = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        f"[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; {script}",
    ]
    return run_command(cmd, timeout=timeout)


def build_powercfg_commands(
    scheme: str,
    max_ac: int,
    max_dc: int,
    min_ac: int,
    min_dc: int,
    boost_ac: int | None = None,
    boost_dc: int | None = None,
    activate_first: bool = False,
) -> list[list[str]]:
    """Monta a sequência de comandos powercfg para ajustar limites de CPU em AC e bateria."""
    commands: list[list[str]] = []
    if activate_first:
        commands.append(["powercfg", "/setactive", scheme])
    commands.extend(
        [
            ["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(max_ac)],
            ["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMAX, str(max_dc)],
            ["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(min_ac)],
            ["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PROCTHROTTLEMIN, str(min_dc)],
        ]
    )
    if boost_ac is not None:
        commands.append(["powercfg", "/setacvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, str(boost_ac)])
    if boost_dc is not None:
        commands.append(["powercfg", "/setdcvalueindex", scheme, POWERCFG_SUB_PROCESSOR, POWERCFG_PERFBOOSTMODE, str(boost_dc)])
    commands.append(["powercfg", "/setactive", scheme])
    return commands


def build_lenovo_fan_script(fan_mode: int, cooling_boost: int, silent: bool = False) -> str:
    """Gera comando PowerShell para alterar modo SmartFan/FanCooling na interface WMI Lenovo."""
    err_act = "SilentlyContinue" if silent else "Stop"
    calls = (
        f"Invoke-CimMethod -InputObject $gz -MethodName SetSmartFanMode -Arguments @{{Data={fan_mode}}} -ErrorAction {err_act} | Out-Null; "
        f"Invoke-CimMethod -InputObject $gz -MethodName SetFanCooling -Arguments @{{Data={cooling_boost}}} -ErrorAction {err_act} | Out-Null"
    )
    query = f"$gz = Get-CimInstance -Namespace root\\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction {err_act} | Select-Object -First 1"
    return f"{query}; if ($gz) {{ {calls} }}" if silent else f"{query}; {calls}"


def _ft_to_int(ft: FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


class NativeCpuTracker:
    """Mede uso de CPU pelo delta de GetSystemTimes sem precisar abrir processos."""

    def __init__(self) -> None:
        self._prev_idle = 0
        self._prev_kernel = 0
        self._prev_user = 0
        self._initialized = False

    def sample_percent(self) -> float:
        idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
        if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return 0.0

        idle_i, kernel_i, user_i = _ft_to_int(idle), _ft_to_int(kernel), _ft_to_int(user)
        if not self._initialized:
            self._prev_idle, self._prev_kernel, self._prev_user = idle_i, kernel_i, user_i
            self._initialized = True
            return 0.0

        d_idle = idle_i - self._prev_idle
        d_kernel = kernel_i - self._prev_kernel
        d_user = user_i - self._prev_user
        self._prev_idle, self._prev_kernel, self._prev_user = idle_i, kernel_i, user_i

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
    commit_limit_gb = mem.ullTotalPageFile / (1024 ** 3)
    commit_used_gb = (mem.ullTotalPageFile - mem.ullAvailPageFile) / (1024 ** 3)
    return {
        "used_pct": round(float(mem.dwMemoryLoad), 1),
        "total_mb": round(total_mb, 1),
        "avail_mb": round(avail_mb, 1),
        "used_mb": round(total_mb - avail_mb, 1),
        "commit_gb": round(commit_used_gb, 2),
        "commit_limit_gb": round(commit_limit_gb, 2),
    }


def get_power_status() -> dict[str, Any]:
    sps = SYSTEM_POWER_STATUS()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
        return {"on_ac": True, "battery_pct": None, "battery_saver": False, "life_seconds": None}
    return {
        "on_ac": sps.ACLineStatus == 1,
        "battery_pct": None if sps.BatteryLifePercent == 255 else int(sps.BatteryLifePercent),
        "battery_saver": sps.SystemStatusFlag == 1,
        "life_seconds": None if sps.BatteryLifeTime == 0xFFFFFFFF else int(sps.BatteryLifeTime),
    }


def _get_process_image_name(pid: int) -> str | None:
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

    return {
        "pid": int(pid.value),
        "process_name": _get_process_image_name(pid.value) or f"pid_{pid.value}",
        "window_title": title,
    }


def set_process_priority(pid: int, priority_class: int) -> tuple[bool, str]:
    if pid <= 4 or pid == os.getpid():
        return False, "PID protegido"
    handle = kernel32.OpenProcess(PROCESS_SET_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False, f"Sem permissão para abrir PID {pid} (erro Win32 {kernel32.GetLastError()})"
    try:
        if not kernel32.SetPriorityClass(handle, priority_class):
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
        if not kernel32.SetProcessAffinityMask(handle, ctypes.c_size_t(mask)):
            return False, f"Falha SetProcessAffinityMask (erro Win32 {kernel32.GetLastError()})"
        return True, f"Afinidade definida para 0x{mask:X}"
    finally:
        kernel32.CloseHandle(handle)


def trim_process_working_set(pid: int) -> tuple[bool, str]:
    """Pede ao Windows para liberar páginas ociosas de RAM do processo sem fechá-lo."""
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


def list_processes_for_ram_trim(min_working_set_bytes: int = 25 * 1024 * 1024) -> list[tuple[int, str]]:
    """Enumera processos ativos via Win32 Toolhelp32 (~2ms, sem abrir PowerShell)."""
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []

    results: list[tuple[int, str]] = []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)

    try:
        has_item = bool(kernel32.Process32FirstW(snap, ctypes.byref(entry)))
        while has_item:
            pid = int(entry.th32ProcessID)
            exe_name = str(entry.szExeFile or "").strip()
            if pid > 4 and exe_name:
                handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if handle:
                    try:
                        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                            if int(pmc.WorkingSetSize) >= min_working_set_bytes:
                                results.append((pid, exe_name))
                    finally:
                        kernel32.CloseHandle(handle)
            has_item = bool(kernel32.Process32NextW(snap, ctypes.byref(entry)))
    finally:
        kernel32.CloseHandle(snap)

    return results
