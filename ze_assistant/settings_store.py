"""Repositório central de preferências do usuário do Zé (`data/user_settings.json`)."""

from __future__ import annotations

import json
import os
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from agent.config import DATA_DIR

USER_SETTINGS_PATH = DATA_DIR / "user_settings.json"

_DEFAULT_VOICE: dict[str, Any] = {
    "wake_on_startup": True,
    "tts_enabled": True,
    "muted": False,
}
_DEFAULT_PERSONALITY: dict[str, Any] = {"custom_instructions": ""}
_DEFAULT_WINDOW: dict[str, Any] = {"always_on_top": False}
_DEFAULT_MCP: dict[str, Any] = {"auto_connect": False}


def _norm_key(text: str) -> str:
    plain = "".join(
        ch for ch in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(ch)
    )
    return re.sub(r"\s+", " ", plain).strip().lower()


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _norm_key(text)).strip("-")
    return slug or uuid.uuid4().hex[:8]


def _default_settings() -> dict[str, Any]:
    return {
        "apps_projects": [],
        "voice": dict(_DEFAULT_VOICE),
        "personality": dict(_DEFAULT_PERSONALITY),
        "window": dict(_DEFAULT_WINDOW),
        "mcp": dict(_DEFAULT_MCP),
    }


def _clean_str(value: Any, max_len: int = 500) -> str:
    return str(value or "").strip()[:max_len]


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"1", "true", "sim", "yes", "on"}:
            return True
        if low in {"0", "false", "nao", "não", "no", "off"}:
            return False
    return default


def _sanitize_app_project(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    name = _clean_str(raw.get("name"), 120)
    path = _clean_str(raw.get("path"), 400)
    command = _clean_str(raw.get("command"), 400)
    url = _clean_str(raw.get("url"), 500)
    if not name or not (path or command or url):
        return None
    item_id = _clean_str(raw.get("id"), 64) or _slugify(name)
    return {
        "id": item_id,
        "name": name,
        "path": path,
        "command": command,
        "url": url,
    }


def _validate_settings(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    defaults = _default_settings()

    apps_clean: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    raw_apps = data.get("apps_projects")
    if isinstance(raw_apps, list):
        for item in raw_apps:
            clean = _sanitize_app_project(item)
            if clean and clean["id"] not in seen_ids:
                seen_ids.add(clean["id"])
                apps_clean.append(clean)

    raw_voice = data.get("voice") if isinstance(data.get("voice"), dict) else {}
    voice = {
        "wake_on_startup": _coerce_bool(raw_voice.get("wake_on_startup"), defaults["voice"]["wake_on_startup"]),
        "tts_enabled": _coerce_bool(raw_voice.get("tts_enabled"), defaults["voice"]["tts_enabled"]),
        "muted": _coerce_bool(raw_voice.get("muted"), defaults["voice"]["muted"]),
    }

    raw_pers = data.get("personality") if isinstance(data.get("personality"), dict) else {}
    personality = {
        "custom_instructions": _clean_str(raw_pers.get("custom_instructions"), 2000),
    }

    raw_win = data.get("window") if isinstance(data.get("window"), dict) else {}
    window = {
        "always_on_top": _coerce_bool(raw_win.get("always_on_top"), defaults["window"]["always_on_top"]),
    }

    raw_mcp = data.get("mcp") if isinstance(data.get("mcp"), dict) else {}
    mcp = {
        "auto_connect": _coerce_bool(raw_mcp.get("auto_connect"), defaults["mcp"]["auto_connect"]),
    }

    return {
        "apps_projects": apps_clean,
        "voice": voice,
        "personality": personality,
        "window": window,
        "mcp": mcp,
    }


def load_settings(path: Path | None = None) -> dict[str, Any]:
    """Lê e valida `data/user_settings.json`, retornando padrões seguros se ausente ou corrompido."""
    target = path or USER_SETTINGS_PATH
    if not target.exists():
        return _default_settings()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _default_settings()
    return _validate_settings(raw)


def save_settings(settings: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Valida e grava `data/user_settings.json` de forma atômica."""
    target = path or USER_SETTINGS_PATH
    validated = _validate_settings(settings)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(validated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, target)
    return validated


def update_settings_section(
    section: str,
    updates: dict[str, Any],
    path: Path | None = None,
) -> dict[str, Any]:
    """Atualiza campos de uma seção de `user_settings.json` e persiste de forma atômica."""
    settings = load_settings(path)
    if section not in settings or not isinstance(settings[section], dict):
        raise ValueError(f"Seção de configuração desconhecida: '{section}'.")
    settings[section].update(updates)
    return save_settings(settings, path)


def upsert_app_project(entry: dict[str, Any], path: Path | None = None) -> dict[str, str]:
    """Insere ou atualiza um app/projeto em `apps_projects` e persiste no disco."""
    clean = _sanitize_app_project(entry)
    if clean is None:
        raise ValueError("App/projeto inválido: informe 'name' e ao menos 'path', 'command' ou 'url'.")

    settings = load_settings(path)
    apps: list[dict[str, str]] = list(settings["apps_projects"])
    target_norm = _norm_key(clean["name"])

    replaced = False
    for idx, existing in enumerate(apps):
        if existing["id"] == clean["id"] or _norm_key(existing["name"]) == target_norm:
            clean["id"] = existing["id"] if not entry.get("id") else clean["id"]
            apps[idx] = clean
            replaced = True
            break

    if not replaced:
        existing_ids = {item["id"] for item in apps}
        base_id = clean["id"]
        suffix = 2
        while clean["id"] in existing_ids:
            clean["id"] = f"{base_id}-{suffix}"
            suffix += 1
        apps.append(clean)

    settings["apps_projects"] = apps
    save_settings(settings, path)
    return clean


def delete_app_project(project_id: str, path: Path | None = None) -> bool:
    """Remove um app/projeto pelo `id` e retorna True se existia."""
    pid = _clean_str(project_id, 64)
    if not pid:
        return False
    settings = load_settings(path)
    before = settings["apps_projects"]
    after = [item for item in before if item["id"] != pid]
    if len(after) == len(before):
        return False
    settings["apps_projects"] = after
    save_settings(settings, path)
    return True


def find_app_project(query: str, path: Path | None = None) -> dict[str, str] | None:
    """Localiza um app/projeto cadastrado por id ou nome (exato ou parcial seguro)."""
    needle = _norm_key(query)
    if not needle:
        return None
    apps = load_settings(path).get("apps_projects") or []
    partial: dict[str, str] | None = None
    for item in apps:
        name_norm = _norm_key(item.get("name", ""))
        id_norm = _norm_key(item.get("id", ""))
        if needle in {name_norm, id_norm}:
            return item
        if partial is None and len(needle) >= 3 and (needle in name_norm or name_norm in needle):
            partial = item
    return partial
