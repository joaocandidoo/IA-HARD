"""Configuração e carregamento de variáveis de ambiente (.env) do assistente Zé."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from agent.config import BASE_DIR, DATA_DIR

ENV_PATH = BASE_DIR / ".env"
QUOTA_PATH = DATA_DIR / "ze_quota.json"

DEFAULT_WAKE_WORDS: tuple[str, ...] = (
    "ei zé",
    "ei ze",
    "oi zé",
    "oi ze",
    "fala zé",
    "fala ze",
    "e ai zé",
    "e aí zé",
    "hey zé",
    "hey ze",
    "zé",
    "ze",
)

# Pastas bloqueadas antes de qualquer envio de conteúdo do Obsidian para APIs externas
DEFAULT_SENSITIVE_OBSIDIAN_DIRS: frozenset[str] = frozenset(
    {
        ".obsidian",
        ".trash",
        ".git",
        "privado",
        "private",
        "senhas",
        "passwords",
        "password",
        "financeiro",
        "financas",
        "finanças",
        "banco",
        "bancos",
        "segredos",
        "secrets",
        "pessoal",
        "personal",
        "diario",
        "diário",
        "medico",
        "médico",
        "saude",
        "saúde",
        "chaves",
        "keys",
        "documentos-pessoais",
        "cpf",
        "backup",
        "backups",
    }
)


def _load_dotenv_file(path: Path) -> None:
    """Carrega .env usando python-dotenv ou parser nativo ultraleve como fallback."""
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(dotenv_path=path, override=False)
        return
    except ImportError:
        pass

    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class ZeConfig:
    gemini_api_key: str
    groq_api_key: str
    obsidian_vault_path: Path | None
    gemini_model: str
    groq_model: str
    groq_stt_model: str
    tts_voice: str
    tts_rate: str
    daily_llm_limit: int
    vad_rms_threshold: float
    sample_rate: int
    sensitive_obsidian_dirs: frozenset[str]
    quota_path: Path
    wake_words: tuple[str, ...] = DEFAULT_WAKE_WORDS


def load_ze_config(env_path: Path = ENV_PATH) -> ZeConfig:
    _load_dotenv_file(env_path)

    vault_raw = os.getenv("OBSIDIAN_VAULT_PATH", "").strip()
    vault_path = Path(vault_raw).expanduser().resolve() if vault_raw else None

    extra_sensitive = os.getenv("ZE_SENSITIVE_OBSIDIAN_DIRS", "").strip()
    sensitive_dirs = set(DEFAULT_SENSITIVE_OBSIDIAN_DIRS)
    if extra_sensitive:
        for item in extra_sensitive.split(","):
            cleaned = item.strip().lower()
            if cleaned:
                sensitive_dirs.add(cleaned)

    def _int_env(name: str, default: int) -> int:
        try:
            return max(1, int(os.getenv(name, str(default)).strip()))
        except ValueError:
            return default

    def _float_env(name: str, default: float) -> float:
        try:
            return max(0.001, float(os.getenv(name, str(default)).strip()))
        except ValueError:
            return default

    return ZeConfig(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        obsidian_vault_path=vault_path,
        gemini_model=os.getenv("ZE_GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash",
        groq_model=os.getenv("ZE_GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile",
        groq_stt_model=os.getenv("ZE_GROQ_STT_MODEL", "whisper-large-v3-turbo").strip() or "whisper-large-v3-turbo",
        tts_voice=os.getenv("ZE_TTS_VOICE", "pt-BR-AntonioNeural").strip() or "pt-BR-AntonioNeural",
        tts_rate=os.getenv("ZE_TTS_RATE", "+5%").strip() or "+5%",
        daily_llm_limit=_int_env("ZE_DAILY_LLM_LIMIT", 120),
        vad_rms_threshold=_float_env("ZE_VAD_RMS_THRESHOLD", 0.015),
        sample_rate=_int_env("ZE_SAMPLE_RATE", 16000),
        sensitive_obsidian_dirs=frozenset(sensitive_dirs),
        quota_path=QUOTA_PATH,
    )
