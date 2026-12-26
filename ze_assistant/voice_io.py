"""Entrada e saída de voz ultraleve para Windows 11 (alvo 8 GB RAM).

- Captura via sounddevice (sem PyAudio) com VAD local por energia RMS.
- Wake word "Zé" / "Ei Zé" usando VAD local + transcrição ultrarrápida Groq Whisper.
- STT via Groq Whisper API (em memória, sem gravar WAV em disco).
- TTS via edge-tts em streaming (decodificação progressiva por sentença com miniaudio + sounddevice,
  com fallback nativo Win32 winmm.dll se miniaudio não estiver instalado).
"""

from __future__ import annotations

import asyncio
import ctypes
import io
import logging
import os
import queue
import re
import tempfile
import threading
import time
import unicodedata
import wave
from collections import deque
from typing import Callable

import httpx
import numpy as np

from .config import ZeConfig

log = logging.getLogger(__name__)

_GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
_STT_PROMPT_HINT = (
    "Ei Zé, Zé, IA-HARD, Candivest, Candinvest, iniciar Candivest, liberar RAM, esfriar CPU, status, Obsidian, abrir, fechar, "
    "confirmar, cancelar, troca a música, próxima música, pula essa, música anterior, "
    "pausa a música, continua a música, aumenta o volume, abaixa o volume, mutar, mudo, "
    "minimiza tudo, troca de janela, bloqueia a tela, Chrome, Spotify, YouTube, "
    "mercado financeiro, bolsa, resumo do mercado, Ibovespa, dólar, melhor ação do dia, maior alta da bolsa, "
    "cotação, análise, TradingView, PETR4, VALE3, ITUB4, BBAS3, WEGE3, TAEE11."
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+|\n+")


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def extract_wake_command(transcript: str, wake_words: tuple[str, ...]) -> tuple[bool, str]:
    """Detecta 'Zé' / 'Ei Zé' no início ou início próximo da fala e devolve (ativou, comando_restante)."""
    raw = (transcript or "").strip()
    if not raw:
        return False, ""

    norm = _strip_accents(raw).lower()
    # Ordena das expressões mais longas para as mais curtas para consumir "ei ze" antes de "ze"
    ordered = sorted({_strip_accents(w).lower() for w in wake_words}, key=len, reverse=True)

    for wake in ordered:
        pattern = rf"^(?:[,\s.!?;:-]*)(?:{re.escape(wake)})(?:\b|[,\s.!?;:-]+)"
        match = re.match(pattern, norm)
        if match:
            remainder = raw[match.end() :].lstrip(" ,.!?;:-")
            return True, remainder

    # Também aceita "ei zé" no meio de frase curta (ex: "ô ei zé libera a ram")
    for wake in ("ei ze", "oi ze", "fala ze", "hey ze"):
        idx = norm.find(wake)
        if 0 <= idx <= 12:
            remainder = raw[idx + len(wake) :].lstrip(" ,.!?;:-")
            return True, remainder

    return False, ""


def _pcm16_to_wav_bytes(samples: np.ndarray, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.astype(np.int16).tobytes())
    return buf.getvalue()


def _clean_text_for_tts(text: str) -> str:
    cleaned = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"\*([^*]+)\*", r"\1", cleaned)
    cleaned = re.sub(r"#+\s*", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


class GroqWhisperSTT:
    """Cliente HTTP leve para transcrição de áudio via Groq Whisper API."""

    def __init__(self, api_key: str, model: str = "whisper-large-v3-turbo", timeout: float = 15.0) -> None:
        self.api_key = api_key
        self.model = model
        self._client = httpx.Client(timeout=timeout)

    def transcribe_wav(self, wav_bytes: bytes, language: str = "pt") -> str:
        if not self.api_key:
            raise RuntimeError("GROQ_API_KEY não configurada no arquivo .env.")
        if not wav_bytes:
            return ""

        headers = {"Authorization": f"Bearer {self.api_key}"}
        files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
        data = {
            "model": self.model,
            "language": language,
            "response_format": "json",
            "temperature": "0",
            "prompt": _STT_PROMPT_HINT,
        }
        resp = self._client.post(_GROQ_STT_URL, headers=headers, files=files, data=data)
        resp.raise_for_status()
        payload = resp.json()
        return str(payload.get("text") or "").strip()

    def close(self) -> None:
        self._client.close()


class EdgeTTSStreamer:
    """TTS em streaming via edge-tts com reprodução de baixa latência e baixo uso de RAM."""

    def __init__(self, voice: str = "pt-BR-AntonioNeural", rate: str = "+5%", enabled: bool = True) -> None:
        self.voice = voice
        self.rate = rate
        self.enabled = enabled
        self._stop_flag = threading.Event()
        self._speak_lock = threading.Lock()

    def stop(self) -> None:
        self._stop_flag.set()

    def play_chime(self, freq_hz: float = 660.0, duration_sec: float = 0.09) -> None:
        """Bip curto sintetizado em memória para feedback instantâneo de escuta/confirmação."""
        if not self.enabled:
            return
        try:
            import sounddevice as sd

            sr = 24000
            t = np.linspace(0, duration_sec, int(sr * duration_sec), endpoint=False)
            fade = np.linspace(1.0, 0.0, len(t))
            tone = (0.14 * np.sin(2.0 * np.pi * freq_hz * t) * fade).astype(np.float32)
            sd.play(tone, samplerate=sr, blocking=True)
        except Exception:
            pass

    def speak(self, text: str) -> None:
        """Sintetiza e reproduz o texto em streaming por sentença (menor latência inicial)."""
        clean = _clean_text_for_tts(text)
        if not clean:
            return
        if not self.enabled:
            print(f"[Zé]: {clean}")
            return

        with self._speak_lock:
            self._stop_flag.clear()
            sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(clean) if s.strip()]
            if not sentences:
                return
            try:
                asyncio.run(self._speak_sentences_async(sentences))
            except RuntimeError:
                # Fallback se já houver event loop ativo na thread
                loop = asyncio.new_event_loop()
                try:
                    loop.run_until_complete(self._speak_sentences_async(sentences))
                finally:
                    loop.close()
            except Exception as exc:
                log.warning("Falha no TTS streaming: %s", exc)
                print(f"[Zé]: {clean}")

    async def _speak_sentences_async(self, sentences: list[str]) -> None:
        import edge_tts

        audio_queue: queue.Queue[bytes | None] = queue.Queue(maxsize=3)
        player_thread = threading.Thread(
            target=self._playback_worker,
            args=(audio_queue,),
            name="ZeTTSPlayer",
            daemon=True,
        )
        player_thread.start()

        try:
            for sentence in sentences:
                if self._stop_flag.is_set():
                    break
                buf = bytearray()
                communicate = edge_tts.Communicate(sentence, voice=self.voice, rate=self.rate)
                async for chunk in communicate.stream():
                    if self._stop_flag.is_set():
                        break
                    if chunk.get("type") == "audio":
                        buf.extend(chunk["data"])
                if buf and not self._stop_flag.is_set():
                    audio_queue.put(bytes(buf))
        finally:
            audio_queue.put(None)
            player_thread.join(timeout=60.0)

    def _playback_worker(self, audio_queue: queue.Queue[bytes | None]) -> None:
        while True:
            mp3_bytes = audio_queue.get()
            if mp3_bytes is None:
                break
            if self._stop_flag.is_set():
                continue
            self._play_mp3_bytes(mp3_bytes)

    def _play_mp3_bytes(self, mp3_bytes: bytes) -> None:
        # Caminho 1 (preferencial): decodificação em memória via miniaudio + sounddevice
        try:
            import miniaudio
            import sounddevice as sd

            decoded = miniaudio.decode(
                mp3_bytes,
                output_format=miniaudio.SampleFormat.SIGNED16,
                nchannels=1,
                sample_rate=24000,
            )
            pcm = np.frombuffer(decoded.samples, dtype=np.int16)
            chunk_size = 4800  # ~200 ms por bloco para permitir interrupção imediata
            with sd.OutputStream(samplerate=24000, channels=1, dtype="int16") as stream:
                for i in range(0, len(pcm), chunk_size):
                    if self._stop_flag.is_set():
                        break
                    stream.write(pcm[i : i + chunk_size])
            return
        except ImportError:
            pass
        except Exception as exc:
            log.debug("Fallback de reprodução MP3 (miniaudio falhou: %s)", exc)

        # Caminho 2 (fallback zero-dependência no Windows): Win32 winmm.dll MCI
        self._play_mp3_winmm(mp3_bytes)

    def _play_mp3_winmm(self, mp3_bytes: bytes) -> None:
        winmm = ctypes.windll.winmm
        alias = f"ze_tts_{int(time.monotonic() * 1000) % 100000}"
        tmp_path = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                tmp.write(mp3_bytes)
                tmp_path = tmp.name
            winmm.mciSendStringW(f'open "{tmp_path}" type mpegvideo alias {alias}', None, 0, None)
            winmm.mciSendStringW(f"play {alias} wait", None, 0, None)
        finally:
            winmm.mciSendStringW(f"close {alias}", None, 0, None)
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


