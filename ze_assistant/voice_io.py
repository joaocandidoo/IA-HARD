"""Entrada e saída de voz ultraleve para Windows 11 (alvo 8 GB RAM).

- Captura via sounddevice (sem PyAudio) com VAD local por energia RMS.
- Wake word híbrida: Vosk 100% local/offline em streaming ("Ei Zé" / "Zé") + Groq Whisper apenas no comando pós-wake (com fallback opcional para wake via Groq).
- STT via Groq Whisper API (em memória, sem gravar WAV em disco).
- TTS via edge-tts em streaming (decodificação progressiva por sentença com miniaudio + sounddevice,
  com fallback nativo Win32 winmm.dll se miniaudio não estiver instalado).
"""

from __future__ import annotations

import asyncio
import ctypes
import io
import json
import logging
import os
import queue
import re
import shutil
import tempfile
import threading
import time
import unicodedata
import wave
import zipfile
from collections import deque
from pathlib import Path
from typing import Callable

import httpx
import numpy as np

from .config import ZeConfig

log = logging.getLogger(__name__)

_GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
_VOSK_MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip"
_VOSK_SAMPLE_RATE = 16000
_VOSK_WAKE_VARIATIONS: tuple[str, ...] = (
    "ei ze",
    "oi ze",
    "fala ze",
    "hey ze",
    "e ze",
    "ai ze",
    "a ze",
)
# Gramática restrita para o modelo vosk-model-small-pt-0.3 (apenas frases compostas de 2 palavras; "zé" isolado bloqueado)
_VOSK_GRAMMAR_PHRASES: tuple[str, ...] = (
    "ei zé",
    "oi zé",
    "fala zé",
    "hey zé",
    "e zé",
    "aí zé",
    "a zé",
    "[unk]",
)
_VOSK_WAKE_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in _VOSK_WAKE_VARIATIONS) + r")\b"
)
_VOSK_MODEL_CACHE: dict[str, object] = {}
_VOSK_CACHE_LOCK = threading.Lock()
_STT_PROMPT_HINT = (
    "Comandos de voz em português do Brasil para o assistente Zé: "
    "abrir Spotify, YouTube, navegador, pastas, pesquisar, notas no Obsidian, Candivest, IA-HARD."
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+|\n+")

# Alucinações clássicas do Whisper quando recebe silêncio, clique ou ruído de fundo
_WHISPER_HALLUCINATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"legendas?\s+pela\s+comunidade"),
    re.compile(r"legendado\s+por"),
    re.compile(r"amara\.org"),
    re.compile(r"obrigad[oa]\s+por\s+assistir"),
    re.compile(r"\binscreva[\s-]?se\b"),
    re.compile(r"deixe\s+(?:o\s+)?seu\s+like"),
    re.compile(r"ate\s+o\s+proximo\s+video"),
    re.compile(r"subtitles?\s+by"),
    re.compile(r"thank(?:s|\s+you)\s+for\s+watching"),
    re.compile(r"^\[.*\]$|^\(.*\)$"),
)

# Interjeições e muletas curtas sem sentido de comando
_FILLER_TOKENS: frozenset[str] = frozenset(
    {
        "a",
        "ah",
        "ahn",
        "ai",
        "an",
        "assim",
        "bem",
        "bom",
        "da",
        "de",
        "do",
        "e",
        "eh",
        "entao",
        "ham",
        "hm",
        "hum",
        "ne",
        "o",
        "os",
        "as",
        "po",
        "pra",
        "pro",
        "que",
        "ta",
        "tipo",
        "uh",
        "uhum",
        "um",
        "uma",
    }
)

