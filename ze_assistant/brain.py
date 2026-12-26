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
import unicodedata
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx

from .config import ZeConfig
from .market_tv import parse_market_intent
from .tools import ZeToolkit

log = logging.getLogger(__name__)

_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

_SYSTEM_PROMPT = (
    "Você é o Zé, assistente de voz pessoal acoplado ao sistema IA-HARD no Windows 11 (notebook com 8 GB de RAM). "
    "Responda em português do Brasil de forma natural, direta e concisa (1 a 3 frases curtas, fáceis de ouvir em voz alta, sem listas longas nem markdown). "
    "Aja de forma autônoma usando Function Calling sempre que o usuário pedir uma ação no computador: "
    "quando pedir para abrir qualquer site, página ou pesquisar na web (mesmo nunca citado antes), deduza a URL oficial (https://...) ou termo de busca e chame open_url; "
    "quando pedir para abrir o Explorador de Arquivos ou entrar em qualquer pasta ou arquivo local, chame open_path; "
    "quando pedir para abrir qualquer programa ou aplicativo, chame open_app; "
    "quando pedir para iniciar ou abrir o Candivest (ou Candinvest), chame start_candivest; "
    "para atalhos de mídia, volume, área de trabalho, alternar janela, bloquear tela ou Win+E, chame run_shortcut; "
    "use também as demais ferramentas para status do PC, liberar RAM, esfriar CPU, fechar apps, manipular arquivos, rodar PowerShell/CMD ou ler/gravar notas no Obsidian. "
    "Se uma ferramenta retornar cancelled=true, apenas confirme educadamente que a ação foi cancelada."
)


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    plain = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", plain).strip().lower()


