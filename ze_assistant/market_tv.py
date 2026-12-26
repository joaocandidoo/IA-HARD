"""Integração local (Nível 1 — ZERO LLM) com dados públicos do mercado financeiro via TradingView.

Arquitetura:
- 0 chamadas e 0 tokens nas APIs do Gemini ou Groq.
- Scanner B3 e índices globais via API pública do TradingView (`scanner.tradingview.com`, com suporte
  opcional a `tradingview-screener` caso disponível no ambiente).
- Análise técnica diária de ativos da B3 via `tradingview-ta` (`TA_Handler`).
- Fallback resiliente via `yfinance` (importado sob demanda para preservar RAM em notebooks de 8 GB).
- Formatação 100% pronta para síntese de voz (`edge-tts`): 2 casas decimais, vírgula em português,
  sem símbolos técnicos (`R$`, `%`, `+`, `&`) nem emojis.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import unicodedata
import warnings
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

log = logging.getLogger(__name__)

_TV_GLOBAL_SCAN_URL = "https://scanner.tradingview.com/global/scan"
_TV_BRAZIL_SCAN_URL = "https://scanner.tradingview.com/brazil/scan"
_BRT_TZ = timezone(timedelta(hours=-3))

# Feriados nacionais fixos e dias sem pregão na B3 (mês, dia)
_B3_FIXED_HOLIDAYS: frozenset[tuple[int, int]] = frozenset(
    {
        (1, 1),    # Confraternização Universal
        (4, 21),   # Tiradentes
        (5, 1),    # Dia do Trabalho
        (9, 7),    # Independência do Brasil
        (10, 12),  # Nossa Senhora Aparecida
        (11, 2),   # Finados
        (11, 15),  # Proclamação da República
        (11, 20),  # Consciência Negra
        (12, 24),  # Véspera de Natal (B3 fechada)
        (12, 25),  # Natal
        (12, 31),  # Véspera de Ano-Novo (B3 fechada)
    }
)

_RECOMMENDATION_PT: dict[str, str] = {
    "STRONG_BUY": "compra forte",
    "BUY": "compra",
    "NEUTRAL": "neutro",
    "SELL": "venda",
    "STRONG_SELL": "venda forte",
}

# Apelidos falados comuns no STT -> ticker principal na B3
_SPOKEN_COMPANY_ALIASES: dict[str, str] = {
    "petrobras": "PETR4",
    "petro": "PETR4",
    "vale": "VALE3",
    "itau": "ITUB4",
    "itau unibanco": "ITUB4",
    "banco do brasil": "BBAS3",
    "bradesco": "BBDC4",
    "santander": "SANB11",
    "weg": "WEGE3",
    "taesa": "TAEE11",
    "ambev": "ABEV3",
    "b3": "B3SA3",
    "suzano": "SUZB3",
    "gerdau": "GGBR4",
    "eletrobras": "ELET3",
    "sabesp": "SBSP3",
    "btg": "BPAC11",
    "btg pactual": "BPAC11",
    "klabin": "KLBN11",
    "caixa seguridade": "CXSE3",
    "bb seguridade": "BBSE3",
    "embraer": "EMBR3",
    "localiza": "RENT3",
    "magalu": "MGLU3",
    "magazine luiza": "MGLU3",
    "prio": "PRIO3",
    "petrorio": "PRIO3",
    "itaúsa": "ITSA4",
    "itausa": "ITSA4",
    "cemig": "CMIG4",
    "copel": "CPLE6",
    "engie": "EGIE3",
    "equatorial": "EQTL3",
    "raia drogasil": "RADL3",
    "rd saude": "RADL3",
    "jbs": "JBSS3",
    "marfrig": "MRFG3",
    "minerva": "BEEF3",
    "cosan": "CSAN3",
    "ultrapar": "UGPA3",
    "vibra": "VBBR3",
    "totvs": "TOTS3",
    "rede dor": "RDOR3",
    "hapvida": "HAPV3",
    "cyrela": "CYRE3",
    "mrv": "MRVE3",
    "banrisul": "BRSR6",
    "sanepar": "SAPR11",
    "isa energia": "ISAE4",
    "transmissao paulista": "ISAE4",
}

_SPOKEN_DIGITS: dict[str, str] = {
    "tres": "3",
    "quatro": "4",
    "cinco": "5",
    "seis": "6",
    "onze": "11",
    "trinta e quatro": "34",
}

# Cesta líquida da B3 para fallback caso o scanner do TradingView oscile
_YF_FALLBACK_B3_BASKET: tuple[str, ...] = (
    "PETR4",
    "VALE3",
    "ITUB4",
    "BBAS3",
    "BBDC4",
    "WEGE3",
    "ABEV3",
    "B3SA3",
    "RENT3",
    "EMBR3",
    "PRIO3",
    "SUZB3",
    "ELET3",
    "SBSP3",
    "BPAC11",
    "ITSA4",
    "RADL3",
    "EQTL3",
    "GGBR4",
    "TAEE11",
)

# Palavras não-financeiras que nunca devem ser interpretadas como ticker
_NON_TICKER_WORDS: frozenset[str] = frozenset(
    {
        "pc",
        "cpu",
        "gpu",
        "ram",
        "ssd",
        "disco",
        "bateria",
        "hardware",
        "sistema",
        "rede",
        "memoria",
        "temperatura",
        "mercado",
        "bolsa",
        "hoje",
        "agora",
        "dia",
        "acao",
        "acoes",
        "logs",
        "codigo",
        "arquivos",
        "arquivo",
        "pasta",
    }
)

_B3_TICKER_RE = re.compile(r"^[A-Z]{4}(?:3|4|5|6|11|33|34|35|39)$")
_B3_STOCK_CORE_RE = re.compile(r"^[A-Z]{4}(?:3|4|5|6)$")
_B3_UNIT_RE = re.compile(r"^[A-Z]{4}11$")


def _norm_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    plain = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", plain).strip().lower()


def format_number_tts(value: float, decimals: int = 2, thousands_sep: bool = True) -> str:
    """Formata número para leitura fluida no edge-tts em português (2 casas decimais e vírgula)."""
    num = round(float(value), decimals)
    if num == 0:
        num = 0.0
    formatted = f"{abs(num):,.{decimals}f}" if thousands_sep else f"{abs(num):.{decimals}f}"
    # Converte 166,987.43 -> 166.987,43
    pt_br = formatted.replace(",", "_").replace(".", ",").replace("_", ".")
    if num < 0:
        return f"menos {pt_br}"
    return pt_br


def format_variation_tts(change_pct: float | None, gerund: bool = False) -> str:
    """Descreve variação percentual sem símbolos técnicos (+, -, %) para leitura natural."""
    if change_pct is None:
        return "sem variação informada"
    rounded = round(float(change_pct), 2)
    abs_str = format_number_tts(abs(rounded), decimals=2, thousands_sep=False)
    if abs(rounded) < 0.01:
        return "estável no zero a zero"
    if rounded > 0:
        return f"subindo {abs_str} por cento" if gerund else f"com alta de {abs_str} por cento"
    return f"caindo {abs_str} por cento" if gerund else f"com queda de {abs_str} por cento"


def score_to_recommendation_key(score: float | None) -> str:
    """Converte o score numérico `Recommend.All` do TradingView (-1..+1) na chave padrão."""
    if score is None:
        return "NEUTRAL"
    val = float(score)
    if val >= 0.5:
        return "STRONG_BUY"
    if val >= 0.1:
        return "BUY"
    if val <= -0.5:
        return "STRONG_SELL"
    if val <= -0.1:
        return "SELL"
    return "NEUTRAL"


def is_b3_market_open(now: datetime | None = None) -> bool:
    """Verifica se o pregão regular da B3 está aberto no horário de Brasília (seg-sex, 10h às 18h)."""
    brt_now = now.astimezone(_BRT_TZ) if now is not None else datetime.now(_BRT_TZ)
    if brt_now.weekday() >= 5:
        return False
    if (brt_now.month, brt_now.day) in _B3_FIXED_HOLIDAYS:
        return False
    minutes = brt_now.hour * 60 + brt_now.minute
    return (10 * 60) <= minutes < (18 * 60)


def normalize_b3_ticker(raw_candidate: str) -> str | None:
    """Normaliza código falado ou digitado (ex: 'petr 4', 'vale três', 'Petrobras') para ticker B3."""
    cleaned = _norm_text(raw_candidate)
    cleaned = re.sub(r"^[\s.,!?;:'\"()\-]+|[\s.,!?;:'\"()\-]+$", "", cleaned)
    cleaned = re.sub(r"\b(hoje|agora|na b3|na bolsa|no tradingview|por favor)\b", "", cleaned).strip()
    cleaned = re.sub(r"^(?:da|do|de|a|o)\s+", "", cleaned).strip()

    if not cleaned or cleaned in _NON_TICKER_WORDS:
        return None

    # Remove prefixo de bolsa ou sufixo Yahoo Finance
    if ":" in cleaned:
        cleaned = cleaned.split(":", 1)[1].strip()
    if cleaned.endswith(".sa"):
        cleaned = cleaned[:-3].strip()

    if cleaned in _SPOKEN_COMPANY_ALIASES:
        return _SPOKEN_COMPANY_ALIASES[cleaned]

    # Converte números falados após 4 letras (ex: "petr quatro" -> "PETR4", "taee onze" -> "TAEE11")
    for word_num, digits in _SPOKEN_DIGITS.items():
        m_word = re.fullmatch(rf"([a-z]{{4}})\s+{re.escape(word_num)}", cleaned)
        if m_word:
            candidate = f"{m_word.group(1).upper()}{digits}"
            return candidate if _B3_TICKER_RE.fullmatch(candidate) else None

    compact = re.sub(r"\s+", "", cleaned).upper()
    if _B3_TICKER_RE.fullmatch(compact):
        return compact

    return None


def parse_market_intent(raw_text: str) -> tuple[str, str | None] | None:
    """Detecta comandos de mercado financeiro no Nível 1 (0 LLM).

    Retorna:
      - ("summary", None) para resumo do mercado / bolsa / Ibovespa e dólar
      - ("top_b3", None) para melhor ação do dia / maior alta da bolsa
      - ("stock", "<TICKER>") para cotação / análise de ação específica na B3
      - None quando a frase não é um comando de mercado financeiro
    """
    n = _norm_text(raw_text)
    if not n:
        return None

    # 1. Melhor ação do dia (B3)
    if (
        re.search(
            r"\b(melhor acao|melhores acoes|maior alta|maiores altas|destaque de alta|acao que mais subiu|qual acao mais subiu)\b",
            n,
        )
        and not re.search(r"\b(carteira|aporte|comprar|investir)\b", n)
    ):
        return ("top_b3", None)

    # 2. Resumo geral do mercado financeiro / bolsa
    if re.search(
        r"\b("
        r"como (?:esta|ta|anda|foi|fechou|opera) (?:o )?mercado(?: financeiro)?(?: hoje| agora)?|"
        r"como (?:esta|ta|anda|foi|fechou|opera) a bolsa(?: de valores| brasileira)?(?: hoje| agora)?|"
        r"resumo do mercado(?: financeiro)?|"
        r"resumo da bolsa|"
        r"panorama do mercado"
        r")\b",
        n,
    ):
        return ("summary", None)

    # 3. Consulta rápida de ação específica
    explicit_stock_patterns = (
        # Ex: "como está a ação PETR4", "como tá a ação da Petrobras", "como está a ação XPTO"
        r"(?:como (?:esta|ta|anda|fechou|opera)\s+(?:a\s+|o\s+)?(?:acao|ativo|papel)\s+(?:da\s+|do\s+|de\s+)?)(.+)$",
        # Ex: "cotação da ação VALE3", "cotação de PETR4"
        r"(?:(?:qual\s+(?:e\s+)?(?:a\s+|o\s+)?)?cotacao\s+(?:atual\s+)?(?:da\s+acao\s+|do\s+ativo\s+|do\s+papel\s+|de\s+|da\s+|do\s+))(.+)$",
        # Ex: "análise técnica de PETR4", "análise da ação VALE3"
        r"(?:(?:qual\s+(?:e\s+)?a\s+)?(?:analise\s+tecnica|recomendacao\s+tecnica)\s+(?:da\s+acao\s+|do\s+ativo\s+|do\s+papel\s+|de\s+|da\s+|do\s+))(.+)$",
        r"(?:(?:qual\s+(?:e\s+)?a\s+)?(?:analise|recomendacao|preco|valor)\s+(?:atual\s+)?(?:da\s+acao|do\s+ativo|do\s+papel)\s+(?:de\s+|da\s+|do\s+)?)(.+)$",
    )
    for pat in explicit_stock_patterns:
        m = re.search(pat, n)
        if not m:
            continue
        raw_target = m.group(1).strip(" .!?")
        if re.search(r"\b(dolar|euro|bitcoin|cripto|ibovespa)\b", raw_target) and normalize_b3_ticker(raw_target) is None:
            if "ibovespa" in raw_target or "dolar" in raw_target:
                return ("summary", None)
            continue
        ticker = normalize_b3_ticker(raw_target)
        return ("stock", ticker or raw_target)

    contextual_stock_patterns = (
        # Ex: "análise de PETR4", "preço de VALE3" (exige ticker válido B3 ou empresa mapeada p/ não colidir com "análise de logs")
        r"(?:(?:qual\s+(?:e\s+)?(?:a\s+|o\s+)?)?(?:analise|recomendacao|preco|valor)\s+(?:atual\s+)?(?:de\s+|da\s+|do\s+))(.+)$",
        # Ex: "como está PETR4", "como tá a VALE3 hoje"
        r"(?:como (?:esta|ta|anda|fechou|opera)\s+(?:a\s+|o\s+)?)(?!(?:pc|cpu|ram|bateria|mercado|bolsa|sistema|hardware)\b)(.+)$",
    )
    for idx, pat in enumerate(contextual_stock_patterns):
        m = re.search(pat, n)
        if not m:
            continue
        raw_target = m.group(1).strip(" .!?")
        ticker = normalize_b3_ticker(raw_target)
        if ticker is not None:
            if idx == 1 and not re.search(r"\d|\b(tres|quatro|cinco|seis|onze)\b", raw_target):
                cleaned_target = re.sub(r"\b(hoje|agora|na bolsa|na b3)\b", "", raw_target).strip()
                cleaned_target = re.sub(r"^(?:a|o)\s+", "", cleaned_target).strip()
                if cleaned_target not in _SPOKEN_COMPANY_ALIASES:
                    continue
            return ("stock", ticker)

    return None


def _is_valid_b3_equity_row(
    ticker: str,
    asset_type: str,
    subtype: str,
    description: str,
) -> bool:
    """Filtra exclusivamente ações (ON/PN) e Units de empresas da B3, ignorando FIIs, ETFs e BDRs."""
    t_up = (ticker or "").strip().upper()
    atype = (asset_type or "").strip().lower()
    sub = (subtype or "").strip().lower()
    desc = (description or "").strip().lower()

    if _B3_STOCK_CORE_RE.fullmatch(t_up) and atype == "stock":
        return True

    if _B3_UNIT_RE.fullmatch(t_up):
        excluded_terms = ("fundo de investimento", "fii", "etf", "index", "indice", "renda fixa", "fip")
        if any(term in desc for term in excluded_terms) or sub == "closedend":
            return False
        if "unit" in desc or sub == "unit":
            return True

    return False


class MarketTVService:
    """Cliente local sem chave paga para consultas rápidas do mercado financeiro via TradingView."""

    def __init__(self, timeout: float = 8.0, cache_ttl_sec: float = 45.0) -> None:
        self.timeout = timeout
        self.cache_ttl_sec = cache_ttl_sec
        self._client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) IA-HARD-Ze/1.0"},
        )
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def close(self) -> None:
        self._client.close()

    def _get_cached(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            ts, value = entry
            if (time.monotonic() - ts) > self.cache_ttl_sec:
                self._cache.pop(key, None)
                return None
            return dict(value)

    def _set_cached(self, key: str, value: dict[str, Any]) -> None:
        with self._lock:
            self._cache[key] = (time.monotonic(), dict(value))

    # ------------------------------------------------------------------
    # Helpers internos de consulta (TradingView + fallback yfinance)
    # ------------------------------------------------------------------
    def _post_tv_scan(self, url: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        resp = self._client.post(url, json=payload)
        resp.raise_for_status()
        body = resp.json()
        rows = body.get("data")
        return rows if isinstance(rows, list) else []

    @staticmethod
    def _fetch_yfinance_quote(yf_symbol: str) -> dict[str, float] | None:
        """Fallback sob demanda via yfinance (carregado apenas se o TradingView falhar)."""
        try:
            logging.getLogger("yfinance").setLevel(logging.CRITICAL)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                import yfinance as yf

                hist = yf.Ticker(yf_symbol).history(period="5d")
            if hist is None or hist.empty or "Close" not in hist:
                return None
            closes = hist["Close"].dropna()
            if closes.empty:
                return None
            last_close = float(closes.iloc[-1])
            prev_close = float(closes.iloc[-2]) if len(closes) >= 2 else last_close
            change_pct = ((last_close - prev_close) / prev_close * 100.0) if prev_close else 0.0
            volume = 0.0
            if "Volume" in hist:
                vols = hist["Volume"].dropna()
                if not vols.empty:
                    volume = float(vols.iloc[-1])
            return {"price": last_close, "change_pct": change_pct, "volume": volume}
        except Exception as exc:
            log.debug("Fallback yfinance falhou para %s: %s", yf_symbol, exc)
            return None

    # ------------------------------------------------------------------
    # 1. Resumo do Mercado (Ibovespa, Dólar USD/BRL e S&P 500)
    # ------------------------------------------------------------------
    def get_market_summary(self, now: datetime | None = None) -> dict[str, Any]:
        cached = self._get_cached("summary")
        if cached is not None and now is None:
            return cached

        market_open = is_b3_market_open(now)
        quotes: dict[str, dict[str, Any]] = {}
        source_used = "tradingview"

        try:
            rows = self._post_tv_scan(
                _TV_GLOBAL_SCAN_URL,
                {
                    "symbols": {
                        "tickers": ["BMFBOVESPA:IBOV", "FX_IDC:USDBRL", "SP:SPX"],
                        "query": {"types": []},
                    },
                    "columns": ["name", "close", "change"],
                },
            )
            for row in rows:
                sym = str(row.get("s") or "")
                vals = row.get("d") or []
                if len(vals) >= 3 and vals[1] is not None:
                    quotes[sym] = {
                        "price": float(vals[1]),
                        "change_pct": float(vals[2]) if vals[2] is not None else 0.0,
                    }
        except Exception as exc:
            log.warning("Falha na consulta de índices no TradingView: %s", exc)

        # Fallback por ativo via yfinance caso falte algum índice
        fallbacks = (
            ("BMFBOVESPA:IBOV", "^BVSP"),
            ("FX_IDC:USDBRL", "BRL=X"),
            ("SP:SPX", "^GSPC"),
        )
        for tv_key, yf_sym in fallbacks:
            if tv_key not in quotes:
                yf_q = self._fetch_yfinance_quote(yf_sym)
                if yf_q is not None:
                    quotes[tv_key] = yf_q
                    source_used = "yfinance_fallback" if len(quotes) == 1 else "tradingview+yfinance"

        ibov = quotes.get("BMFBOVESPA:IBOV")
        usd = quotes.get("FX_IDC:USDBRL")
        spx = quotes.get("SP:SPX")

        if ibov is None and usd is None:
            return {
                "ok": False,
                "offline": True,
                "market_open": market_open,
                "spoken_text": (
                    "Não consegui consultar o resumo do mercado agora porque estou sem conexão com a internet "
                    "ou os serviços de cotação estão temporariamente indisponíveis."
                ),
            }

        spoken = self._build_summary_speech(ibov=ibov, usd=usd, spx=spx, market_open=market_open)
        result = {
            "ok": True,
            "market_open": market_open,
            "source": source_used,
            "ibovespa": ibov,
            "usd_brl": usd,
            "sp500": spx,
            "spoken_text": spoken,
        }
        if now is None:
            self._set_cached("summary", result)
        return result

    @staticmethod
    def _build_summary_speech(
        ibov: dict[str, Any] | None,
        usd: dict[str, Any] | None,
        spx: dict[str, Any] | None,
        market_open: bool,
    ) -> str:
        parts: list[str] = []

        if ibov is not None:
            ibov_pts = format_number_tts(ibov["price"], decimals=2, thousands_sep=True)
            ibov_chg = round(float(ibov.get("change_pct") or 0.0), 2)
            if abs(ibov_chg) < 0.01:
                mood = "opera estável" if market_open else "encerrou estável no último fechamento"
                if market_open:
                    parts.append(f"O mercado hoje {mood}, com o Ibovespa em {ibov_pts} pontos")
                else:
                    parts.append(f"A bolsa está fechada no momento. O Ibovespa {mood}, aos {ibov_pts} pontos")
            else:
                direction = "em alta" if ibov_chg > 0 else "em queda"
                verb = "subindo" if ibov_chg > 0 else "caindo"
                chg_str = format_number_tts(abs(ibov_chg), decimals=2, thousands_sep=False)
                if market_open:
                    parts.append(
                        f"O mercado hoje opera {direction}. O Ibovespa está em {ibov_pts} pontos, {verb} {chg_str} por cento"
                    )
                else:
                    parts.append(
                        f"A bolsa está fechada no momento. No último fechamento, o Ibovespa encerrou {direction}, "
                        f"aos {ibov_pts} pontos, {verb} {chg_str} por cento"
                    )
        elif not market_open:
            parts.append("A bolsa está fechada no momento")

        if usd is not None:
            usd_val = format_number_tts(usd["price"], decimals=2, thousands_sep=False)
            usd_chg = round(float(usd.get("change_pct") or 0.0), 2)
            if abs(usd_chg) >= 0.01:
                usd_var = format_variation_tts(usd_chg, gerund=False)
                parts.append(f"o dólar está cotado a {usd_val} reais, {usd_var}")
            else:
                parts.append(f"o dólar está cotado a {usd_val} reais")

        if spx is not None:
            spx_pts = format_number_tts(spx["price"], decimals=2, thousands_sep=True)
            spx_var = format_variation_tts(spx.get("change_pct"), gerund=market_open)
            parts.append(f"o S e P 500 está em {spx_pts} pontos, {spx_var}")

        if not parts:
            return "Não encontrei dados atualizados do mercado no momento."

        if len(parts) == 1:
            return parts[0] + "."
        if len(parts) == 2:
            return f"{parts[0]}, e {parts[1]}."
        return f"{parts[0]}. {parts[1][:1].upper() + parts[1][1:]}, e {parts[2]}."

    # ------------------------------------------------------------------
    # 2. Melhor Ação do Dia na B3 (Scanner TradingView Brazil)
    # ------------------------------------------------------------------
    def get_top_b3_stock(
        self,
        min_value_traded: float = 1_000_000.0,
        min_volume: int = 100_000,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        cached = self._get_cached("top_b3")
        if cached is not None and now is None:
            return cached

        market_open = is_b3_market_open(now)
        winner = self._scan_top_b3_tradingview(min_value_traded=min_value_traded, min_volume=min_volume)
        source_used = "tradingview"

        if winner is None:
            winner = self._scan_top_b3_yfinance_fallback()
            source_used = "yfinance_fallback"

        if winner is None:
            return {
                "ok": False,
                "offline": True,
                "market_open": market_open,
                "spoken_text": (
                    "Não consegui consultar a maior alta da bolsa agora porque estou sem conexão com a internet "
                    "ou o scanner do TradingView está indisponível."
                ),
            }

        ticker = winner["ticker"]
        price_str = format_number_tts(winner["price"], decimals=2, thousands_sep=False)
        chg = round(float(winner["change_pct"]), 2)
        abs_chg_str = format_number_tts(abs(chg), decimals=2, thousands_sep=False)
        provider_label = "segundo o TradingView" if source_used == "tradingview" else "entre as principais ações da bolsa"

        if chg >= 0:
            if market_open:
                spoken = (
                    f"A maior alta de hoje na bolsa brasileira {provider_label} é {ticker}, "
                    f"cotada a {price_str} reais, com alta de {abs_chg_str} por cento."
                )
            else:
                spoken = (
                    f"A bolsa brasileira está fechada no momento. No último pregão {provider_label}, "
                    f"a maior alta foi {ticker}, fechando cotada a {price_str} reais, com alta de {abs_chg_str} por cento."
                )
        else:
            spoken = (
                f"Hoje as ações líquidas da bolsa brasileira operam em baixa. O melhor desempenho {provider_label} "
                f"é {ticker}, cotada a {price_str} reais, com variação negativa de {abs_chg_str} por cento."
            )

        result = {
            "ok": True,
            "market_open": market_open,
            "source": source_used,
            "ticker": ticker,
            "price": winner["price"],
            "change_pct": winner["change_pct"],
            "volume": winner.get("volume"),
            "value_traded": winner.get("value_traded"),
            "spoken_text": spoken,
        }
        if now is None:
            self._set_cached("top_b3", result)
        return result

    def _scan_top_b3_tradingview(self, min_value_traded: float, min_volume: int) -> dict[str, Any] | None:
        # Tenta usar tradingview_screener caso esteja instalado no ambiente; caso contrário usa o endpoint oficial direto
        try:
            from tradingview_screener import Column, Query  # type: ignore[import-not-found]

            _, df = (
                Query()
                .set_markets("brazil")
                .select("name", "description", "close", "change", "volume", "Value.Traded", "type", "subtype")
                .where(
                    Column("exchange") == "BMFBOVESPA",
                    Column("Value.Traded") > min_value_traded,
                    Column("volume") > min_volume,
                    Column("close") >= 1.0,
                )
                .order_by("change", ascending=False)
                .limit(35)
                .get_scanner_data()
            )
            for _, row in df.iterrows():
                if _is_valid_b3_equity_row(
                    str(row.get("name") or ""),
                    str(row.get("type") or ""),
                    str(row.get("subtype") or ""),
                    str(row.get("description") or ""),
                ):
                    return {
                        "ticker": str(row["name"]).upper(),
                        "price": float(row["close"]),
                        "change_pct": float(row["change"]),
                        "volume": float(row.get("volume") or 0),
                        "value_traded": float(row.get("Value.Traded") or 0),
                    }
        except ImportError:
            pass
        except Exception as exc:
            log.debug("tradingview_screener indisponível, usando scanner HTTP direto: %s", exc)

        try:
            payload = {
                "filter": [
                    {"left": "exchange", "operation": "equal", "right": "BMFBOVESPA"},
                    {"left": "Value.Traded", "operation": "greater", "right": min_value_traded},
                    {"left": "volume", "operation": "greater", "right": min_volume},
                    {"left": "close", "operation": "egreater", "right": 1.0},
                ],
                "options": {"lang": "pt"},
                "markets": ["brazil"],
                "symbols": {"query": {"types": []}, "tickers": []},
                "columns": ["name", "description", "close", "change", "volume", "Value.Traded", "type", "subtype"],
                "sort": {"sortBy": "change", "sortOrder": "desc"},
                "range": [0, 35],
            }
            rows = self._post_tv_scan(_TV_BRAZIL_SCAN_URL, payload)
            for item in rows:
                d = item.get("d") or []
                if len(d) < 8 or d[2] is None or d[3] is None:
                    continue
                ticker_name = str(d[0] or "").upper()
                desc = str(d[1] or "")
                atype = str(d[6] or "")
                subtype = str(d[7] or "")
                if _is_valid_b3_equity_row(ticker_name, atype, subtype, desc):
                    return {
                        "ticker": ticker_name,
                        "price": float(d[2]),
                        "change_pct": float(d[3]),
                        "volume": float(d[4] or 0),
                        "value_traded": float(d[5] or 0),
                    }
        except Exception as exc:
            log.warning("Falha no scanner B3 do TradingView: %s", exc)

        return None

    def _scan_top_b3_yfinance_fallback(self) -> dict[str, Any] | None:
        best: dict[str, Any] | None = None
        for ticker in _YF_FALLBACK_B3_BASKET:
            q = self._fetch_yfinance_quote(f"{ticker}.SA")
            if q is None:
                continue
            if best is None or q["change_pct"] > best["change_pct"]:
                best = {
                    "ticker": ticker,
                    "price": q["price"],
                    "change_pct": q["change_pct"],
                    "volume": q.get("volume", 0.0),
                    "value_traded": None,
                }
        return best

    # ------------------------------------------------------------------
    # 3. Consulta Rápida e Análise Técnica de Ação Específica (B3)
    # ------------------------------------------------------------------
    def get_stock_analysis(self, raw_ticker: str, now: datetime | None = None) -> dict[str, Any]:
        ticker = normalize_b3_ticker(raw_ticker)
        if ticker is None:
            return {
                "ok": False,
                "error": "ticker_invalido",
                "spoken_text": (
                    "Não identifiquei o código dessa ação na bolsa brasileira. "
                    "Diga o código com letras e número, como PETR4, VALE3 ou ITUB4."
                ),
            }

        cache_key = f"stock:{ticker}"
        cached = self._get_cached(cache_key)
        if cached is not None and now is None:
            return cached

        market_open = is_b3_market_open(now)
        data = self._fetch_stock_tradingview_ta(ticker)
        source_used = "tradingview_ta"

        if data is None:
            data = self._fetch_stock_tradingview_scanner(ticker)
            source_used = "tradingview_scanner"

        if data is None:
            yf_q = self._fetch_yfinance_quote(f"{ticker}.SA")
            if yf_q is not None:
                data = {
                    "price": yf_q["price"],
                    "change_pct": yf_q["change_pct"],
                    "recommendation_key": None,
                    "buy_count": None,
                    "neutral_count": None,
                    "sell_count": None,
                }
                source_used = "yfinance_fallback"

        if data is None:
            return {
                "ok": False,
                "offline": True,
                "ticker": ticker,
                "market_open": market_open,
                "spoken_text": (
                    f"Não consegui consultar a ação {ticker} agora. Verifique se o código existe na B3 "
                    "ou se a conexão com a internet está ativa."
                ),
            }

        price_str = format_number_tts(data["price"], decimals=2, thousands_sep=False)
        var_phrase = format_variation_tts(data.get("change_pct"), gerund=False)
        rec_key = data.get("recommendation_key")
        rec_pt = _RECOMMENDATION_PT.get(str(rec_key or ""), "")

        if market_open:
            head = f"A ação {ticker} está cotada a {price_str} reais, {var_phrase}."
        else:
            head = f"Com a bolsa fechada, o último fechamento de {ticker} foi a {price_str} reais, {var_phrase}."

        if rec_pt:
            tail = f" A recomendação técnica diária do TradingView é {rec_pt}."
        else:
            tail = ""

        result = {
            "ok": True,
            "ticker": ticker,
            "market_open": market_open,
            "source": source_used,
            "price": data["price"],
            "change_pct": data.get("change_pct"),
            "recommendation": rec_key,
            "recommendation_pt": rec_pt or None,
            "buy_signals": data.get("buy_count"),
            "neutral_signals": data.get("neutral_count"),
            "sell_signals": data.get("sell_count"),
            "spoken_text": head + tail,
        }
        if now is None:
            self._set_cached(cache_key, result)
        return result

    @staticmethod
    def _fetch_stock_tradingview_ta(ticker: str) -> dict[str, Any] | None:
        try:
            from tradingview_ta import Interval, TA_Handler

            handler = TA_Handler(
                symbol=ticker,
                screener="brazil",
                exchange="BMFBOVESPA",
                interval=Interval.INTERVAL_1_DAY,
                timeout=8,
            )
            analysis = handler.get_analysis()
            ind = analysis.indicators or {}
            summary = analysis.summary or {}
            close_val = ind.get("close")
            if close_val is None:
                return None
            change_val = ind.get("change")
            rec_key = str(summary.get("RECOMMENDATION") or "NEUTRAL").upper()
            if rec_key not in _RECOMMENDATION_PT:
                rec_key = "NEUTRAL"
            return {
                "price": float(close_val),
                "change_pct": float(change_val) if change_val is not None else 0.0,
                "recommendation_key": rec_key,
                "buy_count": summary.get("BUY"),
                "neutral_count": summary.get("NEUTRAL"),
                "sell_count": summary.get("SELL"),
            }
        except Exception as exc:
            log.debug("tradingview_ta falhou para %s: %s", ticker, exc)
            return None

    def _fetch_stock_tradingview_scanner(self, ticker: str) -> dict[str, Any] | None:
        try:
            rows = self._post_tv_scan(
                _TV_BRAZIL_SCAN_URL,
                {
                    "symbols": {"tickers": [f"BMFBOVESPA:{ticker}"], "query": {"types": []}},
                    "columns": ["close", "change", "Recommend.All"],
                },
            )
            if not rows:
                return None
            d = rows[0].get("d") or []
            if not d or d[0] is None:
                return None
            rec_key = score_to_recommendation_key(d[2] if len(d) >= 3 else None)
            return {
                "price": float(d[0]),
                "change_pct": float(d[1]) if len(d) >= 2 and d[1] is not None else 0.0,
                "recommendation_key": rec_key,
                "buy_count": None,
                "neutral_count": None,
                "sell_count": None,
            }
        except Exception as exc:
            log.debug("Scanner individual do TradingView falhou para %s: %s", ticker, exc)
            return None