# Comandos válidos de uma única palavra permitidos no assistente
_VALID_SINGLE_WORD_COMMANDS: frozenset[str] = frozenset(
    {
        "ajuda",
        "anterior",
        "arquivos",
        "bateria",
        "beleza",
        "calculadora",
        "cancela",
        "cancelar",
        "candinvest",
        "candivest",
        "chrome",
        "comandos",
        "continua",
        "continuar",
        "cota",
        "cpu",
        "data",
        "desligar",
        "dia",
        "disco",
        "encerrar",
        "explorador",
        "fechar",
        "fichas",
        "github",
        "gmail",
        "google",
        "hora",
        "horario",
        "horas",
        "memoria",
        "mudo",
        "mutar",
        "nao",
        "netflix",
        "obrigada",
        "obrigado",
        "obsidian",
        "oi",
        "ola",
        "opa",
        "otimo",
        "para",
        "pare",
        "pausa",
        "pausar",
        "perfeito",
        "proxima",
        "ram",
        "sair",
        "salve",
        "saude",
        "show",
        "silenciar",
        "silencio",
        "sim",
        "spotify",
        "ssd",
        "status",
        "tchau",
        "telemetria",
        "temperatura",
        "terminal",
        "valeu",
        "vscode",
        "whatsapp",
        "youtube",
    }
)
_B3_TICKER_RE = re.compile(r"^[a-z]{4}(?:3|4|5|6|11|34)$")


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def is_whisper_hallucination(text: str) -> bool:
    """Detecta transcrições espúrias geradas pelo Whisper em ruído ou silêncio."""
    raw = (text or "").strip()
    if not raw or "♪" in raw or "♫" in raw:
        return True
    norm = re.sub(r"\s+", " ", _strip_accents(raw).lower()).strip(" .!?,;:-…\"'")
    if not norm:
        return True
    if any(p.search(norm) for p in _WHISPER_HALLUCINATION_PATTERNS):
        return True
    tokens = re.findall(r"[a-z0-9]+", norm)
    if not tokens:
        return True
    # Repetição mecânica do mesmo som (ex: "é é é", "hum hum hum")
    if len(tokens) >= 3 and len(set(tokens)) == 1:
        return True
    return False


def is_meaningless_utterance(text: str) -> bool:
    """Retorna True se o texto for ruído, alucinação ou frase curta (<2 palavras) sem sentido."""
    if is_whisper_hallucination(text):
        return True
    norm = re.sub(r"\s+", " ", _strip_accents(text or "").lower()).strip()
    tokens = re.findall(r"[a-z0-9]+", norm)
    if not tokens:
        return True
    if len(tokens) == 1:
        word = tokens[0]
        if word in _VALID_SINGLE_WORD_COMMANDS or _B3_TICKER_RE.fullmatch(word):
            return False
        return True
    # 2+ palavras formadas exclusivamente por interjeições/muletas ou sílabas soltas
    meaningful = [t for t in tokens if t not in _FILLER_TOKENS and len(t) >= 2]
    if not meaningful:
        return True
    if len(tokens) == 2 and sum(len(t) for t in meaningful) < 4:
        return True
    return False


def extract_wake_command(transcript: str, wake_words: tuple[str, ...]) -> tuple[bool, str]:
    """Detecta wake words compostas de 2 palavras com fronteira de palavra e devolve (ativou, comando_restante)."""
    raw = unicodedata.normalize("NFC", (transcript or "").strip())
    if not raw:
        return False, ""

    norm = _strip_accents(raw).lower()
    ordered = sorted(
        {
            re.sub(r"\s+", " ", _strip_accents(w).lower()).strip()
            for w in wake_words
            if w and len(w.strip().split()) >= 2
        },
        key=len,
        reverse=True,
    )

    def _wake_regex(phrase: str) -> str:
        # Aceita pontuação/vírgula entre as palavras da wake word (ex: "Ei, Zé", "Oi, Zé!")
        parts = [re.escape(tok) for tok in phrase.split()]
        return r"\b" + r"[\s,.;:!?-]+".join(parts) + r"\b"

    for wake in ordered:
        pattern = rf"^(?:[,\s.!?;:-]*)(?:{_wake_regex(wake)})(?:[,\s.!?;:-]+|$)"
        match = re.match(pattern, norm)
        if match:
            remainder = raw[match.end() :].lstrip(" ,.!?;:-")
            return True, remainder

    for wake in ordered:
        match = re.search(_wake_regex(wake), norm)
        if match and match.start() <= 15:
            remainder = raw[match.end() :].lstrip(" ,.!?;:-")
            return True, remainder

    return False, ""


