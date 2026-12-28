"""Ponto de entrada do assistente de voz 'Zé' acoplado ao núcleo IA-HARD."""

from __future__ import annotations

import argparse
import logging
import threading

from agent.ai_engine import IAHardAgent

from .brain import ZeBrain
from .config import load_ze_config
from .tools import ZeToolkit
from .voice_io import VoiceIO


def _configure_logging(debug: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def run_ze(
    live: bool = False,
    text_mode: bool = False,
    ptt_mode: bool = False,
    tts_enabled: bool = True,
    start_agent_loop: bool = True,
) -> None:
    config = load_ze_config()
    agent = IAHardAgent(dry_run=not live, auto_mode=True)
    if start_agent_loop:
        agent.start_background_loop()

    voice = VoiceIO(config=config, tts_enabled=tts_enabled, text_mode=text_mode, ptt_mode=ptt_mode)
    toolkit = ZeToolkit(agent=agent, config=config, confirm_fn=voice.ask_voice_confirmation)
    brain = ZeBrain(config=config, toolkit=toolkit)
    stop_event = threading.Event()

    q = brain.quota.get_summary()
    wake_info = f"{config.wake_engine.upper()} (RMS={config.vad_rms_threshold:.4f})"
    mode_label = "TEXTO" if text_mode else ("PUSH-TO-TALK" if ptt_mode else f"WAKE WORD [{wake_info}]")
    print("\n" + "=" * 72)
    print(f" IA-HARD + Assistente Zé  |  Entrada: {mode_label}")
    print(f" IA-HARD: {'ATIVO' if live else 'DRY-RUN (Seguro)'}  |  Cota IA hoje: {q['used']}/{q['limit']}")
    print(f" Gemini: {'OK' if config.gemini_api_key else 'NÃO CONFIGURADO'}  |  Groq: {'OK' if config.groq_api_key else 'NÃO CONFIGURADO'}")
    if not text_mode and not ptt_mode and config.wake_engine == "vosk":
        print(f" Modelo Vosk: {config.vosk_model_path}")
    print(f" Obsidian Vault: {config.obsidian_vault_path or 'NÃO CONFIGURADO'}")
    print("=" * 72)

    if not text_mode and not config.groq_api_key:
        print("[AVISO] GROQ_API_KEY não configurada no .env — STT por voz requer Groq Whisper. Use --text ou configure .env.")

    voice.speak("Zé pronto e conectado ao IA-HARD. Pode chamar.")
    if not text_mode and not ptt_mode:
        wakes_display = ", ".join(f"'{w}'" for w in config.wake_words)
        print(f"[1. WAKE] Escutando wake word ({wakes_display})...", flush=True)

    try:
        while not stop_event.is_set():
            try:
                command = voice.listen_for_wake_and_command(stop_event=stop_event)
                if command is None:
                    break
                if not command.strip():
                    continue

                print(f"[3. BRAIN] Processando: \"{command}\"", flush=True)
                reply = brain.process(command)
                if reply.text:
                    print(f"[3. BRAIN] Rota={reply.route}", flush=True)
                    voice.speak(reply.text)
                if reply.should_exit:
                    break
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                logging.getLogger(__name__).exception("Erro no ciclo principal do Zé")
                print(f"[ERRO] Falha no ciclo do Zé: {type(exc).__name__}: {exc}", flush=True)
    except KeyboardInterrupt:
        print("\n[Zé] Interrompido pelo usuário.")
    finally:
        stop_event.set()
        voice.close()
        brain.close()
        if start_agent_loop:
            agent.stop_background_loop()
        print("[Zé] Encerrado.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Assistente de voz Zé acoplado ao IA-HARD")
    parser.add_argument("--live", action="store_true", help="Inicia o IA-HARD fora do modo Dry-Run")
    parser.add_argument("--text", action="store_true", help="Modo texto no terminal (sem microfone)")
    parser.add_argument("--ptt", action="store_true", help="Modo Push-to-Talk (aperte Enter para falar)")
    parser.add_argument("--no-tts", action="store_true", help="Desativa saída de voz (apenas texto)")
    parser.add_argument(
        "--no-agent-loop",
        action="store_true",
        help="Não inicia loop de telemetria em background (use se o agent.web_server já estiver rodando)",
    )
    parser.add_argument("--debug", action="store_true", help="Ativa logs detalhados")
    args = parser.parse_args()

    _configure_logging(debug=args.debug)
    run_ze(
        live=args.live,
        text_mode=args.text,
        ptt_mode=args.ptt,
        tts_enabled=not args.no_tts,
        start_agent_loop=not args.no_agent_loop,
    )


if __name__ == "__main__":
    main()
