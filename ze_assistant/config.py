"""Configuração e carregamento de variáveis de ambiente (.env) do assistente Zé."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from agent.config import BASE_DIR, DATA_DIR

ENV_PATH = BASE_DIR / ".env"
QUOTA_PATH = DATA_DIR / "ze_quota.json"
DEFAULT_VOSK_MODEL_PATH = DATA_DIR / "vosk-model-small-pt-0.3"

DEFAULT_WAKE_WORDS: tuple[str, ...] = (
    "ei zé",
    "oi zé",
    "fala zé",
    "hey zé",
    "e zé",
    "aí zé",
    "a zé",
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
    max_output_tokens: int = 200
    history_max_turns: int = 3
    history_ttl_sec: int = 300
    cache_ttl_sec: int = 180
    vad_min_speech_ms: int = 350
    wake_engine: str = "vosk"
    stt_engine: str = "auto"
    vosk_model_path: Path = DEFAULT_VOSK_MODEL_PATH
    openai_api_key: str = ""
    deepseek_api_key: str = ""
    openrouter_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    deepseek_model: str = "deepseek-chat"
    openrouter_model: str = "openai/gpt-4o-mini"
    active_provider: str = "gemini"
    active_model: str = ""
    env_path: Path = ENV_PATH


def load_ze_config(env_path: Path = ENV_PATH) -> ZeConfig:
    _load_dotenv_file(env_path)

    vault_raw = os.getenv("OBSIDIAN_VAULT_PATH", "").strip()
    vault_path = Path(vault_raw).expanduser().resolve() if vault_raw else None

    raw_wake_engine = os.getenv("ZE_WAKE_ENGINE", "vosk").strip().lower()
    wake_engine = raw_wake_engine if raw_wake_engine in ("vosk", "groq") else "vosk"

    raw_stt_engine = os.getenv("ZE_STT_ENGINE", "auto").strip().lower()
    stt_engine = raw_stt_engine if raw_stt_engine in ("auto", "vosk", "groq") else "auto"

    raw_vosk_path = (
        os.getenv("ZE_VOSK_MODEL_PATH", "data/vosk-model-small-pt-0.3").strip()
        or "data/vosk-model-small-pt-0.3"
    )
    vosk_candidate = Path(raw_vosk_path).expanduser()
    vosk_model_path = (
        vosk_candidate.resolve()
        if vosk_candidate.is_absolute()
        else (BASE_DIR / vosk_candidate).resolve()
    )

    extra_sensitive = os.getenv("ZE_SENSITIVE_OBSIDIAN_DIRS", "").strip()
    sensitive_dirs = set(DEFAULT_SENSITIVE_OBSIDIAN_DIRS)
    if extra_sensitive:
        for item in extra_sensitive.split(","):
            cleaned = item.strip().lower()
            if cleaned:
                sensitive_dirs.add(cleaned)

    def _int_env(name: str, default: int, min_val: int = 1, max_val: int | None = None) -> int:
        try:
            val = max(min_val, int(os.getenv(name, str(default)).strip()))
            return min(max_val, val) if max_val is not None else val
        except ValueError:
            return default

    def _float_env(name: str, default: float) -> float:
        try:
            return max(0.001, float(os.getenv(name, str(default)).strip()))
        except ValueError:
            return default

    raw_wake_words = os.getenv("ZE_WAKE_WORDS", "").strip()
    if raw_wake_words:
        parsed_wakes = tuple(
            w.strip() for w in raw_wake_words.split(",") if len(w.strip().split()) >= 2
        )
        wake_words = parsed_wakes or DEFAULT_WAKE_WORDS
    else:
        wake_words = DEFAULT_WAKE_WORDS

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
        wake_words=wake_words,
        max_output_tokens=_int_env("ZE_MAX_OUTPUT_TOKENS", 200, min_val=64, max_val=600),
        history_max_turns=_int_env("ZE_HISTORY_MAX_TURNS", 3, min_val=1, max_val=10),
        history_ttl_sec=_int_env("ZE_HISTORY_TTL_SEC", 300, min_val=30, max_val=3600),
        cache_ttl_sec=_int_env("ZE_CACHE_TTL_SEC", 180, min_val=0, max_val=3600),
        vad_min_speech_ms=_int_env("ZE_VAD_MIN_SPEECH_MS", 350, min_val=100, max_val=1500),
        wake_engine=wake_engine,
        stt_engine=stt_engine,
        vosk_model_path=vosk_model_path,
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", "").strip(),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
        openai_model=os.getenv("ZE_OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini",
        deepseek_model=os.getenv("ZE_DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat",
        openrouter_model=os.getenv("ZE_OPENROUTER_MODEL", "openai/gpt-4o-mini").strip() or "openai/gpt-4o-mini",
        active_provider=os.getenv("ZE_ACTIVE_PROVIDER", "gemini").strip().lower() or "gemini",
        active_model=os.getenv("ZE_ACTIVE_MODEL", "").strip(),
        env_path=env_path,
    )
