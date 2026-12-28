"""Ferramentas do assistente Zé acopladas ao IA-HARD, controle do Windows 11 e Obsidian Vault.

Regras de segurança aplicadas em todas as ferramentas:
- Núcleo IA-HARD preservado (usa IAHardAgent, SafetyGuardrails, AgentStorage e win32_native).
- Ações destrutivas exigem confirmação obrigatória por voz antes da execução.
- Conteúdo do Obsidian e de arquivos passa por filtro de pastas sensíveis e redação de segredos
  antes de qualquer retorno para APIs externas (Gemini / Groq).
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import subprocess
import unicodedata
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote_plus, urlparse

from agent.ai_engine import IAHardAgent
from agent.config import PROTECTED_PROCESSES
from agent.win32_native import is_admin, run_command, run_powershell

from .config import ZeConfig
from .market_tv import MarketTVService
from .mcp_client import ObsidianMCPClient

log = logging.getLogger(__name__)

ConfirmationCallback = Callable[[str], tuple[bool, str]]

# Mapeamento de nomes falados comuns -> executável / comando no Windows 11
APP_ALIASES: dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "firefox": "firefox",
    "brave": "brave",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "obsidian": "obsidian://open",
    "bloco de notas": "notepad.exe",
    "notepad": "notepad.exe",
    "calculadora": "calc.exe",
    "calc": "calc.exe",
    "explorador": "explorer.exe",
    "explorador de arquivos": "explorer.exe",
    "arquivos": "explorer.exe",
    "explorer": "explorer.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "cmd": "cmd.exe",
    "prompt": "cmd.exe",
    "gerenciador de tarefas": "taskmgr.exe",
    "configuracoes": "ms-settings:",
    "configurações": "ms-settings:",
    "spotify": "spotify",
    "discord": "discord",
    "whatsapp": "whatsapp:",
    "paint": "mspaint.exe",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "vlc": "vlc",
    "telegram": "telegram",
    "steam": "steam",
    "teams": "msteams:",
    "painel de controle": "control.exe",
    "recorte": "snippingtool.exe",
    "ferramenta de captura": "snippingtool.exe",
}

# Apelidos de sites web comuns (evita abrir via cmd start como executável ou cair no Google)
SITE_ALIASES: dict[str, tuple[str, str]] = {
    "youtube": ("https://www.youtube.com", "o YouTube"),
    "google": ("https://www.google.com", "o Google"),
    "gmail": ("https://mail.google.com", "o Gmail"),
    "email": ("https://mail.google.com", "o Gmail"),
    "e-mail": ("https://mail.google.com", "o Gmail"),
    "github": ("https://github.com", "o GitHub"),
    "chatgpt": ("https://chatgpt.com", "o ChatGPT"),
    "tradingview": ("https://br.tradingview.com", "o TradingView"),
    "whatsapp web": ("https://web.whatsapp.com", "o WhatsApp Web"),
    "linkedin": ("https://www.linkedin.com", "o LinkedIn"),
    "netflix": ("https://www.netflix.com", "a Netflix"),
    "drive": ("https://drive.google.com", "o Google Drive"),
    "google drive": ("https://drive.google.com", "o Google Drive"),
    "planilhas": ("https://docs.google.com/spreadsheets", "o Google Planilhas"),
    "google sheets": ("https://docs.google.com/spreadsheets", "o Google Planilhas"),
    "agenda": ("https://calendar.google.com", "o Google Agenda"),
    "google agenda": ("https://calendar.google.com", "o Google Agenda"),
    "status invest": ("https://statusinvest.com.br", "o Status Invest"),
    "statusinvest": ("https://statusinvest.com.br", "o Status Invest"),
    "investidor 10": ("https://investidor10.com.br", "o Investidor 10"),
    "investidor10": ("https://investidor10.com.br", "o Investidor 10"),
}


def _resolve_site_or_youtube_target(raw: str) -> tuple[str, str] | None:
    """Resolve apelidos de sites (como YouTube) e buscas diretas no YouTube para URL + texto falado."""
    norm = _normalize_query(raw).strip(" ?!.,;:-'\"")
    if not norm:
        return None
    norm = re.sub(r"^(?:o\s+|a\s+|site\s+(?:do\s+|da\s+)?)", "", norm).strip()
    if norm in SITE_ALIASES:
        url, label = SITE_ALIASES[norm]
        return url, f"Abrindo {label}."

    # "pesquisa X no youtube", "coloca X no youtube", "X no youtube", "youtube X"
    m_end = re.match(
        r"^(?:(?:pesquisa|pesquisar|pesquise|busca|buscar|busque|procura|procurar|procure|"
        r"coloca|colocar|coloque|poe|por|bota|botar|toca|tocar|abre|abrir|abra|mostra|mostrar)\s+)?"
        r"(?:(?:sobre|por|de)\s+)?(.+?)\s+no\s+youtube$",
        norm,
    )
    if m_end:
        term = m_end.group(1).strip()
        if term:
            return (
                f"https://www.youtube.com/results?search_query={quote_plus(term)}",
                f"Pesquisando {term} no YouTube.",
            )

    m_start = re.match(
        r"^(?:(?:pesquisa|pesquisar|pesquise|busca|buscar|busque|procura|procurar|procure|"
        r"coloca|colocar|coloque|poe|por|bota|botar|toca|tocar|mostra|mostrar)\s+)?"
        r"(?:no\s+)?youtube\s+(?:(?:sobre|por|de)\s+)?(.+)$",
        norm,
    )
    if m_start:
        term = m_start.group(1).strip()
        if term and term not in {"por favor", "pra mim", "para mim", "agora", "ai"}:
            return (
                f"https://www.youtube.com/results?search_query={quote_plus(term)}",
                f"Pesquisando {term} no YouTube.",
            )

    return None

# Arquivos que nunca podem ser lidos e enviados para APIs externas
_SENSITIVE_FILE_NAMES = frozenset(
    {
        ".env",
        ".env.local",
        ".env.production",
        "secure_vault.db",
        "vault.dpapi",
        "auth.json",
        "id_rsa",
        "id_ed25519",
    }
)
_SENSITIVE_FILE_EXTS = frozenset({".dpapi", ".key", ".pem", ".pfx", ".p12", ".jks", ".kdbx", ".encvault"})

# Padrões de dados sensíveis redigidos antes de enviar texto para Gemini / Groq
_SECRET_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----.*?-----END [A-Z ]+PRIVATE KEY-----", re.DOTALL), "[CHAVE_PRIVADA_REDIGIDA]"),
    (re.compile(r"\b(?:AIza[0-9A-Za-z\-_]{30,}|gsk_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z\-_]{20,}|ghp_[0-9A-Za-z]{20,})\b"), "[API_KEY_REDIGIDA]"),
    (re.compile(r"(?i)\b(senha|password|passwd|token|secret|api_key|apikey|pin)\s*[:=]\s*[^\s,;]+"), r"\1: [REDIGIDO]"),
    (re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b"), "[CPF_REDIGIDO]"),
    (re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b"), "[CARTAO_REDIGIDO]"),
)

# Comandos catastróficos bloqueados permanentemente no PowerShell/CMD
_CATASTROPHIC_SHELL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(format|diskpart|bcdedit|cipher\s+/w|sdelete)\b"),
    re.compile(r"(?i)\b(remove-item|rm|del|rd|rmdir)\b.*(\b[a-z]:\\($|\s|windows|program files|users\b)|-recurse\s+-force\s+/)"),
    re.compile(r"(?i)\breg\s+delete\s+hk(lm|cr)\\(system|software|sam|security)\b"),
    re.compile(r"(?i)\b(stop-computer|restart-computer|shutdown\s+/[sr])\b"),
    re.compile(r"(?i)\bgit\b.*\b(reset\s+--hard|push\s+(?:--force|-f|--force-with-lease)|clean\s+-[a-z]*f)\b"),
)

_FORBIDDEN_GIT_FLAGS = frozenset({"--hard", "--force", "-f", "--force-with-lease"})

_USER_FOLDER_ALIASES = frozenset(
    {
        "desktop",
        "area de trabalho",
        "downloads",
        "download",
        "documents",
        "documentos",
        "pictures",
        "imagens",
        "fotos",
        "videos",
        "music",
        "musicas",
        "musica",
        "home",
        "usuario",
        "explorador",
        "explorador de arquivos",
        "explorer",
        "arquivos",
        "meus arquivos",
    }
)

_PROTECTED_DIRS = ("c:\\windows", "c:\\program files", "c:\\program files (x86)", "c:\\programdata")


def _normalize_query(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    plain = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", plain).strip().lower()


def sanitize_for_api(text: str) -> str:
    """Mascara chaves, senhas, CPFs e cartões antes de o conteúdo sair para APIs externas."""
    redacted = text
    for pattern, repl in _SECRET_REDACTION_PATTERNS:
        redacted = pattern.sub(repl, redacted)
    return redacted


def _enumerate_visible_windows() -> list[dict[str, Any]]:
    """Lista janelas visíveis usando apenas Win32 ctypes (zero dependências pesadas)."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    windows: list[dict[str, Any]] = []

    enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _get_exe_name(pid: int) -> str:
        if pid <= 4:
            return "System"
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return f"pid_{pid}"
        try:
            size = wintypes.DWORD(512)
            buf = ctypes.create_unicode_buffer(512)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name
            return f"pid_{pid}"
        finally:
            kernel32.CloseHandle(handle)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(min(length + 1, 256))
        user32.GetWindowTextW(hwnd, buf, len(buf))
        title = buf.value.strip()
        if not title:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        windows.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "process": _get_exe_name(int(pid.value)),
                "title": title,
            }
        )
        return True

    user32.EnumWindows(enum_proc_t(_callback), 0)
    return windows


