"""Coleta de telemetria em duas cadências: Win32 rápido (3s) e CIM/WMI consolidado (9s)."""

from __future__ import annotations

import json
import logging
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .config import (
    APP_CATEGORIES,
    BATTERY_REPORT_INTERVAL_SEC,
    DATA_DIR,
    DEEP_POLL_INTERVAL_SEC,
    DIAGNOSTICS_PATH,
    PROTECTED_PROCESSES,
)
from .storage import utc_now_iso
from .win32_native import (
    NativeCpuTracker,
    get_foreground_app,
    get_memory_info,
    get_power_status,
    is_admin,
    run_command,
    run_powershell,
)

log = logging.getLogger(__name__)

_DEEP_CIM_PS = r"""
$out = [ordered]@{}
$tempC = $null; $tempSrc = "unavailable"; $throttle = 0; $passive = 100
$fanRpm = $null; $lenovoMode = $null; $lenovoCool = $null

try {
    $gz = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop | Select-Object -First 1
    if ($gz) {
        try {
            $rTemp = Invoke-CimMethod -InputObject $gz -MethodName GetCPUTemp -ErrorAction Stop
            if ($rTemp.Data -and $rTemp.Data -gt 10 -and $rTemp.Data -lt 120) {
                $tempC = [double]$rTemp.Data; $tempSrc = "Lenovo_GameZone_CPU"
            }
        } catch {}
        try { $rFan = Invoke-CimMethod -InputObject $gz -MethodName GetFan1Speed -ErrorAction Stop; if ($null -ne $rFan.Data) { $fanRpm = [int]$rFan.Data } } catch {}
        try { $rMode = Invoke-CimMethod -InputObject $gz -MethodName GetSmartFanMode -ErrorAction Stop; if ($null -ne $rMode.Data) { $lenovoMode = [int]$rMode.Data } } catch {}
        try { $rCool = Invoke-CimMethod -InputObject $gz -MethodName GetFanCoolingStatus -ErrorAction Stop; if ($null -ne $rCool.Data) { $lenovoCool = [int]$rCool.Data } } catch {}
    }
} catch {}

try {
    $ptz = @(Get-CimInstance Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop)
    if ($ptz.Count -gt 0) {
        $best = $ptz | Sort-Object HighPrecisionTemperature -Descending | Select-Object -First 1
        $acpiPerfC = if ($best.HighPrecisionTemperature) { [math]::Round(($best.HighPrecisionTemperature / 10.0) - 273.15, 1) } else { [math]::Round($best.Temperature - 273.15, 1) }
        $throttle = [int]$best.ThrottleReasons
        $passive = [int]$best.PercentPassiveLimit
        if ($null -eq $tempC -and $acpiPerfC -gt 5 -and $acpiPerfC -lt 125) {
            $tempC = $acpiPerfC; $tempSrc = "ACPI_ThermalZone (" + $best.Name + ")"
        }
    }
} catch {}

if ($null -eq $tempC) {
    try {
        $atz = @(Get-CimInstance -Namespace root\WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop)
        if ($atz.Count -gt 0) {
            $maxT = ($atz | Measure-Object -Property CurrentTemperature -Maximum).Maximum
            $tempC = [math]::Round(($maxT / 10.0) - 273.15, 1); $tempSrc = "MSAcpi_ThermalZone"
        }
    } catch {}
}

$out.temp_c = $tempC; $out.temp_source = $tempSrc; $out.throttle_reasons = $throttle
$out.passive_limit_pct = $passive; $out.fan_rpm = $fanRpm
$out.lenovo_fan_mode = $lenovoMode; $out.lenovo_cooling_on = $lenovoCool

try {
    $cpu = Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'" -ErrorAction Stop | Select-Object -First 1
    $out.cpu_perf_pct = [math]::Round([double]$cpu.PercentProcessorPerformance, 1)
    $out.cpu_freq_mhz = [math]::Round([double]$cpu.ProcessorFrequency * ([double]$cpu.PercentProcessorPerformance / 100.0), 0)
    $out.cpu_base_mhz = [double]$cpu.ProcessorFrequency
} catch { $out.cpu_perf_pct = 100.0; $out.cpu_freq_mhz = 2100.0 }

try {
    $gpuSum = (Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -ErrorAction Stop | Measure-Object -Property UtilizationPercentage -Sum).Sum
    $out.gpu_pct = [math]::Min(100.0, [math]::Round([double]$gpuSum, 1))
} catch { $out.gpu_pct = 0.0 }

try {
    $d = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'" -ErrorAction Stop | Select-Object -First 1
    $out.disk_pct = [math]::Min(100.0, [math]::Round([double]$d.PercentDiskTime, 1))
    $out.disk_rw_mbps = [math]::Round(([double]$d.DiskReadBytesPersec + [double]$d.DiskWriteBytesPersec) / 1MB, 2)
    $out.disk_queue = [int]$d.CurrentDiskQueueLength
} catch { $out.disk_pct = 0.0; $out.disk_rw_mbps = 0.0; $out.disk_queue = 0 }

try {
    $ld = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'" -ErrorAction Stop | Select-Object -First 1
    $out.disk_total_gb = [math]::Round($ld.Size / 1GB, 1)
    $out.disk_free_gb = [math]::Round($ld.FreeSpace / 1GB, 1)
} catch {}

try {
    $logicalCpus = [Environment]::ProcessorCount
    $gpMap = @{}
    Get-Process -ErrorAction SilentlyContinue | ForEach-Object {
        $gpMap[[int]$_.Id] = $_
    }
    $procs = @(Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -ErrorAction Stop |
        Where-Object { $_.IDProcess -gt 4 -and $_.Name -notin @("_Total", "Idle", "Memory Compression", "Registry", "System") } |
        ForEach-Object {
            $pidVal = [int]$_.IDProcess
            $gp = $gpMap[$pidVal]
            $resp = if ($null -ne $gp -and $null -ne $gp.Responding) { [bool]$gp.Responding } else { $true }
            $wTitle = if ($null -ne $gp -and $gp.MainWindowTitle) { [string]$gp.MainWindowTitle } else { "" }
            if ($wTitle.Length -gt 64) { $wTitle = $wTitle.Substring(0, 64) }
            [PSCustomObject]@{
                pid = $pidVal
                name = ($_.Name -replace "#\d+$", "") + ".exe"
                cpu_pct = [math]::Round([double]$_.PercentProcessorTime / $logicalCpus, 1)
                ram_mb = [math]::Round([double]$_.WorkingSetPrivate / 1MB, 1)
                responding = $resp
                window_title = $wTitle
            }
        } |
        Sort-Object -Property @{Expression="cpu_pct"; Descending=$true}, @{Expression="ram_mb"; Descending=$true} |
        Select-Object -First 12)
    $out.top_processes = $procs
} catch { $out.top_processes = @() }

$out | ConvertTo-Json -Depth 4 -Compress
"""


