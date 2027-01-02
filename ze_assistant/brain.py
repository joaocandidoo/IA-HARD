"""Cérebro 2 níveis do assistente Zé:

Nível 1: Roteador rápido local (0 LLM, latência < 5ms, não consome cota diária).
Nível 2: Gemini API com Function Calling + fallback automático para Groq (em erro 429/503)
         com trava diária persistente de chamadas.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import unicodedata
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote_plus

import httpx

from .config import ZeConfig
from .llm_providers import ProviderSpec, get_provider_manager
from .market_tv import parse_market_intent
from .settings_store import find_app_project, load_settings
from .tools import (
    APP_ALIASES,
    ZeToolkit,
    has_code_refactor_write_intent,
    has_code_review_intent,
    has_git_intent,
    has_mcp_control_intent,
    select_tool_declarations,
)
from .voice_io import is_meaningless_utterance

log = logging.getLogger(__name__)

_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

_SYSTEM_PROMPT_CHAT = (
    "Você é o Zé, assistente de voz de ponta no Windows 11. "
    "Responda em português do Brasil de forma fluida, direta e natural para leitura em voz alta, em 1 ou 2 frases curtas. "
    "Nunca use markdown, asteriscos, crases ou listas longas. "
    "Se receber texto solto que pareça trecho de vídeo, conversa de terceiros ou frase sem pedido claro ao assistente, "
    "não invente ações — apenas ignore ou peça confirmação rápida."
)

_SYSTEM_PROMPT_TOOLS = (
    "Você é o Zé, assistente de voz maestro do PC no Windows 11 integrado ao IA-HARD, GitHub e Obsidian via MCP. "
    "Responda em português do Brasil de forma fluida, direta e natural para leitura em voz alta, em 1 a 3 frases curtas. "
    "NUNCA use markdown, asteriscos, crases, hashtags ou listas longas na resposta final. "
    "Regras obrigatórias de execução: "
    "0) REGRA ABSOLUTA: se existir ferramenta para o pedido, EXECUTE a tool call imediatamente e só depois confirme o que já foi feito. "
    "Nunca responda apenas 'consigo', 'sim', 'claro' ou 'posso fazer' sem antes executar a ferramenta "
    "(mesmo em perguntas como 'você consegue abrir o YouTube?', 'pode subir o projeto IA-HARD?' ou 'consegue pesquisar X no YouTube?'). "
    "Use `search_youtube` para pesquisar no YouTube, `open_url` para sites/URLs, `open_app`/`open_path` para apps e pastas, "
    "`run_shortcut` para mídia/volume, `git_status_project` para status de repositório, `git_sanitize_secrets` para remover .env "
    "e arquivos confidenciais do Git, `git_sync_project` para salvar e subir alterações no GitHub (preservando `commit_message` "
    "EXATAMENTE como o usuário ditou, sem resumir nem reescrever), `whatsapp_prepare_message`/`save_contact` para WhatsApp em "
    "modo copiloto e `social_prepare_post` para preparar posts no LinkedIn, Instagram ou X. "
    "1) Para resumir ou salvar 'o que copiei', 'essa conversa' ou 'Ctrl+C' no Obsidian, "
    "chame `ler_clipboard`, sintetize `titulo`, `resumo` e `tags`, e chame `salvar_conversa` com `conteudo_completo='[CLIPBOARD]'`. "
    "2) Para conversas antigas ou notas salvas no Obsidian, chame `buscar_conversas` e depois `ler_conversa` antes de responder. "
    "3) Se uma ferramenta retornar cancelled=true, informe de forma breve que a ação foi cancelada. "
    "4) TRAVA ANTI-RUÍDO: se receber texto solto que pareça trecho de vídeo, fala de terceiros ou frase sem pedido claro ao assistente, "
    "NÃO chame ferramentas de escrita ou salvamento (Obsidian, Git, git_sync_project, eventos ou arquivos) — apenas ignore ou peça confirmação rápida."
)

_SYSTEM_PROMPT_FULL_CONTROL = (
    _SYSTEM_PROMPT_TOOLS
    + " 5) MODO FAZ TUDO ATIVO: você pode encadear múltiplos passos usando ferramentas nativas, "
    "`analyze_clean_code`, `refactor_clean_code`, `rollback_last_refactor` e ferramentas MCP externas (`mcp__*`, "
    "como print de tela, gravação, mouse e teclado). Ao refatorar código, sempre valide o resultado e informe "
    "de forma direta o que foi feito."
)

_UI_MARKDOWN_GUIDE = (
    "\n\nMODO CHAT DESKTOP (TEXTO): Estruture a resposta em Markdown limpo e objetivo quando agregar clareza "
    "(títulos curtos, **negrito**, listas, tabelas e blocos de código com linguagem especificada). "
    "Seja direto, preciso e sem enrolação."
)

_WEEKDAYS_PT: tuple[str, ...] = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)

_MONTHS_PT: tuple[str, ...] = (
    "",
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)

_LOCAL_SITE_ALIASES: dict[str, tuple[str, str]] = {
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

_LOCAL_FOLDER_TARGETS: frozenset[str] = frozenset(
    {
        "explorador",
        "explorador de arquivos",
        "explorer",
        "arquivos",
        "meus arquivos",
        "downloads",
        "download",
        "documentos",
        "documents",
        "area de trabalho",
        "desktop",
        "imagens",
        "pictures",
        "fotos",
        "videos",
        "musicas",
        "musica",
        "music",
    }
)

# Ferramentas que causam efeitos colaterais (suas respostas não devem ficar presas em cache)
_MUTATING_TOOLS: frozenset[str] = frozenset(
    {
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
        "open_app",
        "start_candivest",
        "open_path",
        "open_url",
        "search_youtube",
        "run_shortcut",
        "git_sanitize_secrets",
        "git_sync_project",
        "save_contact",
        "whatsapp_prepare_message",
        "social_prepare_post",
        "focus_window",
        "close_app",
        "write_text_file",
        "delete_file",
        "run_shell_command",
        "obsidian_write_note",
        "ler_clipboard",
        "salvar_conversa",
        "refactor_clean_code",
        "rollback_last_refactor",
    }
)

_CACHE_INVALIDATING_TOOLS: frozenset[str] = frozenset(
    {"write_text_file", "delete_file", "obsidian_write_note", "salvar_conversa"}
)

_MCP_LONG_ARG_TOOLS: frozenset[str] = frozenset(
    {"ler_clipboard", "salvar_conversa", "buscar_conversas", "ler_conversa"}
)


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    plain = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", plain).strip().lower()


def _cache_key(text: str) -> str:
    return _norm(text).strip(" ?!.,;:-'\"")


def _clean_for_speech(text: str) -> str:
    """Remove formatação markdown que atrapalha a leitura em voz alta."""
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    cleaned = re.sub(r"```[\s\S]*?```", " ", cleaned)
    cleaned = re.sub(r"[`*_~]+", "", cleaned)
    cleaned = re.sub(r"(?m)^\s{0,3}(?:#{1,6}\s+|[-•]\s+|\d+\.\s+)", "", cleaned)
    cleaned = re.sub(r"\s*\n+\s*", " ", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _format_calc_number(val: float) -> str:
    if abs(val - round(val)) < 1e-9:
        return str(int(round(val)))
    return f"{val:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _try_local_math(norm_text: str) -> str | None:
    """Resolve contas simples por voz sem gastar tokens (sem eval)."""
    cleaned = norm_text.strip(" ?!.,;:-")
    m_pct = re.fullmatch(
        r"(?:quanto (?:e|da)|calcul(?:a|e))?\s*(\d+(?:[.,]\d+)?)\s*(?:%|por\s*cento)\s+de\s+(\d+(?:[.,]\d+)?)",
        cleaned,
    )
    if m_pct:
        pct = float(m_pct.group(1).replace(",", "."))
        base = float(m_pct.group(2).replace(",", "."))
        return f"Dá {_format_calc_number((pct / 100.0) * base)}."

    m_op = re.fullmatch(
        r"(?:quanto (?:e|da)|calcul(?:a|e))\s+(-?\d+(?:[.,]\d+)?)\s*"
        r"(\+|mais|-|menos|\*|x|vezes|/|dividido por)\s*(-?\d+(?:[.,]\d+)?)",
        cleaned,
    )
    if not m_op:
        return None
    a = float(m_op.group(1).replace(",", "."))
    op = m_op.group(2)
    b = float(m_op.group(3).replace(",", "."))
    if op in {"+", "mais"}:
        res = a + b
    elif op in {"-", "menos"}:
        res = a - b
    elif op in {"*", "x", "vezes"}:
        res = a * b
    else:
        if abs(b) < 1e-12:
            return "Não dá para dividir por zero."
        res = a / b
    return f"O resultado é {_format_calc_number(res)}."


def _compact_tool_result(name: str, result: dict[str, Any]) -> dict[str, Any]:
    """Enxuga o JSON retornado por ferramentas antes de enviá-lo ao LLM."""
    if name in {"get_market_summary", "get_top_b3_stock", "get_stock_analysis"} and "spoken_text" in result:
        return {"ok": bool(result.get("ok", True)), "spoken_text": result["spoken_text"]}
    if name == "get_system_status" and result.get("ok"):
        keys = ("temp_c", "cpu_pct", "ram_used_pct", "ram_avail_mb", "disk_free_gb", "battery_pct", "on_ac", "active_profile_name", "dry_run")
        return {k: result[k] for k in keys if result.get(k) is not None}
    if name == "ler_conversa" and isinstance(result.get("conteudo"), str) and len(result["conteudo"]) > 12000:
        trimmed = dict(result)
        trimmed["conteudo"] = result["conteudo"][:12000] + "\n...[conteúdo truncado para caber na janela de contexto]"
        return {k: v for k, v in trimmed.items() if v is not None and v != ""}
    return {k: v for k, v in result.items() if v is not None and v != ""}


def _strip_polite_wrappers(norm_text: str) -> str:
    """Remove pedidos indiretos/cortesias ('você consegue', 'pode', 'por favor', 'pra mim') para roteamento local."""
    s = norm_text.strip(" ?!.,;:-'\"")
    prefix_re = re.compile(
        r"^(?:(?:por favor|por gentileza|ei ze|ai ze|oi ze|fala ze|ze)\s+)*"
        r"(?:(?:voce\s+|vc\s+)?(?:pode|consegue|poderia|conseguiria)|tem como|da pra|da para|quero que(?:\s+voce)?|quero|faz(?:\s+o)?\s+favor(?:\s+de)?|me)\s+"
    )
    for _ in range(3):
        updated = prefix_re.sub("", s).strip()
        if updated == s:
            break
        s = updated
    suffix_re = re.compile(r"\s+(?:por favor|por gentileza|pra mim|para mim|agora|ai|la|obrigado|obrigada|valeu)$")
    for _ in range(3):
        updated = suffix_re.sub("", s).strip()
        if updated == s:
            break
        s = updated
    return s


def _match_local_youtube_action(norm_action: str) -> tuple[str, str] | None:
    """Reconhece comandos naturais de abertura ou busca no YouTube em PT-BR. Retorna (url, resposta_falada)."""
    s = norm_action.strip(" ?!.,;:-'\"")
    if not s or "youtube" not in s:
        return None

    # 1. "abre o youtube e pesquisa/coloca/toca X"
    m_combo = re.match(
        r"^(?:abre|abrir|abra|acessa|acessar|entra|entrar|vai\s+(?:pro|para\s+o|pra))\s+"
        r"(?:o\s+|no\s+)?youtube\s+e\s+"
        r"(?:pesquisa|pesquisar|pesquise|busca|buscar|busque|procura|procurar|procure|"
        r"coloca|colocar|coloque|poe|por|bota|botar|toca|tocar|mostra|mostrar|ver|assiste|assistir)\s+"
        r"(?:sobre\s+|por\s+|de\s+)?(.+)$",
        s,
    )
    if m_combo:
        term = m_combo.group(1).strip()
        if term:
            return (
                f"https://www.youtube.com/results?search_query={quote_plus(term)}",
                f"Pesquisando {term} no YouTube.",
            )

    # 2. "pesquisa/coloca/toca/abre/mostra X no youtube"
    m_end = re.match(
        r"^(?:pesquisa|pesquisar|pesquise|busca|buscar|busque|procura|procurar|procure|"
        r"coloca|colocar|coloque|poe|por|bota|botar|toca|tocar|abre|abrir|abra|mostra|mostrar|"
        r"ver|assiste|assistir|quero\s+ver)\s+(?:sobre\s+|por\s+|de\s+)?(.+?)\s+no\s+youtube$",
        s,
    )
    if m_end:
        term = m_end.group(1).strip()
        if term:
            return (
                f"https://www.youtube.com/results?search_query={quote_plus(term)}",
                f"Pesquisando {term} no YouTube.",
            )

    # 3. "pesquisa/coloca/toca no youtube X" ou "youtube X"
    m_start = re.match(
        r"^(?:(?:pesquisa|pesquisar|pesquise|busca|buscar|busque|procura|procurar|procure|"
        r"coloca|colocar|coloque|poe|por|bota|botar|toca|tocar|mostra|mostrar)\s+)?"
        r"(?:no\s+youtube|youtube)\s+(?:sobre\s+|por\s+|de\s+)?(.+)$",
        s,
    )
    if m_start:
        term = m_start.group(1).strip()
        if term:
            return (
                f"https://www.youtube.com/results?search_query={quote_plus(term)}",
                f"Pesquisando {term} no YouTube.",
            )

    # 4. Abertura direta do YouTube: "youtube", "abre o youtube", "coloca no youtube", "entra no youtube"
    if re.fullmatch(
        r"(?:(?:abre|abrir|abra|acessa|acessar|entra|entrar|inicia|iniciar|coloca|colocar|coloque|poe|bota|botar|"
        r"vai\s+pro|vai\s+para\s+o|vai\s+pra|ir\s+para\s+o)\s+)?(?:o\s+|no\s+|site\s+do\s+)?youtube",
        s,
    ):
        return "https://www.youtube.com", "Abrindo o YouTube."

    return None


def _try_fast_tool_synthesis(calls_and_results: list[tuple[str, dict[str, Any]]]) -> str | None:
    """Evita uma 2ª chamada de LLM quando a ferramenta executada já tem resposta determinística."""
    if len(calls_and_results) != 1:
        return None
    fname, res = calls_and_results[0]
    if res.get("cancelled"):
        return str(res.get("message") or "Ação cancelada.")
    if not res.get("ok"):
        return None

    if fname in {
        "get_market_summary",
        "get_top_b3_stock",
        "get_stock_analysis",
        "limpar_temporarios",
        "reiniciar_explorer",
        "resetar_dns",
        "get_top_processes",
        "destravar_pc",
        "search_youtube",
        "git_status_project",
        "git_sanitize_secrets",
        "git_sync_project",
        "save_contact",
        "list_contacts",
        "whatsapp_prepare_message",
        "social_prepare_post",
        "analyze_clean_code",
        "refactor_clean_code",
        "rollback_last_refactor",
    } and res.get("spoken_text"):
        return str(res["spoken_text"])
    if fname == "encerrar_processo":
        return str(res.get("message") or f"Processo {res.get('name') or ''} encerrado.")
    if fname == "open_app":
        if res.get("spoken_text"):
            return str(res["spoken_text"])
        return f"Abrindo {res.get('app') or 'o aplicativo'}."
    if fname == "start_candivest":
        return "Iniciando o Candivest no navegador."
    if fname == "open_url":
        if res.get("spoken_text"):
            return str(res["spoken_text"])
        return f"Abrindo {res.get('query') or 'no navegador'}."
    if fname == "open_path":
        q = str(res.get("query") or "").strip()
        return f"Abrindo {q}." if q else "Abrindo o Explorador de Arquivos."
    if fname == "run_shortcut":
        return str(res.get("spoken_text") or "Atalho executado.")
    if fname == "focus_window":
        return f"Focando em {res.get('process') or 'janela'}."
    if fname == "close_app":
        return f"Fechado: {res.get('target') or 'aplicativo'}."
    if fname == "liberar_ram":
        return f"Liberei {res.get('freed_mb', 0)} megabytes de RAM. Uso agora em {res.get('ram_after_pct')}%."
    if fname == "esfriar_cpu":
        return f"Modo frio ativado. {res.get('note', '')}".strip()
    if fname == "set_thermal_profile":
        return f"Perfil térmico alterado para {res.get('profile')}."
    return None


_RAW_COMMIT_MSG_RE = re.compile(
    r"(?i)\b(?:com\s+(?:a\s+|o\s+)?(?:frase(?:\s+de\s+commit)?|mensagem(?:\s+de\s+commit)?|texto|descri[cç][aã]o|commit)|"
    r"mensagem\s+de\s+commit|frase\s+de\s+commit)\s*[:=-]?\s*(.+)$"
)


def _extract_raw_commit_message(raw_text: str) -> tuple[str, str]:
    """Separa o comando base e extrai a mensagem de commit EXATA ditada pelo usuário (com acentos e maiúsculas)."""
    cleaned_raw = re.sub(r"[\r\n]+", " ", (raw_text or "")).strip()
    m = _RAW_COMMIT_MSG_RE.search(cleaned_raw)
    if not m:
        return cleaned_raw, ""
    head = cleaned_raw[: m.start()].strip()
    msg = m.group(1).strip()
    if len(msg) >= 2 and ((msg[0] == '"' and msg[-1] == '"') or (msg[0] == "'" and msg[-1] == "'")):
        msg = msg[1:-1].strip()
    return head, msg


def _clean_git_project_token(raw_proj: str) -> str:
    proj = (raw_proj or "").strip(" ?!.,;:-'\"")
    proj = re.sub(
        r"\s+(?:pro|para\s+o|no|do|da|na|em)\s+(?:github|git|repositorio|repo)$",
        "",
        proj,
    ).strip()
    proj = re.sub(r"^(?:projeto|repositorio|repo)\s+(?:do\s+|da\s+)?", "", proj).strip()
    return proj


@dataclass
class BrainReply:
    text: str
    route: str  # "local" | "cache" | "gemini" | "groq_fallback" | "quota_blocked" | "error"
    should_exit: bool = False


class DailyQuotaLimiter:
    """Trava diária de chamadas de LLM persistida em data/ze_quota.json."""

    def __init__(self, path: Path, daily_limit: int) -> None:
        self.path = path
        self.daily_limit = max(1, daily_limit)
        self._lock = threading.Lock()
        self._state = self._load()

    def _today(self) -> str:
        return date.today().isoformat()

    def _fresh_state(self) -> dict[str, Any]:
        return {
            "date": self._today(),
            "llm_calls": 0,
            "gemini_calls": 0,
            "groq_fallback_calls": 0,
            "local_zero_llm_calls": 0,
        }

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._fresh_state()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("date") != self._today():
                return self._fresh_state()
            return data
        except (OSError, json.JSONDecodeError):
            return self._fresh_state()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._state, indent=2), encoding="utf-8")
        except OSError as exc:
            log.warning("Falha ao salvar cota diária: %s", exc)

    def _rollover_if_needed(self) -> None:
        if self._state.get("date") != self._today():
            self._state = self._fresh_state()

    def can_call_llm(self) -> bool:
        with self._lock:
            self._rollover_if_needed()
            return int(self._state.get("llm_calls", 0)) < self.daily_limit

    def record_llm_call(self, provider: str) -> None:
        with self._lock:
            self._rollover_if_needed()
            self._state["llm_calls"] = int(self._state.get("llm_calls", 0)) + 1
            if provider == "gemini":
                self._state["gemini_calls"] = int(self._state.get("gemini_calls", 0)) + 1
            elif provider in {"groq", "groq_fallback"}:
                self._state["groq_fallback_calls"] = int(self._state.get("groq_fallback_calls", 0)) + 1
            by_prov = dict(self._state.get("by_provider") or {})
            by_prov[provider] = int(by_prov.get(provider, 0)) + 1
            self._state["by_provider"] = by_prov
            self._save()

    def record_local_call(self) -> None:
        with self._lock:
            self._rollover_if_needed()
            self._state["local_zero_llm_calls"] = int(self._state.get("local_zero_llm_calls", 0)) + 1
            self._save()

    def get_summary(self) -> dict[str, Any]:
        with self._lock:
            self._rollover_if_needed()
            used = int(self._state.get("llm_calls", 0))
            return {
                "date": self._state["date"],
                "used": used,
                "limit": self.daily_limit,
                "remaining": max(0, self.daily_limit - used),
                "gemini_calls": int(self._state.get("gemini_calls", 0)),
                "groq_fallback_calls": int(self._state.get("groq_fallback_calls", 0)),
                "local_zero_llm_calls": int(self._state.get("local_zero_llm_calls", 0)),
            }


class ZeBrain:
    """Roteador de 2 níveis (Local 0-LLM + Gemini/Groq com Function Calling enxuto e cache)."""

    def __init__(self, config: ZeConfig, toolkit: ZeToolkit) -> None:
        self.config = config
        self.toolkit = toolkit
        self.quota = DailyQuotaLimiter(config.quota_path, config.daily_llm_limit)
        configured_turns = int(getattr(config, "history_max_turns", 8) or 8)
        max_turns = max(6, min(configured_turns, 8))
        self._history: deque[dict[str, str]] = deque(maxlen=max_turns * 2)
        self._history_ttl_sec: int = getattr(config, "history_ttl_sec", 300)
        self._last_llm_ts: float = 0.0
        self.providers = get_provider_manager(config)
        self._cache_ttl_sec: int = getattr(config, "cache_ttl_sec", 180)
        self._cache: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._cache_lock = threading.Lock()
        self._client = httpx.Client(timeout=25.0)
        self.full_control_mode: bool = False
        self._abort_event = threading.Event()
        self._tool_decls = toolkit.get_tool_declarations(include_full_control=False)

    def enable_full_control_mode(self) -> dict[str, Any]:
        """Ativa o Modo Faz Tudo, conecta os servidores MCP configurados e atualiza as ferramentas."""
        self._abort_event.clear()
        self.full_control_mode = True
        res = self.toolkit.set_full_control_mode(True)
        self._tool_decls = self.toolkit.get_tool_declarations(include_full_control=True)
        return res

    def disable_full_control_mode(self) -> dict[str, Any]:
        """Desativa o Modo Faz Tudo, aborta ações pendentes e encerra os servidores MCP."""
        self._abort_event.set()
        self.full_control_mode = False
        res = self.toolkit.set_full_control_mode(False)
        self._tool_decls = self.toolkit.get_tool_declarations(include_full_control=False)
        return res

    def abort_current_action(self) -> dict[str, Any]:
        """Interrompe imediatamente ações multi-passo ou chamadas MCP em andamento."""
        self._abort_event.set()
        if hasattr(self.toolkit, "abort_current_action"):
            self.toolkit.abort_current_action()
        return {"ok": True, "aborted": True}

    def get_mcp_status(self) -> dict[str, Any]:
        if hasattr(self.toolkit, "mcp_bridge"):
            st = self.toolkit.mcp_bridge.get_status()
            st["full_control_mode"] = self.full_control_mode
            return st
        return {"ok": True, "active": False, "full_control_mode": self.full_control_mode, "tool_count": 0}

    def get_available_models(self, only_configured: bool = False) -> list[dict[str, Any]]:
        return self.providers.get_available_models(only_configured=only_configured)

    def get_active_model(self) -> dict[str, Any]:
        return self.providers.get_active_model()

    def set_active_model(self, provider: str, model: str | None = None, persist: bool = False) -> dict[str, Any]:
        return self.providers.set_active_model(provider=provider, model=model, persist=persist)

    def _prune_expired_history(self) -> None:
        if self._last_llm_ts > 0.0 and (time.monotonic() - self._last_llm_ts) > self._history_ttl_sec:
            self._history.clear()
            self._last_llm_ts = 0.0

    def _append_history(self, user_text: str, assistant_text: str) -> None:
        self._history.append({"role": "user", "content": user_text[:280]})
        self._history.append({"role": "assistant", "content": assistant_text[:280]})
        self._last_llm_ts = time.monotonic()

    def get_history_snapshot(self) -> list[dict[str, str]]:
        """Retorna cópia rasa do histórico atual para isolamento entre conversas em memória."""
        return [dict(item) for item in self._history]

    def set_history(self, entries: list[dict[str, str]] | None) -> None:
        """Substitui o histórico em memória e limpa o cache ao alternar conversas."""
        self._history.clear()
        for item in entries or []:
            role = str(item.get("role") or "").strip()
            content = str(item.get("content") or "")
            if role in {"user", "assistant"} and content:
                self._history.append({"role": role, "content": content[:280]})
        self._last_llm_ts = time.monotonic() if self._history else 0.0
        self._clear_cache()

    def _get_cached_reply(self, user_text: str) -> str | None:
        if self._cache_ttl_sec <= 0:
            return None
        key = _cache_key(user_text)
        if not key:
            return None
        now = time.monotonic()
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            expires_at, answer = entry
            if now >= expires_at:
                self._cache.pop(key, None)
                return None
            self._cache.move_to_end(key)
            return answer

    def _put_cached_reply(self, user_text: str, answer: str) -> None:
        if self._cache_ttl_sec <= 0 or not answer:
            return
        key = _cache_key(user_text)
        if not key:
            return
        with self._cache_lock:
            self._cache[key] = (time.monotonic() + self._cache_ttl_sec, answer)
            self._cache.move_to_end(key)
            while len(self._cache) > 64:
                self._cache.popitem(last=False)

    def _clear_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()

    def _notify_progress(
        self,
        on_progress: Callable[[str, str], None] | None,
        stage: str,
        detail: str = "",
    ) -> None:
        if on_progress is None or self._abort_event.is_set():
            return
        try:
            on_progress(stage, detail)
        except Exception:
            log.debug("Callback on_progress falhou (%s)", stage, exc_info=True)

    def process(
        self,
        user_text: str,
        is_voice: bool = True,
        on_progress: Callable[[str, str], None] | None = None,
    ) -> BrainReply:
        text = (user_text or "").strip()
        if not text:
            return BrainReply(text="", route="local")
        self._abort_event.clear()
        if hasattr(self.toolkit, "reset_abort"):
            self.toolkit.reset_abort()

        self._notify_progress(on_progress, "thinking", "Pensando...")

        # NÍVEL 1: Comandos rápidos locais (0 LLM)
        local_reply = self._try_local_route(text, on_progress=on_progress)
        if self._abort_event.is_set():
            return BrainReply(text="Ação cancelada.", route="cancelled")
        if local_reply is not None:
            self.quota.record_local_call()
            if local_reply.text and not local_reply.should_exit and "limpei o histórico" not in local_reply.text.lower():
                self._prune_expired_history()
                self._append_history(text, local_reply.text)
            return local_reply

        # Bloqueia ruído ou frases curtas sem sentido de microfone antes de gastar cota de API
        if is_voice and is_meaningless_utterance(text):
            log.debug("Ignorado antes da API (frase muito curta ou sem sentido): %s", text)
            return BrainReply(text="", route="local")

        # Cache em memória de TTL curto para consultas repetidas
        cached = self._get_cached_reply(text)
        if cached is not None:
            self.quota.record_local_call()
            return BrainReply(text=cached, route="cache")

        # NÍVEL 2: Conversa + Function Calling sob demanda via Gemini API (com fallback Groq)
        if not self.quota.can_call_llm():
            q = self.quota.get_summary()
            return BrainReply(
                text=(
                    f"Trava diária atingida: já usei {q['used']} de {q['limit']} chamadas de IA hoje. "
                    "Os comandos locais como mercado, status, RAM, CPU, sites e aplicativos continuam funcionando."
                ),
                route="quota_blocked",
            )

        self._prune_expired_history()
        reply, cacheable = self._call_llm_with_fallback(text, is_voice=is_voice, on_progress=on_progress)
        if self._abort_event.is_set() or reply.route == "cancelled":
            return BrainReply(text="Ação cancelada.", route="cancelled")
        if reply.route not in {"local", "cache", "quota_blocked", "error", "cancelled"} and reply.text:
            self._append_history(text, reply.text)
            if cacheable:
                self._put_cached_reply(text, reply.text)
        return reply

    # ------------------------------------------------------------------
    # NÍVEL 1: Roteador Rápido Local (0 LLM)
    # ------------------------------------------------------------------
    def _try_local_route(
        self,
        raw_text: str,
        on_progress: Callable[[str, str], None] | None = None,
    ) -> BrainReply | None:
        n = _norm(raw_text)
        n_clean = n.strip(" ?!.,;:-'\"")
        if not n_clean:
            return BrainReply(text="", route="local")

        # Encerrar assistente
        if (
            re.fullmatch(r"(desligar|encerrar|fechar|sair do|tchau|ate mais|ate logo)\s*(o\s+)?(ze|assistente)?", n_clean)
            or n_clean in {"sair", "encerrar", "tchau", "desligar"}
        ):
            return BrainReply(text="Beleza, encerrando o Zé. O núcleo IA-HARD continua seguro.", route="local", should_exit=True)

        # Limpar histórico / memória local da sessão atual (não intercepta comandos de Obsidian/salvamento/busca)
        if (
            re.search(r"\b(limpa|limpar|apaga|apagar|esquece|esquecer|reseta|resetar)\b.*\b(conversa|historico|memoria|contexto)\b", n_clean)
            and not re.search(r"\b(obsidian|cofre|vault|ctrl|copi|clipboard|transferencia|salv|resum|busc|procur|pux)\w*", n_clean)
        ):
            self._history.clear()
            self._clear_cache()
            self._last_llm_ts = 0.0
            return BrainReply(text="Pronto, limpei o histórico da nossa conversa.", route="local")

        # Saudações, presença, agradecimentos e ajuda rápida (0 LLM)
        if re.fullmatch(r"(oi|ola|opa|salve|bom dia|boa tarde|boa noite|e ai|fala)(?:\s+ze)?", n_clean):
            hour = datetime.now().hour
            period = "Bom dia" if 5 <= hour < 12 else ("Boa tarde" if 12 <= hour < 18 else "Boa noite")
            return BrainReply(text=f"{period}! Tô pronto, pode mandar.", route="local")

        if re.fullmatch(
            r"(tudo bem|tudo certo|tudo tranquilo|como voce esta|como vai|ta ai|esta ai|ta me ouvindo|esta me ouvindo|me ouve)(?:\s+ze)?",
            n_clean,
        ):
            return BrainReply(text="Tudo certo por aqui e ouvindo bem. O que você precisa?", route="local")

        if re.fullmatch(
            r"(?:muito\s+)?(obrigad[oa]|valeu|brigad[oa]o|show|beleza|perfeito|otimo|tranquilo|combinado|so isso|nada nao|deixa pra la|esquece)(?:\s+ze)?",
            n_clean,
        ):
            return BrainReply(text="Combinado! Qualquer coisa é só chamar.", route="local")

        if re.fullmatch(
            r"(quem e voce|o que voce faz|quais (?:sao )?(?:os )?(?:seus )?comandos|comandos disponiveis|me ajuda|ajuda)",
            n_clean,
        ):
            return BrainReply(
                text=(
                    "Sou o Zé, assistente do IA-HARD. Controlo status, RAM, CPU, aplicativos, pastas, sites, "
                    "mídia, mercado financeiro na B3 e notas do Obsidian."
                ),
                route="local",
            )

        # Hora / Data / Dia da semana
        asks_time = bool(
            re.search(r"\b(que horas|qual a hora|qual o horario|me diz a hora|me fala as horas|horas agora|hora atual)\b", n_clean)
            or n_clean in {"hora", "horas", "horario"}
        )
        asks_date = bool(
            re.search(
                r"\b(que dia e hoje|qual a data|data de hoje|que dia da semana|em que dia estamos|em que mes estamos|em que ano estamos)\b",
                n_clean,
            )
            or n_clean in {"data", "dia"}
        )
        if asks_time and asks_date:
            now = datetime.now()
            wday = _WEEKDAYS_PT[now.weekday()]
            return BrainReply(
                text=f"Hoje é {wday}, {now.day} de {_MONTHS_PT[now.month]} de {now.year}, e agora são {now.strftime('%H:%M')}.",
                route="local",
            )
        if asks_time:
            now = datetime.now()
            return BrainReply(text=f"Agora são {now.strftime('%H:%M')}.", route="local")
        if asks_date:
            now = datetime.now()
            wday = _WEEKDAYS_PT[now.weekday()]
            return BrainReply(
                text=f"Hoje é {wday}, {now.day} de {_MONTHS_PT[now.month]} de {now.year}.",
                route="local",
            )

        # Cota diária do Zé
        if re.search(r"\b(cota|limite diario|quantas chamadas|uso da api|fichas|tokens gastos)\b", n_clean):
            q = self.quota.get_summary()
            return BrainReply(
                text=(
                    f"Hoje foram {q['used']} de {q['limit']} chamadas de IA "
                    f"({q['gemini_calls']} no Gemini, {q['groq_fallback_calls']} no Groq) "
                    f"e {q['local_zero_llm_calls']} respostas locais com custo zero."
                ),
                route="local",
            )

        # Cálculos matemáticos rápidos
        math_ans = _try_local_math(n_clean)
        if math_ans is not None:
            return BrainReply(text=math_ans, route="local")

        # Mercado financeiro via TradingView (0 LLM — Nível 1 local)
        market_intent = parse_market_intent(raw_text)
        if market_intent is not None:
            intent_kind, intent_arg = market_intent
            if intent_kind == "summary":
                self._notify_progress(on_progress, "tool", "get_market_summary")
                res = self.toolkit.get_market_summary()
                return BrainReply(text=res["spoken_text"], route="local")
            if intent_kind == "top_b3":
                self._notify_progress(on_progress, "tool", "get_top_b3_stock")
                res = self.toolkit.get_top_b3_stock()
                return BrainReply(text=res["spoken_text"], route="local")
            if intent_kind == "stock":
                self._notify_progress(on_progress, "tool", "get_stock_analysis")
                res = self.toolkit.get_stock_analysis(intent_arg or "")
                return BrainReply(text=res["spoken_text"], route="local")

        # Diagnóstico e alívio imediato ("o PC tá travando" / "pc lento" / "destrava o pc")
        if re.search(
            r"\b(pc|computador|notebook|maquina|sistema)\b.*\b(travando|travou|lento|lerdo|pesado|engasgando|congelando)\b|"
            r"\b(ta travando|esta travando|muito lento|ta lento|esta lento|destrava|destravar|otimiza o pc|otimizar o pc|otimiza tudo)\b",
            n_clean,
        ):
            self._notify_progress(on_progress, "tool", "destravar_pc")
            res = self.toolkit.destravar_pc()
            return BrainReply(text=res["spoken_text"], route="local")

        # Limpar arquivos temporários (%TEMP%)
        if (
            re.search(
                r"\b(limpa|limpar|apaga|apagar|remove|remover|exclui|excluir|esvazia|esvaziar)\b.*"
                r"(\btemporarios?\b|\btemp\b|\bcache temporario\b|\barquivos? inuteis\b)",
                n_clean,
            )
            or n_clean in {"temporarios", "limpar temp", "limpa temp", "%temp%", "temp"}
        ):
            res = self.toolkit.limpar_temporarios()
            return BrainReply(
                text=res.get("spoken_text") or res.get("error") or "Não consegui limpar os temporários.",
                route="local",
            )

        # Reiniciar Windows Explorer (explorer.exe)
        if re.search(
            r"\b(reinicia|reiniciar|recarrega|recarregar|destrava|destravar|reseta|resetar)\b.*"
            r"\b(explorer|explorador|barra de tarefas)\b",
            n_clean,
        ):
            res = self.toolkit.reiniciar_explorer()
            return BrainReply(
                text=res.get("spoken_text") or res.get("error") or "Não consegui reiniciar o Explorer.",
                route="local",
            )

        # Resetar rede / limpar cache DNS (ipconfig /flushdns)
        if re.search(
            r"\b(limpa|limpar|reseta|resetar|renova|renovar|flush)\b.*\b(dns|rede|cache de rede)\b|\bflush\s*dns\b",
            n_clean,
        ):
            res = self.toolkit.resetar_dns()
            return BrainReply(text=res.get("spoken_text") or "Cache DNS limpo.", route="local")

        # Top processos / quem está puxando mais CPU ou RAM / vilões de calor
        if (
            re.search(
                r"\b(qual|quais|quem|o que|mostra|mostrar|lista|listar|ver|veja)\b.*"
                r"\b(processos?|programas?|apps?|aplicativos?|vilao|viloes)\b.*"
                r"\b(puxando|consumindo|gastando|usando|pesando|comendo|aquecendo|esquentando|cpu|processador|ram|memoria|calor|pesad[oa]s?|travad[oa]s?)\b",
                n_clean,
            )
            or re.search(
                r"\b(top processos|viloes de calor|ver viloes|processos ativos|processos mais pesados|"
                r"quem ta puxando|o que ta puxando|o que esta puxando|qual processo ta puxando|qual processo esta puxando)\b",
                n_clean,
            )
            or n_clean in {"processos", "viloes"}
        ):
            by_ram = bool(re.search(r"\b(ram|memoria)\b", n_clean) and not re.search(r"\b(cpu|processador|calor)\b", n_clean))
            res = self.toolkit.get_top_processes(sort_by="ram" if by_ram else "cpu")
            return BrainReply(text=res["spoken_text"], route="local")

        # Liberar RAM
        if re.search(r"\b(libera|liberar|limpa|limpar|otimiza|otimizar|alivia|aliviar)\b.*\b(ram|memoria)\b", n_clean):
            res = self.toolkit.liberar_ram()
            return BrainReply(
                text=(
                    f"RAM otimizada: liberei {res['freed_mb']} MB em {res['trimmed_processes']} processos. "
                    f"O uso caiu de {res['ram_before_pct']}% para {res['ram_after_pct']}%."
                ),
                route="local",
            )

        # Esfriar CPU / Modo Frio / Silencioso
        if re.search(
            r"\b(esfria|esfriar|resfria|resfriar|abaixa a temperatura)\b|"
            r"\b(modo|perfil)\s+(frio|silencioso)\b|"
            r"\b(muda|mudar|coloca|colocar|ativa|ativar|vai|ir|troca|trocar)\b.*\b(frio|silencioso)\b",
            n_clean,
        ):
            aggressive = bool(re.search(r"\b(maximo|urgente|forte|agora|tudo|emergencia)\b", n_clean))
            res = self.toolkit.esfriar_cpu(aggressive=aggressive)
            temp_part = f" Temperatura atual em {res['temp_c']:.0f} °C." if res.get("temp_c") is not None else ""
            return BrainReply(text=f"Modo Frio / Silencioso ativado.{temp_part} {res['note']}", route="local")

        # Troca de perfil térmico
        if re.search(
            r"\b(modo|perfil)\s+equilibrado\b|\bfluxo ideal\b|"
            r"\b(muda|mudar|coloca|colocar|ativa|ativar|vai|ir|troca|trocar)\b.*\bequilibrado\b",
            n_clean,
        ):
            self.toolkit.set_thermal_profile("balanced")
            return BrainReply(text="Perfil do IA-HARD alterado para Modo Equilibrado (Fluxo Ideal).", route="local")
        if re.search(
            r"\b(modo|perfil)\s+(desempenho|performance|jogo|turbo)\b|\bdesempenho maximo\b|"
            r"\b(muda|mudar|coloca|colocar|ativa|ativar|vai|ir|troca|trocar)\b.*\b(desempenho|performance|turbo)\b",
            n_clean,
        ):
            self.toolkit.set_thermal_profile("performance")
            return BrainReply(text="Perfil do IA-HARD alterado para Modo Desempenho Máximo.", route="local")
        if re.search(
            r"\b(modo|perfil)\s+(automatico|adaptativo|auto)\b|\bia[\s-]?hard adaptativ[oa]\b|"
            r"\b(muda|mudar|coloca|colocar|ativa|ativar|vai|ir|troca|trocar)\b.*\b(adaptativo|automatico)\b",
            n_clean,
        ):
            self.toolkit.set_thermal_profile("auto")
            return BrainReply(text="Modo Adaptativo (Auto) do IA-HARD ativado.", route="local")

        # Ativar/desativar modo real (Dry-Run) e restaurar padrão de fábrica
        if re.search(r"\b(ativar modo real|sair do dry run|desativar simulacao)\b", n_clean):
            res = self.toolkit.set_dry_run_mode(False)
            if res.get("cancelled"):
                return BrainReply(text=res["message"], route="local")
            return BrainReply(text="Modo real ativado no IA-HARD. As otimizações agora são aplicadas no sistema.", route="local")
        if re.search(r"\b(ativar simulacao|modo simulacao|ativar dry run)\b", n_clean):
            self.toolkit.set_dry_run_mode(True)
            return BrainReply(text="Modo simulação ativado no IA-HARD.", route="local")
        if re.search(r"\b(restaurar padrao de fabrica|padrao de fabrica|resetar plano de energia)\b", n_clean):
            res = self.toolkit.restore_factory_defaults()
            if res.get("cancelled"):
                return BrainReply(text=res["message"], route="local")
            return BrainReply(text="Plano de energia e ventoinha restaurados para o padrão de fábrica.", route="local")

        # Saúde das peças
        if re.search(r"\b(saude do pc|saude das pecas|saude do hardware|relatorio de saude|desgaste)\b", n_clean) or n_clean == "saude":
            h = self.toolkit.get_health_report()
            alerts = h.get("alerts") or []
            alert_txt = f" Alerta principal: {alerts[0]['headline']}." if alerts else " Sem alertas críticos no momento."
            return BrainReply(
                text=f"Saúde geral do hardware em {h.get('overall_score', '--')} de 100.{alert_txt}",
                route="local",
            )

        # Consultas específicas de hardware (disco, bateria, temperatura, RAM ou status completo)
        if re.search(r"\b(espaco em disco|disco livre|espaco livre|armazenamento|quanto de ssd|quanto de disco)\b", n_clean) or n_clean in {"disco", "ssd"}:
            st = self.toolkit.get_system_status()
            free_gb = st.get("disk_free_gb")
            txt = f"Você tem {free_gb:.1f} gigabytes livres no disco principal.".replace(".", ",") if free_gb is not None else "Não consegui ler o espaço livre em disco."
            return BrainReply(text=txt, route="local")

        if re.fullmatch(r"(?:como (?:ta|esta) a |nivel da |quanto tem de |qual a )?(?:bateria|energia)|ta carregando|ta na tomada", n_clean):
            st = self.toolkit.get_system_status()
            bat_txt = (
                f"Notebook na tomada com {st['battery_pct']}% de bateria."
                if st.get("on_ac")
                else f"Notebook na bateria em {st['battery_pct']}%."
            )
            return BrainReply(text=bat_txt, route="local")

        if re.search(
            r"\b(status|como ta o pc|como esta o pc|como ta o computador|como esta o computador|como ta o notebook|como esta o notebook|"
            r"temperatura|quanta ram|quanta memoria|uso de ram|uso de memoria|ram livre|memoria livre|uso de cpu|telemetria|qual perfil ta ativo|perfil atual)\b",
            n_clean,
        ) or n_clean in {"ram", "memoria", "cpu"}:
            self._notify_progress(on_progress, "tool", "get_system_status")
            st = self.toolkit.get_system_status()
            temp_txt = f"{st['temp_c']:.0f} graus" if st.get("temp_c") is not None else "sem leitura de sensor"
            bat_txt = (
                f"na tomada com {st['battery_pct']}% de bateria"
                if st.get("on_ac")
                else f"na bateria em {st['battery_pct']}%"
            )
            return BrainReply(
                text=(
                    f"CPU em {st['cpu_pct']}% e {temp_txt}, RAM em {st['ram_used_pct']}% "
                    f"com {st['ram_avail_mb']:.0f} megabytes livres, {bat_txt}. "
                    f"Perfil {st['active_profile_name']}."
                ),
                route="local",
            )

        # PRIORIDADE ABSOLUTA: Dev & GitHub (status, blindagem de .env e sync SEMPRE antes de abrir apps/Candivest)
        n_action = _strip_polite_wrappers(n_clean)
        git_intent = has_git_intent(raw_text)
        code_intent = has_code_review_intent(raw_text)
        code_write_intent = has_code_refactor_write_intent(raw_text)
        mcp_intent = has_mcp_control_intent(raw_text)

        # Rollback imediato da última refatoração Clean Code (funciona sempre, 0 LLM)
        if re.search(
            r"\b(rollback(?:\s+da\s+refator\w*)?|desfaz(?:er)?\s+(?:a\s+)?(?:ultima\s+)?refator\w*|"
            r"restaur(?:a|ar|e)\s+(?:o\s+)?(?:ultimo\s+)?backup\s+d[eo]\s+codigo)\b",
            n_action,
        ):
            res = self.toolkit.rollback_last_refactor()
            return BrainReply(
                text=res.get("spoken_text") or res.get("error") or "Não foi possível desfazer a última refatoração.",
                route="local",
            )

        # Guarda do Modo Faz Tudo: avisa diretamente quando desligado em pedidos de controle MCP ou edição de código
        if not self.full_control_mode and (code_write_intent or mcp_intent):
            return BrainReply(
                text=(
                    "Essa ação exige controle ativo do PC ou edição de código. "
                    "Ative primeiro o botão Modo Faz Tudo no painel do Zé e tente novamente."
                ),
                route="local",
            )

        if git_intent:
            m_git_sanitize = re.match(
                r"^(?:tir(?:a|ar|e)|remov(?:e|er|a)|limp(?:a|ar|e)|apag(?:a|ar|ue)|blind(?:a|ar|e)|proteg(?:e|er|a))\s+"
                r"(?:o\s+|os\s+|as\s+)?(?:\.?env(?:\s+e\s+arquivos?\s+confidenciais?)?|arquivos?\s+confidenciais?|segredos?)"
                r"(?:\s+do\s+(?:github|git|repositorio|repo))?"
                r"\s+(?:do\s+projeto\s+|do\s+repositorio\s+|do\s+repo\s+|do\s+|da\s+|no\s+|de\s+)([a-z0-9][a-z0-9._\-\s]{1,40})$",
                n_action,
            )
            if m_git_sanitize:
                proj = _clean_git_project_token(m_git_sanitize.group(1))
                if proj:
                    res = self.toolkit.git_sanitize_secrets(proj)
                    return BrainReply(
                        text=res.get("spoken_text") or res.get("error") or f"Não consegui blindar o projeto {proj}.",
                        route="local",
                    )

            m_git_status = re.match(
                r"^(?:(?:ve|ver|mostra|mostrar|checa|checar|verifica|verificar|qual(?:\s+o)?)\s+)?(?:o\s+)?"
                r"(?:git\s+)?status\s+(?:do\s+projeto\s+|do\s+repositorio\s+|do\s+repo\s+|do\s+|da\s+)?([a-z0-9][a-z0-9._\-\s]{1,40})$",
                n_action,
            )
            if m_git_status and not re.search(r"\b(pc|computador|notebook|sistema|hardware)\b", m_git_status.group(1)):
                proj = _clean_git_project_token(m_git_status.group(1))
                if proj:
                    res = self.toolkit.git_status_project(proj)
                    return BrainReply(
                        text=res.get("spoken_text") or res.get("error") or f"Não consegui verificar o projeto {proj}.",
                        route="local",
                    )

            head_raw, exact_commit_msg = _extract_raw_commit_message(raw_text)
            head_action = _strip_polite_wrappers(_norm(head_raw).strip(" ?!.,;:-'\""))
            m_git_sync = re.match(
                r"^(?:sobe|subir|atualiza|atualizar|sincroniza|sincronizar|salva\s+e\s+sobe|salvar\s+e\s+subir|"
                r"salva\s+no\s+github|salvar\s+no\s+github|commita(?:\s+e\s+sobe)?|commitar(?:\s+e\s+subir)?|"
                r"faz\s+commit(?:\s+e\s+push)?|faz\s+push(?:\s+do|\s+no)?|d[aá]\s+push(?:\s+no|\s+do)?|manda|mandar|envia|enviar)\s+"
                r"(?:as\s+atualizacoes\s+do\s+|as\s+alteracoes\s+do\s+|as\s+mudancas\s+do\s+|"
                r"o\s+repositorio\s+do\s+|o\s+repositorio\s+|repositorio\s+do\s+|repositorio\s+|"
                r"o\s+projeto\s+|projeto\s+|o\s+repo\s+|repo\s+|o\s+|a\s+)?"
                r"([a-z0-9][a-z0-9._\-\s]{1,45}?)"
                r"(?:\s+(?:pro|para\s+o|no|do|em)\s+(?:github|git|repositorio|repo))?$",
                head_action,
            )
            if m_git_sync:
                proj = _clean_git_project_token(m_git_sync.group(1))
                if proj:
                    res = self.toolkit.git_sync_project(proj, commit_message=exact_commit_msg)
                    return BrainReply(
                        text=res.get("spoken_text") or res.get("error") or f"Não consegui sincronizar o projeto {proj}.",
                        route="local",
                    )

        # Iniciar Candivest / Candinvest (0 LLM — nunca dispara se houver intenção de Git/GitHub/subir)
        if not git_intent and (
            re.search(
                r"\b(inicia|iniciar|abre|abrir|roda|rodar|executa|executar|liga|ligar|carrega|carregar|lanca|lancar|comeca|comecar)\b.*\b(cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest)\b",
                n_clean,
            )
            or re.fullmatch(r"(?:o\s+)?(?:cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest)", n_clean)
        ):
            res = self.toolkit.start_candivest()
            if res.get("ok"):
                return BrainReply(
                    text="Iniciando o Candivest. O painel vai abrir no navegador em instantes.",
                    route="local",
                )
            return BrainReply(
                text=res.get("error") or "Não consegui iniciar o Candivest.",
                route="local",
            )

        # Ações diretas no YouTube (antes dos atalhos de mídia para não confundir "toca X no youtube" com play/pause)
        yt_match = _match_local_youtube_action(n_action)
        if yt_match is not None:
            yt_url, yt_spoken = yt_match
            res = self.toolkit.open_url(yt_url)
            if res.get("ok"):
                return BrainReply(text=yt_spoken, route="local")
            return BrainReply(text=res.get("error") or "Não consegui abrir o YouTube.", route="local")

        # Atalhos de mídia e sistema (0 LLM)
        if re.search(r"\b(troca|trocar|pula|pular|passa|passar|muda|mudar|proxima)\b.*\b(musica|faixa|som)\b|\b(proxima musica|pula essa)\b", n_clean) or n_clean == "proxima":
            self.toolkit.run_shortcut("next")
            return BrainReply(text="Passando para a próxima música.", route="local")
        if re.search(r"\b(volta|voltar|anterior)\b.*\b(musica|faixa)\b|\b(musica anterior)\b", n_clean) or n_clean == "anterior":
            self.toolkit.run_shortcut("previous")
            return BrainReply(text="Voltando para a música anterior.", route="local")
        if (
            "youtube" not in n_clean
            and (
                re.search(r"\b(pausa|pausar|parar|para|toca|tocar|continua|continuar|despausa|despausar)\b.*\b(musica|som|video)\b", n_clean)
                or n_clean in {"pausa", "pausar", "continua", "continuar"}
            )
        ):
            self.toolkit.run_shortcut("play_pause")
            return BrainReply(text="Feito.", route="local")
        if re.search(r"\b(aumenta|aumentar|sobe|subir)\b.*\b(volume|som)\b", n_clean):
            steps = 10 if "muito" in n_clean else (2 if "pouco" in n_clean else 5)
            self.toolkit.run_shortcut("vol_up", steps=steps)
            return BrainReply(text="Volume aumentado.", route="local")
        if re.search(r"\b(abaixa|abaixar|diminui|diminuir|baixa|baixar)\b.*\b(volume|som)\b", n_clean):
            steps = 10 if "muito" in n_clean else (2 if "pouco" in n_clean else 5)
            self.toolkit.run_shortcut("vol_down", steps=steps)
            return BrainReply(text="Volume diminuído.", route="local")
        if re.search(r"\b(muta|mutar|mudo|tira o som|tirar o som|silencia|silenciar)\b", n_clean):
            self.toolkit.run_shortcut("mute")
            return BrainReply(text="Áudio alternado para mudo.", route="local")
        if re.search(r"\b(minimiza tudo|minimizar tudo|mostrar area de trabalho|mostra a area de trabalho|ir para area de trabalho)\b", n_clean):
            self.toolkit.run_shortcut("show_desktop")
            return BrainReply(text="Mostrando a área de trabalho.", route="local")
        if re.search(r"\b(troca de janela|trocar de janela|muda de janela|mudar de janela|alt tab)\b", n_clean):
            self.toolkit.run_shortcut("alt_tab")
            return BrainReply(text="Alternando janela.", route="local")
        if re.search(r"\b(bloqueia|bloquear|tranca|trancar)\b.*\b(tela|pc|computador|notebook)\b", n_clean):
            self.toolkit.run_shortcut("lock_pc")
            return BrainReply(text="Bloqueando o computador.", route="local")

        # Pesquisas diretas no Google (0 LLM)
        m_search = re.match(
            r"^(?:pesquisa|pesquisar|pesquise|busca|buscar|busque|procura|procurar|procure)\s+"
            r"(?:(?:no\s+google|na\s+internet|na\s+web|online)\s+)?(?:sobre\s+|por\s+)?(.+)$",
            n_action,
        )
        if m_search and not re.search(
            r"\b(obsidian|vault|cofre|notas?|arquivos?|pastas?|conversas?|chats?|historico|salvas?|salvei|antig[oa]s?|passad[oa]s?)\b",
            m_search.group(1),
        ):
            term = m_search.group(1).strip()
            res = self.toolkit.open_url(term)
            if res.get("ok"):
                return BrainReply(text=res.get("spoken_text") or f"Pesquisando {term} no navegador.", route="local")
            return BrainReply(text=res.get("error") or f"Não consegui pesquisar {term}.", route="local")

        # Abrir sites, pastas/Explorador ou programas/aplicativos instalados (0 LLM — nunca intercepta Git, código, MCP nem copiloto social)
        m_open = (
            re.match(
                r"^(?:abre|abrir|abra|inicia|iniciar|executa|executar|roda|rodar|acessa|acessar|entra|entrar)\s+"
                r"(?:o\s+|a\s+|os\s+|as\s+|no\s+|na\s+)?(.+)$",
                n_action,
            )
            if not (git_intent or code_intent or mcp_intent)
            else None
        )
        if (
            m_open
            and not re.search(
                r"\be\s+(?:escrev|anot|le|ler|resum|apag|cri|pesquis|mand|envi|post|public|prepar)\w*|"
                r"\b(?:para\s+(?:mandar|enviar|postar|publicar)|com\s+(?:a\s+)?mensagem)\b",
                m_open.group(1),
            )
        ):
            raw_target = m_open.group(1).strip()

            # Não interceptar leitura/edição de notas do Obsidian (mas permitir "abre o obsidian")
            if not re.match(r"^(?:minha\s+|uma\s+)?notas?\b", raw_target) and "no obsidian" not in raw_target:
                # 0. App ou projeto cadastrado pelo usuário em Apps & Projetos
                project_q = re.sub(r"^(?:projeto|pasta do projeto|aplicativo|programa|app)\s+", "", raw_target).strip()
                registered = find_app_project(raw_target) or find_app_project(project_q)
                if registered is not None:
                    res = self.toolkit.open_app(registered["id"])
                    if res.get("ok"):
                        return BrainReply(text=f"Abrindo {registered['name']}.", route="local")
                    return BrainReply(text=res.get("error") or f"Não consegui abrir {registered['name']}.", route="local")

                # 1. Site explícito ou apelido conhecido
                site_target = re.sub(r"^site\s+(?:do\s+|da\s+)?", "", raw_target).strip()
                if site_target in _LOCAL_SITE_ALIASES:
                    url, label = _LOCAL_SITE_ALIASES[site_target]
                    res = self.toolkit.open_url(url)
                    if res.get("ok"):
                        return BrainReply(text=f"Abrindo {label}.", route="local")
                if re.fullmatch(r"(?:https?://)?[a-z0-9.-]+\.(?:com|com\.br|org|net|io|dev|gov\.br|edu|ai)(?:/\S*)?", site_target):
                    res = self.toolkit.open_url(site_target)
                    if res.get("ok"):
                        return BrainReply(text=f"Abrindo {site_target}.", route="local")

                # 2. Explorador de Arquivos e pastas do usuário
                if raw_target in _LOCAL_FOLDER_TARGETS or raw_target.startswith("pasta "):
                    folder_q = raw_target[6:].strip() if raw_target.startswith("pasta ") else raw_target
                    res = self.toolkit.open_path(folder_q)
                    if res.get("ok"):
                        label = "o Explorador de Arquivos" if res.get("path") == "explorer.exe" else folder_q
                        return BrainReply(text=f"Abrindo {label}.", route="local")
                    return BrainReply(text=res.get("error") or f"Não encontrei a pasta {folder_q}.", route="local")

                # 3. Aplicativo / programa instalado
                explicit_app = bool(re.match(r"^(?:programa|aplicativo|app)\s+", raw_target))
                app_q = re.sub(r"^(?:programa|aplicativo|app)\s+", "", raw_target).strip()
                if app_q == "navegador":
                    app_q = "chrome"
                is_known_alias = app_q in APP_ALIASES
                has_shortcut = (
                    not is_known_alias
                    and len(app_q.split()) <= 3
                    and hasattr(self.toolkit, "_find_windows_shortcut")
                    and self.toolkit._find_windows_shortcut(app_q) is not None
                )
                if explicit_app or is_known_alias or has_shortcut:
                    res = self.toolkit.open_app(app_q)
                    if res.get("ok"):
                        return BrainReply(text=f"Abrindo {app_q}.", route="local")
                    return BrainReply(text=res.get("error") or f"Não consegui abrir {app_q}.", route="local")

        # Atalhos diretos de 1 palavra para apps/pastas muito comuns
        if n_clean in {"explorador", "arquivos"}:
            self.toolkit.open_path("explorador")
            return BrainReply(text="Abrindo o Explorador de Arquivos.", route="local")
        if n_clean in {"calculadora", "chrome", "spotify", "obsidian", "vscode", "terminal"}:
            self.toolkit.open_app(n_clean)
            return BrainReply(text=f"Abrindo {n_clean}.", route="local")

        # Listar notas gerais do Obsidian localmente (0 LLM) — conversas/histórico vão para o MCP no Nível 2
        if (
            re.search(r"\b(lista|listar|quais|mostra|mostrar)\b.*\bnotas?\b.*\bobsidian\b", n_clean)
            and not re.search(r"\b(conversas?|historico)\b", n_clean)
        ):
            res = self.toolkit.obsidian_list_notes()
            if not res.get("ok"):
                return BrainReply(text=res.get("error") or "Obsidian não configurado.", route="local")
            notes = [Path(p).stem for p in (res.get("notes") or [])[:6]]
            if not notes:
                return BrainReply(text="Não encontrei notas visíveis no seu Obsidian Vault.", route="local")
            return BrainReply(
                text=f"Encontrei {res['count']} notas no Obsidian, incluindo: {', '.join(notes)}.",
                route="local",
            )

        # Fechar aplicativo ou encerrar processo por PID/nome
        m_close = re.match(
            r"^(?:fecha|fechar|encerra|encerrar|mata|matar|finaliza|finalizar)\s+(?:o|a|os|as)?\s*(?:processo\s+)?(.+)$",
            n_clean,
        )
        if m_close and not re.search(r"\b(ze|assistente)\b", m_close.group(1)):
            target = m_close.group(1).strip(" .!?")
            force = "forca" in n_clean or "forcado" in n_clean
            m_pid = re.fullmatch(r"(?:pid\s*)?(\d{2,7})", target)
            if m_pid:
                res = self.toolkit.encerrar_processo(pid=int(m_pid.group(1)), force=True)
                if res.get("cancelled"):
                    return BrainReply(text=res["message"], route="local")
                return BrainReply(
                    text=res.get("message") or res.get("error") or "Não consegui encerrar o processo.",
                    route="local",
                )
            res = self.toolkit.close_app(target, force=force)
            if res.get("cancelled"):
                return BrainReply(text=res["message"], route="local")
            if res.get("ok"):
                return BrainReply(text=f"Fechado: {res['target']}.", route="local")
            return BrainReply(text=res.get("error") or res.get("output") or f"Não consegui fechar {target}.", route="local")

        # Focar janela já aberta (não intercepta pedidos de pasta/site/arquivo/conversas/Obsidian)
        m_focus = re.match(r"^(?:foca|focar|vai pro|vai para o|vai pra|mostra|mostrar)\s+(?:o|a|no|na)?\s*(.+)$", n_clean)
        if m_focus and not re.search(
            r"\b(status|saude|notas?|arquivos?|pasta|site|explorador|conversas?|historico|obsidian|cofre|vault|resumo|copi\w*)\b",
            m_focus.group(1),
        ):
            target = m_focus.group(1).strip(" .!?")
            res = self.toolkit.focus_window(target)
            if res.get("ok"):
                return BrainReply(text=f"Focando em {res['process']}.", route="local")

        # Listar janelas abertas
        if re.search(r"\b(quais janelas|janelas abertas|apps abertos|aplicativos abertos)\b", n_clean):
            res = self.toolkit.list_open_windows()
            names = list(dict.fromkeys(w["process"].replace(".exe", "") for w in res["windows"]))[:6]
            return BrainReply(
                text=f"Você tem {res['count']} janelas abertas, incluindo: {', '.join(names)}." if names else "Nenhuma janela aberta detectada.",
                route="local",
            )

        return None

    # ------------------------------------------------------------------
    # NÍVEL 2: Multi-IA plugável com fallback automático (429 / rede / 5xx)
    # ------------------------------------------------------------------
    def _call_llm_with_fallback(
        self,
        user_text: str,
        is_voice: bool = True,
        on_progress: Callable[[str, str], None] | None = None,
    ) -> tuple[BrainReply, bool]:
        if self._abort_event.is_set():
            return BrainReply(text="Ação cancelada.", route="cancelled"), False

        self._tool_decls = self.toolkit.get_tool_declarations(include_full_control=self.full_control_mode)
        selected_tools = list(
            select_tool_declarations(
                user_text,
                self._tool_decls,
                full_control_mode=self.full_control_mode,
            )
        )
        if self.full_control_mode:
            seen_names = {str(t.get("name") or "") for t in selected_tools}
            mcp_decls: list[dict[str, Any]] = []
            if hasattr(self.toolkit, "mcp_bridge"):
                try:
                    mcp_decls.extend(self.toolkit.mcp_bridge.list_tools())
                except Exception:
                    log.debug("Falha ao listar ferramentas do MCPBridgeManager", exc_info=True)
            for decl in self._tool_decls:
                if str(decl.get("name") or "").startswith("mcp__"):
                    mcp_decls.append(decl)
            for decl in mcp_decls:
                dname = str(decl.get("name") or "")
                if dname and dname not in seen_names:
                    selected_tools.append(decl)
                    seen_names.add(dname)
        candidates = self.providers.get_ordered_candidates()
        if not candidates:
            return (
                BrainReply(
                    text=(
                        "Nenhuma chave de IA na nuvem está configurada no `.env`. "
                        "Configure `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY` ou `OPENROUTER_API_KEY` em Configurações."
                    ),
                    route="error",
                ),
                False,
            )

        active_pid = self.providers.get_active_model().get("provider")
        errors: list[str] = []

        for idx, (spec, model_id, api_key) in enumerate(candidates):
            if self._abort_event.is_set():
                return BrainReply(text="Ação cancelada.", route="cancelled"), False
            provider = spec.provider_id
            has_next = idx + 1 < len(candidates)
            next_name = candidates[idx + 1][0].provider_id if has_next else ""
            try:
                if spec.protocol == "gemini":
                    answer, cacheable = self._run_gemini_loop(
                        user_text,
                        selected_tools,
                        model_id=model_id,
                        api_key=api_key,
                        is_voice=is_voice,
                        on_progress=on_progress,
                    )
                else:
                    answer, cacheable = self._run_openai_compat_loop(
                        spec=spec,
                        model_id=model_id,
                        api_key=api_key,
                        user_text=user_text,
                        selected_tools=selected_tools,
                        is_voice=is_voice,
                        on_progress=on_progress,
                    )

                if self._abort_event.is_set():
                    return BrainReply(text="Ação cancelada.", route="cancelled"), False

                self.providers.clear_cooldown(provider)
                route = "groq_fallback" if (provider == "groq" and active_pid != "groq") else provider
                self.quota.record_llm_call(route)
                final_text = _clean_for_speech(answer) if is_voice else (answer or "").strip()
                return BrainReply(text=final_text or "Feito.", route=route), cacheable
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                errors.append(f"{provider} HTTP {status}")
                if status == 429:
                    self.providers.mark_rate_limited(provider, cooldown_sec=60.0)
                if has_next and status in {408, 429, 500, 502, 503, 504}:
                    log.warning("%s retornou HTTP %s — acionando fallback automático para %s.", provider, status, next_name)
                else:
                    log.warning("Erro %s HTTP %s: %s", provider, status, exc.response.text[:300])
            except httpx.RequestError as exc:
                errors.append(f"{provider} rede: {exc}")
                log.warning("Erro de rede em %s (%s)%s", provider, exc, f" — tentando {next_name}." if has_next else ".")
            except Exception as exc:
                errors.append(f"{provider}: {exc}")
                log.warning("Falha em %s (%s)%s", provider, exc, f" — tentando {next_name}." if has_next else ".")

        detail = f" ({'; '.join(errors)})" if errors else ""
        return (
            BrainReply(
                text=f"Não consegui obter resposta dos provedores de IA agora{detail}. Tente novamente em instantes.",
                route="error",
            ),
            False,
        )

    def _build_system_prompt(self, selected_tools: list[dict[str, Any]], is_voice: bool = True) -> str:
        if not selected_tools:
            prompt = _SYSTEM_PROMPT_CHAT
        elif self.full_control_mode:
            prompt = _SYSTEM_PROMPT_FULL_CONTROL
        else:
            prompt = _SYSTEM_PROMPT_TOOLS

        if not is_voice:
            prompt = (
                prompt.replace(
                    "Nunca use markdown, asteriscos, crases ou listas longas.",
                    "Formate a resposta em Markdown claro quando útil.",
                )
                .replace(
                    "NUNCA use markdown, asteriscos, crases, hashtags ou listas longas na resposta final.",
                    "Formate a resposta final em Markdown limpo e bem estruturado.",
                )
                .replace("em 1 ou 2 frases curtas.", "de forma clara e objetiva.")
                .replace("em 1 a 3 frases curtas.", "de forma clara e objetiva.")
                + _UI_MARKDOWN_GUIDE
            )

        settings = load_settings()
        custom_instructions = (settings.get("personality") or {}).get("custom_instructions", "").strip()
        if custom_instructions:
            prompt += f"\n\nInstruções personalizadas do usuário (siga sempre): {custom_instructions}"

        if selected_tools:
            apps = settings.get("apps_projects") or []
            if apps:
                summary = "; ".join(
                    f"{item['name']} ({item.get('path') or item.get('url') or item.get('command')})"
                    for item in apps[:20]
                )
                prompt += (
                    f"\n\nApps e projetos cadastrados pelo usuário (use `open_app` pelo nome ou trabalhe na pasta): {summary}."
                )
        return prompt

    def _run_gemini_loop(
        self,
        user_text: str,
        selected_tools: list[dict[str, Any]],
        model_id: str | None = None,
        api_key: str | None = None,
        is_voice: bool = True,
        on_progress: Callable[[str, str], None] | None = None,
    ) -> tuple[str, bool]:
        chosen_model = model_id or self.config.gemini_model
        chosen_key = api_key or self.config.gemini_api_key
        url = f"{_GEMINI_BASE_URL}/{chosen_model}:generateContent"
        headers = {
            "x-goog-api-key": chosen_key,
            "Content-Type": "application/json",
        }
        base_max_tokens = getattr(self.config, "max_output_tokens", 200)
        has_mcp_tools = any(
            t.get("name") in _MCP_LONG_ARG_TOOLS or str(t.get("name", "")).startswith("mcp__")
            for t in selected_tools
        )
        if not is_voice:
            max_tokens = max(base_max_tokens, 2048)
        elif has_mcp_tools or self.full_control_mode:
            max_tokens = max(base_max_tokens, 1500)
        else:
            max_tokens = base_max_tokens
        sys_prompt = self._build_system_prompt(selected_tools, is_voice=is_voice)

        gen_config: dict[str, Any] = {
            "temperature": 0.3,
            "maxOutputTokens": max_tokens,
        }
        if "gemini-2.5-flash" in chosen_model.lower():
            gen_config["thinkingConfig"] = {"thinkingBudget": 0}

        contents: list[dict[str, Any]] = []
        for msg in self._history:
            role = "user" if msg["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": msg["content"]}]})
        contents.append({"role": "user", "parts": [{"text": user_text}]})

        cacheable = True
        max_steps = 8 if self.full_control_mode else 5
        for step in range(max_steps):
            if self._abort_event.is_set():
                return "Ação cancelada.", False
            if step > 0:
                self._notify_progress(on_progress, "generating", "Gerando resposta...")
            payload: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": sys_prompt}]},
                "contents": contents,
                "generationConfig": gen_config,
            }
            if selected_tools:
                payload["tools"] = [{"functionDeclarations": selected_tools}]

            resp = self._client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            if self._abort_event.is_set():
                return "Ação cancelada.", False
            data = resp.json()

            candidates = data.get("candidates") or []
            if not candidates:
                return "Não recebi resposta do modelo.", False

            model_content = candidates[0].get("content") or {}
            parts = model_content.get("parts") or []
            fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]

            if not fn_calls:
                self._notify_progress(on_progress, "generating", "Gerando resposta...")
                joiner = "\n\n" if not is_voice else " "
                texts = [p.get("text", "") for p in parts if "text" in p]
                return (joiner.join(t.strip() for t in texts if t.strip()) or "Feito."), cacheable

            calls_and_results: list[tuple[str, dict[str, Any]]] = []
            response_parts = []
            for call in fn_calls:
                if self._abort_event.is_set():
                    return "Ação cancelada.", False
                fname = str(call.get("name") or "")
                fargs = call.get("args") or {}
                if fname in _MUTATING_TOOLS or fname.startswith("mcp__"):
                    cacheable = False
                if fname in _CACHE_INVALIDATING_TOOLS:
                    self._clear_cache()
                self._notify_progress(on_progress, "tool", fname)
                result = self._execute_tool_with_mcp_fallback(fname, fargs)
                calls_and_results.append((fname, result))
                response_parts.append(
                    {
                        "functionResponse": {
                            "name": fname,
                            "response": _compact_tool_result(fname, result),
                        }
                    }
                )

            if not self.full_control_mode:
                fast_reply = _try_fast_tool_synthesis(calls_and_results)
                if fast_reply is not None:
                    return fast_reply, cacheable

            contents.append({"role": "model", "parts": parts})
            contents.append({"role": "user", "parts": response_parts})

        return "Concluí as ações solicitadas.", False

    def _run_openai_compat_loop(
        self,
        spec: ProviderSpec,
        model_id: str,
        api_key: str,
        user_text: str,
        selected_tools: list[dict[str, Any]],
        is_voice: bool = True,
        on_progress: Callable[[str, str], None] | None = None,
    ) -> tuple[str, bool]:
        headers: dict[str, str] = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            **dict(spec.extra_headers),
        }
        base_max_tokens = getattr(self.config, "max_output_tokens", 200)
        has_mcp_tools = any(
            t.get("name") in _MCP_LONG_ARG_TOOLS or str(t.get("name", "")).startswith("mcp__")
            for t in selected_tools
        )
        if not is_voice:
            max_tokens = max(base_max_tokens, 2048)
        elif has_mcp_tools or self.full_control_mode:
            max_tokens = max(base_max_tokens, 1500)
        else:
            max_tokens = base_max_tokens
        sys_prompt = self._build_system_prompt(selected_tools, is_voice=is_voice)
        openai_tools = [
            {
                "type": "function",
                "function": {
                    "name": d["name"],
                    "description": d["description"],
                    "parameters": d["parameters"],
                },
            }
            for d in selected_tools
        ]

        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        messages.extend(self._history)
        messages.append({"role": "user", "content": user_text})

        is_reasoning_model = model_id.lower().startswith(("o1", "o3", "o4", "gpt-5"))
        cacheable = True
        max_steps = 8 if self.full_control_mode else 5
        for step in range(max_steps):
            if self._abort_event.is_set():
                return "Ação cancelada.", False
            if step > 0:
                self._notify_progress(on_progress, "generating", "Gerando resposta...")
            payload: dict[str, Any] = {
                "model": model_id,
                "messages": messages,
            }
            if is_reasoning_model:
                payload["max_completion_tokens"] = max_tokens
            else:
                payload["temperature"] = 0.3
                payload["max_tokens"] = max_tokens
            if openai_tools:
                payload["tools"] = openai_tools
                payload["tool_choice"] = "auto"

            resp = self._client.post(spec.chat_url, headers=headers, json=payload)
            resp.raise_for_status()
            if self._abort_event.is_set():
                return "Ação cancelada.", False
            data = resp.json()

            msg = ((data.get("choices") or [{}])[0]).get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                self._notify_progress(on_progress, "generating", "Gerando resposta...")
                return str(msg.get("content") or "Feito.").strip(), cacheable

            calls_and_results: list[tuple[str, dict[str, Any]]] = []
            tool_messages: list[dict[str, Any]] = []
            for tc in tool_calls:
                if self._abort_event.is_set():
                    return "Ação cancelada.", False
                fn = tc.get("function") or {}
                fname = str(fn.get("name") or "")
                raw_args = fn.get("arguments") or "{}"
                try:
                    fargs = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except json.JSONDecodeError:
                    fargs = {}
                if fname in _MUTATING_TOOLS or fname.startswith("mcp__"):
                    cacheable = False
                if fname in _CACHE_INVALIDATING_TOOLS:
                    self._clear_cache()
                self._notify_progress(on_progress, "tool", fname)
                result = self._execute_tool_with_mcp_fallback(fname, fargs)
                calls_and_results.append((fname, result))
                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "name": fname,
                        "content": json.dumps(_compact_tool_result(fname, result), ensure_ascii=False),
                    }
                )

            if not self.full_control_mode:
                fast_reply = _try_fast_tool_synthesis(calls_and_results)
                if fast_reply is not None:
                    return fast_reply, cacheable

            messages.append(msg)
            messages.extend(tool_messages)

        return "Concluí as ações solicitadas.", False

    def _execute_tool_with_mcp_fallback(self, fname: str, fargs: dict[str, Any]) -> dict[str, Any]:
        result = self.toolkit.execute(fname, fargs)
        if (
            fname.startswith("mcp__")
            and not result.get("ok")
            and not result.get("cancelled")
            and hasattr(self.toolkit, "mcp_bridge")
            and self.toolkit.mcp_bridge.has_tool(fname)
            and "desconhecida" in str(result.get("error") or "").lower()
        ):
            return self.toolkit.mcp_bridge.call_tool(fname, fargs, abort_flag=self._abort_event)
        return result

    def _run_groq_loop(self, user_text: str, selected_tools: list[dict[str, Any]]) -> tuple[str, bool]:
        spec = self.providers.get_spec("groq")
        model_id = self.providers.get_provider_model("groq") or self.config.groq_model
        api_key = self.providers.get_api_key("groq") or self.config.groq_api_key
        return self._run_openai_compat_loop(spec, model_id, api_key, user_text, selected_tools)

    def close(self) -> None:
        self._client.close()
        if hasattr(self.toolkit, "close"):
            self.toolkit.close()
