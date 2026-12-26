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
from urllib.parse import quote_plus

from agent.ai_engine import IAHardAgent
from agent.config import PROTECTED_PROCESSES
from agent.win32_native import is_admin, run_command, run_powershell

from .config import ZeConfig
from .market_tv import MarketTVService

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
}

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
    ) -> None:
        self.agent = agent
        self.config = config
        self.confirm_fn = confirm_fn
        self.market = MarketTVService()

    def close(self) -> None:
        self.market.close()

    def _confirm_destructive(self, action_type: str, summary: str, cmd_preview: str = "") -> tuple[bool, str]:
        approved, heard = self.confirm_fn(summary)
        self.agent.storage.log_action(
            "voice_confirm",
            action_type,
            summary[:140],
            "approved" if approved else "rejected",
            f"Resposta por voz: {heard}",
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

    # ------------------------------------------------------------------
    # 2. Controle de Apps e Janelas (Windows 11)
    # ------------------------------------------------------------------
    def list_open_windows(self) -> dict[str, Any]:
        wins = _enumerate_visible_windows()
        compact = [{"pid": w["pid"], "process": w["process"], "title": w["title"][:80]} for w in wins[:25]]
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
        elif act == "previous":
            _tap(0xB1)
        elif act == "play_pause":
            _tap(0xB3)
        elif act == "mute":
            _tap(0xAD)
        elif act == "vol_up":
            _tap(0xAF, steps)
        elif act == "vol_down":
            _tap(0xAE, steps)
        elif act == "show_desktop":
            _combo(0x5B, 0x44)  # Win + D
        elif act == "win_e":
            _combo(0x5B, 0x45)  # Win + E
        elif act == "alt_tab":
            _combo(0x12, 0x09)  # Alt + Tab
        elif act == "lock_pc":
            user32.LockWorkStation()
        else:
            return {"ok": False, "error": f"Atalho desconhecido: {action}"}

        self.agent.storage.log_action("voice_tool", "run_shortcut", f"Atalho: {act}", "applied", "")
        return {"ok": True, "action": act}

    def open_url(self, url_or_search: str) -> dict[str, Any]:
        """Abre uma URL no navegador padrão ou realiza uma busca no Google."""
        raw = (url_or_search or "").strip()
        if not raw:
            return {"ok": False, "error": "Informe uma URL ou termo para buscar."}

        if raw.lower().startswith(("http://", "https://")):
            target = raw
        elif " " not in raw and "." in raw and not raw.startswith("."):
            target = f"https://{raw}"
        else:
            target = f"https://www.google.com/search?q={quote_plus(raw)}"

        try:
            os.startfile(target)  # type: ignore[attr-defined]
            self.agent.storage.log_action("voice_tool", "open_url", f"Abrir URL: {raw[:100]}", "applied", target)
            return {"ok": True, "url": target, "query": raw}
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
        for item in sorted(target.glob(pattern or "*"))[:40]:
            if item.name.lower() in self.config.sensitive_obsidian_dirs:
                continue
            entries.append({"name": item.name, "is_dir": item.is_dir()})
        return {"ok": True, "directory": str(target), "count": len(entries), "items": entries}

    def read_text_file(self, path: str, max_chars: int = 3000) -> dict[str, Any]:
        target = self._resolve_user_path(path)
        if not target.exists() or not target.is_file():
            return {"ok": False, "error": f"Arquivo não encontrado: {target}"}
        if self._is_sensitive_file(target):
            return {"ok": False, "error": "Leitura bloqueada: arquivo ou pasta sensível protegida antes da API."}

        text = target.read_text(encoding="utf-8", errors="replace")[: max(200, min(max_chars, 6000))]
        return {"ok": True, "path": str(target), "content": sanitize_for_api(text)}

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

        output = sanitize_for_api((out or err or "Sem saída.")[:2500])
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
            if len(notes) >= 40:
                break
        return {"ok": True, "vault": str(vault), "count": len(notes), "notes": notes}

    def obsidian_read_note(self, note: str, max_chars: int = 3500) -> dict[str, Any]:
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

        raw = target.read_text(encoding="utf-8", errors="replace")[: max(200, min(max_chars, 6000))]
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
    # Dispatcher & Declarações JSON Schema (Gemini + Groq Function Calling)
    # ------------------------------------------------------------------
    def execute(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        params = args or {}
        dispatch: dict[str, Callable[..., dict[str, Any]]] = {
            "get_system_status": lambda: self.get_system_status(),
            "get_health_report": lambda: self.get_health_report(),
            "liberar_ram": lambda: self.liberar_ram(),
            "esfriar_cpu": lambda: self.esfriar_cpu(aggressive=bool(params.get("aggressive", False))),
            "set_thermal_profile": lambda: self.set_thermal_profile(str(params.get("profile_id", ""))),
            "set_dry_run_mode": lambda: self.set_dry_run_mode(bool(params.get("enabled", True))),
            "restore_factory_defaults": lambda: self.restore_factory_defaults(),
            "list_open_windows": lambda: self.list_open_windows(),
            "open_app": lambda: self.open_app(str(params.get("app_name", ""))),
            "start_candivest": lambda: self.start_candivest(),
            "open_path": lambda: self.open_path(str(params.get("query", ""))),
            "open_url": lambda: self.open_url(str(params.get("url_or_search", ""))),
            "run_shortcut": lambda: self.run_shortcut(str(params.get("action", "")), int(params.get("steps", 5))),
            "focus_window": lambda: self.focus_window(str(params.get("query", ""))),
            "close_app": lambda: self.close_app(str(params.get("target", "")), force=bool(params.get("force", False))),
            "list_files": lambda: self.list_files(str(params.get("path", "")), str(params.get("pattern", "*"))),
            "read_text_file": lambda: self.read_text_file(str(params.get("path", "")), int(params.get("max_chars", 3000))),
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
    def get_tool_declarations() -> list[dict[str, Any]]:
        """Declarações de Function Calling compatíveis com Gemini API e adaptáveis para Groq/OpenAI."""
        return [
            {
                "name": "get_system_status",
                "description": "Obtém telemetria atual do IA-HARD: temperatura da CPU, uso de CPU, RAM livre/usada, GPU, bateria, perfil térmico e app em foco.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_health_report",
                "description": "Obtém o score de saúde do hardware e alertas de desgaste/upgrade do IA-HARD.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "liberar_ram",
                "description": "Libera memória RAM de forma segura (EmptyWorkingSet) sem fechar aplicativos abertos.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "esfriar_cpu",
                "description": "Esfria a CPU reduzindo teto de clock e Turbo Boost via powercfg e perfil silencioso do IA-HARD.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "aggressive": {
                            "type": "boolean",
                            "description": "Se true, força teto térmico de emergência (70% AC / 60% bateria e ventoinha máxima).",
                        }
                    },
                },
            },
            {
                "name": "set_thermal_profile",
                "description": "Altera o perfil térmico do IA-HARD.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "profile_id": {
                            "type": "string",
                            "enum": ["quiet", "balanced", "performance", "auto"],
                            "description": "Perfil desejado: quiet, balanced, performance ou auto.",
                        }
                    },
                    "required": ["profile_id"],
                },
            },
            {
                "name": "set_dry_run_mode",
                "description": "Ativa ou desativa o modo simulação (Dry-Run) do IA-HARD. Desativar exige confirmação por voz.",
                "parameters": {
                    "type": "object",
                    "properties": {"enabled": {"type": "boolean"}},
                    "required": ["enabled"],
                },
            },
            {
                "name": "restore_factory_defaults",
                "description": "Restaura powercfg e ventoinha para o padrão de fábrica salvo no cofre do IA-HARD (exige confirmação por voz).",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "list_open_windows",
                "description": "Lista as janelas e aplicativos atualmente abertos no Windows.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "open_app",
                "description": "Abre um programa ou aplicativo instalado no Windows (ex: chrome, vscode, obsidian, spotify, discord, calculadora, bloco de notas).",
                "parameters": {
                    "type": "object",
                    "properties": {"app_name": {"type": "string", "description": "Nome do aplicativo ou executável."}},
                    "required": ["app_name"],
                },
            },
            {
                "name": "start_candivest",
                "description": "Inicia o aplicativo Candivest (Candinvest): sobe o servidor local se ainda não estiver rodando e abre o painel no navegador.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "open_path",
                "description": "Abre o Explorador de Arquivos (quando query for vazio, 'arquivos' ou 'explorador') ou localiza e abre qualquer pasta ou arquivo nas pastas do usuário (Desktop, Downloads, Documents, Pictures, Videos, Music, Home).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Nome da pasta, arquivo, caminho ou vazio/'explorador' para abrir o Explorador de Arquivos.",
                        }
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "open_url",
                "description": "Abre qualquer URL http:// ou https:// diretamente no navegador padrão, ou faz uma busca no Google quando recebe texto comum.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url_or_search": {
                            "type": "string",
                            "description": "URL completa (ex: https://youtube.com) ou termo de pesquisa.",
                        }
                    },
                    "required": ["url_or_search"],
                },
            },
            {
                "name": "run_shortcut",
                "description": "Executa atalhos de mídia e teclado no Windows (trocar música, pausar, volume, mudo, mostrar área de trabalho, abrir Explorador com Win+E, alternar janela ou bloquear tela).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["next", "previous", "play_pause", "mute", "vol_up", "vol_down", "show_desktop", "win_e", "alt_tab", "lock_pc"],
                            "description": "Atalho desejado.",
                        },
                        "steps": {
                            "type": "integer",
                            "description": "Quantidade de passos para vol_up ou vol_down (padrão: 5, cerca de 10%).",
                        },
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "focus_window",
                "description": "Traz uma janela aberta para o primeiro plano buscando pelo título ou nome do processo.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "Parte do título ou nome do app."}},
                    "required": ["query"],
                },
            },
            {
                "name": "close_app",
                "description": "Fecha um aplicativo/processo aberto (exige confirmação obrigatória por voz).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": "Nome do aplicativo ou processo."},
                        "force": {"type": "boolean", "description": "Se true, encerra forçadamente (/F)."},
                    },
                    "required": ["target"],
                },
            },
            {
                "name": "list_files",
                "description": "Lista arquivos e pastas em um diretório (padrão: Desktop).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Caminho da pasta (vazio = Desktop)."},
                        "pattern": {"type": "string", "description": "Filtro glob, ex: *.txt ou *."},
                    },
                },
            },
            {
                "name": "read_text_file",
                "description": "Lê conteúdo de um arquivo de texto comum (arquivos sensíveis são bloqueados).",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "Caminho do arquivo."}},
                    "required": ["path"],
                },
            },
            {
                "name": "write_text_file",
                "description": "Cria ou sobrescreve um arquivo de texto. Sobrescrever exige confirmação por voz.",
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
                "description": "Apaga um arquivo (exige confirmação obrigatória por voz).",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "run_shell_command",
                "description": "Executa comando PowerShell ou CMD sob demanda (exige confirmação obrigatória por voz).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "Comando a executar."},
                        "shell": {"type": "string", "enum": ["powershell", "cmd"]},
                    },
                    "required": ["command"],
                },
            },
            {
                "name": "obsidian_list_notes",
                "description": "Lista notas .md no Obsidian Vault (pastas sensíveis são ocultadas automaticamente).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "subfolder": {"type": "string", "description": "Subpasta opcional dentro do vault."},
                        "query": {"type": "string", "description": "Termo de filtro no nome da nota."},
                    },
                },
            },
            {
                "name": "obsidian_read_note",
                "description": "Lê uma nota .md do Obsidian Vault com filtro de privacidade.",
                "parameters": {
                    "type": "object",
                    "properties": {"note": {"type": "string", "description": "Nome ou caminho relativo da nota .md."}},
                    "required": ["note"],
                },
            },
            {
                "name": "obsidian_write_note",
                "description": "Cria, adiciona texto (append) ou sobrescreve uma nota .md no Obsidian Vault.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "note": {"type": "string", "description": "Nome ou caminho relativo da nota .md."},
                        "content": {"type": "string", "description": "Conteúdo Markdown a gravar."},
                        "mode": {"type": "string", "enum": ["append", "create", "overwrite"]},
                    },
                    "required": ["note", "content"],
                },
            },
            {
                "name": "get_market_summary",
                "description": "Obtém o resumo atual do mercado financeiro (Ibovespa, Dólar USD/BRL e S&P 500) via TradingView sem custo de API.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_top_b3_stock",
                "description": "Consulta o scanner da B3 no TradingView para encontrar a ação com maior alta percentual do dia e liquidez relevante.",
                "parameters": {"type": "object", "properties": {}},
            },
            {
                "name": "get_stock_analysis",
                "description": "Busca cotação atual, variação do dia e recomendação técnica diária do TradingView para uma ação da B3.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "ticker": {"type": "string", "description": "Código da ação na B3, ex: PETR4, VALE3, ITUB4, TAEE11."}
                    },
                    "required": ["ticker"],
                },
            },
        ]