def parse_battery_xml(xml_path: Path) -> list[dict[str, Any]]:
    """Extrai dados de capacidade e ciclos das baterias do XML gerado pelo powercfg."""
    root = ET.parse(xml_path).getroot()
    ns = {"b": "http://schemas.microsoft.com/battery/2012"}
    batteries: list[dict[str, Any]] = []
    for el in root.findall(".//b:Batteries/b:Battery", ns):
        design = int(el.findtext("b:DesignCapacity", default="0", namespaces=ns) or 0)
        full = int(el.findtext("b:FullChargeCapacity", default="0", namespaces=ns) or 0)
        cycles = int(el.findtext("b:CycleCount", default="0", namespaces=ns) or 0)
        health_pct = round((full / design) * 100.0, 2) if design > 0 else None
        batteries.append(
            {
                "id": el.findtext("b:Id", default="", namespaces=ns).strip(),
                "manufacturer": el.findtext("b:Manufacturer", default="", namespaces=ns).strip(),
                "chemistry": el.findtext("b:Chemistry", default="", namespaces=ns).strip(),
                "design_capacity_mwh": design,
                "full_charge_capacity_mwh": full,
                "cycle_count": cycles,
                "health_percent": health_pct,
                "wear_percent": round(100.0 - health_pct, 2) if health_pct is not None else None,
            }
        )
    return batteries


