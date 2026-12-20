"""
Módulo 4 — Otimização de Desempenho:
- Gerenciamento de prioridade e afinidade (P-Cores) para processos em primeiro plano (jogos, IDEs, renderização).
- Otimização inteligente de RAM (Working Set Trim seguro em apps ociosos em background — essencial para 8 GB!).
- Detecção de gargalos de memória/paginação e E/S de disco.
"""

from __future__ import annotations

import subprocess
import time
from typing import Any

from .config import PROTECTED_PROCESSES, ThermalProfile
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .win32_native import (
    ABOVE_NORMAL_PRIORITY_CLASS,
    NORMAL_PRIORITY_CLASS,
    get_memory_info,
    set_process_affinity,
    set_process_priority,
    trim_process_working_set,
)

# No i5-13420H: todos os 12 threads = 0x0FFF; 4 P-Cores (8 threads) = 0x00FF
ALL_CORES_MASK_13420H = 0x0FFF
PCORE_MASK_13420H = 0x00FF


class PerformanceOptimizer:
    def __init__(self, storage: AgentStorage, guardrails: SafetyGuardrails) -> None:
        self.storage = storage
        self.guardrails = guardrails
        self._boosted_pid: int | None = None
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
        """Prioriza o aplicativo em primeiro plano quando for jogo, IDE pesada ou renderização."""
        if failsafe:
            return {"ok": True, "skipped": True, "reason": "Failsafe térmico ativo — boost de prioridade pausado"}

        low = (fg_process or "").strip().lower()
        if fg_pid <= 4 or low in PROTECTED_PROCESSES:
            return {"ok": True, "skipped": True, "reason": "App em foco protegido ou desktop"}

        if fg_category not in {"gaming", "heavy_creative", "dev_ide"}:
            # Se trocou para app leve, restaura prioridade do app anterior se necessário
            if self._boosted_pid and self._boosted_pid != fg_pid and not self.guardrails.dry_run:
                set_process_priority(self._boosted_pid, NORMAL_PRIORITY_CLASS)
                self._boosted_pid = None
            return {"ok": True, "skipped": True, "reason": f"Categoria '{fg_category}' não requer elevação"}

        if self._boosted_pid == fg_pid:
            return {"ok": True, "unchanged": True, "pid": fg_pid, "process": fg_process}

        # Jogos se beneficiam muito dos P-Cores (menos latência que E-Cores); render/IDE usam todos os 12 threads
        target_mask = PCORE_MASK_13420H if fg_category == "gaming" else ALL_CORES_MASK_13420H
        mask_label = "P-Cores (0x00FF)" if fg_category == "gaming" else "Todos os 12 threads (0x0FFF)"
        preview = f"SetPriorityClass(PID={fg_pid}, ABOVE_NORMAL) + Affinity({mask_label})"

        dec = self.guardrails.validate_action(
            action_type="foreground_performance_boost",
            title=f"Priorizar '{fg_process}' em primeiro plano ({fg_category})",
            description=f"Alocando prioridade ABOVE_NORMAL e afinidade {mask_label} para reduzir engasgos.",
            command_preview=preview,
            payload={"pid": fg_pid, "process": fg_process, "category": fg_category, "mask": hex(target_mask)},
            risk_level="low",
            target_process=fg_process,
        )
        if not dec.allowed:
            return {"ok": True, "simulated": True, "preview": preview, "reason": dec.blocked_reason}

        # Restaura o anterior
        if self._boosted_pid and self._boosted_pid != fg_pid:
            set_process_priority(self._boosted_pid, NORMAL_PRIORITY_CLASS)

        ok_p, msg_p = set_process_priority(fg_pid, ABOVE_NORMAL_PRIORITY_CLASS)
        ok_a, msg_a = set_process_affinity(fg_pid, target_mask)
        if ok_p:
            self._boosted_pid = fg_pid

        self.storage.log_action(
            "live",
            "performance_optimizer",
            f"Otimizar App em Foco: {fg_process}",
            "applied" if ok_p else "failed",
            f"{msg_p} | {msg_a}",
            preview,
        )
        return {"ok": ok_p, "simulated": False, "pid": fg_pid, "process": fg_process, "msg": f"{msg_p} | {msg_a}"}

    def optimize_ram_pressure(
        self,
        ram_used_pct: float,
        top_processes: list[dict[str, Any]],
        fg_pid: int,
        profile: ThermalProfile,
    ) -> dict[str, Any]:
        """
        Alivia pressão de memória (CRÍTICO neste notebook de 8 GB DDR5) compactando o
        Working Set de processos pesados em segundo plano sem fechá-los.
        """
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
        preview = f"EmptyWorkingSet seguro em processos ociosos de fundo: {names}"

        dec = self.guardrails.validate_action(
            action_type="ram_working_set_trim",
            title=f"Alívio seguro de RAM ({ram_used_pct:.0f}% em uso)",
            description=f"RAM acima de {profile.ram_trim_threshold_pct:.0f}%. Compactando páginas ociosas em segundo plano sem encerrar nenhum programa.",
            command_preview=preview,
            payload={"ram_used_pct": ram_used_pct, "candidates": candidates},
            risk_level="low",
        )
        if not dec.allowed:
            return {"ok": True, "simulated": True, "preview": preview, "candidates": len(candidates)}

        trimmed = []
        for c in candidates:
            ok, _ = trim_process_working_set(int(c["pid"]))
            if ok:
                trimmed.append(c["name"])

        self._last_ram_trim_ts = now
        self.storage.log_action(
            "live",
            "ram_optimizer",
            f"Otimização de RAM ({ram_used_pct:.0f}%)",
            "applied" if trimmed else "skipped",
            f"Working set aliviado em {len(trimmed)} processos: {', '.join(trimmed)}",
            preview,
        )
        return {"ok": True, "simulated": False, "trimmed": trimmed}

    def optimize_ram_now(self, fg_pid: int = 0) -> dict[str, Any]:
        """
        Ação sob demanda (1 clique do usuário): aplica EmptyWorkingSet seguro em todos os
        processos de usuário elegíveis (sem fechar nenhum aplicativo) e mede ganho real.
        """
        before = get_memory_info()
        ps = (
            "Get-Process | Where-Object { $_.Id -gt 4 -and $_.WorkingSet64 -ge 25MB } | "
            "Select-Object Id, ProcessName | ConvertTo-Json -Compress"
        )
        trimmed_count = 0
        trimmed_apps: set[str] = set()
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=10,
            )
            import json as _json

            raw = proc.stdout.strip()
            items = _json.loads(raw) if raw else []
            if isinstance(items, dict):
                items = [items]
            for it in items:
                pid = int(it.get("Id") or 0)
                pname = f"{it.get('ProcessName', '')}.exe"
                if pid <= 4 or pid == fg_pid or pname.lower() in PROTECTED_PROCESSES:
                    continue
                ok, _ = trim_process_working_set(pid)
                if ok:
                    trimmed_count += 1
                    trimmed_apps.add(str(it.get("ProcessName") or ""))
        except Exception:
            pass

        after = get_memory_info()
        freed_mb = round(max(0.0, after["avail_mb"] - before["avail_mb"]), 1)
        self.storage.log_action(
            "live",
            "ram_optimizer",
            "Otimização Manual de RAM (EmptyWorkingSet)",
            "applied",
            f"RAM {before['used_pct']:.0f}% -> {after['used_pct']:.0f}% (+{freed_mb} MB livres em {trimmed_count} processos)",
            f"EmptyWorkingSet seguro em {trimmed_count} processos",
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
        """Detecta gargalos de RAM/paginação e disco NVMe em tempo real."""
        findings = []
        ram_pct = float(sample.get("ram_used_pct") or 0.0)
        commit_gb = float(sample.get("ram_commit_gb") or 0.0)
        total_gb = float(sample.get("ram_total_mb") or 8192.0) / 1024.0
        disk_pct = float(sample.get("disk_pct") or 0.0)
        disk_q = int(sample.get("disk_queue") or 0)

        if ram_pct >= 88.0:
            findings.append(
                f"Pressão alta de RAM ({ram_pct:.0f}% usada): sistema forçando paginação para o SSD NVMe."
            )
        if commit_gb > (total_gb * 1.8):
            findings.append(
                f"Commit de memória virtual em {commit_gb:.1f} GB (mais de 1.8x os {total_gb:.1f} GB físicos): alto risco de travamentos e desgaste extra no SSD."
            )
        if disk_pct >= 80.0 or disk_q >= 4:
            findings.append(
                f"Gargalo de E/S de disco detectado (uso {disk_pct:.0f}%, fila={disk_q})."
            )
        return findings