def ensure_vosk_model(model_path: Path | str = "data/vosk-model-small-pt-0.3") -> Path:
    """Garante que o modelo Vosk PT-BR exista em disco; baixa e extrai na primeira execução."""
    target_dir = Path(model_path).expanduser()
    if not target_dir.is_absolute():
        from agent.config import BASE_DIR

        target_dir = (BASE_DIR / target_dir).resolve()

    # Suporta tanto layout novo (am/ ou conf/) quanto layout plano do vosk-model-small-pt-0.3 (final.mdl / mfcc.conf)
    has_vosk_files = (
        (target_dir / "am").is_dir()
        or (target_dir / "conf").is_dir()
        or (target_dir / "final.mdl").is_file()
        or (target_dir / "mfcc.conf").is_file()
    )
    if target_dir.is_dir() and has_vosk_files:
        return target_dir

    parent_dir = target_dir.parent
    parent_dir.mkdir(parents=True, exist_ok=True)

    print(
        f"\n[Zé] Primeira execução do Wake Word local (Vosk): baixando modelo PT-BR leve "
        f"de '{_VOSK_MODEL_URL}' para '{target_dir}'..."
    )

    tmp_zip_fd, tmp_zip_str = tempfile.mkstemp(prefix=".vosk_pt_", suffix=".zip", dir=str(parent_dir))
    os.close(tmp_zip_fd)
    tmp_zip = Path(tmp_zip_str)
    tmp_extract = Path(tempfile.mkdtemp(prefix=".vosk_extract_", dir=str(parent_dir)))

    try:
        with httpx.stream("GET", _VOSK_MODEL_URL, follow_redirects=True, timeout=180.0) as resp:
            resp.raise_for_status()
            with tmp_zip.open("wb") as wf:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    if chunk:
                        wf.write(chunk)

        with zipfile.ZipFile(tmp_zip, "r") as zf:
            zf.extractall(tmp_extract)

        entries = [p for p in tmp_extract.iterdir() if p.name != "__MACOSX"]
        source_dir = entries[0] if (len(entries) == 1 and entries[0].is_dir()) else tmp_extract

        if target_dir.exists():
            shutil.rmtree(target_dir)
        shutil.move(str(source_dir), str(target_dir))
        print(f"[Zé] Modelo Vosk salvo e pronto em '{target_dir}'.\n")
        return target_dir
    finally:
        if tmp_zip.exists():
            try:
                tmp_zip.unlink()
            except OSError:
                pass
        if tmp_extract.exists():
            shutil.rmtree(tmp_extract, ignore_errors=True)


def _extract_vosk_wake_match(text: str, extra_wake_words: tuple[str, ...] = ()) -> str:
    """Retorna a wake word de 2 palavras reconhecida de forma limpa (com fronteira \\b), ou ''."""
    if not text:
        return ""
    cleaned = re.sub(r"\[unk\]", " ", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"[^\w\s]", " ", _strip_accents(cleaned).lower())
    norm = re.sub(r"\s+", " ", cleaned).strip()
    if not norm:
        return ""
    m = _VOSK_WAKE_RE.search(norm)
    if m:
        return m.group(0)
    for word in extra_wake_words:
        nw = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", _strip_accents(word).lower())).strip()
        if nw and len(nw.split()) >= 2:
            m_extra = re.search(rf"\b{re.escape(nw).replace(r'\ ', r'\s+')}\b", norm)
            if m_extra:
                return m_extra.group(0)
    return ""


def _matches_vosk_wake(text: str, extra_wake_words: tuple[str, ...] = ()) -> bool:
    """Detecta variações compostas da wake word no resultado do Vosk com fronteira de palavra."""
    return bool(_extract_vosk_wake_match(text, extra_wake_words))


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
            tone = (0.18 * np.sin(2.0 * np.pi * freq_hz * t) * fade).astype(np.float32)
            sd.play(tone, samplerate=sr, blocking=True)
            return
        except Exception as exc:
            log.debug("Bip via sounddevice falhou (%s); tentando winsound.Beep.", exc)

        if os.name == "nt":
            try:
                import winsound

                winsound.Beep(max(37, min(32767, int(freq_hz))), max(40, int(duration_sec * 1000)))
            except Exception as exc:
                log.warning("Falha ao reproduzir bip de confirmação (winsound): %s", exc)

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
                    while not self._stop_flag.is_set():
                        try:
                            audio_queue.put(bytes(buf), timeout=0.1)
                            break
                        except queue.Full:
                            continue
        finally:
            if self._stop_flag.is_set():
                while not audio_queue.empty():
                    try:
                        audio_queue.get_nowait()
                    except queue.Empty:
                        break
            try:
                audio_queue.put(None, timeout=0.5)
            except queue.Full:
                pass
            player_thread.join(timeout=5.0)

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
        status_buf = ctypes.create_unicode_buffer(64)
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
                tmp.write(mp3_bytes)
                tmp_path = tmp.name
            winmm.mciSendStringW(f'open "{tmp_path}" type mpegvideo alias {alias}', None, 0, None)
            winmm.mciSendStringW(f"play {alias}", None, 0, None)
            while not self._stop_flag.is_set():
                res = winmm.mciSendStringW(f"status {alias} mode", status_buf, 64, None)
                if res != 0 or status_buf.value.strip().lower() not in {"playing", "seeking"}:
                    break
                time.sleep(0.04)
            if self._stop_flag.is_set():
                winmm.mciSendStringW(f"stop {alias}", None, 0, None)
        finally:
            winmm.mciSendStringW(f"close {alias}", None, 0, None)
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


