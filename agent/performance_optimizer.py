"""Otimização de desempenho: foco em primeiro plano, compactação segura de RAM e alertas de I/O."""

from __future__ import annotations

import logging
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .config import ALL_CORES_MASK, PCORE_AFFINITY_MASK, PROTECTED_PROCESSES, ThermalProfile
from .safety_guardrails import SafetyGuardrails
from .storage import AgentStorage
from .win32_native import (
    ABOVE_NORMAL_PRIORITY_CLASS,
    NORMAL_PRIORITY_CLASS,
    _get_process_image_name,
    get_memory_info,
    hidden_subprocess_flags,
    list_processes_for_ram_trim,
    run_command,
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
        """Executa EmptyWorkingSet sob demanda via Win32 nativo (~20ms) e retorna ganho real."""
        before = get_memory_info()
        trimmed_count = 0
        trimmed_apps: set[str] = set()

        candidates = list_processes_for_ram_trim(min_working_set_bytes=25 * 1024 * 1024)
        for pid, exe_name in candidates:
            pname = exe_name if exe_name.lower().endswith(".exe") else f"{exe_name}.exe"
            if pid <= 4 or pid == fg_pid or pname.lower() in PROTECTED_PROCESSES or exe_name.lower() in PROTECTED_PROCESSES:
                continue
            if trim_process_working_set(pid)[0]:
                trimmed_count += 1
                trimmed_apps.add(exe_name.removesuffix(".exe").removesuffix(".EXE"))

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

    @staticmethod
    def _format_bytes(num_bytes: int) -> str:
        if num_bytes >= 1024 * 1024 * 1024:
            return f"{num_bytes / (1024 ** 3):.2f} GB".replace(".", ",")
        if num_bytes >= 1024 * 1024:
            return f"{num_bytes / (1024 ** 2):.1f} MB".replace(".", ",")
        if num_bytes >= 1024:
            return f"{num_bytes / 1024:.0f} KB"
        return f"{num_bytes} B"

    def clean_temp_files(self) -> dict[str, Any]:
        """Limpa arquivos temporários ociosos em %TEMP%, preservando arquivos bloqueados/em uso."""
        temp_root = Path(os.environ.get("TEMP") or tempfile.gettempdir()).resolve()
        if not temp_root.exists() or not temp_root.is_dir():
            return {"ok": False, "error": "Pasta %TEMP% não encontrada."}

        skip_prefixes = ("ia_hard", "ze_", "antigravity", ".system_generated")
        freed_bytes = 0
        deleted_files = 0
        deleted_dirs = 0
        skipped_locked = 0

        def _clean_dir(folder: Path, is_root: bool = False) -> None:
            nonlocal freed_bytes, deleted_files, deleted_dirs, skipped_locked
            try:
                entries = list(os.scandir(folder))
            except OSError:
                return

            for entry in entries:
                low_name = entry.name.lower()
                if is_root and low_name.startswith(skip_prefixes):
                    continue
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_file(follow_symlinks=False):
                        try:
                            fsize = entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            fsize = 0
                        try:
                            os.unlink(entry.path)
                            freed_bytes += fsize
                            deleted_files += 1
                        except OSError:
                            skipped_locked += 1
                    elif entry.is_dir(follow_symlinks=False):
                        sub_path = Path(entry.path)
                        _clean_dir(sub_path, is_root=False)
                        try:
                            os.rmdir(entry.path)
                            deleted_dirs += 1
                        except OSError:
                            pass
                except OSError:
                    skipped_locked += 1

        _clean_dir(temp_root, is_root=True)
        freed_mb = round(freed_bytes / (1024 * 1024), 2)
        freed_label = self._format_bytes(freed_bytes)
        msg = (
            f"Temporários limpos: {freed_label} liberados ({deleted_files} arquivos removidos"
            + (f", {skipped_locked} em uso mantidos)." if skipped_locked else ").")
        )
        self.storage.log_action(
            "live",
            "maintenance",
            "Limpeza de Temporários (%TEMP%)",
            "applied",
            msg,
            f"clean {temp_root}",
            after_value=f"+{freed_label} livres",
        )
        return {
            "ok": True,
            "freed_bytes": freed_bytes,
            "freed_mb": freed_mb,
            "freed_label": freed_label,
            "deleted_files": deleted_files,
            "deleted_dirs": deleted_dirs,
            "skipped_locked": skipped_locked,
            "temp_dir": str(temp_root),
            "message": msg,
        }

    def restart_explorer(self) -> dict[str, Any]:
        """Reinicia o Windows Explorer (explorer.exe) para destravar barra de tarefas e janelas."""
        run_command(["taskkill", "/F", "/IM", "explorer.exe"], timeout=8)
        time.sleep(0.5)
        try:
            creationflags = hidden_subprocess_flags(
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
            subprocess.Popen(
                ["explorer.exe"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
        except OSError as exc:
            return {"ok": False, "error": f"Falha ao reiniciar explorer.exe: {exc}"}

        msg = "Windows Explorer reiniciado — barra de tarefas e janelas recarregadas."
        self.storage.log_action(
            "live",
            "maintenance",
            "Reiniciar Windows Explorer",
            "applied",
            msg,
            "taskkill /F /IM explorer.exe && start explorer.exe",
        )
        return {"ok": True, "message": msg}

    def flush_dns(self) -> dict[str, Any]:
        """Limpa o cache DNS via ipconfig /flushdns com fallback nativo dnsapi.DnsFlushResolverCache."""
        ok, out, err = run_command(["ipconfig", "/flushdns"], timeout=10)
        method_used = "ipconfig /flushdns"
        if not ok and os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes

                flush_fn = ctypes.windll.dnsapi.DnsFlushResolverCache
                flush_fn.argtypes = []
                flush_fn.restype = wintypes.BOOL
                if bool(flush_fn()):
                    ok = True
                    method_used = "dnsapi.DnsFlushResolverCache (Win32)"
            except Exception as exc:
                log.debug("Fallback DnsFlushResolverCache falhou: %s", exc)

        msg = (
            "Cache de rede (DNS) limpo com sucesso."
            if ok
            else "Não foi possível limpar o DNS (execute scripts/launch_agent_admin.bat como Administrador)."
        )
        self.storage.log_action(
            "live",
            "maintenance",
            "Resetar Rede (Flush DNS)",
            "applied" if ok else "failed",
            msg,
            method_used,
        )
        return {"ok": ok, "message": msg, "method": method_used, "raw_output": out or err}

    def terminate_process_safe(self, pid: int = 0, name: str = "", force: bool = True) -> dict[str, Any]:
        """Encerra um processo de usuário travado ou pesado, bloqueando processos críticos do sistema."""
        pid_int = int(pid or 0)
        raw_name = (name or "").strip()

        if pid_int <= 0 and not raw_name:
            return {"ok": False, "error": "Informe o PID ou nome do processo a encerrar."}

        if pid_int > 0:
            if pid_int <= 4 or pid_int == os.getpid():
                return {"ok": False, "error": "Processo crítico protegido pelo IA-HARD."}
            resolved = _get_process_image_name(pid_int) or raw_name or f"pid_{pid_int}"
            low_res = resolved.lower()
            if low_res in PROTECTED_PROCESSES:
                return {
                    "ok": False,
                    "error": f"Bloqueado por segurança: '{resolved}' é um processo protegido do sistema.",
                }
            cmd = ["taskkill", "/PID", str(pid_int), "/T"]
            if force:
                cmd.append("/F")
            ok, out, err = run_command(cmd, timeout=10)
            msg = (
                f"Processo {resolved} (PID {pid_int}) encerrado com segurança."
                if ok
                else f"Não foi possível encerrar {resolved} (PID {pid_int}): {err or out}"
            )
            self.storage.log_action(
                "live",
                "process_control",
                f"Encerrar processo: {resolved} (PID {pid_int})",
                "applied" if ok else "failed",
                msg,
                " ".join(cmd),
            )
            return {"ok": ok, "pid": pid_int, "name": resolved, "message": msg}

        exe_name = raw_name if raw_name.lower().endswith(".exe") else f"{raw_name}.exe"
        if raw_name.lower() in PROTECTED_PROCESSES or exe_name.lower() in PROTECTED_PROCESSES:
            return {
                "ok": False,
                "error": f"Bloqueado por segurança: '{exe_name}' é um processo protegido do sistema.",
            }
        cmd = ["taskkill", "/IM", exe_name, "/T"]
        if force:
            cmd.append("/F")
        ok, out, err = run_command(cmd, timeout=10)
        msg = (
            f"Aplicativo {exe_name} encerrado com segurança."
            if ok
            else f"Não foi possível encerrar {exe_name}: {err or out}"
        )
        self.storage.log_action(
            "live",
            "process_control",
            f"Encerrar aplicativo: {exe_name}",
            "applied" if ok else "failed",
            msg,
            " ".join(cmd),
        )
        return {"ok": ok, "pid": 0, "name": exe_name, "message": msg}