class SoundDeviceListener:
    """Captura de microfone via sounddevice (sem PyAudio) com VAD por energia RMS."""

    def __init__(self, config: ZeConfig) -> None:
        self.sample_rate = config.sample_rate
        self.rms_threshold = config.vad_rms_threshold
        self.block_ms = 50
        self.block_frames = int(self.sample_rate * self.block_ms / 1000)

    def record_utterance(
        self,
        max_duration_sec: float = 9.0,
        silence_duration_sec: float = 0.9,
        wait_for_speech_timeout_sec: float | None = None,
        stop_event: threading.Event | None = None,
    ) -> bytes | None:
        """Aguarda início da fala (VAD RMS) e grava até silêncio ou limite de tempo. Retorna WAV em memória."""
        import sounddevice as sd

        pre_roll_blocks = max(1, int(0.35 / (self.block_ms / 1000.0)))
        silence_blocks_needed = max(1, int(silence_duration_sec / (self.block_ms / 1000.0)))
        max_speech_blocks = max(1, int(max_duration_sec / (self.block_ms / 1000.0)))

        pre_roll: deque[np.ndarray] = deque(maxlen=pre_roll_blocks)
        captured: list[np.ndarray] = []
        audio_q: queue.Queue[np.ndarray] = queue.Queue(maxsize=64)

        def _callback(indata: np.ndarray, frames: int, time_info: object, status: object) -> None:
            if status:
                log.debug("sounddevice status: %s", status)
            try:
                audio_q.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass

        speaking = False
        silent_blocks = 0
        speech_blocks = 0
        started_waiting = time.monotonic()

        with sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.block_frames,
            callback=_callback,
        ):
            while True:
                if stop_event and stop_event.is_set():
                    return None
                if (
                    not speaking
                    and wait_for_speech_timeout_sec is not None
                    and (time.monotonic() - started_waiting) >= wait_for_speech_timeout_sec
                ):
                    return None

                try:
                    block = audio_q.get(timeout=0.15)
                except queue.Empty:
                    continue

                rms = float(np.sqrt(np.mean((block.astype(np.float32) / 32768.0) ** 2)))

                if not speaking:
                    pre_roll.append(block)
                    if rms >= self.rms_threshold:
                        speaking = True
                        captured.extend(pre_roll)
                        speech_blocks = 1
                        silent_blocks = 0
                else:
                    captured.append(block)
                    speech_blocks += 1
                    if rms < self.rms_threshold * 0.75:
                        silent_blocks += 1
                    else:
                        silent_blocks = 0

                    if silent_blocks >= silence_blocks_needed or speech_blocks >= max_speech_blocks:
                        break

        # Descarta ruídos muito curtos (<0.25s de fala útil)
        if speech_blocks < 5 or not captured:
            return None

        pcm = np.concatenate(captured)
        return _pcm16_to_wav_bytes(pcm, self.sample_rate)