@dataclass
class BrainReply:
    text: str
    route: str  # "local" | "gemini" | "groq_fallback" | "quota_blocked" | "error"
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
            elif provider == "groq_fallback":
                self._state["groq_fallback_calls"] = int(self._state.get("groq_fallback_calls", 0)) + 1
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
    """Roteador de 2 níveis (Local 0-LLM + Gemini/Groq com Function Calling)."""

    def __init__(self, config: ZeConfig, toolkit: ZeToolkit) -> None:
        self.config = config
        self.toolkit = toolkit
        self.quota = DailyQuotaLimiter(config.quota_path, config.daily_llm_limit)
        self._history: deque[dict[str, str]] = deque(maxlen=8)
        self._client = httpx.Client(timeout=25.0)
        self._tool_decls = toolkit.get_tool_declarations()

    def process(self, user_text: str) -> BrainReply:
        text = (user_text or "").strip()
        if not text:
            return BrainReply(text="", route="local")

        # NÍVEL 1: Comandos rápidos locais (0 LLM)
        local_reply = self._try_local_route(text)
        if local_reply is not None:
            self.quota.record_local_call()
            return local_reply

        # NÍVEL 2: Conversa + Function Calling via Gemini API (com fallback Groq em erro 429)
        if not self.quota.can_call_llm():
            q = self.quota.get_summary()
            return BrainReply(
                text=(
                    f"Trava diária atingida: já usei {q['used']} de {q['limit']} chamadas de IA hoje. "
                    "Os comandos rápidos locais como mercado financeiro, status, liberar RAM, esfriar CPU e abrir apps continuam funcionando normalmente."
                ),
                route="quota_blocked",
            )

        reply = self._call_llm_with_fallback(text)
        if reply.route in {"gemini", "groq_fallback"} and reply.text:
            self._history.append({"role": "user", "content": text})
            self._history.append({"role": "assistant", "content": reply.text})
        return reply

    # ------------------------------------------------------------------
    # NÍVEL 1: Roteador Rápido Local (0 LLM)
    # ------------------------------------------------------------------
    def _try_local_route(self, raw_text: str) -> BrainReply | None:
        n = _norm(raw_text)

        # Encerrar assistente
        if re.fullmatch(r"(desligar|encerrar|fechar|sair do|tchau|ate mais)\s*(ze)?", n) or n in {"sair", "encerrar", "tchau"}:
            return BrainReply(text="Beleza, encerrando o Zé. O núcleo IA-HARD continua seguro.", route="local", should_exit=True)

        # Hora / data
        if re.search(r"\b(que horas sao|me diz a hora|que hora e|horas agora)\b", n):
            now = datetime.now()
            return BrainReply(text=f"Agora são {now.strftime('%H:%M')}.", route="local")
        if re.search(r"\b(que dia e hoje|qual a data|data de hoje)\b", n):
            now = datetime.now()
            return BrainReply(text=f"Hoje é {now.strftime('%d/%m/%Y')}.", route="local")

        # Cota diária do Zé
        if re.search(r"\b(cota|limite diario|quantas chamadas|uso da api)\b", n):
            q = self.quota.get_summary()
            return BrainReply(
                text=(
                    f"Hoje foram {q['used']} de {q['limit']} chamadas de IA "
                    f"({q['gemini_calls']} no Gemini, {q['groq_fallback_calls']} no fallback Groq) "
                    f"e {q['local_zero_llm_calls']} comandos locais sem gastar API."
                ),
                route="local",
            )

        # Mercado financeiro via TradingView (0 LLM — Nível 1 local)
        market_intent = parse_market_intent(raw_text)
        if market_intent is not None:
            intent_kind, intent_arg = market_intent
            if intent_kind == "summary":
                res = self.toolkit.get_market_summary()
                return BrainReply(text=res["spoken_text"], route="local")
            if intent_kind == "top_b3":
                res = self.toolkit.get_top_b3_stock()
                return BrainReply(text=res["spoken_text"], route="local")
            if intent_kind == "stock":
                res = self.toolkit.get_stock_analysis(intent_arg or "")
                return BrainReply(text=res["spoken_text"], route="local")

        # Liberar RAM
        if re.search(r"\b(libera|liberar|limpa|limpar|otimiza|otimizar|alivia|aliviar)\b.*\b(ram|memoria)\b", n):
            res = self.toolkit.liberar_ram()
            return BrainReply(
                text=(
                    f"RAM aliviada: liberei {res['freed_mb']} megabytes em {res['trimmed_processes']} processos. "
                    f"Uso foi de {res['ram_before_pct']}% para {res['ram_after_pct']}%."
                ),
                route="local",
            )

        # Esfriar CPU / Modo Frio
        if re.search(r"\b(esfria|esfriar|resfria|resfriar|abaixa a temperatura|modo frio|modo silencioso)\b", n):
            aggressive = bool(re.search(r"\b(maximo|urgente|forte|agora|tudo|emergencia)\b", n))
            res = self.toolkit.esfriar_cpu(aggressive=aggressive)
            temp_part = f" Temperatura atual em {res['temp_c']:.0f} graus." if res.get("temp_c") is not None else ""
            return BrainReply(text=f"Modo frio ativado.{temp_part} {res['note']}", route="local")

        # Troca de perfil térmico
        if re.search(r"\b(modo equilibrado|perfil equilibrado|fluxo ideal)\b", n):
            self.toolkit.set_thermal_profile("balanced")
            return BrainReply(text="Perfil do IA-HARD alterado para Modo Equilibrado.", route="local")
        if re.search(r"\b(modo desempenho|desempenho maximo|modo performance|modo jogo|modo turbo)\b", n):
            self.toolkit.set_thermal_profile("performance")
            return BrainReply(text="Perfil do IA-HARD alterado para Modo Desempenho Máximo.", route="local")
        if re.search(r"\b(modo automatico|perfil automatico|modo adaptativo)\b", n):
            self.toolkit.set_thermal_profile("auto")
            return BrainReply(text="Modo adaptativo automático do IA-HARD ativado.", route="local")

        # Ativar/desativar modo real (Dry-Run)
        if re.search(r"\b(ativar modo real|sair do dry run|desativar simulacao)\b", n):
            res = self.toolkit.set_dry_run_mode(False)
            if res.get("cancelled"):
                return BrainReply(text=res["message"], route="local")
            return BrainReply(text="Modo real ativado no IA-HARD. As otimizações agora são aplicadas no sistema.", route="local")
        if re.search(r"\b(ativar simulacao|modo simulacao|ativar dry run)\b", n):
            self.toolkit.set_dry_run_mode(True)
            return BrainReply(text="Modo simulação ativado no IA-HARD.", route="local")

        # Saúde das peças
        if re.search(r"\b(saude do pc|saude das pecas|saude do hardware|relatorio de saude|desgaste)\b", n):
            h = self.toolkit.get_health_report()
            alerts = h.get("alerts") or []
            alert_txt = f" Alerta principal: {alerts[0]['headline']}." if alerts else " Sem alertas críticos no momento."
            return BrainReply(
                text=f"Saúde geral do hardware em {h.get('overall_score', '--')} de 100.{alert_txt}",
                route="local",
            )

        # Status / Temperatura / RAM / CPU / Bateria
        if re.search(r"\b(status|como ta o pc|como esta o pc|temperatura|quanta ram|uso de ram|uso de cpu|bateria)\b", n):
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
        # Iniciar Candivest / Candinvest (0 LLM)
        if (
            re.search(
                r"\b(inicia|iniciar|abre|abrir|roda|rodar|executa|executar|sobe|subir|liga|ligar|carrega|carregar|lanca|lancar|comeca|comecar)\b.*\b(cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest)\b",
                n,
            )
            or re.fullmatch(r"(?:o\s+)?(?:cand[ie]?n?\s*vest[ei]?|cand[ie]?n?\s*invest)", n)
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

        # Atalhos de mídia e sistema (0 LLM)
        if re.search(r"\b(troca|trocar|pula|pular|passa|passar|muda|mudar|proxima)\b.*\b(musica|faixa|som)\b|\b(proxima musica|pula essa)\b", n):
            self.toolkit.run_shortcut("next")
            return BrainReply(text="Passando para a próxima música.", route="local")
        if re.search(r"\b(volta|voltar|anterior)\b.*\b(musica|faixa)\b|\b(musica anterior)\b", n):
            self.toolkit.run_shortcut("previous")
            return BrainReply(text="Voltando para a música anterior.", route="local")
        if re.search(r"\b(pausa|pausar|parar|para|toca|tocar|continua|continuar|despausa|despausar)\b.*\b(musica|som|video)\b", n):
            self.toolkit.run_shortcut("play_pause")
            return BrainReply(text="Feito.", route="local")
        if re.search(r"\b(aumenta|aumentar|sobe|subir)\b.*\b(volume|som)\b", n):
            self.toolkit.run_shortcut("vol_up", steps=5)
            return BrainReply(text="Volume aumentado.", route="local")
        if re.search(r"\b(abaixa|abaixar|diminui|diminuir|baixa|baixar)\b.*\b(volume|som)\b", n):
            self.toolkit.run_shortcut("vol_down", steps=5)
            return BrainReply(text="Volume diminuído.", route="local")
        if re.search(r"\b(muta|mutar|mudo|tira o som|tirar o som|silencia|silenciar)\b", n):
            self.toolkit.run_shortcut("mute")
            return BrainReply(text="Áudio alternado para mudo.", route="local")
        if re.search(r"\b(minimiza tudo|minimizar tudo|mostrar area de trabalho|mostra a area de trabalho|ir para area de trabalho)\b", n):
            self.toolkit.run_shortcut("show_desktop")
            return BrainReply(text="Mostrando a área de trabalho.", route="local")
        if re.search(r"\b(troca de janela|trocar de janela|muda de janela|mudar de janela|alt tab)\b", n):
            self.toolkit.run_shortcut("alt_tab")
            return BrainReply(text="Alternando janela.", route="local")
        if re.search(r"\b(bloqueia|bloquear|tranca|trancar)\b.*\b(tela|pc|computador|notebook)\b", n):
            self.toolkit.run_shortcut("lock_pc")
            return BrainReply(text="Bloqueando o computador.", route="local")

        # Fechar aplicativo (com confirmação obrigatória por voz)
        m_close = re.match(r"^(?:fecha|fechar|encerra|encerrar|mata|matar)\s+(?:o|a|os|as)?\s*(.+)$", n)
        if m_close and not re.search(r"\b(ze|assistente)\b", m_close.group(1)):
            target = m_close.group(1).strip(" .!?")
            force = "forca" in n or "forcado" in n
            res = self.toolkit.close_app(target, force=force)
            if res.get("cancelled"):
                return BrainReply(text=res["message"], route="local")
            if res.get("ok"):
                return BrainReply(text=f"Fechado: {res['target']}.", route="local")
            return BrainReply(text=res.get("error") or res.get("output") or f"Não consegui fechar {target}.", route="local")

        # Focar janela já aberta (não intercepta pedidos de pasta/site/arquivo)
        m_focus = re.match(r"^(?:foca|focar|vai pro|vai para o|vai pra|mostra|mostrar)\s+(?:o|a|no|na)?\s*(.+)$", n)
        if m_focus and not re.search(r"\b(status|saude|notas|arquivos|arquivo|pasta|site|explorador)\b", m_focus.group(1)):
            target = m_focus.group(1).strip(" .!?")
            res = self.toolkit.focus_window(target)
            if res.get("ok"):
                return BrainReply(text=f"Focando em {res['process']}.", route="local")

        # Listar janelas abertas
        if re.search(r"\b(quais janelas|janelas abertas|apps abertos|aplicativos abertos)\b", n):
            res = self.toolkit.list_open_windows()
            names = list(dict.fromkeys(w["process"].replace(".exe", "") for w in res["windows"]))[:6]
            return BrainReply(
                text=f"Você tem {res['count']} janelas abertas, incluindo: {', '.join(names)}." if names else "Nenhuma janela aberta detectada.",
                route="local",
            )

        return None

    # ------------------------------------------------------------------
    # NÍVEL 2: Gemini API + Fallback Groq (429 / 503 / indisponível)
    # ------------------------------------------------------------------
    def _call_llm_with_fallback(self, user_text: str) -> BrainReply:
        gemini_err: str | None = None

        if self.config.gemini_api_key:
            try:
                answer = self._run_gemini_loop(user_text)
                self.quota.record_llm_call("gemini")
                return BrainReply(text=answer, route="gemini")
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                gemini_err = f"Gemini HTTP {status}"
                if status in {429, 500, 502, 503, 504}:
                    log.warning("Gemini retornou HTTP %s — acionando fallback automático Groq.", status)
                else:
                    log.warning("Erro Gemini HTTP %s: %s", status, exc.response.text[:300])
            except Exception as exc:
                gemini_err = str(exc)
                log.warning("Falha na chamada Gemini (%s) — tentando fallback Groq.", exc)
        else:
            gemini_err = "GEMINI_API_KEY ausente"

        if self.config.groq_api_key:
            try:
                answer = self._run_groq_loop(user_text)
                self.quota.record_llm_call("groq_fallback")
                return BrainReply(text=answer, route="groq_fallback")
            except Exception as exc:
                log.error("Falha também no fallback Groq: %s", exc)
                return BrainReply(
                    text="Não consegui falar com o Gemini nem com o fallback Groq agora. Tente de novo ou use um comando local.",
                    route="error",
                )

        return BrainReply(
            text=f"Não consegui usar a IA na nuvem ({gemini_err}) e a GROQ_API_KEY não está configurada.",
            route="error",
        )

    def _run_gemini_loop(self, user_text: str) -> str:
        url = f"{_GEMINI_BASE_URL}/{self.config.gemini_model}:generateContent"
        headers = {
            "x-goog-api-key": self.config.gemini_api_key,
            "Content-Type": "application/json",
        }

        contents: list[dict[str, Any]] = []
        for msg in self._history:
            role = "user" if msg["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": msg["content"]}]})
        contents.append({"role": "user", "parts": [{"text": user_text}]})

        for _step in range(4):
            payload = {
                "systemInstruction": {"parts": [{"text": _SYSTEM_PROMPT}]},
                "contents": contents,
                "tools": [{"functionDeclarations": self._tool_decls}],
                "generationConfig": {"temperature": 0.4, "maxOutputTokens": 450},
            }
            resp = self._client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

            candidates = data.get("candidates") or []
            if not candidates:
                return "Não recebi resposta do modelo."

            model_content = candidates[0].get("content") or {}
            parts = model_content.get("parts") or []
            fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]

            if not fn_calls:
                texts = [p.get("text", "") for p in parts if "text" in p]
                return " ".join(t.strip() for t in texts if t.strip()) or "Feito."

            contents.append({"role": "model", "parts": parts})
            response_parts = []
            for call in fn_calls:
                fname = str(call.get("name") or "")
                fargs = call.get("args") or {}
                result = self.toolkit.execute(fname, fargs)
                response_parts.append(
                    {
                        "functionResponse": {
                            "name": fname,
                            "response": result,
                        }
                    }
                )
            contents.append({"role": "user", "parts": response_parts})

        return "Concluí as ações solicitadas."

    def _run_groq_loop(self, user_text: str) -> str:
        headers = {
            "Authorization": f"Bearer {self.config.groq_api_key}",
            "Content-Type": "application/json",
        }
        openai_tools = [
            {
                "type": "function",
                "function": {
                    "name": d["name"],
                    "description": d["description"],
                    "parameters": d["parameters"],
                },
            }
            for d in self._tool_decls
        ]

        messages: list[dict[str, Any]] = [{"role": "system", "content": _SYSTEM_PROMPT}]
        messages.extend(self._history)
        messages.append({"role": "user", "content": user_text})

        for _step in range(4):
            payload = {
                "model": self.config.groq_model,
                "messages": messages,
                "tools": openai_tools,
                "tool_choice": "auto",
                "temperature": 0.4,
                "max_tokens": 450,
            }
            resp = self._client.post(_GROQ_CHAT_URL, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

            msg = ((data.get("choices") or [{}])[0]).get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                return str(msg.get("content") or "Feito.").strip()

            messages.append(msg)
            for tc in tool_calls:
                fn = tc.get("function") or {}
                fname = str(fn.get("name") or "")
                raw_args = fn.get("arguments") or "{}"
                try:
                    fargs = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except json.JSONDecodeError:
                    fargs = {}
                result = self.toolkit.execute(fname, fargs)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "name": fname,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )

        return "Concluí as ações solicitadas."

    def close(self) -> None:
        self._client.close()
        if hasattr(self.toolkit, "close"):
            self.toolkit.close()
