"""Testes automatizados da integração local (Nível 1 — 0 LLM) do Zé com o TradingView."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import httpx

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from ze_assistant.brain import ZeBrain
from ze_assistant.config import ZeConfig
from ze_assistant.market_tv import (
    MarketTVService,
    format_number_tts,
    is_b3_market_open,
    normalize_b3_ticker,
    parse_market_intent,
)

_BRT = timezone(timedelta(hours=-3))


class _DummyToolkit:
    """Toolkit leve para validar o roteador Nível 1 do ZeBrain com zero chaves de LLM."""

    def __init__(self, market: MarketTVService) -> None:
        self.market = market

    @staticmethod
    def get_tool_declarations() -> list[dict]:
        return []

    def get_market_summary(self) -> dict:
        return self.market.get_market_summary()

    def get_top_b3_stock(self) -> dict:
        return self.market.get_top_b3_stock()

    def get_stock_analysis(self, ticker: str) -> dict:
        return self.market.get_stock_analysis(ticker)

    def close(self) -> None:
        self.market.close()


class TestMarketTVRoutingAndFormatting(unittest.TestCase):
    def test_intent_triggers_cover_all_three_features(self) -> None:
        summary_phrases = (
            "como está o mercado financeiro hoje",
            "como tá o mercado",
            "como está a bolsa hoje",
            "resumo do mercado",
            "Ei Zé, como tá a bolsa agora?",
        )
        for phrase in summary_phrases:
            self.assertEqual(parse_market_intent(phrase), ("summary", None), msg=phrase)

        top_phrases = (
            "qual é a melhor ação do dia hoje",
            "qual a melhor ação de hoje",
            "maior alta da bolsa",
            "melhor ação do dia",
        )
        for phrase in top_phrases:
            self.assertEqual(parse_market_intent(phrase), ("top_b3", None), msg=phrase)

        stock_cases = (
            ("como está a ação PETR4", ("stock", "PETR4")),
            ("cotação de VALE3", ("stock", "VALE3")),
            ("análise de ITUB4", ("stock", "ITUB4")),
            ("como tá a ação petr quatro", ("stock", "PETR4")),
            ("cotação da Petrobras", ("stock", "PETR4")),
            ("análise técnica de TAEE 11", ("stock", "TAEE11")),
        )
        for phrase, expected in stock_cases:
            self.assertEqual(parse_market_intent(phrase), expected, msg=phrase)

    def test_intent_does_not_hijack_pc_or_generic_commands(self) -> None:
        non_market = (
            "como tá o pc",
            "como está a bateria",
            "liberar ram",
            "esfriar cpu",
            "análise de logs",
            "análise do código",
            "abrir o spotify",
        )
        for phrase in non_market:
            self.assertIsNone(parse_market_intent(phrase), msg=phrase)

    def test_tts_number_formatting_uses_comma_and_two_decimals(self) -> None:
        self.assertEqual(format_number_tts(166987.431), "166.987,43")
        self.assertEqual(format_number_tts(5.6487, thousands_sep=False), "5,65")
        self.assertEqual(format_number_tts(-1.2, thousands_sep=False), "menos 1,20")
        self.assertEqual(normalize_b3_ticker("BMFBOVESPA:BBAS3"), "BBAS3")
        self.assertEqual(normalize_b3_ticker("WEGE3.SA"), "WEGE3")

    def test_b3_schedule_detects_open_weekend_and_holiday(self) -> None:
        wed_open = datetime(2026, 12, 23, 14, 30, tzinfo=_BRT)
        sat_closed = datetime(2026, 12, 26, 14, 30, tzinfo=_BRT)
        xmas_closed = datetime(2026, 12, 25, 14, 30, tzinfo=_BRT)
        after_hours = datetime(2026, 12, 23, 19, 0, tzinfo=_BRT)

        self.assertTrue(is_b3_market_open(wed_open))
        self.assertFalse(is_b3_market_open(sat_closed))
        self.assertFalse(is_b3_market_open(xmas_closed))
        self.assertFalse(is_b3_market_open(after_hours))

    def test_offline_graceful_fallback_never_crashes_and_uses_zero_llm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ZeConfig(
                gemini_api_key="",
                groq_api_key="",
                obsidian_vault_path=None,
                gemini_model="gemini-2.5-flash",
                groq_model="llama-3.3-70b-versatile",
                groq_stt_model="whisper-large-v3-turbo",
                tts_voice="pt-BR-AntonioNeural",
                tts_rate="+5%",
                daily_llm_limit=1,
                vad_rms_threshold=0.015,
                sample_rate=16000,
                sensitive_obsidian_dirs=frozenset(),
                quota_path=Path(tmp) / "ze_quota_test.json",
            )
            market = MarketTVService(timeout=1.0, cache_ttl_sec=0.0)
            toolkit = _DummyToolkit(market)
            brain = ZeBrain(config=cfg, toolkit=toolkit)  # type: ignore[arg-type]
            try:
                with (
                    patch.object(market, "_post_tv_scan", side_effect=httpx.ConnectError("sem internet")),
                    patch.object(market, "_fetch_yfinance_quote", return_value=None),
                    patch.object(market, "_fetch_stock_tradingview_ta", return_value=None),
                ):
                    r1 = brain.process("como está o mercado financeiro hoje")
                    r2 = brain.process("qual é a melhor ação do dia hoje")
                    r3 = brain.process("como está a ação PETR4")

                for reply in (r1, r2, r3):
                    self.assertEqual(reply.route, "local")
                    self.assertTrue(len(reply.text) > 15)
                    for forbidden in ("R$", "%", "&"):
                        self.assertNotIn(forbidden, reply.text)

                q = brain.quota.get_summary()
                self.assertEqual(q["used"], 0)
                self.assertEqual(q["gemini_calls"], 0)
                self.assertEqual(q["groq_fallback_calls"], 0)
                self.assertEqual(q["local_zero_llm_calls"], 3)
            finally:
                brain.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