class VoiceIO:
    """Fachada unificada de entrada/saída de voz (Wake Word + STT + TTS + Confirmação)."""

    def __init__(
        self,
        config: ZeConfig,
        tts_enabled: bool = True,
        text_mode: bool = False,
        ptt_mode: bool = False,
    ) -> None:
        self.config = config
        self.text_mode = text_mode
        self.ptt_mode = ptt_mode
        self.stt = GroqWhisperSTT(config.groq_api_key, model=config.groq_stt_model)
        self.tts = EdgeTTSStreamer(voice=config.tts_voice, rate=config.tts_rate, enabled=(tts_enabled and not text_mode))
        self.listener = SoundDeviceListener(config)

    def speak(self, text: str) -> None:
        print(f"Zé: {text}")
        if not self.text_mode:
            self.tts.speak(text)

    def listen_for_wake_and_command(
        self,
        stop_event: threading.Event | None = None,
        on_wake: Callable[[], None] | None = None,
    ) -> str | None:
        """Escuta continuamente pela wake word 'Zé' / 'Ei Zé' e devolve o comando transcrito."""
        if self.text_mode:
            try:
                raw = input("\nVocê> ").strip()
            except (EOFError, KeyboardInterrupt):
                return None
            if not raw:
                return ""
            woke, rem = extract_wake_command(raw, self.config.wake_words)
            return rem if (woke and rem) else raw

        if self.ptt_mode:
            try:
                input("\n[Enter para falar com o Zé] ")
            except (EOFError, KeyboardInterrupt):
                return None
            self.tts.play_chime(740.0, 0.07)
            wav = self.listener.record_utterance(
                max_duration_sec=10.0,
                silence_duration_sec=1.0,
                wait_for_speech_timeout_sec=8.0,
                stop_event=stop_event,
            )
            if not wav:
                return ""
            try:
                return self.stt.transcribe_wav(wav)
            except Exception as exc:
                log.warning("Erro STT Groq: %s", exc)
                return ""

        # Modo Wake Word contínuo (VAD local -> Groq Whisper)
        wav = self.listener.record_utterance(
            max_duration_sec=6.0,
            silence_duration_sec=0.8,
            wait_for_speech_timeout_sec=None,
            stop_event=stop_event,
        )
        if not wav:
            return ""

        try:
            transcript = self.stt.transcribe_wav(wav)
        except Exception as exc:
            log.warning("Falha na transcrição STT: %s", exc)
            return ""

        if not transcript:
            return ""

        woke, inline_command = extract_wake_command(transcript, self.config.wake_words)
        if not woke:
            log.debug("Ignorado (sem wake word): %s", transcript)
            return ""

        if on_wake:
            on_wake()

        if inline_command:
            print(f"\nVocê (wake): {inline_command}")
            return inline_command

        # Usuário disse apenas "Ei Zé" — responde rápido e captura o comando completo
        self.tts.play_chime(780.0, 0.08)
        self.speak("Tô ouvindo.")
        cmd_wav = self.listener.record_utterance(
            max_duration_sec=10.0,
            silence_duration_sec=1.0,
            wait_for_speech_timeout_sec=7.0,
            stop_event=stop_event,
        )
        if not cmd_wav:
            return ""
        try:
            cmd_text = self.stt.transcribe_wav(cmd_wav)
        except Exception as exc:
            log.warning("Falha STT no comando pós-wake: %s", exc)
            return ""
        if cmd_text:
            print(f"\nVocê: {cmd_text}")
        return cmd_text

    def ask_voice_confirmation(self, action_summary: str) -> tuple[bool, str]:
        """Confirmação obrigatória por voz para ações destrutivas."""
        prompt = (
            f"Atenção. Ação destrutiva solicitada: {action_summary}. "
            "Diga 'sim, confirmar' para executar ou 'cancelar' para abortar."
        )
        self.tts.play_chime(520.0, 0.12)
        self.speak(prompt)

        if self.text_mode:
            try:
                answer = input("Confirmação [sim/nao]> ").strip()
            except (EOFError, KeyboardInterrupt):
                return False, "cancelado"
        else:
            wav = self.listener.record_utterance(
                max_duration_sec=5.0,
                silence_duration_sec=0.85,
                wait_for_speech_timeout_sec=8.0,
            )
            if not wav:
                return False, "sem resposta por voz"
            try:
                answer = self.stt.transcribe_wav(wav)
            except Exception as exc:
                log.warning("Erro STT na confirmação: %s", exc)
                return False, "erro na transcrição da confirmação"
            print(f"Confirmação ouvida: {answer}")

        norm = _strip_accents(answer).lower().strip()
        negatives = ("nao", "cancela", "cancelar", "aborta", "abortar", "para", "pare", "negativo")
        if any(re.search(rf"\b{w}\b", norm) for w in negatives):
            return False, answer

        affirmatives = ("sim", "confirma", "confirmar", "confirmo", "autorizo", "pode", "executa", "executar", "ok")
        if any(re.search(rf"\b{w}\b", norm) for w in affirmatives):
            return True, answer

        return False, answer or "resposta ambígua"

    def close(self) -> None:
        self.tts.stop()
        self.stt.close()
