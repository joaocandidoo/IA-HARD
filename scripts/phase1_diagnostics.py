"""
Fase 1 — Módulo de Diagnóstico Automático de Hardware, Sensores e Interfaces de Controle.
Execução 100% somente leitura (read-only): não altera nenhuma configuração do sistema.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def is_admin() -> bool:
    if os.name == "nt":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return os.geteuid() == 0 if hasattr(os, "geteuid") else False


def run_ps(script: str, timeout: int = 20) -> dict[str, Any]:
    """Executa comando PowerShell somente leitura e faz parse JSON quando possível."""
    cmd = [
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-Command",
        f"[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; {script}",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        parsed = None
        if stdout:
            try:
                parsed = json.loads(stdout)
            except json.JSONDecodeError:
                parsed = stdout
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "data": parsed,
            "raw": stdout,
            "error": stderr if stderr else None,
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": -1, "data": None, "raw": "", "error": "timeout"}
    except Exception as exc:
        return {"ok": False, "returncode": -1, "data": None, "raw": "", "error": str(exc)}


def run_cmd(args: list[str], timeout: int = 15) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": proc.stdout.strip(),
            "stderr": proc.stderr.strip(),
        }
    except FileNotFoundError:
        return {"ok": False, "returncode": 127, "stdout": "", "stderr": "not_found"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": "timeout"}
    except Exception as exc:
        return {"ok": False, "returncode": -1, "stdout": "", "stderr": str(exc)}


def collect_system_hardware() -> dict[str, Any]:
    ps = r"""
    $os = Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, BuildNumber, OSArchitecture, TotalVisibleMemorySize, FreePhysicalMemory
    $cs = Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer, Model, SystemFamily, SystemSKUNumber, TotalPhysicalMemory, NumberOfLogicalProcessors, NumberOfProcessors
    $board = Get-CimInstance Win32_BaseBoard | Select-Object Manufacturer, Product, Version
    $bios = Get-CimInstance Win32_BIOS | Select-Object Manufacturer, SMBIOSBIOSVersion, ReleaseDate
    $cpu = @(Get-CimInstance Win32_Processor | Select-Object Name, Manufacturer, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed, CurrentClockSpeed, L2CacheSize, L3CacheSize, SocketDesignation, VirtualizationFirmwareEnabled)
    $gpus = @(Get-CimInstance Win32_VideoController | Select-Object Name, AdapterCompatibility, DriverVersion, AdapterRAM, Status, PNPDeviceID)
    $ramModules = @(Get-CimInstance Win32_PhysicalMemory | Select-Object Manufacturer, PartNumber, Capacity, Speed, ConfiguredClockSpeed, DeviceLocator, SMBIOSMemoryType)
    $disks = @(Get-CimInstance Win32_DiskDrive | Select-Object Model, InterfaceType, MediaType, Size, Status, FirmwareRevision)
    $logical = @(Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | Select-Object DeviceID, VolumeName, Size, FreeSpace)
    $batteries = @(Get-CimInstance Win32_Battery | Select-Object Name, Status, BatteryStatus, EstimatedChargeRemaining, EstimatedRunTime, DesignVoltage)
    [PSCustomObject]@{
        os = $os
        computer = $cs
        baseboard = $board
        bios = $bios
        cpu = $cpu
        gpus = $gpus
        ram_modules = $ramModules
        disks = $disks
        logical_disks = $logical
        batteries = $batteries
    } | ConvertTo-Json -Depth 5 -Compress
    """
    res = run_ps(ps, timeout=20)
    return res["data"] if isinstance(res["data"], dict) else {"error": res.get("error"), "raw": res.get("raw")}


def collect_battery_report(data_dir: Path) -> dict[str, Any]:
    xml_path = data_dir / "battery_report.xml"
    data_dir.mkdir(parents=True, exist_ok=True)
    res = run_cmd(["powercfg", "/batteryreport", "/xml", "/output", str(xml_path)], timeout=15)
    if not xml_path.exists():
        return {"available": False, "error": res.get("stderr") or "battery_report_failed"}

    try:
        root = ET.parse(xml_path).getroot()
        ns = {"b": "http://schemas.microsoft.com/battery/2012"}
        batteries = []
        for el in root.findall(".//b:Batteries/b:Battery", ns):
            design = int(el.findtext("b:DesignCapacity", default="0", namespaces=ns) or 0)
            full = int(el.findtext("b:FullChargeCapacity", default="0", namespaces=ns) or 0)
            cycles = int(el.findtext("b:CycleCount", default="0", namespaces=ns) or 0)
            health_pct = round((full / design) * 100.0, 2) if design > 0 else None
            wear_pct = round(100.0 - health_pct, 2) if health_pct is not None else None
            batteries.append(
                {
                    "id": el.findtext("b:Id", default="", namespaces=ns).strip(),
                    "manufacturer": el.findtext("b:Manufacturer", default="", namespaces=ns).strip(),
                    "chemistry": el.findtext("b:Chemistry", default="", namespaces=ns).strip(),
                    "design_capacity_mwh": design,
                    "full_charge_capacity_mwh": full,
                    "cycle_count": cycles,
                    "health_percent": health_pct,
                    "wear_percent": wear_pct,
                }
            )
        return {"available": True, "batteries": batteries}
    except Exception as exc:
        return {"available": False, "error": str(exc)}


def probe_thermal_and_fan_sensors() -> dict[str, Any]:
    ps = r"""
    $report = [ordered]@{}

    try {
        $tz = @(Get-CimInstance -Namespace root\WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | ForEach-Object {
            [PSCustomObject]@{
                instance = $_.InstanceName
                temp_c = [math]::Round(($_.CurrentTemperature / 10.0) - 273.15, 1)
                critical_c = if ($_.CriticalTripPoint) { [math]::Round(($_.CriticalTripPoint / 10.0) - 273.15, 1) } else { $null }
            }
        })
        $report.acpi_thermal_zones = @{ accessible = $true; count = $tz.Count; zones = $tz }
    } catch {
        $report.acpi_thermal_zones = @{ accessible = $false; error = $_.Exception.Message }
    }

    try {
        $perfTz = @(Get-CimInstance -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop | ForEach-Object {
            [PSCustomObject]@{
                name = $_.Name
                temp_c = if ($_.HighPrecisionTemperature) { [math]::Round(($_.HighPrecisionTemperature / 10.0) - 273.15, 1) } else { [math]::Round($_.Temperature - 273.15, 1) }
                throttle_reasons = $_.ThrottleReasons
                percent_passive_limit = $_.PercentPassiveLimit
            }
        })
        $report.perf_thermal_zones = @{ accessible = $true; count = $perfTz.Count; zones = $perfTz }
    } catch {
        $report.perf_thermal_zones = @{ accessible = $false; error = $_.Exception.Message }
    }

    try {
        $procPerf = @(Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'" -ErrorAction Stop | Select-Object Name, PercentProcessorUtility, PercentProcessorPerformance, ProcessorFrequency, PercentProcessorTime)
        $report.cpu_perf_counters = @{ accessible = $true; sample = $procPerf }
    } catch {
        $report.cpu_perf_counters = @{ accessible = $false; error = $_.Exception.Message }
    }

    try {
        $gpuSum = Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -ErrorAction Stop | Measure-Object -Property UtilizationPercentage -Sum
        $report.gpu_perf_counters = @{ accessible = $true; utilization_percent = [math]::Min(100, [math]::Round($gpuSum.Sum, 1)); engines = $gpuSum.Count }
    } catch {
        $report.gpu_perf_counters = @{ accessible = $false; error = $_.Exception.Message }
    }

    foreach ($ns in @("root\LibreHardwareMonitor", "root\OpenHardwareMonitor")) {
        $key = $ns.Replace("root\", "").ToLower()
        try {
            $sensors = @(Get-CimInstance -Namespace $ns -ClassName Sensor -ErrorAction Stop | Select-Object Name, SensorType, Value, Identifier)
            $report[$key] = @{ accessible = $true; sensor_count = $sensors.Count }
        } catch {
            $report[$key] = @{ accessible = $false; error = $_.Exception.Message }
        }
    }

    # Lenovo WMI GameZone / SmartFan detection
    $lenovo = [ordered]@{ detected = $false; accessible_now = $false; methods = @(); error = $null }
    try {
        $gzClass = Get-CimClass -Namespace root\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop
        $lenovo.detected = $true
        $lenovo.methods = @($gzClass.CimClassMethods.Name | Where-Object { $_ -match "Temp|Fan|Thermal|SmartFan|Power|Cpu|Gpu" })
        try {
            $inst = Get-CimInstance -Namespace root\WMI -ClassName LENOVO_GAMEZONE_DATA -ErrorAction Stop
            $lenovo.accessible_now = [bool]$inst
        } catch {
            $lenovo.error = $_.Exception.Message
        }
    } catch {}
    $report.lenovo_wmi = $lenovo

    $report | ConvertTo-Json -Depth 6 -Compress
    """
    res = run_ps(ps, timeout=20)
    sensors = res["data"] if isinstance(res["data"], dict) else {"error": res.get("error")}

    nvidia_path = shutil.which("nvidia-smi")
    if not nvidia_path and Path(r"C:\Windows\System32\nvidia-smi.exe").exists():
        nvidia_path = r"C:\Windows\System32\nvidia-smi.exe"
    sensors["nvidia_smi"] = {"available": bool(nvidia_path), "path": nvidia_path}
    return sensors


def probe_power_and_controls() -> dict[str, Any]:
    controls: dict[str, Any] = {}
    controls["power_plans_raw"] = run_cmd(["powercfg", "/list"])["stdout"]
    controls["active_scheme"] = run_cmd(["powercfg", "/getactivescheme"])["stdout"]

    proc_q = run_cmd(["powercfg", "/query", "SCHEME_CURRENT", "SUB_PROCESSOR"])
    stdout_low = proc_q["stdout"].lower()
    controls["processor_subgroup_accessible"] = proc_q["ok"]
    controls["processor_knobs_visible"] = {
        "max_processor_state": "bc5038f7-23e0-4960-96da-33abaf5935ec" in stdout_low,
        "min_processor_state": "893dee8e-2bef-41e0-89c6-b55d0929964c" in stdout_low,
        "system_cooling_policy": "94d3a615-a299-4a57-a6a4-6f8113be2477" in stdout_low,
        "perf_boost_mode_turbo": "be337238-0d82-4146-a960-4f3749d470c7" in stdout_low,
        "max_processor_frequency": "75b0ae3f-bce0-45a7-8c89-c9611c25e100" in stdout_low,
    }
    sleep_out = run_cmd(["powercfg", "/a"])["stdout"]
    controls["modern_standby_s0ix"] = "s0" in sleep_out.lower()
    controls["python_executable"] = sys.executable
    controls["python_version"] = platform.python_version()
    return controls


def check_undervolt_and_lock_hints(hw: dict[str, Any]) -> dict[str, Any]:
    ps = r"""
    $dg = $null
    try {
        $dg = Get-CimInstance -ClassName Win32_DeviceGuard -Namespace root\Microsoft\Windows\DeviceGuard -ErrorAction Stop | Select-Object VirtualizationBasedSecurityStatus
    } catch {}
    $hvci = $null
    try {
        $hvci = (Get-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity" -ErrorAction Stop).Enabled
    } catch {}
    [PSCustomObject]@{ device_guard = $dg; hvci_enabled = $hvci } | ConvertTo-Json -Depth 4 -Compress
    """
    res = run_ps(ps, timeout=10)
    sec = res["data"] if isinstance(res["data"], dict) else {}

    cpu_name = ""
    cpu_obj = hw.get("cpu")
    if isinstance(cpu_obj, list) and cpu_obj:
        cpu_name = str(cpu_obj[0].get("Name", ""))
    elif isinstance(cpu_obj, dict):
        cpu_name = str(cpu_obj.get("Name", ""))

    vbs_running = isinstance(sec.get("device_guard"), dict) and sec["device_guard"].get("VirtualizationBasedSecurityStatus") == 2
    hvci_on = sec.get("hvci_enabled") == 1

    cpu_low = cpu_name.lower()
    is_intel_locked_h = ("intel" in cpu_low) and ("13420h" in cpu_low or ("h" in cpu_low.split("-")[-1] and "hx" not in cpu_low))

    undervolt_supported = False
    reasons = []
    if is_intel_locked_h:
        reasons.append(
            f"CPU '{cpu_name}' pertence à família Intel Core H (não-HX) com bloqueio de voltagem no firmware (Plundervolt/OC Lock)."
        )
    if vbs_running or hvci_on:
        reasons.append(
            "VBS / HVCI (Isolamento de Núcleo do Windows 11) está ATIVO, bloqueando escrita direta em registradores MSR."
        )
    if not reasons:
        reasons.append("Nenhum bloqueio evidente detectado; ainda assim, undervolt exige validação manual com aprovação humana.")

    return {
        "cpu_name": cpu_name,
        "vbs_running": vbs_running,
        "hvci_enabled": hvci_on,
        "undervolt_software_supported": undervolt_supported,
        "recommended_safe_alternatives": [
            "Controle dinâmico de Turbo Boost via powercfg (GUID be337238-0d82-4146-a960-4f3749d470c7)",
            "Limitação inteligente de Estado Máximo do Processador (PROCTHROTTLEMAX) em tarefas leves",
            "Perfis Térmicos nativos Lenovo WMI (LENOVO_GAMEZONE_DATA: Quiet / Balanced / Performance) com privilégio de Administrador",
            "Contenção automática de processos em segundo plano que elevam CPU/RAM",
        ],
        "assessment": reasons,
    }


def run_full_diagnostics(output_path: Path | None = None) -> dict[str, Any]:
    base_dir = output_path.parent if output_path else Path(__file__).resolve().parent.parent / "data"
    hw = collect_system_hardware()
    battery = collect_battery_report(base_dir)
    sensors = probe_thermal_and_fan_sensors()
    controls = probe_power_and_controls()
    locks = check_undervolt_and_lock_hints(hw)

    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "host": platform.node(),
        "os_python": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
            "python_version": platform.python_version(),
        },
        "is_admin": is_admin(),
        "hardware": hw,
        "battery_report": battery,
        "sensors": sensors,
        "controls": controls,
        "security_and_locks": locks,
    }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    return report


if __name__ == "__main__":
    base_dir = Path(__file__).resolve().parent.parent
    out_file = base_dir / "data" / "phase1_diagnostics.json"
    result = run_full_diagnostics(out_file)
    print(f"Diagnostico Fase 1 salvo em: {out_file}")
    print(f"Modelo: {result.get('hardware', {}).get('computer', {}).get('SystemFamily')} ({result.get('hardware', {}).get('computer', {}).get('Model')})")
    cpus = result.get("hardware", {}).get("cpu") or []
    if cpus:
        print(f"CPU: {cpus[0].get('Name')}")
    print(f"Admin: {result.get('is_admin')} | Lenovo WMI detectado: {result.get('sensors', {}).get('lenovo_wmi', {}).get('detected')}")