def classify_foreground_process(process_name: str) -> str:
    low = (process_name or "").strip().lower()
    for cat, names in APP_CATEGORIES.items():
        if low in names:
            return cat
    return "general"


class TelemetryCollector:
    def __init__(self) -> None:
        self._cpu_tracker = NativeCpuTracker()
        self._cpu_tracker.sample_percent()  # referência inicial para o próximo delta
        self._is_admin = is_admin()
        self._last_deep_ts = 0.0
        self._last_bat_report_ts = 0.0
        self._cached_deep: dict[str, Any] = {
            "temp_c": None,
            "temp_source": "pending",
            "throttle_reasons": 0,
            "passive_limit_pct": 100,
            "cpu_perf_pct": 100.0,
            "cpu_freq_mhz": 2100.0,
            "gpu_pct": 0.0,
            "disk_pct": 0.0,
            "disk_rw_mbps": 0.0,
            "disk_queue": 0,
            "fan_rpm": None,
            "lenovo_fan_mode": None,
            "lenovo_cooling_on": None,
            "top_processes": [],
            "disk_free_gb": None,
            "disk_total_gb": None,
        }
        self._cached_battery_health = self._load_initial_battery_health()
        self._hardware_profile = self._load_hardware_profile()

    def _load_hardware_profile(self) -> dict[str, Any]:
        if not DIAGNOSTICS_PATH.exists():
            return {}
        try:
            return json.loads(DIAGNOSTICS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("Falha ao ler diagnóstico salvo: %s", exc)
            return {}

    def _load_initial_battery_health(self) -> dict[str, Any]:
        xml_path = DATA_DIR / "battery_report.xml"
        if xml_path.exists():
            return self._parse_battery_xml(xml_path)
        return self.refresh_battery_health()

    def _parse_battery_xml(self, xml_path: Path) -> dict[str, Any]:
        try:
            batteries = parse_battery_xml(xml_path)
            if not batteries:
                return {"available": False}
            return {"available": True, **batteries[0]}
        except (OSError, ET.ParseError, ValueError) as exc:
            log.warning("Erro ao interpretar battery_report.xml: %s", exc)
            return {"available": False}

    def refresh_battery_health(self) -> dict[str, Any]:
        xml_path = DATA_DIR / "battery_report.xml"
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        run_command(["powercfg", "/batteryreport", "/xml", "/output", str(xml_path)], timeout=12)
        if xml_path.exists():
            self._cached_battery_health = self._parse_battery_xml(xml_path)
            self._last_bat_report_ts = time.monotonic()
        return self._cached_battery_health

    def get_hardware_profile(self) -> dict[str, Any]:
        return self._hardware_profile

    def _poll_deep_cim(self) -> None:
        ok, stdout, err = run_powershell(_DEEP_CIM_PS, timeout=12)
        if not ok or not stdout:
            if err:
                log.debug("Coleta CIM falhou: %s", err)
            return
        try:
            data = json.loads(stdout)
            if isinstance(data, dict):
                self._cached_deep.update(data)
                self._last_deep_ts = time.monotonic()
        except json.JSONDecodeError as exc:
            log.warning("JSON inválido retornado pela coleta CIM: %s", exc)

    def collect(self, active_profile: str = "balanced", failsafe_active: bool = False, force_deep: bool = False) -> dict[str, Any]:
        now_mono = time.monotonic()
        if force_deep or (now_mono - self._last_deep_ts) >= DEEP_POLL_INTERVAL_SEC:
            self._poll_deep_cim()
        if (now_mono - self._last_bat_report_ts) >= BATTERY_REPORT_INTERVAL_SEC:
            self.refresh_battery_health()

        cpu_pct = self._cpu_tracker.sample_percent()
        mem = get_memory_info()
        pwr = get_power_status()
        fg = get_foreground_app()

        cpu_perf_pct = float(self._cached_deep.get("cpu_perf_pct") or 100.0)
        gpu_pct = float(self._cached_deep.get("gpu_pct") or 0.0)

        # Estimativa de consumo quando não há sensor RAPL (base ~4.5W idle + 38.5W CPU + 7W iGPU)
        load_factor = max(0.0, min(1.0, (cpu_pct / 100.0) * (cpu_perf_pct / 100.0)))
        est_power_w = round(4.5 + (load_factor * 38.5) + (gpu_pct / 100.0 * 7.0), 1)

        disk_total_gb = self._cached_deep.get("disk_total_gb")
        disk_free_gb = self._cached_deep.get("disk_free_gb")
        disk_used_gb: float | None = None
        disk_used_pct: float | None = None
        if disk_total_gb is not None and disk_free_gb is not None and float(disk_total_gb) > 0:
            disk_used_gb = round(max(0.0, float(disk_total_gb) - float(disk_free_gb)), 1)
            disk_used_pct = round((disk_used_gb / float(disk_total_gb)) * 100.0, 1)

        raw_procs = self._cached_deep.get("top_processes") or []
        enriched_procs: list[dict[str, Any]] = []
        for p in raw_procs:
            if not isinstance(p, dict):
                continue
            pname = str(p.get("name") or "")
            enriched_procs.append(
                {
                    **p,
                    "responding": bool(p.get("responding", True)),
                    "is_protected": pname.lower() in PROTECTED_PROCESSES or int(p.get("pid") or 0) <= 4,
                }
            )

        return {
            "ts": utc_now_iso(),
            "is_admin": self._is_admin,
            "temp_c": self._cached_deep.get("temp_c"),
            "temp_source": self._cached_deep.get("temp_source", "unavailable"),
            "throttle_reasons": int(self._cached_deep.get("throttle_reasons") or 0),
            "passive_limit_pct": int(self._cached_deep.get("passive_limit_pct") or 100),
            "cpu_pct": cpu_pct,
            "cpu_perf_pct": cpu_perf_pct,
            "cpu_freq_mhz": float(self._cached_deep.get("cpu_freq_mhz") or 2100.0),
            "turbo_active": cpu_perf_pct > 102.0,
            "est_package_power_w": est_power_w,
            "gpu_pct": gpu_pct,
            "ram_used_pct": mem["used_pct"],
            "ram_total_mb": mem["total_mb"],
            "ram_avail_mb": mem["avail_mb"],
            "ram_used_mb": mem["used_mb"],
            "ram_commit_gb": mem["commit_gb"],
            "ram_commit_limit_gb": mem["commit_limit_gb"],
            "disk_pct": float(self._cached_deep.get("disk_pct") or 0.0),
            "disk_rw_mbps": float(self._cached_deep.get("disk_rw_mbps") or 0.0),
            "disk_queue": int(self._cached_deep.get("disk_queue") or 0),
            "disk_free_gb": disk_free_gb,
            "disk_total_gb": disk_total_gb,
            "disk_used_gb": disk_used_gb,
            "disk_used_pct": disk_used_pct,
            "fan_rpm": self._cached_deep.get("fan_rpm"),
            "lenovo_fan_mode": self._cached_deep.get("lenovo_fan_mode"),
            "lenovo_cooling_on": self._cached_deep.get("lenovo_cooling_on"),
            "battery_pct": pwr["battery_pct"],
            "on_ac": pwr["on_ac"],
            "battery_saver": pwr["battery_saver"],
            "battery_health": self._cached_battery_health,
            "fg_pid": fg["pid"],
            "fg_process": fg["process_name"],
            "fg_window": fg["window_title"],
            "fg_category": classify_foreground_process(fg["process_name"]),
            "active_profile": active_profile,
            "failsafe_active": failsafe_active,
            "top_processes": enriched_procs,
        }