def _rms_to_ui_level(rms: float) -> float:
    """Normaliza energia RMS bruta para escala perceptual [0.0, 1.0] para medidor visual."""
    usable = max(0.0, float(rms) - 0.0025)
    if usable <= 0.0:
        return 0.0
    return round(min(1.0, (usable / 0.11) ** 0.65), 3)


class SoundDeviceListener:
    """Captura de microfone via sounddevice (sem PyAudio) com VAD por energia RMS."""

    def __init__(self, config: ZeConfig) -> None:
        self.sample_rate = config.sample_rate
        self.rms_threshold = config.vad_rms_threshold
        self.min_speech_ms = getattr(config, "vad_min_speech_ms", 350)
        self.block_ms = 50
        self.block_frames = int(self.sample_rate * self.block_ms / 1000)
        self.last_capture_status: str = ""
        self.last_peak_rms: float = 0.0
        self.last_voiced_blocks: int = 0
        self.last_threshold_used: float = self.rms_threshold

    def record_utterance(
        self,
        max_duration_sec: float = 8.0,
        silence_duration_sec: float = 0.95,
        wait_for_speech_timeout_sec: float | None = None,
        stop_event: threading.Event | None = None,
        cancel_event: threading.Event | None = None,
        finalize_on_stop: bool = False,
        on_level: Callable[[float], None] | None = None,
        level_fps: float = 15.0,
        min_voiced_blocks: int | None = None,
        min_speech_duration_sec: float | None = None,
        rms_threshold_override: float | None = None,
    ) -> bytes | None:
        """Aguarda início da fala (VAD RMS) e grava até silêncio, parada manual ou limite de tempo."""
        import sounddevice as sd

        base_threshold = (
            max(0.002, float(rms_threshold_override))
            if rms_threshold_override is not None
            else self.rms_threshold
        )
        threshold = min(base_threshold, 0.006) if finalize_on_stop else base_threshold
        self.last_threshold_used = threshold
        self.last_peak_rms = 0.0
        self.last_voiced_blocks = 0
        self.last_capture_status = ""

        block_sec = self.block_ms / 1000.0
        pre_roll_blocks = max(1, round(0.40 / block_sec))
        silence_blocks_needed = max(1, round(silence_duration_sec / block_sec))
        max_speech_blocks = max(1, round(max_duration_sec / block_sec))
        min_speech_sec = (
            max(0.10, float(min_speech_duration_sec))
            if min_speech_duration_sec is not None
            else max(0.10, self.min_speech_ms / 1000.0)
        )
        required_voiced = (
            min_voiced_blocks
            if min_voiced_blocks is not None
            else max(2, round(min_speech_sec / block_sec))
        )
        level_interval = 1.0 / max(1.0, float(level_fps))
        last_level_emit = 0.0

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
        total_blocks = 0
        voiced_blocks = 0
        peak_rms = 0.0
        started_waiting = time.monotonic()

        with sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.block_frames,
            callback=_callback,
        ):
            while True:
                if cancel_event and cancel_event.is_set():
                    self.last_capture_status = "cancelled"
                    self.last_peak_rms = peak_rms
                    self.last_voiced_blocks = voiced_blocks
                    return None
                if stop_event and stop_event.is_set():
                    if finalize_on_stop:
                        self.last_capture_status = "stopped_manual"
                        break
                    self.last_capture_status = "stopped"
                    self.last_peak_rms = peak_rms
                    self.last_voiced_blocks = voiced_blocks
                    return None
                if (
                    not speaking
                    and wait_for_speech_timeout_sec is not None
                    and (time.monotonic() - started_waiting) >= wait_for_speech_timeout_sec
                ):
                    self.last_capture_status = "timeout_silence"
                    self.last_peak_rms = peak_rms
                    self.last_voiced_blocks = voiced_blocks
                    return None

                try:
                    block = audio_q.get(timeout=0.06)
                except queue.Empty:
                    continue

                rms = float(np.sqrt(np.mean((block.astype(np.float32) / 32768.0) ** 2)))
                if rms > peak_rms:
                    peak_rms = rms

                if on_level is not None:
                    now_ts = time.monotonic()
                    if (now_ts - last_level_emit) >= level_interval:
                        last_level_emit = now_ts
                        try:
                            on_level(_rms_to_ui_level(rms))
                        except Exception:
                            log.debug("Falha ignorada no callback on_level", exc_info=True)

                if not speaking:
                    pre_roll.append(block)
                    if rms >= threshold:
                        speaking = True
                        captured.extend(pre_roll)
                        total_blocks = 1
                        voiced_blocks = 1
                        silent_blocks = 0
                else:
                    captured.append(block)
                    total_blocks += 1
                    if rms < threshold * 0.80:
                        silent_blocks += 1
                    else:
                        voiced_blocks += 1
                        silent_blocks = 0

                    if silent_blocks >= silence_blocks_needed or total_blocks >= max_speech_blocks:
                        break

        self.last_peak_rms = peak_rms
        self.last_voiced_blocks = voiced_blocks

        # Descarta cliques, batidas e ruídos curtos sem blocos reais de voz suficientes
        if voiced_blocks < required_voiced or not captured:
            self.last_capture_status = f"too_short ({voiced_blocks}/{required_voiced} blocos)"
            return None

        # Remove excesso de silêncio final (mantém ~150ms) para reduzir payload enviado ao STT
        if silent_blocks > 3 and len(captured) > silent_blocks:
            captured = captured[: -(silent_blocks - 3)]

        self.last_capture_status = "ok"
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
        self._vosk_model: object | None = None
        self._vosk_recognizer: object | None = None
        self._tts_cooldown_sec: float = 1.5
        self._tts_cooldown_until: float = 0.0

    def _wait_tts_cooldown(self, stop_event: threading.Event | None = None) -> bool:
        """Aguarda o fim do cooldown pós-TTS para o Zé não escutar a própria voz."""
        while time.monotonic() < self._tts_cooldown_until:
            if stop_event and stop_event.is_set():
                return False
            time.sleep(min(0.05, max(0.0, self._tts_cooldown_until - time.monotonic())))
        return True

    def speak(self, text: str) -> None:
        print(f"[4. FALANDO] {text}", flush=True)
        if not self.text_mode:
            try:
                self.tts.speak(text)
            except Exception as exc:
                log.exception("Falha ao reproduzir fala no TTS")
                print(f"[4. FALANDO] Erro no TTS: {type(exc).__name__}: {exc}", flush=True)
            finally:
                self._tts_cooldown_until = time.monotonic() + self._tts_cooldown_sec

    def _build_vosk_grammar_json(self) -> str:
        return json.dumps(list(_VOSK_GRAMMAR_PHRASES), ensure_ascii=False)

    def _get_vosk_model(self) -> object:
        """Carrega o modelo Vosk uma única vez na memória e o mantém na instância/cache."""
        if self._vosk_model is not None:
            return self._vosk_model

        import vosk

        vosk.SetLogLevel(-1)
        vosk_path = getattr(self.config, "vosk_model_path", "data/vosk-model-small-pt-0.3")
        model_dir = ensure_vosk_model(vosk_path)
        cache_key = str(model_dir.resolve())

        with _VOSK_CACHE_LOCK:
            model = _VOSK_MODEL_CACHE.get(cache_key)
            if model is None:
                model_path_str = cache_key
                try:
                    model_path_str.encode("ascii")
                except UnicodeEncodeError:
                    try:
                        rel = os.path.relpath(model_dir, Path.cwd())
                        rel.encode("ascii")
                        model_path_str = rel
                    except (ValueError, UnicodeEncodeError):
                        pass
                model = vosk.Model(model_path_str)
                _VOSK_MODEL_CACHE[cache_key] = model

        self._vosk_model = model
        return self._vosk_model

    def _get_vosk_recognizer(self) -> object:
        """Carrega o modelo Vosk uma única vez na memória e retorna o KaldiRecognizer focado nas wake words."""
        if self._vosk_recognizer is not None:
            return self._vosk_recognizer

        import vosk

        model = self._get_vosk_model()
        self._vosk_recognizer = vosk.KaldiRecognizer(model, _VOSK_SAMPLE_RATE, self._build_vosk_grammar_json())
        return self._vosk_recognizer

    def _transcribe_wav_vosk(self, wav_bytes: bytes) -> str:
        """Transcreve wav_bytes localmente usando o modelo Vosk já carregado na instância."""
        if not wav_bytes:
            return ""

        import vosk

        model = self._get_vosk_model()
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            sample_rate = wf.getframerate() or self.config.sample_rate
            pcm_bytes = wf.readframes(wf.getnframes())

        if not pcm_bytes:
            return ""

        recognizer = vosk.KaldiRecognizer(model, sample_rate)
        parts: list[str] = []
        chunk_size = 4000
        for offset in range(0, len(pcm_bytes), chunk_size):
            chunk = pcm_bytes[offset : offset + chunk_size]
            if recognizer.AcceptWaveform(chunk):
                payload = json.loads(recognizer.Result() or "{}")
                part = str(payload.get("text") or "").strip()
                if part:
                    parts.append(part)

        final_payload = json.loads(recognizer.FinalResult() or "{}")
        final_part = str(final_payload.get("text") or "").strip()
        if final_part:
            parts.append(final_part)

        return " ".join(parts).strip()

    def _transcribe_command(self, wav_bytes: bytes, context: str = "comando") -> str:
        """Transcreve wav_bytes conforme ZE_STT_ENGINE ('auto', 'vosk' ou 'groq')."""
        if not wav_bytes:
            return ""

        stt_engine = getattr(self.config, "stt_engine", "auto").strip().lower()
        if stt_engine not in ("auto", "vosk", "groq"):
            stt_engine = "auto"

        if stt_engine == "vosk" or (stt_engine == "auto" and not self.config.groq_api_key):
            try:
                local_text = self._transcribe_wav_vosk(wav_bytes)
                print(f'[2. STT] Vosk ({context}): "{local_text}"', flush=True)
                return local_text
            except Exception as exc:
                log.exception("Falha STT Vosk (%s)", context)
                print(f"[2. STT] Erro no Vosk local ({context}): {type(exc).__name__}: {exc}", flush=True)
                return ""

        try:
            groq_text = self.stt.transcribe_wav(wav_bytes)
            print(f'[2. STT] Groq ({context}): "{groq_text}"', flush=True)
            return groq_text
        except Exception as exc:
            log.warning("Falha STT Groq (%s): %s", context, exc)
            if stt_engine == "groq":
                print(f"[2. STT] Erro na Groq STT ({context}): {type(exc).__name__}: {exc}", flush=True)
                return ""

            if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
                reason = f"HTTP {exc.response.status_code}"
            elif "429" in str(exc):
                reason = "HTTP 429"
            else:
                reason = f"{type(exc).__name__}: {exc}"

            try:
                local_text = self._transcribe_wav_vosk(wav_bytes)
            except Exception as vosk_exc:
                log.exception("Falha no fallback STT Vosk (%s)", context)
                print(
                    f"[2. STT] Groq falhou ({reason}) e fallback Vosk falhou: {type(vosk_exc).__name__}: {vosk_exc}",
                    flush=True,
                )
                return ""

            print(
                f'[2. STT] Groq falhou ({reason}) -> fallback Vosk ({context}): "{local_text}"',
                flush=True,
            )
            return local_text

    def _reset_vosk_recognizer(self, recognizer: object) -> None:
        if hasattr(recognizer, "Reset"):
            recognizer.Reset()
        elif self._vosk_model is not None:
            import vosk

            self._vosk_recognizer = vosk.KaldiRecognizer(
                self._vosk_model, _VOSK_SAMPLE_RATE, self._build_vosk_grammar_json()
            )

    def _emit_wake_feedback(self, matched_phrase: str, engine: str, on_wake: Callable[[], None] | None) -> None:
        print(f"\n[1. WAKE] Detectada ({engine}: '{matched_phrase}')! Pode falar...", flush=True)
        if on_wake is not None:
            on_wake()
        else:
            self.tts.play_chime(780.0, 0.09)
        # Pausa curta (~200ms) após o bip de confirmação antes de gravar o comando
        time.sleep(0.20)

    def _report_empty_capture(self, timeout_sec: float) -> None:
        status = self.listener.last_capture_status
        peak = self.listener.last_peak_rms
        thr = self.listener.last_threshold_used
        if status == "timeout_silence":
            print(
                f"[2. STT] Nenhum comando captado em {timeout_sec:.1f}s "
                f"(pico RMS={peak:.4f}, threshold={thr:.4f}).",
                flush=True,
            )
        elif status.startswith("too_short"):
            print(
                f"[2. STT] Áudio descartado ({status}, pico RMS={peak:.4f}, threshold={thr:.4f}).",
                flush=True,
            )

    def _listen_wake_and_command_vosk(
        self,
        stop_event: threading.Event | None = None,
        on_wake: Callable[[], None] | None = None,
    ) -> str | None:
        """Modo híbrido: escuta wake word 100% local via Vosk e envia apenas o comando pós-wake à Groq (com fallback Vosk)."""
        import sounddevice as sd

        if not self._wait_tts_cooldown(stop_event):
            return None

        recognizer = self._get_vosk_recognizer()
        self._reset_vosk_recognizer(recognizer)

        pcm_q: queue.Queue[bytes] = queue.Queue(maxsize=64)
        block_frames = 2400  # 150 ms @ 16000 Hz
        # Margem segura entre ruído ambiente (~0.002) e voz normal (~0.09)
        min_wake_rms = max(0.010, self.config.vad_rms_threshold * 0.80)
        recent_rms: deque[float] = deque(maxlen=6)

        def _raw_callback(indata: object, frames: int, time_info: object, status: object) -> None:
            if status:
                log.debug("Vosk RawInputStream status: %s", status)
            try:
                pcm_q.put_nowait(bytes(indata))
            except queue.Full:
                pass

        woke = False
        matched_candidate = ""
        last_partial_match = ""
        partial_stable_hits = 0
        with sd.RawInputStream(
            samplerate=_VOSK_SAMPLE_RATE,
            blocksize=block_frames,
            dtype="int16",
            channels=1,
            callback=_raw_callback,
        ):
            while True:
                if stop_event and stop_event.is_set():
                    return None
                try:
                    data = pcm_q.get(timeout=0.15)
                except queue.Empty:
                    continue

                samples = np.frombuffer(data, dtype=np.int16)
                block_rms = float(np.sqrt(np.mean((samples.astype(np.float32) / 32768.0) ** 2))) if samples.size else 0.0
                recent_rms.append(block_rms)
                has_voice_energy = max(recent_rms, default=0.0) >= min_wake_rms

                if recognizer.AcceptWaveform(data):
                    payload = json.loads(recognizer.Result() or "{}")
                    candidate = str(payload.get("text") or "")
                    last_partial_match = ""
                    partial_stable_hits = 0
                    matched = _extract_vosk_wake_match(candidate, self.config.wake_words)
                    if matched and has_voice_energy:
                        log.info("Wake word detectada localmente (Vosk final): %s", matched)
                        matched_candidate = matched
                        woke = True
                        break
                else:
                    payload = json.loads(recognizer.PartialResult() or "{}")
                    candidate = str(payload.get("partial") or "")
                    matched = _extract_vosk_wake_match(candidate, self.config.wake_words)
                    if matched and has_voice_energy:
                        if matched == last_partial_match:
                            partial_stable_hits += 1
                        else:
                            last_partial_match = matched
                            partial_stable_hits = 1
                        if partial_stable_hits >= 2:
                            log.info("Wake word detectada localmente (Vosk estável): %s", matched)
                            matched_candidate = matched
                            woke = True
                            break
                    elif not matched:
                        last_partial_match = ""
                        partial_stable_hits = 0

        # Stream do Vosk fechado ao sair do bloco `with`
        if not woke:
            self._reset_vosk_recognizer(recognizer)
            return ""

        self._emit_wake_feedback(matched_candidate, "Vosk", on_wake)
        self._reset_vosk_recognizer(recognizer)

        post_wake_timeout = 6.0
        post_wake_threshold = max(0.008, self.config.vad_rms_threshold * 0.65)
        cmd_wav = self.listener.record_utterance(
            max_duration_sec=9.0,
            silence_duration_sec=0.95,
            min_speech_duration_sec=0.25,
            wait_for_speech_timeout_sec=post_wake_timeout,
            stop_event=stop_event,
            rms_threshold_override=post_wake_threshold,
        )
        if not cmd_wav:
            self._report_empty_capture(post_wake_timeout)
            return ""

        cmd_text = self._transcribe_command(cmd_wav, context="comando pós-wake")
        if not cmd_text:
            print("[2. STT] Transcrição vazia.", flush=True)
            return ""

        if is_whisper_hallucination(cmd_text):
            print(f"[2. STT] Ignorado (alucinação/ruído): '{cmd_text}'", flush=True)
            return ""

        woke_again, cleaned_cmd = extract_wake_command(cmd_text, self.config.wake_words)
        if woke_again and cleaned_cmd:
            cmd_text = cleaned_cmd

        if is_meaningless_utterance(cmd_text):
            print(f"[2. STT] Ignorado (muito curto/sem sentido): '{cmd_text}'", flush=True)
            return ""

        return cmd_text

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
            self.tts.play_chime(740.0, 0.08)
            time.sleep(0.22)
            wav = self.listener.record_utterance(
                max_duration_sec=10.0,
                silence_duration_sec=0.95,
                min_speech_duration_sec=0.35,
                wait_for_speech_timeout_sec=8.0,
                stop_event=stop_event,
            )
            if not wav:
                self._report_empty_capture(8.0)
                return ""
            transcript = self._transcribe_command(wav, context="PTT")
            if not transcript:
                return ""
            woke, rem = extract_wake_command(transcript, self.config.wake_words)
            cmd = rem if (woke and rem) else transcript
            if is_meaningless_utterance(cmd):
                print(f"[Zé] Transcrição ignorada no PTT (ruído/sem sentido): '{transcript}'", flush=True)
                return ""
            print(f"Você: {cmd}", flush=True)
            return cmd

        wake_engine = getattr(self.config, "wake_engine", "vosk").lower()
        if wake_engine == "vosk":
            try:
                return self._listen_wake_and_command_vosk(stop_event=stop_event, on_wake=on_wake)
            except Exception as exc:
                log.exception("Falha no motor de wake word Vosk")
                print(f"\n[Zé] Erro no Wake Word Vosk: {exc}", flush=True)
                if not self.config.groq_api_key:
                    raise
                print("[Zé] Alternando para fallback de wake word via Groq STT...", flush=True)

        # Fallback: Modo Wake Word contínuo via Groq (VAD local -> Groq Whisper)
        if not self._wait_tts_cooldown(stop_event):
            return None
        wav = self.listener.record_utterance(
            max_duration_sec=6.0,
            silence_duration_sec=0.95,
            min_speech_duration_sec=0.35,
            wait_for_speech_timeout_sec=None,
            stop_event=stop_event,
        )
        if not wav:
            return ""

        transcript = self._transcribe_command(wav, context="wake")
        if not transcript or is_whisper_hallucination(transcript):
            return ""

        woke, inline_command = extract_wake_command(transcript, self.config.wake_words)
        if not woke:
            print(f"[Zé] Ouvido sem wake word: '{transcript}'", flush=True)
            return ""

        self._emit_wake_feedback(transcript, "Groq", on_wake)

        if inline_command:
            if is_meaningless_utterance(inline_command):
                print(f"[Zé] Comando inline ignorado (ruído/sem sentido): '{inline_command}'", flush=True)
                return ""
            print(f"Você: {inline_command}", flush=True)
            return inline_command

        # Usuário disse apenas "Ei Zé" — responde rápido e captura o comando completo
        self.speak("Tô ouvindo.")
        time.sleep(0.22)
        cmd_wav = self.listener.record_utterance(
            max_duration_sec=10.0,
            silence_duration_sec=0.95,
            min_speech_duration_sec=0.35,
            wait_for_speech_timeout_sec=7.0,
            stop_event=stop_event,
            rms_threshold_override=max(0.006, self.config.vad_rms_threshold * 0.75),
        )
        if not cmd_wav:
            self._report_empty_capture(7.0)
            return ""
        cmd_text = self._transcribe_command(cmd_wav, context="comando pós-wake")
        woke_again, cleaned_cmd = extract_wake_command(cmd_text, self.config.wake_words)
        if woke_again and cleaned_cmd:
            cmd_text = cleaned_cmd
        if not cmd_text or is_meaningless_utterance(cmd_text):
            print(f"[Zé] Comando pós-wake ignorado (ruído/sem sentido): '{cmd_text}'", flush=True)
            return ""
        print(f"Você: {cmd_text}", flush=True)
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
                min_voiced_blocks=3,
            )
            if not wav:
                return False, "sem resposta por voz"
            answer = self._transcribe_command(wav, context="confirmação")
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
