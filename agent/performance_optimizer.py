"""Otimização de desempenho: foco em primeiro plano, compactação segura de RAM e alertas de I/O."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from .config import ALL_CORES_MASK, PCORE_AFFINITY_MASK, PROTECTED_PROCESSES, ThermalProfile
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .win32_native import (
    ABOVE_NORMAL_PRIORITY_CLASS,
    NORMAL_PRIORITY_CLASS,
    get_memory_info,
    run_powershell,
    set_process_affinity,
    set_process_priority,
    trim_process_working_set,
)

log = logging.getLogger(__name__)


class PerformanceOptimizer:
    def __init__(self, storage: AgentStorage, guardrails: SafetyGuardrails) -> None:
        self.storage = storage
        self.guardrails = guardrails
        self._boosted_pid: int | None = None
        self._last_simulated_fg_pid: int | None = None
        self._last_ram_trim_ts = 0.0
        self._ram_trim_cooldown_sec = 45.0

    def optimize_foreground_app(
        self,
        fg_pid: int,
        fg_process: str,
        fg_category: str,
        profile: ThermalProfile,
        failsafe: bool = False,
    ) -> dict[str, Any]:
        if failsafe:
            return {"ok": True, "skipped": True, "reason": "Failsafe térmico ativo"}

        low = (fg_process or "").strip().lower()
        if fg_pid <= 4 or low in PROTECTED_PROCESSES:
            return {"ok": True, "skipped": True, "reason": "App protegido ou desktop"}

        if fg_category not in {"gaming", "heavy_creative", "dev_ide"}:
            if self._boosted_pid and self._boosted_pid != fg_pid and not self.guardrails.dry_run:
                set_process_priority(self._boosted_pid, NORMAL_PRIORITY_CLASS)
                self._boosted_pid = None
            return {"ok": True, "skipped": True, "reason": f"Categoria '{fg_category}' não requer elevação"}

        if not self.guardrails.dry_run and self._boosted_pid == fg_pid:
            return {"ok": True, "unchanged": True, "pid": fg_pid, "process": fg_process}
        if self.guardrails.dry_run and self._last_simulated_fg_pid == fg_pid:
            return {"ok": True, "unchanged": True, "simulated": True, "pid": fg_pid, "process": fg_process}

        # Jogos ficam nos P-Cores (menor latência); IDEs e render aproveitam todos os 12 threads
        target_mask = PCORE_AFFINITY_MASK if fg_category == "gaming" else ALL_CORES_MASK
        mask_label = f"P-Cores (0x{PCORE_AFFINITY_MASK:04X})" if fg_category == "gaming" else f"Todos (0x{ALL_CORES_MASK:04X})"
        preview = f"SetPriorityClass(PID={fg_pid}, ABOVE_NORMAL) + Affinity({mask_label})"

        dec = self.guardrails.validate_action(
            action_type="foreground_performance_boost",
            title=f"Priorizar '{fg_process}' ({fg_category})",
            description=f"Prioridade ABOVE_NORMAL e afinidade {mask_label}.",
            command_preview=preview,
            payload={"pid": fg_pid, "process": fg_process, "category": fg_category, "mask": hex(target_mask)},
            risk_level="low",
            target_process=fg_process,
        )
        if not dec.allowed:
            self._last_simulated_fg_pid = fg_pid
            return {"ok": True, "simulated": True, "preview": preview, "reason": dec.blocked_reason}

        if self._boosted_pid and self._boosted_pid != fg_pid:
            set_process_priority(self._boosted_pid, NORMAL_PRIORITY_CLASS)

        ok_p, msg_p = set_process_priority(fg_pid, ABOVE_NORMAL_PRIORITY_CLASS)
        ok_a, msg_a = set_process_affinity(fg_pid, target_mask)
        if ok_p:
            self._boosted_pid = fg_pid

        self.storage.log_action(
            "live", "performance_optimizer", f"Otimizar Foco: {fg_process}",
            "applied" if ok_p else "failed", f"{msg_p} | {msg_a}", preview,
        )
        return {"ok": ok_p, "simulated": False, "pid": fg_pid, "process": fg_process, "msg": f"{msg_p} | {msg_a}"}

    def optimize_ram_pressure(
        self,
        ram_used_pct: float,
        top_processes: list[dict[str, Any]],
        fg_pid: int,
        profile: ThermalProfile,
    ) -> dict[str, Any]:
        """Compacta working set de processos pesados ociosos quando a RAM passa do limiar do perfil."""
        now = time.monotonic()
        if ram_used_pct < profile.ram_trim_threshold_pct:
            return {"ok": True, "needed": False, "ram_used_pct": ram_used_pct}
        if (now - self._last_ram_trim_ts) < self._ram_trim_cooldown_sec:
            return {"ok": True, "needed": True, "cooldown": True}

        candidates = [
            p
            for p in top_processes
            if int(p.get("pid") or 0) not in {0, fg_pid}
            and str(p.get("name") or "").lower() not in PROTECTED_PROCESSES
            and float(p.get("ram_mb") or 0.0) >= 180.0
            and float(p.get("cpu_pct") or 0.0) < 8.0
        ][:5]
        if not candidates:
            return {"ok": True, "needed": True, "candidates": 0}

        names = ", ".join(f"{c['name']}({c['ram_mb']}MB)" for c in candidates)
        preview = f"EmptyWorkingSet em processos ociosos: {names}"

        dec = self.guardrails.validate_action(
            action_type="ram_working_set_trim",
            title=f"Alívio seguro de RAM ({ram_used_pct:.0f}%)",
            description=f"RAM acima de {profile.ram_trim_threshold_pct:.0f}%. Compactando páginas ociosas sem fechar apps.",
            command_preview=preview,
            payload={"ram_used_pct": ram_used_pct, "candidates": candidates},
            risk_level="low",
        )
        self._last_ram_trim_ts = now
        if not dec.allowed:
            return {"ok": True, "simulated": True, "preview": preview, "candidates": len(candidates)}

        trimmed = [c["name"] for c in candidates if trim_process_working_set(int(c["pid"]))[0]]
        self.storage.log_action(
            "live", "ram_optimizer", f"Otimização de RAM ({ram_used_pct:.0f}%)",
            "applied" if trimmed else "skipped",
            f"Working set aliviado em {len(trimmed)} processos: {', '.join(trimmed)}",
            preview,
        )
        return {"ok": True, "simulated": False, "trimmed": trimmed}

    def optimize_ram_now(self, fg_pid: int = 0) -> dict[str, Any]:
        """Executa EmptyWorkingSet sob demanda nos processos elegíveis e retorna ganho real."""
        before = get_memory_info()
        ps = (
            "Get-Process | Where-Object { $_.Id -gt 4 -and $_.WorkingSet64 -ge 25MB } | "
            "Select-Object Id, ProcessName | ConvertTo-Json -Compress"
        )
        trimmed_count = 0
        trimmed_apps: set[str] = set()

        ok, stdout, err = run_powershell(ps, timeout=10)
        if ok and stdout:
            try:
                items = json.loads(stdout)
                if isinstance(items, dict):
                    items = [items]
                for it in items:
                    pid = int(it.get("Id") or 0)
                    pname = f"{it.get('ProcessName', '')}.exe"
                    if pid <= 4 or pid == fg_pid or pname.lower() in PROTECTED_PROCESSES:
                        continue
                    if trim_process_working_set(pid)[0]:
                        trimmed_count += 1
                        trimmed_apps.add(str(it.get("ProcessName") or ""))
            except (json.JSONDecodeError, ValueError) as exc:
                log.warning("Falha ao listar processos para otimização de RAM: %s", exc)
        elif err:
            log.warning("Erro PowerShell ao listar processos: %s", err)

        after = get_memory_info()
        freed_mb = round(max(0.0, after["avail_mb"] - before["avail_mb"]), 1)
        self.storage.log_action(
            "live", "ram_optimizer", "Otimização Manual de RAM (EmptyWorkingSet)", "applied",
            f"RAM {before['used_pct']:.0f}% -> {after['used_pct']:.0f}% (+{freed_mb} MB livres em {trimmed_count} processos)",
            f"EmptyWorkingSet em {trimmed_count} processos",
            before_value=f"{before['used_pct']:.1f}% ({before['avail_mb']:.0f} MB livres)",
            after_value=f"{after['used_pct']:.1f}% ({after['avail_mb']:.0f} MB livres)",
        )
        return {
            "ok": True,
            "before": before,
            "after": after,
            "freed_mb": freed_mb,
            "trimmed_processes": trimmed_count,
            "apps": sorted(trimmed_apps),
        }

    def analyze_io_bottlenecks(self, sample: dict[str, Any]) -> list[str]:
        findings = []
        ram_pct = float(sample.get("ram_used_pct") or 0.0)
        commit_gb = float(sample.get("ram_commit_gb") or 0.0)
        total_gb = float(sample.get("ram_total_mb") or 8192.0) / 1024.0
        disk_pct = float(sample.get("disk_pct") or 0.0)
        disk_q = int(sample.get("disk_queue") or 0)

        if ram_pct >= 88.0:
            findings.append(f"RAM em {ram_pct:.0f}%: sistema paginando para o SSD.")
        if commit_gb > (total_gb * 1.8):
            findings.append(f"Memória comprometida em {commit_gb:.1f} GB (>1.8x dos {total_gb:.1f} GB físicos).")
        if disk_pct >= 80.0 or disk_q >= 4:
            findings.append(f"Disco sob gargalo (uso {disk_pct:.0f}%, fila={disk_q}).")
        return findings
