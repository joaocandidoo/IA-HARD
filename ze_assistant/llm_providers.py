"""Gerenciador Multi-IA plugável em tempo real para o assistente Zé.

Suporta provedores nativos Gemini e compatíveis com API OpenAI:
- Gemini (`GEMINI_API_KEY`)
- Groq (`GROQ_API_KEY`)
- OpenAI (`OPENAI_API_KEY`)
- DeepSeek (`DEEPSEEK_API_KEY` -> https://api.deepseek.com)
- OpenRouter (`OPENROUTER_API_KEY` -> https://openrouter.ai/api/v1)

Inclui helper atômico para salvar/atualizar chaves no `.env` sem apagar comentários
ou outras configurações existentes.
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import ENV_PATH, ZeConfig, _load_dotenv_file

_ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_ACTIVE_LINE_RE = re.compile(r"^(\s*)([A-Z][A-Z0-9_]*)\s*=")


@dataclass(frozen=True)
class ProviderSpec:
    provider_id: str
    label: str
    env_key: str
    model_env_key: str
    default_model: str
    suggested_models: tuple[str, ...]
    protocol: str  # "gemini" | "openai"
    base_url: str
    chat_url: str
    extra_headers: tuple[tuple[str, str], ...] = ()


PROVIDER_SPECS: dict[str, ProviderSpec] = {
    "gemini": ProviderSpec(
        provider_id="gemini",
        label="Google Gemini",
        env_key="GEMINI_API_KEY",
        model_env_key="ZE_GEMINI_MODEL",
        default_model="gemini-2.5-flash",
        suggested_models=("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"),
        protocol="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/models",
        chat_url="https://generativelanguage.googleapis.com/v1beta/models",
    ),
    "groq": ProviderSpec(
        provider_id="groq",
        label="Groq",
        env_key="GROQ_API_KEY",
        model_env_key="ZE_GROQ_MODEL",
        default_model="llama-3.3-70b-versatile",
        suggested_models=("llama-3.3-70b-versatile", "llama-3.1-8b-instant", "openai/gpt-oss-120b"),
        protocol="openai",
        base_url="https://api.groq.com/openai/v1",
        chat_url="https://api.groq.com/openai/v1/chat/completions",
    ),
    "openai": ProviderSpec(
        provider_id="openai",
        label="OpenAI",
        env_key="OPENAI_API_KEY",
        model_env_key="ZE_OPENAI_MODEL",
        default_model="gpt-4o-mini",
        suggested_models=("gpt-4o-mini", "gpt-4o"),
        protocol="openai",
        base_url="https://api.openai.com/v1",
        chat_url="https://api.openai.com/v1/chat/completions",
    ),
    "deepseek": ProviderSpec(
        provider_id="deepseek",
        label="DeepSeek",
        env_key="DEEPSEEK_API_KEY",
        model_env_key="ZE_DEEPSEEK_MODEL",
        default_model="deepseek-chat",
        suggested_models=("deepseek-chat", "deepseek-reasoner"),
        protocol="openai",
        base_url="https://api.deepseek.com",
        chat_url="https://api.deepseek.com/chat/completions",
    ),
    "openrouter": ProviderSpec(
        provider_id="openrouter",
        label="OpenRouter",
        env_key="OPENROUTER_API_KEY",
        model_env_key="ZE_OPENROUTER_MODEL",
        default_model="openai/gpt-4o-mini",
        suggested_models=(
            "openai/gpt-4o-mini",
            "openai/gpt-4o",
            "meta-llama/llama-3.3-70b-instruct",
            "deepseek/deepseek-chat",
        ),
        protocol="openai",
        base_url="https://openrouter.ai/api/v1",
        chat_url="https://openrouter.ai/api/v1/chat/completions",
        extra_headers=(
            ("HTTP-Referer", "http://localhost"),
            ("X-Title", "IA-HARD Ze Assistant"),
        ),
    ),
}

PROVIDER_ORDER: tuple[str, ...] = ("gemini", "groq", "openai", "deepseek", "openrouter")

_ENV_KEY_BY_ALIAS: dict[str, str] = {
    **{pid: spec.env_key for pid, spec in PROVIDER_SPECS.items()},
    **{spec.env_key.lower(): spec.env_key for spec in PROVIDER_SPECS.values()},
}


def _format_env_value(val: str) -> str:
    cleaned = re.sub(r"[\r\n]+", " ", str(val or "")).strip()
    if any(ch in cleaned for ch in ("#", '"')) and not (cleaned.startswith('"') and cleaned.endswith('"')):
        escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return cleaned


def update_env_variables(updates: dict[str, str], env_path: Path = ENV_PATH) -> dict[str, Any]:
    """Salva ou atualiza variáveis no `.env` de forma atômica preservando comentários e linhas existentes."""
    if not updates:
        return {"ok": False, "error": "Nenhuma variável informada para atualizar."}

    normalized: dict[str, str] = {}
    for raw_key, raw_val in updates.items():
        key = (raw_key or "").strip().upper()
        if not _ENV_KEY_RE.match(key):
            return {"ok": False, "error": f"Nome de variável inválido no .env: '{raw_key}'."}
        normalized[key] = _format_env_value(raw_val)

    existing_text = env_path.read_text(encoding="utf-8", errors="replace") if env_path.exists() else ""
    lines = existing_text.splitlines()

    seen_keys: set[str] = set()
    output_lines: list[str] = []

    for line in lines:
        m = _ACTIVE_LINE_RE.match(line)
        if m:
            indent, key = m.group(1), m.group(2)
            if key in normalized:
                if key not in seen_keys:
                    output_lines.append(f"{indent}{key}={normalized[key]}")
                    seen_keys.add(key)
                continue
        output_lines.append(line)

    missing_keys = [k for k in normalized if k not in seen_keys]
    if missing_keys:
        if output_lines and output_lines[-1].strip() != "":
            output_lines.append("")
        for key in missing_keys:
            output_lines.append(f"{key}={normalized[key]}")

    final_content = "\n".join(output_lines) + "\n"
    env_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = env_path.with_suffix(env_path.suffix + ".tmp")
    tmp_path.write_text(final_content, encoding="utf-8")
    os.replace(tmp_path, env_path)

    for key, val in normalized.items():
        clean_runtime = val.strip('"').strip("'")
        os.environ[key] = clean_runtime

    if _DEFAULT_MANAGER is not None:
        _DEFAULT_MANAGER.refresh_from_environ()

    return {
        "ok": True,
        "env_path": str(env_path),
        "updated_keys": list(normalized.keys()),
    }


def save_api_key(provider_or_env_key: str, api_key: str, env_path: Path = ENV_PATH) -> dict[str, Any]:
    """Salva ou atualiza uma chave de API no `.env` (aceita nome do provedor ou da variável)."""
    raw = (provider_or_env_key or "").strip()
    env_key = _ENV_KEY_BY_ALIAS.get(raw.lower(), raw.upper())
    if not _ENV_KEY_RE.match(env_key):
        return {
            "ok": False,
            "error": (
                f"Provedor ou chave desconhecida: '{provider_or_env_key}'. "
                f"Use um de: {', '.join(PROVIDER_ORDER)}."
            ),
        }
    res = update_env_variables({env_key: (api_key or "").strip()}, env_path=env_path)
    if not res.get("ok"):
        return res
    return {
        "ok": True,
        "env_key": env_key,
        "configured": bool((api_key or "").strip()),
        "env_path": str(env_path),
    }


class LLMProviderManager:
    """Gerencia provedores Multi-IA, seleção de modelo ativo em tempo real e ordem de fallback."""

    def __init__(self, config: ZeConfig | None = None, env_path: Path = ENV_PATH) -> None:
        self._lock = threading.RLock()
        self.env_path = getattr(config, "env_path", None) or env_path
        _load_dotenv_file(self.env_path)
        self._keys: dict[str, str] = {}
        self._selected_models: dict[str, str] = {}
        self._cooldown_until: dict[str, float] = {p: 0.0 for p in PROVIDER_ORDER}
        self._active_provider: str = "gemini"
        self._init_state(config)

    def _init_state(self, config: ZeConfig | None) -> None:
        cfg_keys = {
            "gemini": getattr(config, "gemini_api_key", "") if config else "",
            "groq": getattr(config, "groq_api_key", "") if config else "",
            "openai": getattr(config, "openai_api_key", "") if config else "",
            "deepseek": getattr(config, "deepseek_api_key", "") if config else "",
            "openrouter": getattr(config, "openrouter_api_key", "") if config else "",
        }
        cfg_models = {
            "gemini": getattr(config, "gemini_model", "") if config else "",
            "groq": getattr(config, "groq_model", "") if config else "",
            "openai": getattr(config, "openai_model", "") if config else "",
            "deepseek": getattr(config, "deepseek_model", "") if config else "",
            "openrouter": getattr(config, "openrouter_model", "") if config else "",
        }

        for pid in PROVIDER_ORDER:
            spec = PROVIDER_SPECS[pid]
            key_val = (cfg_keys.get(pid) or os.getenv(spec.env_key, "")).strip()
            model_val = (cfg_models.get(pid) or os.getenv(spec.model_env_key, "") or spec.default_model).strip()
            self._keys[pid] = key_val
            self._selected_models[pid] = model_val or spec.default_model

        preferred_prov = (
            (getattr(config, "active_provider", "") if config else "")
            or os.getenv("ZE_ACTIVE_PROVIDER", "")
            or "gemini"
        ).strip().lower()
        preferred_model = (
            (getattr(config, "active_model", "") if config else "")
            or os.getenv("ZE_ACTIVE_MODEL", "")
        ).strip()

        if preferred_prov not in PROVIDER_SPECS:
            preferred_prov = "gemini"

        if self._keys.get(preferred_prov):
            self._active_provider = preferred_prov
        else:
            first_ready = next((p for p in PROVIDER_ORDER if self._keys.get(p)), preferred_prov)
            self._active_provider = first_ready

        if preferred_model and self._active_provider == preferred_prov:
            self._selected_models[self._active_provider] = preferred_model

    def sync_from_config(self, config: ZeConfig) -> None:
        with self._lock:
            self._init_state(config)

    def refresh_from_environ(self) -> None:
        with self._lock:
            for pid in PROVIDER_ORDER:
                spec = PROVIDER_SPECS[pid]
                env_val = os.getenv(spec.env_key)
                if env_val is not None:
                    self._keys[pid] = env_val.strip()
                env_model = os.getenv(spec.model_env_key, "").strip()
                if env_model and not self._selected_models.get(pid):
                    self._selected_models[pid] = env_model
            if not self._keys.get(self._active_provider):
                first_ready = next((p for p in PROVIDER_ORDER if self._keys.get(p)), None)
                if first_ready:
                    self._active_provider = first_ready

    def get_api_key(self, provider: str) -> str:
        with self._lock:
            return self._keys.get(provider, "")

    def get_spec(self, provider: str) -> ProviderSpec:
        return PROVIDER_SPECS[provider]

    def get_provider_model(self, provider: str) -> str:
        with self._lock:
            spec = PROVIDER_SPECS[provider]
            return self._selected_models.get(provider) or spec.default_model

    def _models_for_provider(self, provider: str) -> list[str]:
        spec = PROVIDER_SPECS[provider]
        current = self._selected_models.get(provider) or spec.default_model
        ordered: list[str] = []
        for candidate in (current, *spec.suggested_models):
            clean = (candidate or "").strip()
            if clean and clean not in ordered:
                ordered.append(clean)
        return ordered

    def get_available_models(self, only_configured: bool = False) -> list[dict[str, Any]]:
        """Lista modelos por provedor; provedores sem chave aparecem marcados como 'configurar API'."""
        with self._lock:
            items: list[dict[str, Any]] = []
            for pid in PROVIDER_ORDER:
                spec = PROVIDER_SPECS[pid]
                configured = bool(self._keys.get(pid))
                if only_configured and not configured:
                    continue
                active_model_for_pid = self._selected_models.get(pid) or spec.default_model
                for model_id in self._models_for_provider(pid):
                    is_active = configured and (pid == self._active_provider) and (model_id == active_model_for_pid)
                    status = "ativo" if is_active else ("disponível" if configured else "configurar API")
                    suffix = "" if configured else " (configurar API)"
                    items.append(
                        {
                            "provider": pid,
                            "provider_label": spec.label,
                            "model": model_id,
                            "configured": configured,
                            "active": is_active,
                            "status": status,
                            "env_key": spec.env_key,
                            "label": f"{spec.label} — {model_id}{suffix}",
                        }
                    )
            return items

    def get_active_model(self) -> dict[str, Any]:
        """Retorna o provedor e modelo atualmente ativos."""
        with self._lock:
            pid = self._active_provider
            spec = PROVIDER_SPECS[pid]
            model_id = self._selected_models.get(pid) or spec.default_model
            configured = bool(self._keys.get(pid))
            return {
                "provider": pid,
                "provider_label": spec.label,
                "model": model_id,
                "protocol": spec.protocol,
                "configured": configured,
                "status": "ativo" if configured else "configurar API",
                "env_key": spec.env_key,
            }

    def set_active_model(
        self,
        provider: str,
        model: str | None = None,
        persist: bool = False,
    ) -> dict[str, Any]:
        """Troca o provedor e modelo ativos em tempo real (com validação de chave)."""
        pid = (provider or "").strip().lower()
        if pid not in PROVIDER_SPECS:
            return {
                "ok": False,
                "error": f"Provedor inválido '{provider}'. Opções: {', '.join(PROVIDER_ORDER)}.",
            }

        spec = PROVIDER_SPECS[pid]
        with self._lock:
            self.refresh_from_environ()
            if not self._keys.get(pid):
                return {
                    "ok": False,
                    "provider": pid,
                    "env_key": spec.env_key,
                    "status": "configurar API",
                    "error": f"Chave {spec.env_key} não configurada no .env (configurar API).",
                }

            chosen_model = (model or "").strip() or self._selected_models.get(pid) or spec.default_model
            self._active_provider = pid
            self._selected_models[pid] = chosen_model
            self._cooldown_until[pid] = 0.0

        if persist:
            update_env_variables(
                {
                    "ZE_ACTIVE_PROVIDER": pid,
                    "ZE_ACTIVE_MODEL": chosen_model,
                    spec.model_env_key: chosen_model,
                },
                env_path=self.env_path,
            )

        return {"ok": True, **self.get_active_model()}

    def mark_rate_limited(self, provider: str, cooldown_sec: float = 60.0) -> None:
        with self._lock:
            if provider in self._cooldown_until:
                self._cooldown_until[provider] = time.monotonic() + max(1.0, cooldown_sec)

    def clear_cooldown(self, provider: str) -> None:
        with self._lock:
            if provider in self._cooldown_until:
                self._cooldown_until[provider] = 0.0

    def get_ordered_candidates(self) -> list[tuple[ProviderSpec, str, str]]:
        """Retorna lista ordenada de (spec, model, api_key) com provedor ativo primeiro e fallback automático."""
        with self._lock:
            configured_pids: list[str] = []
            if self._keys.get(self._active_provider):
                configured_pids.append(self._active_provider)
            for pid in PROVIDER_ORDER:
                if pid not in configured_pids and self._keys.get(pid):
                    configured_pids.append(pid)

            now = time.monotonic()
            ready = [p for p in configured_pids if now >= self._cooldown_until.get(p, 0.0)]
            cooling = [p for p in configured_pids if p not in ready]

            return [
                (
                    PROVIDER_SPECS[pid],
                    self._selected_models.get(pid) or PROVIDER_SPECS[pid].default_model,
                    self._keys[pid],
                )
                for pid in (ready + cooling)
            ]


_MANAGER_INIT_LOCK = threading.Lock()
_DEFAULT_MANAGER: LLMProviderManager | None = None


def get_provider_manager(config: ZeConfig | None = None) -> LLMProviderManager:
    """Obtém (e opcionalmente sincroniza) o gerenciador global Multi-IA."""
    global _DEFAULT_MANAGER
    with _MANAGER_INIT_LOCK:
        if _DEFAULT_MANAGER is None:
            _DEFAULT_MANAGER = LLMProviderManager(config=config)
        elif config is not None:
            _DEFAULT_MANAGER.sync_from_config(config)
        return _DEFAULT_MANAGER


def get_available_models(only_configured: bool = False) -> list[dict[str, Any]]:
    return get_provider_manager().get_available_models(only_configured=only_configured)


def get_active_model() -> dict[str, Any]:
    return get_provider_manager().get_active_model()


def set_active_model(provider: str, model: str | None = None, persist: bool = False) -> dict[str, Any]:
    return get_provider_manager().set_active_model(provider=provider, model=model, persist=persist)
