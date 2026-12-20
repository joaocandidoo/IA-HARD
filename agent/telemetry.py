"""
Módulo 1 — Monitoramento em Tempo Real (Telemetria) ultraleve.
Combina Win32 nativo (a cada 3s) com consulta CIM/WMI consolidada (a cada 9s)
para manter consumo do próprio agente abaixo de 0.5% de CPU.
"""

from __future__ import annotations

import json
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import (
    APP_CATEGORIES,
    BATTERY_REPORT_INTERVAL_SEC,
    DATA_DIR,
    DEEP_POLL_INTERVAL_SEC,
    DIAGNOSTICS_PATH,
)
from .win32_native import (
    NativeCpuTracker,
    get_foreground_app,
    get_memory_info,
    get_power_status,
    is_admin,
)


def classify_foreground_process(process_name: str) -> str:
    low = (process_name or "").strip().lower()
    for cat, names in APP_CATEGORIES.items():
        if low in names:
            return cat
    return "general"


class TelemetryCollector:
    def __init__(self) -> None:
        self._cpu_tracker = NativeCpuTracker()
        # Inicializa a primeira leitura de delta de CPU
        self._cpu_tracker.sample_percent()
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
        self._cached_battery_health: dict[str, Any] = self._load_initial_battery_health()
        self._hardware_profile: dict[str, Any] = self._load_hardware_profile()

    def _load_hardware_profile(self) -> dict[str, Any]:
        if DIAGNOSTICS_PATH.exists():
            try:
                return json.loads(DIAGNOSTICS_PATH.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {}

    def _load_initial_battery_health(self) -> dict[str, Any]:
        xml_path = DATA_DIR / "battery_report.xml"
        if xml_path.exists():
            return self._parse_battery_xml(xml_path)
        return self.refresh_battery_health()

    def _parse_battery_xml(self, xml_path: Path) -> dict[str, Any]:
        try:
            root = ET.parse(xml_path).getroot()
            ns = {"b": "http://schemas.microsoft.com/battery/2012"}
            el = root.find(".//b:Batteries/b:Battery", ns)
            if el is None:
                return {"available": False}
            design = int(el.findtext("b:DesignCapacity", default="0", namespaces=ns) or 0)
            full = int(el.findtext("b:FullChargeCapacity", default="0", namespaces=ns) or 0)
            cycles = int(el.findtext("b:CycleCount", default="0", namespaces=ns) or 0)
            health_pct = round((full / design) * 100.0, 2) if design > 0 else None
            return {
                "available": True,
                "id": el.findtext("b:Id", default="", namespaces=ns).strip(),
                "manufacturer": el.findtext("b:Manufacturer", default="", namespaces=ns).strip(),
                "chemistry": el.findtext("b:Chemistry", default="", namespaces=ns).strip(),
                "design_capacity_mwh": design,
                "full_charge_capacity_mwh": full,
                "cycle_count": cycles,
                "health_percent": health_pct,
                "wear_percent": round(100.0 - health_pct, 2) if health_pct is not None else None,
            }
        except Exception:
            return {"available": False}

    def refresh_battery_health(self) -> dict[str, Any]:
        xml_path = DATA_DIR / "battery_report.xml"
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(
                ["powercfg", "/batteryreport", "/xml", "/output", str(xml_path)],
                capture_output=True,
                timeout=12,
                check=False,
            )
            if xml_path.exists():
                self._cached_battery_health = self._parse_battery_xml(xml_path)
                self._last_bat_report_ts = time.monotonic()
        except Exception:
            pass
        return self._cached_battery_health

    def get_hardware_profile(self) -> dict[str, Any]:
        return self._hardware_profile

    def get_battery_health(self) -> dict[str, Any]:
        return self._cached_battery_health

    def _poll_deep_cim(self) -> None:
        ps = r"""
        $out = [ordered]@{}

        # Temperatura: tenta Lenovo GameZone (se Admin), depois ACPI, depois PerfThermalZone
        $tempC = $null
        $tempSrc = "unavailable"
        $throttle = 0
        $passive = 100
        $fanRpm = $null
        $lenovoMode = $null
        $lenovoCool = $null

        try {
            $gz = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop | Select-Object -First 1
            if ($gz) {
                try {
                    $rTemp = Invoke-CimMethod -InputObject $gz -MethodName GetCPUTemp -ErrorAction Stop
                    if ($rTemp.Data -and $rTemp.Data -gt 10 -and $rTemp.Data -lt 120) {
                        $tempC = [double]$rTemp.Data
                        $tempSrc = "Lenovo_GameZone_CPU"
                    }
                } catch {}
                try {
                    $rFan = Invoke-CimMethod -InputObject $gz -MethodName GetFan1Speed -ErrorAction Stop
                    if ($null -ne $rFan.Data) { $fanRpm = [int]$rFan.Data }
                } catch {}
                try {
                    $rMode = Invoke-CimMethod -InputObject $gz -MethodName GetSmartFanMode -ErrorAction Stop
                    if ($null -ne $rMode.Data) { $lenovoMode = [int]$rMode.Data }
                } catch {}
                try {
                    $rCool = Invoke-CimMethod -InputObject $gz -MethodName GetFanCoolingStatus -ErrorAction Stop
                    if ($null -ne $rCool.Data) { $lenovoCool = [int]$rCool.Data }
                } catch {}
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
                    $tempC = $acpiPerfC
                    $tempSrc = "ACPI_ThermalZone (" + $best.Name + ")"
                }
            }
        } catch {}

        if ($null -eq $tempC) {
            try {
                $atz = @(Get-CimInstance -Namespace root\WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop)
                if ($atz.Count -gt 0) {
                    $maxT = ($atz | Measure-Object -Property CurrentTemperature -Maximum).Maximum
                    $tempC = [math]::Round(($maxT / 10.0) - 273.15, 1)
                    $tempSrc = "MSAcpi_ThermalZone"
                }
            } catch {}
        }

        $out.temp_c = $tempC
        $out.temp_source = $tempSrc
        $out.throttle_reasons = $throttle
        $out.passive_limit_pct = $passive
        $out.fan_rpm = $fanRpm
        $out.lenovo_fan_mode = $lenovoMode
        $out.lenovo_cooling_on = $lenovoCool

        try {
            $cpu = Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'" -ErrorAction Stop | Select-Object -First 1
            $out.cpu_perf_pct = [math]::Round([double]$cpu.PercentProcessorPerformance, 1)
            $out.cpu_freq_mhz = [math]::Round([double]$cpu.ProcessorFrequency * ([double]$cpu.PercentProcessorPerformance / 100.0), 0)
            $out.cpu_base_mhz = [double]$cpu.ProcessorFrequency
        } catch {
            $out.cpu_perf_pct = 100.0
            $out.cpu_freq_mhz = 2100.0
        }

        try {
            $gpuSum = (Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -ErrorAction Stop | Measure-Object -Property UtilizationPercentage -Sum).Sum
            $out.gpu_pct = [math]::Min(100.0, [math]::Round([double]$gpuSum, 1))
        } catch {
            $out.gpu_pct = 0.0
        }

        try {
            $d = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'" -ErrorAction Stop | Select-Object -First 1
            $out.disk_pct = [math]::Min(100.0, [math]::Round([double]$d.PercentDiskTime, 1))
            $out.disk_rw_mbps = [math]::Round(([double]$d.DiskReadBytesPersec + [double]$d.DiskWriteBytesPersec) / 1MB, 2)
            $out.disk_queue = [int]$d.CurrentDiskQueueLength
        } catch {
            $out.disk_pct = 0.0
            $out.disk_rw_mbps = 0.0
            $out.disk_queue = 0
        }

        try {
            $ld = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'" -ErrorAction Stop | Select-Object -First 1
            $out.disk_total_gb = [math]::Round($ld.Size / 1GB, 1)
            $out.disk_free_gb = [math]::Round($ld.FreeSpace / 1GB, 1)
        } catch {}

        # Top processos por CPU% + RAM (via PerfFormattedData_PerfProc_Process -> instantâneo)
        try {
            $logicalCpus = [Environment]::ProcessorCount
            $procs = @(Get-CimInstance Win32_PerfFormattedData_PerfProc_Process -ErrorAction Stop |
                Where-Object { $_.IDProcess -gt 4 -and $_.Name -notin @("_Total", "Idle") } |
                ForEach-Object {
                    [PSCustomObject]@{
                        pid = [int]$_.IDProcess
                        name = ($_.Name -replace "#\d+$", "") + ".exe"
                        cpu_pct = [math]::Round([double]$_.PercentProcessorTime / $logicalCpus, 1)
                        ram_mb = [math]::Round([double]$_.WorkingSetPrivate / 1MB, 1)
                    }
                } |
                Sort-Object -Property @{Expression="cpu_pct"; Descending=$true}, @{Expression="ram_mb"; Descending=$true} |
                Select-Object -First 10)
            $out.top_processes = $procs
        } catch {
            $out.top_processes = @()
        }

        $out | ConvertTo-Json -Depth 4 -Compress
        """
        try:
            proc = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    f"[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; {ps}",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=12,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout.strip())
                if isinstance(data, dict):
                    self._cached_deep.update(data)
                    self._last_deep_ts = time.monotonic()
        except Exception:
            pass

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
        fg_cat = classify_foreground_process(fg["process_name"])

        temp_c = self._cached_deep.get("temp_c")
        temp_source = self._cached_deep.get("temp_source", "unavailable")
        cpu_perf_pct = float(self._cached_deep.get("cpu_perf_pct") or 100.0)
        cpu_freq_mhz = float(self._cached_deep.get("cpu_freq_mhz") or 2100.0)

        # Estima potência térmica relativa (Watts estimados para i5-13420H: ~4W idle, ~45W TDP nominal)
        # Marcado explicitamente como estimativa quando não há sensor RAPL/LHM direto
        load_factor = max(0.0, min(1.0, (cpu_pct / 100.0) * (cpu_perf_pct / 100.0)))
        est_power_w = round(4.5 + (load_factor * 38.5) + (float(self._cached_deep.get("gpu_pct") or 0.0) / 100.0 * 7.0), 1)

        sample = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "is_admin": self._is_admin,
            "temp_c": temp_c,
            "temp_source": temp_source,
            "throttle_reasons": int(self._cached_deep.get("throttle_reasons") or 0),
            "passive_limit_pct": int(self._cached_deep.get("passive_limit_pct") or 100),
            "cpu_pct": cpu_pct,
            "cpu_perf_pct": cpu_perf_pct,
            "cpu_freq_mhz": cpu_freq_mhz,
            "turbo_active": cpu_perf_pct > 102.0,
            "est_package_power_w": est_power_w,
            "gpu_pct": float(self._cached_deep.get("gpu_pct") or 0.0),
            "ram_used_pct": mem["used_pct"],
            "ram_total_mb": mem["total_mb"],
            "ram_avail_mb": mem["avail_mb"],
            "ram_used_mb": mem["used_mb"],
            "ram_commit_gb": mem["commit_gb"],
            "ram_commit_limit_gb": mem["commit_limit_gb"],
            "disk_pct": float(self._cached_deep.get("disk_pct") or 0.0),
            "disk_rw_mbps": float(self._cached_deep.get("disk_rw_mbps") or 0.0),
            "disk_queue": int(self._cached_deep.get("disk_queue") or 0),
            "disk_free_gb": self._cached_deep.get("disk_free_gb"),
            "disk_total_gb": self._cached_deep.get("disk_total_gb"),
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
            "fg_category": fg_cat,
            "active_profile": active_profile,
            "failsafe_active": failsafe_active,
            "top_processes": self._cached_deep.get("top_processes") or [],
        }
        return sample
