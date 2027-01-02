"""Ponto de entrada do assistente de voz 'Zé' acoplado ao núcleo IA-HARD."""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

from agent.ai_engine import IAHardAgent

from .brain import ZeBrain
from .config import load_ze_config
from .tools import ZeToolkit
from .voice_io import VoiceIO


def _configure_logging(debug: bool = False, log_file: str | None = None) -> None:
    handlers: list[logging.Handler] = []
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))

    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
        # Sob pythonw.exe stdout/stderr são None; garante captura de erros de arranque
        if sys.stdout is None:
            sys.stdout = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        if sys.stderr is None:
            sys.stderr = open(log_path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115

    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers or None,
        force=True,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def run_ze(
    live: bool = False,
    text_mode: bool = False,
    ptt_mode: bool = False,
    tts_enabled: bool = True,
    start_agent_loop: bool = True,
    ui_mode: bool = False,
) -> None:
    config = load_ze_config()
    agent = IAHardAgent(dry_run=not live, auto_mode=True)
    if start_agent_loop:
        agent.start_background_loop()

    voice = VoiceIO(config=config, tts_enabled=tts_enabled, text_mode=text_mode, ptt_mode=ptt_mode)

    if ui_mode:
        panel_ref: list[Any] = []

        def _ui_confirm(action_summary: str) -> tuple[bool, str]:
            if panel_ref:
                return panel_ref[0].ask_confirmation(action_summary)
            return voice.ask_voice_confirmation(action_summary)

        toolkit = ZeToolkit(agent=agent, config=config, confirm_fn=_ui_confirm)
        brain = ZeBrain(config=config, toolkit=toolkit)
        try:
            from .ui_panel import run_ze_ui

            panel = run_ze_ui(
                config=config,
                brain=brain,
                voice=voice,
                start_wake_listening=(not text_mode and not ptt_mode),
            )
            panel_ref.append(panel)
            panel.run()
        finally:
            if panel_ref:
                panel_ref[0].shutdown()
            else:
                voice.close()
                brain.close()
            if start_agent_loop:
                agent.stop_background_loop()
            logging.getLogger(__name__).info("[Zé] Encerrado (modo UI).")
        return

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


def _acquire_single_instance_mutex(name: str = "Local\\IAHard_ZeAssistant_SingleInstance") -> int | None:
    """Adquire mutex nomeado no Windows para impedir instâncias duplicadas do Zé.

    Retorna o handle do mutex em caso de sucesso, 0 se já existir outra instância ativa,
    ou None em sistemas não-Windows.
    """
    if os.name != "nt":
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return None
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return 0
    return int(handle)


def _release_single_instance_mutex(handle: int | None) -> None:
    if os.name == "nt" and handle:
        ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(handle)


def main() -> None:
    parser = argparse.ArgumentParser(description="Assistente de voz Zé acoplado ao IA-HARD")
    parser.add_argument("--live", action="store_true", help="Inicia o IA-HARD fora do modo Dry-Run")
    parser.add_argument("--ui", action="store_true", help="Inicia o aplicativo desktop Zé IA via pywebview")
    parser.add_argument("--text", action="store_true", help="Modo texto no terminal (sem microfone)")
    parser.add_argument("--ptt", action="store_true", help="Modo Push-to-Talk (aperte Enter para falar)")
    parser.add_argument("--no-tts", action="store_true", help="Desativa saída de voz (apenas texto)")
    parser.add_argument(
        "--no-agent-loop",
        action="store_true",
        help="Não inicia loop de telemetria em background (use se o agent.web_server já estiver rodando)",
    )
    parser.add_argument("--log-file", default="", help="Arquivo de log opcional para diagnóstico de arranque")
    parser.add_argument("--debug", action="store_true", help="Ativa logs detalhados")
    args = parser.parse_args()

    effective_log = args.log_file.strip() or (
        str(Path(__file__).resolve().parent.parent / "data" / "ze_ui.log")
        if (args.ui or sys.stdout is None)
        else None
    )
    _configure_logging(debug=args.debug, log_file=effective_log)

    mutex_handle = _acquire_single_instance_mutex()
    if mutex_handle == 0:
        msg = "[Zé] Já existe uma instância do ze_assistant em execução. Encerrando esta duplicata."
        logging.getLogger(__name__).info(msg)
        print(msg, flush=True)
        sys.exit(0)
    try:
        run_ze(
            live=args.live,
            text_mode=args.text,
            ptt_mode=args.ptt,
            tts_enabled=not args.no_tts,
            start_agent_loop=not args.no_agent_loop,
            ui_mode=args.ui,
        )
    except Exception:
        logging.getLogger(__name__).exception("Falha fatal no arranque/execução do Zé")
        raise
    finally:
        _release_single_instance_mutex(mutex_handle)


if __name__ == "__main__":
    main()