class ZeToolkit:
    """Conjunto de ferramentas executáveis pelo roteador local e por Function Calling."""

    def __init__(
        self,
        agent: IAHardAgent,
        config: ZeConfig,
        confirm_fn: ConfirmationCallback,
        mcp_client: ObsidianMCPClient | None = None,
        auto_confirm_panel_actions: bool = False,
    ) -> None:
        self.agent = agent
        self.config = config
        self.confirm_fn = confirm_fn
        self.auto_confirm_panel_actions = auto_confirm_panel_actions
        self.market = MarketTVService()
        self.mcp_obsidian = mcp_client or ObsidianMCPClient(vault_path=config.obsidian_vault_path)
        self._last_clipboard_text: str = ""

    def close(self) -> None:
        self.market.close()
        self.mcp_obsidian.close()

    def _confirm_destructive(self, action_type: str, summary: str, cmd_preview: str = "") -> tuple[bool, str]:
        if self.auto_confirm_panel_actions and action_type in {
            "disable_dry_run",
            "factory_reset",
            "close_app",
            "terminate_process",
        }:
            self.agent.storage.log_action(
                "web_chat",
                action_type,
                summary[:140],
                "approved",
                "Comando direto autenticado no chat do painel IA-HARD",
                cmd_preview,
            )
            return True, "painel_web_autenticado"

        approved, heard = self.confirm_fn(summary)
        self.agent.storage.log_action(
            "voice_confirm",
            action_type,
            summary[:140],
            "approved" if approved else "rejected",
            f"Resposta: {heard}",
            cmd_preview,
        )
        if not approved:
            return False, f"Ação cancelada por segurança ({heard})."
        return True, heard

    # ------------------------------------------------------------------
    # 1. Funções do núcleo IA-HARD
    # ------------------------------------------------------------------
    def get_system_status(self) -> dict[str, Any]:
        sample = self.agent.step(force_deep=False, force_health=False)
        st = self.agent.get_full_state()
        health = st.get("health") or {}
        return {
            "ok": True,
            "temp_c": sample.get("temp_c"),
            "cpu_pct": sample.get("cpu_pct"),
            "cpu_freq_mhz": sample.get("cpu_freq_mhz"),
            "gpu_pct": sample.get("gpu_pct"),
            "ram_used_pct": sample.get("ram_used_pct"),
            "ram_avail_mb": sample.get("ram_avail_mb"),
            "ram_total_mb": sample.get("ram_total_mb"),
            "disk_free_gb": sample.get("disk_free_gb"),
            "on_ac": sample.get("on_ac"),
            "battery_pct": sample.get("battery_pct"),
            "fg_process": sample.get("fg_process"),
            "active_profile": st["active_profile"]["id"],
            "active_profile_name": st["active_profile"]["name"],
            "auto_mode": st["auto_mode"],
            "dry_run": st["dry_run"],
            "failsafe_active": st["failsafe"]["active"],
            "is_admin": st["is_admin"],
            "health_score": health.get("overall_score"),
            "health_status": health.get("overall_status"),
        }

    def get_health_report(self) -> dict[str, Any]:
        self.agent.step(force_deep=True, force_health=True)
        h = self.agent.latest_health or {}
        alerts = [
            {"component": a.get("component"), "severity": a.get("severity"), "headline": a.get("headline")}
            for a in (h.get("replacement_alerts") or [])
        ]
        return {
            "ok": True,
            "overall_score": h.get("overall_score"),
            "overall_status": h.get("overall_status"),
            "alerts": alerts[:5],
            "villains_count": len(self.agent.latest_villains),
            "io_findings": self.agent.latest_io_findings[:3],
        }

    def liberar_ram(self) -> dict[str, Any]:
        fg_pid = int(self.agent.latest_sample.get("fg_pid") or 0)
        res = self.agent.perf.optimize_ram_now(fg_pid=fg_pid)
        self.agent.step(force_deep=False, force_health=False)
        return {
            "ok": bool(res.get("ok")),
            "freed_mb": res.get("freed_mb", 0.0),
            "trimmed_processes": res.get("trimmed_processes", 0),
            "ram_before_pct": (res.get("before") or {}).get("used_pct"),
            "ram_after_pct": (res.get("after") or {}).get("used_pct"),
            "avail_after_mb": (res.get("after") or {}).get("avail_mb"),
        }

    def esfriar_cpu(self, aggressive: bool = False) -> dict[str, Any]:
        """Esfria a CPU via IA-HARD + powercfg (Modo Frio / Silencioso ou resfriamento forte)."""
        res = self.agent.set_profile("quiet", manual=True)
        if aggressive:
            on_ac = bool(self.agent.latest_sample.get("on_ac", True))
            res["failsafe_power"] = self.agent.flow.apply_power_profile(
                self.agent.active_profile, on_ac=on_ac, failsafe=True, force=True
            )
            res["failsafe_fan"] = self.agent.flow.apply_lenovo_fan_curve(
                self.agent.active_profile, self.agent.latest_sample.get("temp_c"), failsafe=True
            )
        return {
            "ok": bool(res.get("ok")),
            "profile": "quiet",
            "aggressive": aggressive,
            "dry_run": self.agent.guardrails.dry_run,
            "is_admin": is_admin(),
            "temp_c": self.agent.latest_sample.get("temp_c"),
            "note": (
                "IA-HARD está em modo Simulação (Dry-Run); diga 'ativar modo real' para aplicar powercfg de fato."
                if self.agent.guardrails.dry_run and not aggressive
                else "Limites de CPU via powercfg e perfil frio aplicados."
            ),
        }

    def set_thermal_profile(self, profile_id: str) -> dict[str, Any]:
        pid = (profile_id or "").strip().lower()
        if pid == "auto":
            return self.agent.set_auto_mode(True)
        if pid not in {"quiet", "balanced", "performance"}:
            return {"ok": False, "error": "Perfil inválido. Use: quiet, balanced, performance ou auto."}
        res = self.agent.set_profile(pid, manual=True)
        return {
            "ok": bool(res.get("ok")),
            "profile": pid,
            "dry_run": self.agent.guardrails.dry_run,
            "auto_mode": self.agent.auto_mode,
        }

    def set_dry_run_mode(self, enabled: bool) -> dict[str, Any]:
        if not enabled:
            ok, msg = self._confirm_destructive(
                "disable_dry_run",
                "desativar o modo simulação do IA-HARD e aplicar alterações reais de energia e processos",
            )
            if not ok:
                return {"ok": False, "cancelled": True, "message": msg}
        return self.agent.set_dry_run(bool(enabled))

    def restore_factory_defaults(self) -> dict[str, Any]:
        ok, msg = self._confirm_destructive(
            "factory_reset",
            "restaurar o plano de energia powercfg e ventoinha para o padrão de fábrica",
            "powercfg /setactive <snapshot_original>",
        )
        if not ok:
            return {"ok": False, "cancelled": True, "message": msg}
        return self.agent.guardrails.restore_factory_defaults(execute=True)

    def limpar_temporarios(self) -> dict[str, Any]:
        """Limpa a pasta %TEMP% com segurança e informa o espaço liberado."""
        res = self.agent.perf.clean_temp_files()
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error") or "Falha ao limpar temporários."}
        freed = res.get("freed_label") or f"{res.get('freed_mb', 0)} MB"
        deleted = int(res.get("deleted_files") or 0)
        skipped = int(res.get("skipped_locked") or 0)
        if deleted == 0 and res.get("freed_bytes", 0) == 0:
            spoken = "A pasta de temporários já está limpa (apenas arquivos em uso pelo Windows foram mantidos)."
        else:
            tail = f" ({skipped} arquivos em uso foram preservados com segurança)." if skipped else "."
            spoken = f"Limpeza concluída! Removi {deleted} arquivos temporários e liberei {freed}{tail}"
        return {**res, "spoken_text": spoken}

    def reiniciar_explorer(self) -> dict[str, Any]:
        """Reinicia o Windows Explorer (explorer.exe) para destravar janelas e barra de tarefas."""
        res = self.agent.perf.restart_explorer()
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error") or "Falha ao reiniciar o Explorer."}
        return {**res, "spoken_text": "Pronto! Reiniciei o Windows Explorer para destravar a barra de tarefas e as janelas."}

    def resetar_dns(self) -> dict[str, Any]:
        """Executa ipconfig /flushdns para limpar o cache de rede."""
        res = self.agent.perf.flush_dns()
        spoken = (
            "Cache DNS da rede resetado com sucesso."
            if res.get("ok")
            else (res.get("message") or "Não consegui limpar o cache DNS.")
        )
        return {**res, "spoken_text": spoken}

    def get_top_processes(self, sort_by: str = "cpu", limit: int = 5) -> dict[str, Any]:
        """Retorna os processos que mais consomem CPU ou RAM e identifica vilões ou travamentos."""
        need_deep = not bool((self.agent.latest_sample or {}).get("top_processes"))
        sample = self.agent.step(force_deep=need_deep, force_health=False)
        procs = list(sample.get("top_processes") or [])
        by_ram = (sort_by or "").strip().lower() in {"ram", "memoria", "memory"}
        if by_ram:
            procs.sort(key=lambda p: (float(p.get("ram_mb") or 0.0), float(p.get("cpu_pct") or 0.0)), reverse=True)
        else:
            procs.sort(key=lambda p: (float(p.get("cpu_pct") or 0.0), float(p.get("ram_mb") or 0.0)), reverse=True)

        top = procs[: max(1, min(int(limit or 5), 10))]
        frozen = [p for p in procs if not bool(p.get("responding", True))]
        villains = list(self.agent.latest_villains or [])

        if not top:
            spoken = "Não encontrei nenhum processo pesado fora do normal agora."
        else:
            lead = top[0]
            metric_label = "memória RAM" if by_ram else "CPU"
            summary_items = [
                f"{p['name']} ({p['cpu_pct']}% CPU, {round(float(p['ram_mb']))} MB RAM)"
                for p in top[:3]
            ]
            spoken = (
                f"Quem mais puxa {metric_label} agora é {lead['name']} (PID {lead['pid']}), "
                f"com {lead['cpu_pct']}% de CPU e {round(float(lead['ram_mb']))} MB de RAM. "
                f"Top 3: {', '.join(summary_items)}."
            )
            if frozen:
                f_names = ", ".join(f"{p['name']} (PID {p['pid']})" for p in frozen[:2])
                spoken += f" Atenção: detectei processo não respondendo ({f_names})."
            elif villains:
                v_names = ", ".join(v["name"] for v in villains[:2])
                spoken += f" Vilão em segundo plano detectado: {v_names}."

        return {
            "ok": True,
            "sort_by": "ram" if by_ram else "cpu",
            "top_processes": top,
            "frozen_processes": frozen,
            "villains": villains,
            "spoken_text": spoken,
        }

    def encerrar_processo(self, target: str = "", pid: int = 0, force: bool = True) -> dict[str, Any]:
        """Encerra um processo travado/pesado por PID ou nome, respeitando a lista de proteção."""
        pid_int = int(pid or 0)
        clean_target = (target or "").strip()
        label = f"PID {pid_int}" if pid_int > 0 else clean_target
        if not label:
            return {"ok": False, "error": "Informe o nome ou PID do processo."}

        approved, msg = self._confirm_destructive(
            "terminate_process",
            f"encerrar o processo {label}",
            f"taskkill {label}",
        )
        if not approved:
            return {"ok": False, "cancelled": True, "message": msg}

        res = self.agent.perf.terminate_process_safe(pid=pid_int, name=clean_target, force=force)
        if res.get("ok"):
            self.agent.step(force_deep=True, force_health=False)
        return res

    def destravar_pc(self) -> dict[str, Any]:
        """Diagnóstico e alívio imediato quando o usuário relata que o PC está lento ou travando."""
        need_deep = not bool((self.agent.latest_sample or {}).get("top_processes"))
        sample_before = self.agent.step(force_deep=need_deep, force_health=False)
        fg_pid = int(sample_before.get("fg_pid") or 0)
        ram_res = self.agent.perf.optimize_ram_now(fg_pid=fg_pid)
        villains = list(self.agent.latest_villains or [])
        contained = (
            self.agent.cooling.contain_background_villains(villains, self.agent.active_profile)
            if villains
            else []
        )
        sample_after = self.agent.step(force_deep=False, force_health=False)

        procs = list(sample_before.get("top_processes") or [])
        top_cpu = procs[0] if procs else None
        frozen = [p for p in procs if not bool(p.get("responding", True))]

        freed_mb = ram_res.get("freed_mb", 0.0)
        ram_after = (ram_res.get("after") or {}).get("used_pct", sample_after.get("ram_used_pct"))
        temp_c = sample_after.get("temp_c")

        parts: list[str] = [
            f"Já aliviei a memória: liberei {freed_mb} MB em {ram_res.get('trimmed_processes', 0)} processos (RAM agora em {ram_after}%)."
        ]
        if contained:
            parts.append(f"Contive {len(contained)} vilão(ões) de segundo plano nos núcleos eficientes.")
        if frozen:
            f0 = frozen[0]
            parts.append(
                f"Encontrei '{f0['name']}' (PID {f0['pid']}) travado sem responder — posso encerrá-lo se você pedir 'fecha {f0['name']}'."
            )
        elif top_cpu and float(top_cpu.get("cpu_pct") or 0.0) >= 12.0:
            parts.append(
                f"Quem mais exige CPU agora é {top_cpu['name']} ({top_cpu['cpu_pct']}% CPU e {round(float(top_cpu['ram_mb']))} MB RAM)."
            )
        else:
            temp_str = f", temperatura em {temp_c:.0f} °C" if temp_c is not None else ""
            parts.append(f"CPU estabilizada em {sample_after.get('cpu_pct', 0)}%{temp_str}.")

        spoken = " ".join(parts)
        return {
            "ok": True,
            "freed_mb": freed_mb,
            "ram_after_pct": ram_after,
            "top_cpu_process": top_cpu,
            "frozen_processes": frozen,
            "contained_villains": len(contained),
            "spoken_text": spoken,
        }

    # ------------------------------------------------------------------
    # 2. Controle de Apps e Janelas (Windows 11)
    # ------------------------------------------------------------------
    def list_open_windows(self) -> dict[str, Any]:
        wins = _enumerate_visible_windows()
        compact = [{"process": w["process"], "title": w["title"][:60]} for w in wins[:15]]
        return {"ok": True, "count": len(wins), "windows": compact}
    def _find_windows_shortcut(self, query: str) -> Path | None:
        needle = _normalize_query(query)
        if not needle:
            return None

        search_dirs = [
            Path.home() / "Desktop",
            Path("C:/Users/Public/Desktop"),
            Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path("C:/ProgramData/Microsoft/Windows/Start Menu/Programs"),
        ]
        exts = {".lnk", ".url", ".bat"}
        partial_match: Path | None = None

        for folder in search_dirs:
            if not folder.exists():
                continue
            try:
                for item in folder.rglob("*"):
                    if not item.is_file() or item.suffix.lower() not in exts:
                        continue
                    stem = _normalize_query(item.stem)
                    if stem == needle:
                        return item
                    if partial_match is None and needle in stem:
                        partial_match = item
            except OSError:
                continue
        return partial_match

    def run_shortcut(self, action: str, steps: int = 5) -> dict[str, Any]:
        """Executa atalhos de mídia e teclado nativos do Windows 11."""
        user32 = ctypes.windll.user32
        act = (action or "").strip().lower()

        def _tap(vk: int, repeat: int = 1) -> None:
            for _ in range(max(1, min(repeat, 15))):
                user32.keybd_event(vk, 0, 0, 0)
                user32.keybd_event(vk, 0, 0x0002, 0)

        def _combo(mod_vk: int, key_vk: int) -> None:
            user32.keybd_event(mod_vk, 0, 0, 0)
            user32.keybd_event(key_vk, 0, 0, 0)
            user32.keybd_event(key_vk, 0, 0x0002, 0)
            user32.keybd_event(mod_vk, 0, 0x0002, 0)

        if act == "next":
            _tap(0xB0)
            spoken = "Passando para a próxima faixa."
        elif act == "previous":
            _tap(0xB1)
            spoken = "Voltando para a faixa anterior."
        elif act == "play_pause":
            _tap(0xB3)
            spoken = "Mídia alternada entre reproduzir e pausar."
        elif act == "mute":
            _tap(0xAD)
            spoken = "Áudio alternado para mudo."
        elif act == "vol_up":
            _tap(0xAF, steps)
            spoken = "Volume aumentado."
        elif act == "vol_down":
            _tap(0xAE, steps)
            spoken = "Volume diminuído."
        elif act == "show_desktop":
            _combo(0x5B, 0x44)  # Win + D
            spoken = "Mostrando a área de trabalho."
        elif act == "win_e":
            _combo(0x5B, 0x45)  # Win + E
            spoken = "Abrindo o Explorador de Arquivos."
        elif act == "alt_tab":
            _combo(0x12, 0x09)  # Alt + Tab
            spoken = "Alternando de janela."
        elif act == "lock_pc":
            user32.LockWorkStation()
            spoken = "Bloqueando o computador."
        else:
            return {"ok": False, "error": f"Atalho desconhecido: {action}"}

        self.agent.storage.log_action("voice_tool", "run_shortcut", f"Atalho: {act}", "applied", "")
        return {"ok": True, "action": act, "detail": spoken, "spoken_text": spoken}

    def search_youtube(self, query: str) -> dict[str, Any]:
        """Abre uma pesquisa direta no YouTube no navegador padrão."""
        term = (query or "").strip()
        if not term:
            return self.open_url("https://www.youtube.com")
        url = f"https://www.youtube.com/results?search_query={quote_plus(term)}"
        try:
            os.startfile(url)  # type: ignore[attr-defined]
            spoken = f"Pesquisando {term} no YouTube."
            self.agent.storage.log_action("voice_tool", "search_youtube", f"YouTube: {term[:100]}", "applied", url)
            return {"ok": True, "url": url, "query": term, "detail": spoken, "spoken_text": spoken}
        except OSError as exc:
            return {"ok": False, "error": f"Não consegui pesquisar no YouTube: {exc}"}

    def open_url(self, url_or_search: str) -> dict[str, Any]:
        """Abre uma URL no navegador padrão, site conhecido, busca no YouTube ou busca no Google."""
        raw = (url_or_search or "").strip()
        if not raw:
            return {"ok": False, "error": "Informe uma URL ou termo para buscar."}

        spoken_text: str | None = None
        if raw.lower().startswith(("http://", "https://")):
            target = raw
            parsed = urlparse(target)
            host = (parsed.netloc or "").lower()
            if "youtube.com" in host or "youtu.be" in host:
                qs = parse_qs(parsed.query)
                yt_query = (qs.get("search_query") or [""])[0].strip()
                spoken_text = f"Pesquisando {yt_query} no YouTube." if yt_query else "Abrindo o YouTube."
            else:
                spoken_text = f"Abrindo {host or raw}."
        else:
            resolved = _resolve_site_or_youtube_target(raw)
            if resolved is not None:
                target, spoken_text = resolved
            elif " " not in raw and "." in raw and not raw.startswith("."):
                target = f"https://{raw}"
                spoken_text = f"Abrindo {raw}."
            else:
                target = f"https://www.google.com/search?q={quote_plus(raw)}"
                spoken_text = f"Pesquisando {raw} no navegador."

        try:
            os.startfile(target)  # type: ignore[attr-defined]
            self.agent.storage.log_action("voice_tool", "open_url", f"Abrir URL: {raw[:100]}", "applied", target)
            return {"ok": True, "url": target, "query": raw, "spoken_text": spoken_text}
        except OSError as exc:
            return {"ok": False, "error": f"Não consegui abrir '{target}': {exc}"}

    def open_path(self, query: str = "") -> dict[str, Any]:
        """Abre o Explorador de Arquivos ou localiza e abre qualquer pasta/arquivo do usuário."""
        raw = (query or "").strip()
        norm = _normalize_query(raw)

        if not norm or norm in {"arquivos", "explorador", "explorador de arquivos", "explorer", "meus arquivos"}:
            try:
                subprocess.Popen(["explorer.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.agent.storage.log_action("voice_tool", "open_path", "Abrir Explorador de Arquivos", "applied", "explorer.exe")
                return {"ok": True, "path": "explorer.exe", "query": raw}
            except OSError as exc:
                return {"ok": False, "error": f"Não consegui abrir o Explorador de Arquivos: {exc}"}

        # Caminho direto já existente
        direct = Path(raw).expanduser()
        if direct.exists():
            try:
                os.startfile(str(direct))  # type: ignore[attr-defined]
                self.agent.storage.log_action("voice_tool", "open_path", f"Abrir {raw}", "applied", str(direct))
                return {"ok": True, "path": str(direct), "is_dir": direct.is_dir(), "query": raw}
            except OSError as exc:
                return {"ok": False, "error": f"Não consegui abrir '{direct}': {exc}"}

        home = Path.home()
        folder_aliases: dict[str, Path] = {
            "desktop": home / "Desktop",
            "area de trabalho": home / "Desktop",
            "downloads": home / "Downloads",
            "download": home / "Downloads",
            "documents": home / "Documents",
            "documentos": home / "Documents",
            "pictures": home / "Pictures",
            "imagens": home / "Pictures",
            "fotos": home / "Pictures",
            "videos": home / "Videos",
            "music": home / "Music",
            "musicas": home / "Music",
            "musica": home / "Music",
            "home": home,
            "usuario": home,
        }
        alias_target = folder_aliases.get(norm)
        if alias_target and alias_target.exists():
            try:
                os.startfile(str(alias_target))  # type: ignore[attr-defined]
                self.agent.storage.log_action("voice_tool", "open_path", f"Abrir {raw}", "applied", str(alias_target))
                return {"ok": True, "path": str(alias_target), "is_dir": True, "query": raw}
            except OSError as exc:
                return {"ok": False, "error": f"Não consegui abrir '{alias_target}': {exc}"}

        ignored_dirs = {".git", ".venv", "node_modules", "appdata"}
        search_roots = [
            home / "Desktop",
            home / "Downloads",
            home / "Documents",
            home / "Pictures",
            home / "Videos",
            home / "Music",
            home,
        ]
        visited_dirs: set[str] = set()
        exact_dir: Path | None = None
        exact_file: Path | None = None
        partial_dir: Path | None = None
        partial_file: Path | None = None

        def _scan(folder: Path, depth: int) -> None:
            nonlocal exact_dir, exact_file, partial_dir, partial_file
            if depth > 3 or exact_dir is not None:
                return
            try:
                key_dir = str(folder.resolve()).lower()
            except OSError:
                key_dir = str(folder).lower()
            if key_dir in visited_dirs:
                return
            visited_dirs.add(key_dir)

            try:
                with os.scandir(folder) as it:
                    entries = list(it)
            except OSError:
                return

            subdirs: list[Path] = []
            for entry in entries:
                name_low = entry.name.lower()
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if is_dir and name_low in ignored_dirs:
                    continue

                entry_path = Path(entry.path)
                name_norm = _normalize_query(entry.name)
                stem_norm = _normalize_query(entry_path.stem) if not is_dir else name_norm

                if name_norm == norm or stem_norm == norm:
                    if is_dir:
                        exact_dir = entry_path
                        return
                    if exact_file is None:
                        exact_file = entry_path
                elif norm in name_norm:
                    if is_dir and partial_dir is None:
                        partial_dir = entry_path
                    elif not is_dir and partial_file is None:
                        partial_file = entry_path

                if is_dir and depth < 3:
                    subdirs.append(entry_path)

            for sub in subdirs:
                _scan(sub, depth + 1)
                if exact_dir is not None:
                    return

        for root in search_roots:
            if root.exists():
                _scan(root, 1)
                if exact_dir is not None:
                    break

        match = exact_dir or exact_file or partial_dir or partial_file
        if match is None:
            return {"ok": False, "error": f"Não encontrei nenhuma pasta ou arquivo correspondente a '{raw}'."}

        try:
            os.startfile(str(match))  # type: ignore[attr-defined]
            self.agent.storage.log_action("voice_tool", "open_path", f"Abrir {raw}", "applied", str(match))
            return {"ok": True, "path": str(match), "is_dir": match.is_dir(), "query": raw}
        except OSError as exc:
            return {"ok": False, "error": f"Encontrei '{match}', mas não consegui abrir: {exc}"}

    def start_candivest(self) -> dict[str, Any]:
        """Inicia o servidor e abre o painel web do Candivest."""
        custom_dir = os.getenv("CANDIVEST_DIR", "").strip()
        candivest_dir = Path(custom_dir).expanduser() if custom_dir else (Path.home() / "Desktop" / "Candivest")
        ps1_path = candivest_dir / "abrir-candivest.ps1"
        cmd_path = candivest_dir / "Abrir Candivest.cmd"
        lnk_path = Path.home() / "Desktop" / "Abrir Candivest.lnk"

        try:
            if ps1_path.exists():
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-WindowStyle",
                        "Hidden",
                        "-File",
                        str(ps1_path),
                    ],
                    cwd=str(candivest_dir),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
                target = str(ps1_path)
            elif cmd_path.exists():
                os.startfile(str(cmd_path))  # type: ignore[attr-defined]
                target = str(cmd_path)
            elif lnk_path.exists():
                os.startfile(str(lnk_path))  # type: ignore[attr-defined]
                target = str(lnk_path)
            else:
                return {
                    "ok": False,
                    "error": f"Não encontrei o inicializador do Candivest em '{candivest_dir}'.",
                }

            self.agent.storage.log_action(
                "voice_tool", "start_candivest", "Iniciar Candivest", "applied", f"Alvo: {target}"
            )
            return {"ok": True, "app": "Candivest", "target": target, "url": "http://localhost:8080"}
        except OSError as exc:
            return {"ok": False, "error": f"Não consegui iniciar o Candivest: {exc}"}

    def open_app(self, app_name: str) -> dict[str, Any]:
        raw = (app_name or "").strip()
        if not raw:
            return {"ok": False, "error": "Informe o nome do aplicativo ou caminho."}

        norm = _normalize_query(raw)
        if re.fullmatch(r"(?:abrir\s+)?(?:cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest)", norm):
            return self.start_candivest()

        # Redireciona sites conhecidos (ex: YouTube, Gmail, GitHub) para open_url em vez de `cmd start`
        site_match = _resolve_site_or_youtube_target(raw)
        if site_match is not None:
            return self.open_url(site_match[0])

        # Redireciona pastas comuns do Windows e Explorador para open_path
        if norm in _USER_FOLDER_ALIASES:
            return self.open_path(raw)

        key = raw.lower()
        target = APP_ALIASES.get(key) or APP_ALIASES.get(norm) or raw

        try:
            if target.startswith(("http://", "https://", "obsidian://", "ms-settings:", "whatsapp:")):
                os.startfile(target)  # type: ignore[attr-defined]
            elif Path(target).exists():
                os.startfile(str(Path(target)))  # type: ignore[attr-defined]
            else:
                shortcut = self._find_windows_shortcut(raw)
                if shortcut is not None:
                    target = str(shortcut)
                    os.startfile(target)  # type: ignore[attr-defined]
                else:
                    subprocess.Popen(
                        ["cmd", "/c", "start", "", target],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
            self.agent.storage.log_action("voice_tool", "open_app", f"Abrir {raw}", "applied", f"Alvo: {target}")
            return {"ok": True, "app": raw, "target": target}
        except OSError as exc:
            return {"ok": False, "error": f"Não consegui abrir '{raw}': {exc}"}
            
    def focus_window(self, query: str) -> dict[str, Any]:
        q = (query or "").strip().lower()
        if not q:
            return {"ok": False, "error": "Informe o nome da janela ou aplicativo para focar."}

        wins = _enumerate_visible_windows()
        match = next(
            (w for w in wins if q in w["title"].lower() or q in w["process"].lower()),
            None,
        )
        if not match:
            return {"ok": False, "error": f"Nenhuma janela aberta encontrada para '{query}'."}

        user32 = ctypes.windll.user32
        hwnd = match["hwnd"]
        # SW_RESTORE = 9
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        return {"ok": True, "focused_title": match["title"], "process": match["process"], "pid": match["pid"]}

    def close_app(self, target: str, force: bool = False) -> dict[str, Any]:
        q = (target or "").strip()
        if not q:
            return {"ok": False, "error": "Informe o aplicativo ou janela a fechar."}

        q_low = q.lower()
        alias_exe = APP_ALIASES.get(q_low, q_low)
        exe_candidate = alias_exe if alias_exe.endswith(".exe") else f"{alias_exe}.exe"

        if q_low in PROTECTED_PROCESSES or exe_candidate in PROTECTED_PROCESSES:
            return {"ok": False, "error": f"Bloqueado por segurança: '{q}' é um processo protegido do Windows."}

        # Procura processo correspondente nas janelas abertas
        wins = _enumerate_visible_windows()
        matched_procs = sorted(
            {
                w["process"]
                for w in wins
                if q_low in w["process"].lower() or q_low in w["title"].lower() or exe_candidate == w["process"].lower()
            }
        )
        image_name = matched_procs[0] if matched_procs else exe_candidate
        if image_name.lower() in PROTECTED_PROCESSES:
            return {"ok": False, "error": f"Bloqueado por segurança: '{image_name}' é um processo protegido."}

        cmd = ["taskkill", "/IM", image_name]
        if force:
            cmd.append("/F")

        approved, msg = self._confirm_destructive(
            "close_app",
            f"fechar o aplicativo {image_name}" + (" de forma forçada" if force else ""),
            " ".join(cmd),
        )
        if not approved:
            return {"ok": False, "cancelled": True, "message": msg}

        ok, out, err = run_command(cmd, timeout=10)
        return {"ok": ok, "target": image_name, "output": out or err}

    # ------------------------------------------------------------------
    # 3. Arquivos locais (com travas de segurança)
    # ------------------------------------------------------------------
    def _is_sensitive_file(self, path: Path) -> bool:
        low_name = path.name.lower()
        if low_name in _SENSITIVE_FILE_NAMES or path.suffix.lower() in _SENSITIVE_FILE_EXTS:
            return True
        lowered_parts = {p.lower() for p in path.parts}
        return bool(lowered_parts & self.config.sensitive_obsidian_dirs)

    def _resolve_user_path(self, raw_path: str) -> Path:
        p = Path(raw_path).expanduser()
        if not p.is_absolute():
            p = Path.home() / "Desktop" / p
        return p.resolve()

    def list_files(self, path: str = "", pattern: str = "*") -> dict[str, Any]:
        target = self._resolve_user_path(path) if path else (Path.home() / "Desktop")
        if not target.exists() or not target.is_dir():
            return {"ok": False, "error": f"Pasta não encontrada: {target}"}

        entries = []
        for item in sorted(target.glob(pattern or "*"))[:25]:
            if item.name.lower() in self.config.sensitive_obsidian_dirs:
                continue
            entries.append(f"{item.name}/" if item.is_dir() else item.name)
        return {"ok": True, "directory": target.name or str(target), "count": len(entries), "items": entries}

    def read_text_file(self, path: str, max_chars: int = 1200) -> dict[str, Any]:
        target = self._resolve_user_path(path)
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"Arquivo não encontrado: {target}"}
        if self._is_sensitive_file(target):
            return {"ok": False, "error": "Leitura bloqueada: arquivo ou pasta sensível protegida antes da API."}

        text = target.read_text(encoding="utf-8", errors="replace")[: max(200, min(max_chars, 2500))]
        return {"ok": True, "file": target.name, "content": sanitize_for_api(text)}

    def write_text_file(self, path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
        target = self._resolve_user_path(path)
        low_str = str(target).lower()
        if any(low_str.startswith(d) for d in _PROTECTED_DIRS):
            return {"ok": False, "error": "Bloqueado: não é permitido gravar em diretórios do sistema."}
        if self._is_sensitive_file(target):
            return {"ok": False, "error": "Bloqueado: arquivo sensível protegido."}

        if target.exists():
            if not overwrite:
                return {"ok": False, "error": f"O arquivo '{target.name}' já existe. Use overwrite=true para substituir."}
            approved, msg = self._confirm_destructive(
                "overwrite_file",
                f"sobrescrever o arquivo {target.name}",
                f"write {target}",
            )
            if not approved:
                return {"ok": False, "cancelled": True, "message": msg}

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        self.agent.storage.log_action("voice_tool", "write_file", f"Gravar {target.name}", "applied", str(target))
        return {"ok": True, "path": str(target), "bytes": len(content.encode("utf-8"))}

    def delete_file(self, path: str) -> dict[str, Any]:
        target = self._resolve_user_path(path)
        low_str = str(target).lower()
        if any(low_str.startswith(d) for d in _PROTECTED_DIRS):
            return {"ok": False, "error": "Bloqueado: diretórios do sistema são protegidos."}
        if not target.exists():
            return {"ok": False, "error": f"Arquivo não encontrado: {target}"}
        if target.is_dir():
            return {"ok": False, "error": "Por segurança, exclusão recursiva de pastas não é permitida por voz."}

        approved, msg = self._confirm_destructive(
            "delete_file",
            f"apagar permanentemente o arquivo {target.name}",
            f"del {target}",
        )
        if not approved:
            return {"ok": False, "cancelled": True, "message": msg}

        target.unlink()
        return {"ok": True, "deleted": str(target)}

    # ------------------------------------------------------------------
    # 4. PowerShell / CMD sob demanda (sempre com confirmação por voz)
    # ------------------------------------------------------------------
    def run_shell_command(self, command: str, shell: str = "powershell") -> dict[str, Any]:
        cmd_text = (command or "").strip()
        if not cmd_text:
            return {"ok": False, "error": "Comando vazio."}

        for pattern in _CATASTROPHIC_SHELL_PATTERNS:
            if pattern.search(cmd_text):
                return {"ok": False, "error": "Comando bloqueado pela trava de segurança contra ações catastróficas."}

        shell_norm = "cmd" if (shell or "").strip().lower() == "cmd" else "powershell"
        approved, msg = self._confirm_destructive(
            "run_shell_command",
            f"executar no {shell_norm}: {cmd_text[:120]}",
            f"{shell_norm}: {cmd_text}",
        )
        if not approved:
            return {"ok": False, "cancelled": True, "message": msg}

        if shell_norm == "cmd":
            ok, out, err = run_command(["cmd", "/c", cmd_text], timeout=15)
        else:
            ok, out, err = run_powershell(cmd_text, timeout=15)

        output = sanitize_for_api((out or err or "Sem saída.")[:1000])
        return {"ok": ok, "shell": shell_norm, "output": output}

    # ------------------------------------------------------------------
    # 5. Obsidian Vault (.md) com filtro estrito de pastas sensíveis
    # ------------------------------------------------------------------
    def _resolve_obsidian_note(self, relpath: str) -> tuple[Path | None, str]:
        vault = self.config.obsidian_vault_path
        if vault is None or not vault.exists():
            return None, "OBSIDIAN_VAULT_PATH não configurado ou pasta inexistente no .env."

        cleaned = (relpath or "").strip().lstrip("/\\")
        if not cleaned:
            return None, "Informe o nome ou caminho relativo da nota .md."
        if not cleaned.lower().endswith(".md"):
            cleaned += ".md"

        candidate = (vault / cleaned).resolve()
        try:
            rel = candidate.relative_to(vault)
        except ValueError:
            return None, "Caminho inválido: tentativa de sair da pasta OBSIDIAN_VAULT_PATH."

        if any(part.lower() in self.config.sensitive_obsidian_dirs for part in rel.parts):
            return None, f"Bloqueado por privacidade: a nota '{rel.as_posix()}' está em pasta sensível."

        return candidate, ""

    def _is_sensitive_relpath(self, rel: Path) -> bool:
        return any(part.lower() in self.config.sensitive_obsidian_dirs for part in rel.parts)

    def obsidian_list_notes(self, subfolder: str = "", query: str = "") -> dict[str, Any]:
        vault = self.config.obsidian_vault_path
        if vault is None or not vault.exists():
            return {"ok": False, "error": "OBSIDIAN_VAULT_PATH não configurado ou pasta inexistente."}

        base = (vault / subfolder.strip().lstrip("/\\")).resolve() if subfolder else vault
        try:
            rel_base = base.relative_to(vault)
        except ValueError:
            return {"ok": False, "error": "Subpasta fora do Obsidian Vault."}
        if self._is_sensitive_relpath(rel_base):
            return {"ok": False, "error": "Pasta bloqueada pelo filtro de privacidade do Obsidian."}
        if not base.exists():
            return {"ok": False, "error": f"Subpasta não encontrada: {subfolder}"}

        q = (query or "").strip().lower()
        notes: list[str] = []
        for md in sorted(base.rglob("*.md")):
            rel = md.relative_to(vault)
            if self._is_sensitive_relpath(rel):
                continue
            rel_str = rel.as_posix()
            if q and q not in rel_str.lower():
                continue
            notes.append(rel_str)
            if len(notes) >= 25:
                break
        return {"ok": True, "count": len(notes), "notes": notes}

    def obsidian_read_note(self, note: str, max_chars: int = 1500) -> dict[str, Any]:
        target, err = self._resolve_obsidian_note(note)
        if err or target is None:
            return {"ok": False, "error": err}

        if not target.exists():
            # Busca pelo nome do arquivo no vault ignorando pastas sensíveis
            vault = self.config.obsidian_vault_path
            assert vault is not None
            needle = target.name.lower()
            found = next(
                (
                    p
                    for p in vault.rglob("*.md")
                    if p.name.lower() == needle and not self._is_sensitive_relpath(p.relative_to(vault))
                ),
                None,
            )
            if not found:
                return {"ok": False, "error": f"Nota '{note}' não encontrada no Obsidian."}
            target = found

        raw = target.read_text(encoding="utf-8", errors="replace")[: max(200, min(max_chars, 2500))]
        # Filtra dados sensíveis antes de retornar o texto para a API do Gemini/Groq
        safe_content = sanitize_for_api(raw)
        rel = target.relative_to(self.config.obsidian_vault_path)  # type: ignore[arg-type]
        return {"ok": True, "note": rel.as_posix(), "content": safe_content}

    def obsidian_write_note(self, note: str, content: str, mode: str = "append") -> dict[str, Any]:
        target, err = self._resolve_obsidian_note(note)
        if err or target is None:
            return {"ok": False, "error": err}

        mode_norm = (mode or "append").strip().lower()
        if mode_norm not in {"append", "create", "overwrite"}:
            return {"ok": False, "error": "Modo inválido. Use: append, create ou overwrite."}

        if mode_norm == "create" and target.exists():
            return {"ok": False, "error": f"A nota '{target.name}' já existe. Use mode='append' ou 'overwrite'."}

        if mode_norm == "overwrite" and target.exists():
            approved, msg = self._confirm_destructive(
                "obsidian_overwrite",
                f"sobrescrever toda a nota {target.name} no Obsidian",
                f"overwrite {target}",
            )
            if not approved:
                return {"ok": False, "cancelled": True, "message": msg}

        target.parent.mkdir(parents=True, exist_ok=True)
        if mode_norm == "append" and target.exists():
            with target.open("a", encoding="utf-8") as fh:
                fh.write("\n" + content.strip() + "\n")
        else:
            target.write_text(content, encoding="utf-8")

        rel = target.relative_to(self.config.obsidian_vault_path)  # type: ignore[arg-type]
        self.agent.storage.log_action("voice_tool", "obsidian_write", f"Obsidian ({mode_norm}): {rel.as_posix()}", "applied", "")
        return {"ok": True, "note": rel.as_posix(), "mode": mode_norm}

    # ------------------------------------------------------------------
    # 6. Mercado Financeiro Local (TradingView + fallback yfinance — 0 LLM)
    # ------------------------------------------------------------------
    def get_market_summary(self) -> dict[str, Any]:
        return self.market.get_market_summary()

    def get_top_b3_stock(self) -> dict[str, Any]:
        return self.market.get_top_b3_stock()

    def get_stock_analysis(self, ticker: str) -> dict[str, Any]:
        return self.market.get_stock_analysis(ticker)

    # ------------------------------------------------------------------
    # 7. Dev & GitHub (descoberta em Desktop + status/add/commit/push seguros)
    # ------------------------------------------------------------------
    @staticmethod
    def _compact_repo_key(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", _normalize_query(name))

    def _discover_desktop_git_repos(self) -> list[Path]:
        """Localiza repositórios Git em Desktop (até 2 níveis) e no diretório atual."""
        desktop = Path.home() / "Desktop"
        ignored = {".git", ".venv", "venv", "node_modules", "__pycache__"}
        repos: list[Path] = []
        seen: set[str] = set()

        def _add_if_repo(candidate: Path) -> None:
            try:
                if not candidate.is_dir() or not (candidate / ".git").exists():
                    return
                key = str(candidate.resolve()).lower()
            except OSError:
                return
            if key not in seen:
                seen.add(key)
                repos.append(candidate.resolve())

        _add_if_repo(Path.cwd())
        if desktop.exists():
            try:
                for child in sorted(desktop.iterdir()):
                    if not child.is_dir() or child.name.lower() in ignored or child.name.startswith("."):
                        continue
                    if (child / ".git").exists():
                        _add_if_repo(child)
                        continue
                    try:
                        for sub in sorted(child.iterdir()):
                            if sub.is_dir() and sub.name.lower() not in ignored and not sub.name.startswith("."):
                                _add_if_repo(sub)
                    except OSError:
                        continue
            except OSError:
                pass
        return repos

    def _find_git_project(self, project_name: str) -> tuple[Path | None, list[str]]:
        """Encontra um repositório Git pelo nome falado (ex.: IA-HARD, CandInvest, Candivest)."""
        repos = self._discover_desktop_git_repos()
        names = [r.name for r in repos]
        raw = (project_name or "").strip()
        if not raw:
            return None, names

        norm_q = _normalize_query(raw)
        key_q = self._compact_repo_key(raw)
        alt_keys = {key_q}
        if key_q in {"candinvest", "candivest", "candiveste"}:
            alt_keys.update({"candinvest", "candivest"})

        # 1. Match exato normalizado ou compacto
        for repo in repos:
            r_norm = _normalize_query(repo.name)
            r_key = self._compact_repo_key(repo.name)
            if r_norm == norm_q or r_key in alt_keys:
                return repo, names

        # 2. Match parcial seguro (quando o nome tem pelo menos 3 caracteres)
        if len(key_q) >= 3:
            for repo in repos:
                r_key = self._compact_repo_key(repo.name)
                if key_q in r_key or r_key in key_q:
                    return repo, names

        return None, names

    @staticmethod
    def _run_git_safe(repo: Path, git_args: list[str], timeout: int = 30) -> tuple[bool, str, str]:
        """Executa subcomandos Git não destrutivos, bloqueando reset --hard e push --force."""
        lowered = [str(a).strip().lower() for a in git_args]
        if any(flag in _FORBIDDEN_GIT_FLAGS for flag in lowered):
            return False, "", "Bloqueado por segurança: flags destrutivas do Git (--hard, --force, -f) não são permitidas."
        if "reset" in lowered and "--hard" in lowered:
            return False, "", "Bloqueado por segurança: git reset --hard não é permitido."
        if "clean" in lowered and any(a.startswith("-") and "f" in a for a in lowered):
            return False, "", "Bloqueado por segurança: git clean -f não é permitido."
        return run_command(["git", "-C", str(repo), *git_args], timeout=timeout)

    @staticmethod
    def _parse_git_branch_header(header: str) -> tuple[str, int, int]:
        """Extrai branch, commits à frente (ahead) e atrás (behind) da linha `## ...`."""
        branch = "desconhecida"
        ahead = 0
        behind = 0
        line = (header or "").strip()
        if line.startswith("## "):
            body = line[3:].strip()
            branch = body.split("...", 1)[0].split(" ", 1)[0].strip() or branch
            m_ahead = re.search(r"ahead\s+(\d+)", body)
            m_behind = re.search(r"behind\s+(\d+)", body)
            if m_ahead:
                ahead = int(m_ahead.group(1))
            if m_behind:
                behind = int(m_behind.group(1))
        return branch, ahead, behind

    @staticmethod
    def _generate_commit_message(porcelain_lines: list[str]) -> str:
        """Gera uma mensagem de commit objetiva a partir dos arquivos alterados."""
        files: list[str] = []
        for line in porcelain_lines:
            raw_path = line[3:].strip() if len(line) > 3 else ""
            if " -> " in raw_path:
                raw_path = raw_path.split(" -> ", 1)[1].strip()
            clean_name = Path(raw_path.strip('"')).name
            if clean_name and clean_name not in files:
                files.append(clean_name)

        if not files:
            return "chore: atualiza arquivos do projeto"
        if len(files) == 1:
            return f"chore: atualiza {files[0]}"
        if len(files) <= 3:
            return f"chore: atualiza {', '.join(files)}"
        return f"chore: atualiza {len(files)} arquivos ({files[0]}, {files[1]} e mais)"

    def git_status_project(self, project_name: str) -> dict[str, Any]:
        """Consulta branch e arquivos pendentes de um projeto Git localizado no Desktop."""
        repo, available = self._find_git_project(project_name)
        if repo is None:
            avail_txt = f" Projetos disponíveis: {', '.join(available[:8])}." if available else ""
            return {
                "ok": False,
                "error": f"Não encontrei o repositório Git '{project_name}' no Desktop.{avail_txt}",
                "available_projects": available[:10],
            }

        ok_br, br_out, br_err = self._run_git_safe(repo, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=15)
        ok_st, st_out, st_err = self._run_git_safe(repo, ["status", "--short", "--branch"], timeout=15)
        if not ok_st:
            return {
                "ok": False,
                "project": repo.name,
                "error": sanitize_for_api((st_err or st_out or "Falha ao executar git status.")[:300]),
            }

        lines = [ln for ln in st_out.splitlines() if ln.strip()]
        header = lines[0] if lines and lines[0].startswith("## ") else ""
        branch_hdr, ahead, behind = self._parse_git_branch_header(header)
        branch = (br_out.strip() if ok_br and br_out.strip() else branch_hdr)
        changed = [ln.strip() for ln in lines[1:]] if header else [ln.strip() for ln in lines]

        if not changed and ahead == 0 and behind == 0:
            detail = f"Branch {branch} limpa e sincronizada."
            spoken = f"O projeto {repo.name} está na branch {branch}, limpo e sem alterações pendentes."
        else:
            parts = [f"O projeto {repo.name} está na branch {branch}"]
            if changed:
                parts.append(f"com {len(changed)} arquivo{'s' if len(changed) != 1 else ''} alterado{'s' if len(changed) != 1 else ''}")
            else:
                parts.append("sem arquivos pendentes")
            if ahead:
                parts.append(f"e {ahead} commit{'s' if ahead != 1 else ''} pronto{'s' if ahead != 1 else ''} para subir")
            if behind:
                parts.append(f"e {behind} commit{'s' if behind != 1 else ''} atrás do remoto")
            spoken = " ".join(parts) + "."
            detail = spoken

        return {
            "ok": True,
            "project": repo.name,
            "path": str(repo),
            "branch": branch,
            "clean": len(changed) == 0,
            "changed_count": len(changed),
            "ahead": ahead,
            "behind": behind,
            "files": changed[:15],
            "detail": detail,
            "spoken_text": spoken,
        }

    def git_sync_project(self, project_name: str, commit_message: str = "") -> dict[str, Any]:
        """Executa git status, git add -A, git commit e git push seguros em um projeto do Desktop."""
        repo, available = self._find_git_project(project_name)
        if repo is None:
            avail_txt = f" Projetos disponíveis: {', '.join(available[:8])}." if available else ""
            return {
                "ok": False,
                "error": f"Não encontrei o repositório Git '{project_name}' no Desktop.{avail_txt}",
                "available_projects": available[:10],
            }

        ok_br, br_out, br_err = self._run_git_safe(repo, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=15)
        if not ok_br:
            return {
                "ok": False,
                "project": repo.name,
                "error": sanitize_for_api((br_err or br_out or "Não consegui identificar a branch atual.")[:300]),
            }
        branch = br_out.strip() or "main"
        if branch == "HEAD":
            return {
                "ok": False,
                "project": repo.name,
                "branch": branch,
                "error": f"O projeto {repo.name} está em detached HEAD. Selecione uma branch antes de sincronizar.",
            }

        ok_st, st_out, st_err = self._run_git_safe(repo, ["status", "--porcelain"], timeout=15)
        if not ok_st:
            return {
                "ok": False,
                "project": repo.name,
                "branch": branch,
                "error": sanitize_for_api((st_err or st_out or "Falha ao ler git status.")[:300]),
            }

        porcelain_lines = [ln for ln in st_out.splitlines() if ln.strip()]
        committed = False
        final_msg = ""

        if porcelain_lines:
            ok_add, add_out, add_err = self._run_git_safe(repo, ["add", "-A"], timeout=30)
            if not ok_add:
                return {
                    "ok": False,
                    "project": repo.name,
                    "branch": branch,
                    "step": "add",
                    "error": sanitize_for_api((add_err or add_out or "Falha no git add -A.")[:300]),
                }

            clean_msg = re.sub(r"[\r\n]+", " ", (commit_message or "")).strip()
            final_msg = clean_msg or self._generate_commit_message(porcelain_lines)
            ok_cm, cm_out, cm_err = self._run_git_safe(repo, ["commit", "-m", final_msg], timeout=30)
            if not ok_cm:
                err_txt = sanitize_for_api((cm_err or cm_out or "Falha no git commit.")[:300])
                return {
                    "ok": False,
                    "project": repo.name,
                    "branch": branch,
                    "step": "commit",
                    "error": err_txt,
                }
            committed = True

        # Verifica se há commits para subir quando não houve commit novo
        ok_sb, sb_out, _ = self._run_git_safe(repo, ["status", "--short", "--branch"], timeout=15)
        header = sb_out.splitlines()[0] if ok_sb and sb_out.splitlines() else ""
        _, ahead, _ = self._parse_git_branch_header(header)

        if not committed and ahead == 0:
            spoken = f"O projeto {repo.name} na branch {branch} já está limpo e sincronizado com o GitHub."
            return {
                "ok": True,
                "project": repo.name,
                "branch": branch,
                "committed": False,
                "pushed": False,
                "changed_count": 0,
                "detail": spoken,
                "spoken_text": spoken,
            }

        ok_push, push_out, push_err = self._run_git_safe(repo, ["push"], timeout=45)
        if not ok_push:
            err_txt = sanitize_for_api((push_err or push_out or "Falha no git push.")[:300])
            return {
                "ok": False,
                "project": repo.name,
                "branch": branch,
                "committed": committed,
                "commit_message": final_msg,
                "pushed": False,
                "step": "push",
                "error": err_txt,
            }

        self.agent.storage.log_action(
            "voice_tool",
            "git_sync_project",
            f"Git sync {repo.name} ({branch})",
            "applied",
            final_msg or "push pendente",
        )
        if committed:
            spoken = (
                f"Pronto! Salvei {len(porcelain_lines)} alteração"
                f"{'ões' if len(porcelain_lines) != 1 else ''} e subi o projeto {repo.name} "
                f"na branch {branch} para o GitHub."
            )
        else:
            spoken = f"Pronto! Subi os commits pendentes do projeto {repo.name} na branch {branch} para o GitHub."

        return {
            "ok": True,
            "project": repo.name,
            "branch": branch,
            "committed": committed,
            "commit_message": final_msg,
            "pushed": True,
            "changed_count": len(porcelain_lines),
            "detail": spoken,
            "spoken_text": spoken,
        }

    # ------------------------------------------------------------------
    # 8. Captura de Clipboard (pyperclip) + Ponte Cliente MCP Obsidian
    # ------------------------------------------------------------------
    def ler_clipboard(self, max_chars: int = 12000) -> dict[str, Any]:
        """Lê o texto atual da área de transferência (Ctrl+C) via pyperclip."""
        try:
            import pyperclip

            raw = pyperclip.paste()
        except Exception as exc:
            return {"ok": False, "error": f"Falha ao acessar a área de transferência via pyperclip: {exc}"}

        normalized = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not normalized:
            return {
                "ok": False,
                "error": "A área de transferência (Ctrl+C) está vazia ou não contém texto.",
            }

        safe_full = sanitize_for_api(normalized)
        self._last_clipboard_text = safe_full

        limit = max(500, min(int(max_chars or 12000), 25000))
        preview = safe_full[:limit]
        return {
            "ok": True,
            "total_chars": len(safe_full),
            "truncado_para_leitura": len(safe_full) > limit,
            "conteudo_clipboard": preview,
            "instrucao_salvamento": (
                "Para gravar o texto copiado integral sem truncar nem gastar tokens reescrevendo tudo, "
                "chame salvar_conversa passando conteudo_completo='[CLIPBOARD]'."
            ),
        }

    def _sanitize_mcp_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Aplica filtro anti-vazamento de segredos sobre textos retornados pelo servidor MCP."""
        cleaned: dict[str, Any] = {}
        for key, val in payload.items():
            if isinstance(val, str):
                cleaned[key] = sanitize_for_api(val)
            elif isinstance(val, list):
                new_list = []
                for item in val:
                    if isinstance(item, dict):
                        new_list.append(
                            {
                                ik: (sanitize_for_api(iv) if isinstance(iv, str) else iv)
                                for ik, iv in item.items()
                            }
                        )
                    elif isinstance(item, str):
                        new_list.append(sanitize_for_api(item))
                    else:
                        new_list.append(item)
                cleaned[key] = new_list
            else:
                cleaned[key] = val
        return cleaned

    def _execute_mcp_tool(self, name: str, params: dict[str, Any]) -> dict[str, Any]:
        """Encaminha chamadas de ferramentas ao servidor MCP (`mcp_obsidian_server.py`)."""
        call_args = dict(params)

        if name == "salvar_conversa":
            raw_tags = call_args.get("tags")
            if isinstance(raw_tags, str):
                call_args["tags"] = [t.strip() for t in re.split(r"[,;]+", raw_tags) if t.strip()]
            elif not isinstance(raw_tags, list):
                call_args["tags"] = []
            else:
                call_args["tags"] = [str(t) for t in raw_tags if str(t).strip()]

            raw_full = str(call_args.get("conteudo_completo") or "").strip()
            placeholder_tokens = {"[clipboard]", "{{clipboard}}", "<clipboard>", "[area_de_transferencia]", "clipboard"}
            if not raw_full or raw_full.lower() in placeholder_tokens:
                if not self._last_clipboard_text:
                    clip_res = self.ler_clipboard()
                    if not clip_res.get("ok"):
                        return clip_res
                call_args["conteudo_completo"] = self._last_clipboard_text

        res = self.mcp_obsidian.call_tool(name, call_args)
        if name == "salvar_conversa" and res.get("ok"):
            self._last_clipboard_text = ""
            self.agent.storage.log_action(
                "mcp_tool",
                "salvar_conversa",
                f"Obsidian MCP: {res.get('caminho_relativo') or res.get('arquivo')}",
                "applied",
                "",
            )
        return self._sanitize_mcp_payload(res)

    # ------------------------------------------------------------------
    # Dispatcher & Declarações JSON Schema (Gemini + Groq Function Calling)
    # ------------------------------------------------------------------
    def execute(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        params = args or {}
        if name == "ler_clipboard":
            try:
                return self.ler_clipboard(int(params.get("max_chars", 12000)))
            except Exception as exc:
                log.exception("Erro ao ler clipboard")
                return {"ok": False, "error": f"Erro em ler_clipboard: {exc}"}

        if self.mcp_obsidian.has_tool(name):
            try:
                return self._execute_mcp_tool(name, params)
            except Exception as exc:
                log.exception("Erro ao executar ferramenta MCP '%s'", name)
                return {"ok": False, "error": f"Erro MCP em {name}: {exc}"}

        dispatch: dict[str, Callable[..., dict[str, Any]]] = {
            "get_system_status": lambda: self.get_system_status(),
            "get_health_report": lambda: self.get_health_report(),
            "liberar_ram": lambda: self.liberar_ram(),
            "esfriar_cpu": lambda: self.esfriar_cpu(aggressive=bool(params.get("aggressive", False))),
            "set_thermal_profile": lambda: self.set_thermal_profile(str(params.get("profile_id", ""))),
            "set_dry_run_mode": lambda: self.set_dry_run_mode(bool(params.get("enabled", True))),
            "restore_factory_defaults": lambda: self.restore_factory_defaults(),
            "limpar_temporarios": lambda: self.limpar_temporarios(),
            "reiniciar_explorer": lambda: self.reiniciar_explorer(),
            "resetar_dns": lambda: self.resetar_dns(),
            "get_top_processes": lambda: self.get_top_processes(
                str(params.get("sort_by", "cpu")), int(params.get("limit", 5))
            ),
            "encerrar_processo": lambda: self.encerrar_processo(
                str(params.get("target", "")), int(params.get("pid", 0)), force=bool(params.get("force", True))
            ),
            "destravar_pc": lambda: self.destravar_pc(),
            "list_open_windows": lambda: self.list_open_windows(),
            "open_app": lambda: self.open_app(str(params.get("app_name", ""))),
            "start_candivest": lambda: self.start_candivest(),
            "open_path": lambda: self.open_path(str(params.get("query", ""))),
            "open_url": lambda: self.open_url(str(params.get("url_or_search", ""))),
            "search_youtube": lambda: self.search_youtube(str(params.get("query", ""))),
            "run_shortcut": lambda: self.run_shortcut(str(params.get("action", "")), int(params.get("steps", 5))),
            "git_status_project": lambda: self.git_status_project(str(params.get("project_name", ""))),
            "git_sync_project": lambda: self.git_sync_project(
                str(params.get("project_name", "")), str(params.get("commit_message", ""))
            ),
            "focus_window": lambda: self.focus_window(str(params.get("query", ""))),
            "close_app": lambda: self.close_app(str(params.get("target", "")), force=bool(params.get("force", False))),
            "list_files": lambda: self.list_files(str(params.get("path", "")), str(params.get("pattern", "*"))),
            "read_text_file": lambda: self.read_text_file(str(params.get("path", "")), int(params.get("max_chars", 1200))),
            "write_text_file": lambda: self.write_text_file(
                str(params.get("path", "")), str(params.get("content", "")), overwrite=bool(params.get("overwrite", False))
            ),
            "delete_file": lambda: self.delete_file(str(params.get("path", ""))),
            "run_shell_command": lambda: self.run_shell_command(
                str(params.get("command", "")), str(params.get("shell", "powershell"))
            ),
            "obsidian_list_notes": lambda: self.obsidian_list_notes(
                str(params.get("subfolder", "")), str(params.get("query", ""))
            ),
            "obsidian_read_note": lambda: self.obsidian_read_note(str(params.get("note", ""))),
            "obsidian_write_note": lambda: self.obsidian_write_note(
                str(params.get("note", "")), str(params.get("content", "")), str(params.get("mode", "append"))
            ),
            "get_market_summary": lambda: self.get_market_summary(),
            "get_top_b3_stock": lambda: self.get_top_b3_stock(),
            "get_stock_analysis": lambda: self.get_stock_analysis(str(params.get("ticker", ""))),
        }
        fn = dispatch.get(name)
        if fn is None:
            return {"ok": False, "error": f"Ferramenta desconhecida: {name}"}
        try:
            return fn()
        except Exception as exc:
            log.exception("Erro ao executar ferramenta '%s'", name)
            return {"ok": False, "error": f"Erro em {name}: {exc}"}

    @staticmethod
    def get_builtin_tool_declarations() -> list[dict[str, Any]]:
        """Declarações nativas enxutas de Function Calling (mínimo de tokens por schema)."""
        return [
            {
                "name": "ler_clipboard",
                "description": "Lê o texto copiado atualmente na área de transferência do sistema (Ctrl+C / Clipboard).",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_system_status",
                "description": "Telemetria atual do PC: CPU, temperatura, RAM, disco, bateria e perfil térmico.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_health_report",
                "description": "Score de saúde e alertas de desgaste do hardware.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "liberar_ram",
                "description": "Libera memória RAM sem fechar programas.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "esfriar_cpu",
                "description": "Ativa perfil silencioso e reduz aquecimento da CPU.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "aggressive": {"type": "boolean", "description": "True para resfriamento máximo."}
                    },
                },
            },
            {
                "name": "set_thermal_profile",
                "description": "Muda perfil térmico do IA-HARD.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "profile_id": {
                            "type": "string",
                            "enum": ["quiet", "balanced", "performance", "auto"],
                        }
                    },
                    "required": ["profile_id"],
                },
            },
            {
                "name": "set_dry_run_mode",
                "description": "Ativa/desativa modo simulação (Dry-Run).",
                "parameters": {
                    "type": "object",
                    "properties": {"enabled": {"type": "boolean"}},
                    "required": ["enabled"],
                },
            },
            {
                "name": "restore_factory_defaults",
                "description": "Restaura energia e ventoinha ao padrão de fábrica.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "limpar_temporarios",
                "description": "Limpa a pasta %TEMP% de arquivos temporários e informa o espaço liberado.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "reiniciar_explorer",
                "description": "Reinicia o explorer.exe para destravar barra de tarefas e janelas do Windows.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "resetar_dns",
                "description": "Roda ipconfig /flushdns para resetar cache de rede e DNS.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_top_processes",
                "description": "Lista os processos que mais puxam CPU ou RAM e detecta apps travados ou vilões de calor.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "sort_by": {"type": "string", "enum": ["cpu", "ram"]},
                        "limit": {"type": "integer"},
                    },
                },
            },
            {
                "name": "encerrar_processo",
                "description": "Encerra com segurança um processo travado ou pesado pelo nome ou PID (bloqueia processos do sistema).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string"},
                        "pid": {"type": "integer"},
                        "force": {"type": "boolean"},
                    },
                },
            },
            {
                "name": "destravar_pc",
                "description": "Diagnostica lentidão/travamento, otimiza a RAM na hora, contém vilões de fundo e aponta o processo culpado.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "list_open_windows",
                "description": "Lista janelas abertas no Windows.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "open_app",
                "description": (
                    "Abre aplicativo local do Windows (Spotify, VS Code, Chrome, Edge, Obsidian, Explorador de Arquivos, "
                    "Discord, Calculadora, Terminal) ou site conhecido."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "app_name": {
                            "type": "string",
                            "description": "Nome do aplicativo ou pasta comum (ex: spotify, vscode, chrome, edge, explorador).",
                        }
                    },
                    "required": ["app_name"],
                },
            },
            {
                "name": "start_candivest",
                "description": "Inicia servidor e painel web do Candivest.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "open_path",
                "description": "Abre o Explorador de Arquivos ou uma pasta/arquivo específico do usuário (Desktop, Downloads, Documentos).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Nome da pasta, arquivo ou caminho (ex: downloads, documentos, explorador).",
                        }
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "search_youtube",
                "description": (
                    "Pesquisa vídeos ou músicas diretamente no YouTube abrindo "
                    "https://www.youtube.com/results?search_query=..."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Termo exato para pesquisar no YouTube.",
                        }
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "open_url",
                "description": (
                    "Abre uma URL https://, site conhecido (YouTube, Gmail, GitHub, TradingView) ou faz pesquisa no Google."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url_or_search": {
                            "type": "string",
                            "description": "URL completa, nome de site conhecido ou termo de busca.",
                        }
                    },
                    "required": ["url_or_search"],
                },
            },
            {
                "name": "run_shortcut",
                "description": "Controla mídia (play/pause, próxima, anterior), volume (aumentar, diminuir, mudo) e atalhos do Windows.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["next", "previous", "play_pause", "mute", "vol_up", "vol_down", "show_desktop", "win_e", "alt_tab", "lock_pc"],
                        },
                        "steps": {"type": "integer", "description": "Passos de volume (padrão 5)."},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "git_status_project",
                "description": (
                    "Verifica branch atual e alterações pendentes (git status) de um projeto Git no Desktop "
                    "(ex: IA-HARD, CandInvest)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_name": {
                            "type": "string",
                            "description": "Nome da pasta/projeto Git no Desktop (ex: IA-HARD, CandInvest).",
                        }
                    },
                    "required": ["project_name"],
                },
            },
            {
                "name": "git_sync_project",
                "description": (
                    "Salva e sobe atualizações de um projeto Git no Desktop para o GitHub "
                    "(git status, git add -A, git commit e git push seguros, sem comandos destrutivos)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "project_name": {
                            "type": "string",
                            "description": "Nome da pasta/projeto Git no Desktop (ex: IA-HARD, CandInvest).",
                        },
                        "commit_message": {
                            "type": "string",
                            "description": "Mensagem opcional do commit; deixe vazio para gerar automaticamente.",
                        },
                    },
                    "required": ["project_name"],
                },
            },
            {
                "name": "focus_window",
                "description": "Foca janela aberta pelo nome ou título.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
            {
                "name": "close_app",
                "description": "Fecha aplicativo aberto (pede confirmação).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string"},
                        "force": {"type": "boolean"},
                    },
                    "required": ["target"],
                },
            },
            {
                "name": "list_files",
                "description": "Lista arquivos de uma pasta (padrão Desktop).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "pattern": {"type": "string"},
                    },
                },
            },
            {
                "name": "read_text_file",
                "description": "Lê arquivo de texto local.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "write_text_file",
                "description": "Cria ou sobrescreve arquivo de texto comum fora do Obsidian (ex: Desktop).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "content": {"type": "string"},
                        "overwrite": {"type": "boolean"},
                    },
                    "required": ["path", "content"],
                },
            },
            {
                "name": "delete_file",
                "description": "Apaga arquivo local (pede confirmação).",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "run_shell_command",
                "description": "Executa comando PowerShell ou CMD (pede confirmação).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string"},
                        "shell": {"type": "string", "enum": ["powershell", "cmd"]},
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "get_market_summary",
                "description": "Resumo atual do mercado (Ibovespa, Dólar e S&P 500).",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_top_b3_stock",
                "description": "Maior alta do dia na B3 com liquidez.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_stock_analysis",
                "description": "Cotação e recomendação técnica diária de ação da B3.",
                "parameters": {
                    "type": "object",
                    "properties": {"ticker": {"type": "string"}},
                    "required": ["ticker"],
                },
            },
        ]

    def get_tool_declarations(self) -> list[dict[str, Any]]:
        """Mescla ferramentas locais do Zé com ferramentas descobertas automaticamente via servidor MCP."""
        decls = self.get_builtin_tool_declarations()
        seen_names = {d["name"] for d in decls}
        for mcp_decl in self.mcp_obsidian.list_tool_declarations():
            tname = mcp_decl.get("name")
            if tname and tname not in seen_names:
                decls.append(mcp_decl)
                seen_names.add(tname)
        return decls


_OBSIDIAN_MCP_DOMAIN_RE = re.compile(
    r"\b(obsidian|vault|cofre|historico(?:[\s-]?ia)?|conversas?|bate[\s-]?papos?|chats?|"
    r"copi(?:ei|ou|ado|ada|ar|e)|colad[oa]|ctrl\s*\+?\s*c|control\s*c|clipboard|area de transferencia|transferencia|"
    r"resum(?:e|a|ir|o|iu)|notas?|anotac(?:ao|oes)|anot(?:a|ar|e)|caderno|markdown|"
    r"lembr(?:a|ar|e)|pux(?:a|ar|e)|resgat(?:a|ar|e)|recuper(?:a|ar|e)|"
    r"salvei|salvou|salvas|guardei|guardad[oa]s?|falamos|conversamos|discutimos|estudamos|"
    r"assuntos?\s+(?:passados?|antigos?|anteriores?)|conversas?\s+antigas?)\b|\.md\b"
)

_EXPLICIT_WEB_OR_APP_RE = re.compile(
    r"\b(google|youtube|site|url|navegador|chrome|edge|firefox|brave|internet|web|online|gmail|github|"
    r"netflix|linkedin|chatgpt|tradingview|drive|planilhas|agenda|status\s*invest|investidor\s*10|"
    r"spotify|discord|vscode|whatsapp|calculadora|notepad|bloco de notas|janela|programa|aplicativo|app|video|canal)\b|https?://"
)

_TOOL_DOMAIN_RULES: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (
        _OBSIDIAN_MCP_DOMAIN_RE,
        ("ler_clipboard", "salvar_conversa", "buscar_conversas", "ler_conversa"),
    ),
    (
        re.compile(
            r"\b(pc|computador|notebook|maquina|sistema|ia[\s-]?hard|cpu|processador|ram|memoria|temperatura|quente|esquentando|"
            r"esfri(?:a|ar)|resfri(?:a|ar)|cooler|ventoinha|fan|bateria|tomada|energia|powercfg|perfil|termico|saude|hardware|"
            r"desgaste|disco|ssd|gpu|lento|lerdo|travando|travou|engasgando|gargalo|otimiz(?:a|ar)|dry[\s-]?run|simulacao|fabrica|"
            r"processos?|vilao|viloes|puxando|consumindo|temporarios?|temp|dns|rede|explorer|barra de tarefas)\b"
        ),
        (
            "get_system_status",
            "get_health_report",
            "get_top_processes",
            "liberar_ram",
            "destravar_pc",
            "limpar_temporarios",
            "reiniciar_explorer",
            "resetar_dns",
            "encerrar_processo",
            "esfriar_cpu",
            "set_thermal_profile",
            "set_dry_run_mode",
            "restore_factory_defaults",
        ),
    ),
    (
        re.compile(
            r"\b(arquivos?|pastas?|diretorios?|explorador|explorer|desktop|area de trabalho|downloads?|documentos|imagens|fotos|"
            r"videos|musicas|apag(?:a|ar)|delet(?:a|ar)|exclu(?:i|ir)|sobrescrev(?:e|er)|grav(?:a|ar)\s+arquivo|"
            r"salv(?:a|ar)\s+(?:um\s+|o\s+)?arquivo|cri(?:a|ar)\s+arquivo|l(?:e|er)\s+(?:o\s+)?arquivo)\b|\.(?:txt|json|csv|log|py|bat|ps1)\b"
        ),
        ("list_files", "read_text_file", "write_text_file", "delete_file", "open_path"),
    ),
    (
        re.compile(
            r"\b(git|github|commit(?:a|ar)?|push|branch|repositorio|repo|sincroniz(?:a|ar)|"
            r"sub(?:e|ir)\s+(?:o\s+|as\s+)?(?:atualizac(?:ao|oes)|alterac(?:ao|oes)|codigo|projeto|mudancas)|"
            r"status\s+do\s+projeto|salv(?:a|ar)\s+(?:no\s+)?github|ia[\s-]?hard|cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest)\b"
        ),
        ("git_status_project", "git_sync_project"),
    ),
    (
        re.compile(r"\b(powershell|cmd|terminal|shell|prompt|comando|script|ipconfig|ping|winget)\b"),
        ("run_shell_command",),
    ),
    (
        re.compile(
            r"\b(mercado|bolsa|bovespa|ibovespa|ibov|dolar|sp\s*500|b3|ac(?:ao|oes)|fiis?|cotac(?:ao|oes)|pregao|tradingview)\b|"
            r"\b[a-z]{4}(?:3|4|5|6|11|34)\b"
        ),
        ("get_market_summary", "get_top_b3_stock", "get_stock_analysis"),
    ),
    (
        re.compile(
            r"\b(abr(?:e|ir|a)|inici(?:a|ar)|execut(?:a|ar)|rod(?:a|ar)|fech(?:a|ar)|encerr(?:a|ar)|mat(?:a|ar)|foc(?:a|ar)|"
            r"coloc(?:a|ar|ue)|poe|bota(?:r)?|acess(?:a|ar)|entr(?:a|ar)|assist(?:e|ir)|mostr(?:a|ar)|"
            r"janelas?|programas?|aplicativos?|apps?|sites?|url|navegador|chrome|edge|firefox|brave|youtube|google|gmail|github|"
            r"netflix|linkedin|chatgpt|drive|planilhas|agenda|video|canal|"
            r"pesquis(?:a|ar|e)|busc(?:a|ar|que)|procur(?:a|ar|e)|cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest|"
            r"musica|faixa|som|volume|mudo|mutar|paus(?:a|ar)|toc(?:a|ar)|tela|bloque(?:ia|ar)|minimiz(?:a|ar)|atalho|"
            r"spotify|discord|vscode|whatsapp|calculadora|bloco de notas|notepad)\b|https?://"
        ),
        (
            "open_app",
            "start_candivest",
            "open_path",
            "search_youtube",
            "open_url",
            "run_shortcut",
            "focus_window",
            "close_app",
            "list_open_windows",
        ),
    ),
)


def select_tool_declarations(user_text: str, declarations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Seleciona apenas as ferramentas cujo domínio corresponde à pergunta; retorna [] em conversa pura."""
    if not declarations:
        return []
    norm = _normalize_query(user_text)
    if not norm:
        return []

    wanted_names: set[str] = set()
    obsidian_matched = bool(_OBSIDIAN_MCP_DOMAIN_RE.search(norm))
    explicit_web_or_app = bool(_EXPLICIT_WEB_OR_APP_RE.search(norm))

    for pattern, tool_names in _TOOL_DOMAIN_RULES:
        if pattern.search(norm):
            # Evita expor open_url (busca no Google) quando o usuário quer buscar conversas no Obsidian
            if (
                obsidian_matched
                and not explicit_web_or_app
                and "open_url" in tool_names
                and not re.search(r"\b(abr(?:e|ir|a)|fech(?:a|ar)|foc(?:a|ar)|musica|volume|tela)\b", norm)
            ):
                continue
            wanted_names.update(tool_names)

    if not wanted_names:
        return []
    return [d for d in declarations if d.get("name") in wanted_names]
