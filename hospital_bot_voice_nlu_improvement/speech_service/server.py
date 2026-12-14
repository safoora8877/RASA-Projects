"""Local speech service for the hospital bot: speech-to-text and text-to-speech.

Free and offline. Runs in its own venv (speech_env), never in rasa_env.

Endpoints
    GET  /health                -> {"status": "ok", "stt_model": ..., "tts_engine": ...}
    POST /stt   multipart "audio" (ogg/opus, webm/opus, wav, mp3 ...)
                form fields: language ("en" default | "auto" | ISO code),
                             task ("transcribe" default | "translate")
                -> {"text", "language", "language_probability", "avg_logprob",
                    "no_speech_prob", "duration", "processing_ms"}
                413 audio too long / too big, 422 {"error": "no_speech"}
    POST /tts   JSON {"text": ..., "format": "ogg_opus" | "mp3" | "wav"}
                -> audio bytes with the matching Content-Type

Environment
    SPEECH_PORT   port (default 5070)
    SPEECH_HOST   bind address (default 127.0.0.1)
    STT_MODEL     faster-whisper model (default "base.en"; "small" is the
                  multilingual option needed for Urdu / task=translate)
    STT_THREADS   CPU threads for ctranslate2 (default 4)
    TTS_ENGINE    "auto" (default: piper if a voice is present, else pyttsx3),
                  "piper", "pyttsx3" or "edge" (edge-tts, ONLINE, optional,
                  only if you installed edge-tts yourself)
    PIPER_VOICE   voice name inside speech_service/voices/ (default
                  en_US-lessac-medium). Download with download_voice.py.
    EDGE_VOICE    edge-tts voice (default en-US-AriaNeural; e.g. ur-PK-UzmaNeural)
"""
import io
import inspect
import logging
import os
import struct
import tempfile
import threading
import time
import wave

import sys

import numpy as np
from flask import Flask, jsonify, request, Response

import vocabulary

# Shared spoken-text rules live in the project (addons/speech_text.py, plain
# Python, no Rasa imports), so the web widget gets exactly the same wording as
# the Telegram voice notes through POST /speech_text.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    from addons.speech_text import to_speech_text
except Exception as _err:  # noqa: BLE001 - endpoint then returns 503
    to_speech_text = None
    _SPEECH_TEXT_IMPORT_ERROR = repr(_err)

# ── config ──────────────────────────────────────────────────────────────────
HERE = os.path.dirname(os.path.abspath(__file__))
VOICES_DIR = os.path.join(HERE, "voices")

PORT = int(os.environ.get("SPEECH_PORT", "5070"))
HOST = os.environ.get("SPEECH_HOST", "127.0.0.1")
STT_MODEL_NAME = os.environ.get("STT_MODEL", "base.en")
STT_THREADS = int(os.environ.get("STT_THREADS", "4"))
TTS_ENGINE_PREF = os.environ.get("TTS_ENGINE", "auto").lower()
PIPER_VOICE = os.environ.get("PIPER_VOICE", "en_US-lessac-medium")
EDGE_VOICE = os.environ.get("EDGE_VOICE", "en-US-AriaNeural")

# Browser origins allowed to call this service (the web widget served by
# `python -m http.server 8080 --directory web`). Only what is needed.
CORS_ORIGINS = [
    o.strip() for o in os.environ.get(
        "SPEECH_CORS_ORIGINS", "http://localhost:8080,http://127.0.0.1:8080"
    ).split(",") if o.strip()
]

MAX_AUDIO_SECONDS = 60.0
MAX_AUDIO_BYTES = 10 * 1024 * 1024
MAX_TTS_CHARS = 2000
STT_SAMPLE_RATE = 16000
# Whisper's own "no speech" rule: high no-speech probability AND poor logprob.
NO_SPEECH_PROB_THRESHOLD = 0.6
NO_SPEECH_LOGPROB_THRESHOLD = -1.0

logging.basicConfig(
    level=os.environ.get("SPEECH_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s - %(message)s",
)
log = logging.getLogger("speech_service")
logging.getLogger("werkzeug").setLevel(logging.WARNING)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_AUDIO_BYTES + 64 * 1024  # body incl. multipart overhead

_stt_lock = threading.Lock()
_tts_lock = threading.Lock()


# ── speech-to-text ──────────────────────────────────────────────────────────
def load_stt_model():
    from faster_whisper import WhisperModel

    t0 = time.time()
    model = WhisperModel(
        STT_MODEL_NAME, device="cpu", compute_type="int8", cpu_threads=STT_THREADS
    )
    supports_hotwords = "hotwords" in inspect.signature(model.transcribe).parameters
    log.info(
        "STT model '%s' loaded in %.1fs (int8, %d threads, hotwords=%s)",
        STT_MODEL_NAME, time.time() - t0, STT_THREADS, supports_hotwords,
    )
    return model, supports_hotwords


def is_english_only_model() -> bool:
    return STT_MODEL_NAME.endswith(".en")


def decode_to_pcm(audio_bytes: bytes) -> np.ndarray:
    """Any container/codec -> float32 mono 16 kHz, using PyAV via faster-whisper."""
    from faster_whisper.audio import decode_audio

    return decode_audio(io.BytesIO(audio_bytes), sampling_rate=STT_SAMPLE_RATE)


def transcribe(audio: np.ndarray, language, task: str) -> dict:
    kwargs = dict(
        language=language,
        task=task,
        beam_size=5,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=500),
        initial_prompt=vocabulary.initial_prompt(),
        condition_on_previous_text=False,
    )
    if SUPPORTS_HOTWORDS:
        kwargs["hotwords"] = vocabulary.hotwords()
    with _stt_lock:
        segments, info = STT_MODEL.transcribe(audio, **kwargs)
        segments = list(segments)  # generator: run it now, inside the lock

    texts = [s.text.strip() for s in segments if s.text and s.text.strip()]
    text = " ".join(texts).strip()
    if segments:
        avg_logprob = float(np.mean([s.avg_logprob for s in segments]))
        no_speech_prob = float(np.mean([s.no_speech_prob for s in segments]))
    else:
        avg_logprob = None
        no_speech_prob = 1.0
    return {
        "text": text,
        "language": info.language,
        "language_probability": round(float(info.language_probability), 4),
        "avg_logprob": None if avg_logprob is None else round(avg_logprob, 4),
        "no_speech_prob": round(no_speech_prob, 4),
        "duration": round(float(info.duration), 2),
    }


def looks_like_no_speech(result: dict) -> bool:
    if not result["text"]:
        return True
    lp = result["avg_logprob"]
    return (
        result["no_speech_prob"] > NO_SPEECH_PROB_THRESHOLD
        and lp is not None
        and lp < NO_SPEECH_LOGPROB_THRESHOLD
    )


# ── text-to-speech engines ─────────────────────────────────────────────────
def _pcm16_to_wav(pcm: bytes, rate: int, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class PiperEngine:
    name = "piper"

    def __init__(self, voice_name: str):
        from piper import PiperVoice  # piper-tts

        onnx = os.path.join(VOICES_DIR, voice_name + ".onnx")
        cfg = onnx + ".json"
        if not (os.path.exists(onnx) and os.path.exists(cfg)):
            raise FileNotFoundError(
                f"Piper voice not found: {onnx} (+ .json). "
                f"Run: python speech_service/download_voice.py"
            )
        self.voice = PiperVoice.load(onnx, config_path=cfg)
        self.voice_name = voice_name
        # warm-up so the first real request is not slow
        self.synth_wav("Hello.")

    def synth_wav(self, text: str) -> bytes:
        voice = self.voice
        # piper-tts >= 1.3: synthesize() yields AudioChunk objects
        if hasattr(voice, "synthesize_wav"):
            buf = io.BytesIO()
            with wave.open(buf, "wb") as w:
                voice.synthesize_wav(text, w)
            return buf.getvalue()
        # piper-tts 1.2: synthesize(text, wave_file)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            voice.synthesize(text, w)
        return buf.getvalue()


class Pyttsx3Engine:
    """Windows SAPI voices through pyttsx3. Offline. Writes a temp WAV file
    because SAPI can only save to a path; the file is removed right away."""

    name = "pyttsx3"

    def __init__(self):
        import pyttsx3

        self._pyttsx3 = pyttsx3
        engine = pyttsx3.init()
        voices = engine.getProperty("voices")
        self.voice_name = voices[0].name if voices else "default"
        # prefer an English voice if several are installed
        for v in voices:
            if "english" in (v.name or "").lower() or "en_" in str(v.id).lower():
                engine.setProperty("voice", v.id)
                self.voice_name = v.name
                break
        engine.setProperty("rate", 170)
        self.engine = engine

    def synth_wav(self, text: str) -> bytes:
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="tts_")
        os.close(fd)
        try:
            self.engine.save_to_file(text, path)
            self.engine.runAndWait()
            with open(path, "rb") as f:
                return f.read()
        finally:
            try:
                os.remove(path)
            except OSError:
                pass


class EdgeEngine:
    """OPTIONAL and ONLINE (Microsoft Edge read-aloud voices, no key). Off by
    default; enable with TTS_ENGINE=edge after `pip install edge-tts`. Only
    useful for languages the offline engines lack (e.g. Urdu)."""

    name = "edge-tts (online)"

    def __init__(self, voice: str):
        import edge_tts  # noqa: F401

        self.voice_name = voice

    def synth_wav(self, text: str) -> bytes:
        import asyncio
        import edge_tts

        async def run():
            comm = edge_tts.Communicate(text, self.voice_name)
            chunks = []
            async for item in comm.stream():
                if item["type"] == "audio":
                    chunks.append(item["data"])
            return b"".join(chunks)

        mp3 = asyncio.run(run())
        return convert_audio(mp3, "wav")


def pick_tts_engine():
    pref = TTS_ENGINE_PREF
    errors = []
    order = {"auto": ["piper", "pyttsx3"], "piper": ["piper"],
             "pyttsx3": ["pyttsx3"], "edge": ["edge"]}.get(pref, ["piper", "pyttsx3"])
    for name in order:
        try:
            if name == "piper":
                eng = PiperEngine(PIPER_VOICE)
            elif name == "pyttsx3":
                eng = Pyttsx3Engine()
            else:
                eng = EdgeEngine(EDGE_VOICE)
            log.info("TTS engine: %s (voice: %s)", eng.name, eng.voice_name)
            return eng
        except Exception as ex:  # noqa: BLE001
            errors.append(f"{name}: {ex}")
            log.warning("TTS engine %s unavailable: %s", name, ex)
    log.error("No TTS engine available: %s", "; ".join(errors))
    return None


# ── audio conversion (PyAV, installed by faster-whisper) ───────────────────
FORMATS = {
    # format -> (container, codec, sample rate, content type, file ext)
    "ogg_opus": ("ogg", "libopus", 48000, "audio/ogg", "ogg"),
    "mp3": ("mp3", "libmp3lame", 24000, "audio/mpeg", "mp3"),
    "wav": ("wav", "pcm_s16le", 22050, "audio/wav", "wav"),
    # webm/opus is what Chrome's MediaRecorder produces; handy for tests
    "webm_opus": ("webm", "libopus", 48000, "audio/webm", "webm"),
}


def convert_audio(src_bytes: bytes, fmt: str) -> bytes:
    import av

    container_fmt, codec, rate, _ct, _ext = FORMATS[fmt]
    out_buf = io.BytesIO()
    with av.open(io.BytesIO(src_bytes)) as inp, av.open(out_buf, "w", format=container_fmt) as out:
        in_stream = inp.streams.audio[0]
        out_stream = out.add_stream(codec, rate=rate)
        if codec == "libopus":
            out_stream.bit_rate = 32000
            sample_fmt = "s16"
        elif codec == "libmp3lame":
            out_stream.bit_rate = 64000
            sample_fmt = "s16p"
        else:
            sample_fmt = "s16"
        try:
            out_stream.layout = "mono"
        except Exception:  # noqa: BLE001 - older PyAV: set via resampler only
            pass
        resampler = av.AudioResampler(format=sample_fmt, layout="mono", rate=rate)
        for frame in inp.decode(in_stream):
            for rf in resampler.resample(frame):
                for packet in out_stream.encode(rf):
                    out.mux(packet)
        # flush resampler + encoder
        for rf in resampler.resample(None):
            for packet in out_stream.encode(rf):
                out.mux(packet)
        for packet in out_stream.encode(None):
            out.mux(packet)
    return out_buf.getvalue()


# ── CORS (web widget only) ─────────────────────────────────────────────────
@app.after_request
def add_cors_headers(resp):
    origin = request.headers.get("Origin")
    if origin and origin in CORS_ORIGINS:
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Expose-Headers"] = "X-Audio-Duration"
        resp.headers["Access-Control-Max-Age"] = "600"
    return resp


# ── routes ─────────────────────────────────────────────────────────────────
@app.post("/speech_text")
def speech_text():
    """Spoken version of a bot turn: JSON {"messages": [Rasa reply dicts]}
    -> {"text": "..."}. Same rules as the Telegram voice notes."""
    if to_speech_text is None:
        return jsonify(error="speech_text_unavailable", message=_SPEECH_TEXT_IMPORT_ERROR), 503
    body = request.get_json(silent=True) or {}
    messages = body.get("messages")
    if not isinstance(messages, list):
        return jsonify(error="missing_messages", message='"messages" must be a list of reply objects'), 400
    try:
        text = to_speech_text(messages)
    except Exception as ex:  # noqa: BLE001
        log.exception("speech_text failed: %s", ex)
        return jsonify(error="speech_text_failed", message=str(ex)), 500
    return jsonify(text=text)


@app.get("/health")
def health():
    return jsonify(
        status="ok",
        stt_model=STT_MODEL_NAME,
        tts_engine=TTS_ENGINE.name if TTS_ENGINE else None,
        tts_voice=getattr(TTS_ENGINE, "voice_name", None),
        hotwords=SUPPORTS_HOTWORDS,
    )


@app.post("/stt")
def stt():
    t0 = time.time()
    f = request.files.get("audio")
    if f is None:
        return jsonify(error="missing_audio", message='multipart field "audio" is required'), 400
    data = f.read()
    if len(data) > MAX_AUDIO_BYTES:
        log.info("STT rejected: %d bytes > %d", len(data), MAX_AUDIO_BYTES)
        return jsonify(error="audio_too_large", message="audio must be 10 MB or smaller",
                       max_bytes=MAX_AUDIO_BYTES), 413
    if not data:
        return jsonify(error="empty_audio", message="audio file is empty"), 400

    language = (request.form.get("language") or "en").strip().lower()
    task = (request.form.get("task") or "transcribe").strip().lower()
    if task not in ("transcribe", "translate"):
        return jsonify(error="bad_task", message='task must be "transcribe" or "translate"'), 400
    if is_english_only_model():
        if task == "translate":
            return jsonify(
                error="translate_needs_multilingual_model",
                message=f'STT_MODEL={STT_MODEL_NAME} is English-only; start the service with '
                        f'STT_MODEL=small for translate / non-English speech',
            ), 400
        language = "en"
    lang_arg = None if language == "auto" else language

    try:
        audio = decode_to_pcm(data)
    except Exception as ex:  # noqa: BLE001
        log.info("STT decode failed (%d bytes, %s): %s", len(data), f.mimetype, ex)
        return jsonify(error="undecodable_audio", message="could not decode the audio file"), 400

    duration = len(audio) / STT_SAMPLE_RATE
    if duration > MAX_AUDIO_SECONDS:
        log.info("STT rejected: %.1fs > %.0fs", duration, MAX_AUDIO_SECONDS)
        return jsonify(error="audio_too_long", message="audio must be 60 seconds or shorter",
                       duration=round(duration, 2), max_seconds=MAX_AUDIO_SECONDS), 413

    result = transcribe(audio, lang_arg, task)
    result["duration"] = round(duration, 2)
    result["processing_ms"] = int((time.time() - t0) * 1000)

    if looks_like_no_speech(result):
        log.info("STT no_speech: dur=%.1fs proc=%dms no_speech_prob=%.2f",
                 duration, result["processing_ms"], result["no_speech_prob"])
        result["error"] = "no_speech"
        return jsonify(result), 422

    log.info("STT ok: dur=%.1fs proc=%dms lang=%s words=%d",
             duration, result["processing_ms"], result["language"], len(result["text"].split()))
    return jsonify(result)


@app.post("/tts")
def tts():
    t0 = time.time()
    if TTS_ENGINE is None:
        return jsonify(error="tts_unavailable", message="no TTS engine could be started"), 503
    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    fmt = (body.get("format") or "ogg_opus").strip().lower()
    if not text:
        return jsonify(error="missing_text", message='"text" is required'), 400
    if len(text) > MAX_TTS_CHARS:
        return jsonify(error="text_too_long", message=f"text must be {MAX_TTS_CHARS} characters or fewer"), 413
    if fmt not in FORMATS:
        return jsonify(error="bad_format", message='format must be one of: ' + ", ".join(FORMATS)), 400

    try:
        with _tts_lock:
            wav = TTS_ENGINE.synth_wav(text)
        out = wav if fmt == "wav" else convert_audio(wav, fmt)
    except Exception as ex:  # noqa: BLE001
        log.exception("TTS failed: %s", ex)
        return jsonify(error="tts_failed", message=str(ex)), 500

    _c, _codec, _rate, content_type, ext = FORMATS[fmt]
    dur = _wav_duration(wav)
    log.info("TTS ok: chars=%d fmt=%s audio=%.1fs proc=%dms",
             len(text), fmt, dur, int((time.time() - t0) * 1000))
    return Response(out, mimetype=content_type,
                    headers={"Content-Disposition": f'inline; filename="speech.{ext}"',
                             "X-Audio-Duration": f"{dur:.2f}"})


def _wav_duration(wav_bytes: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except (wave.Error, struct.error, EOFError):
        return 0.0


@app.errorhandler(413)
def too_large(_e):
    return jsonify(error="audio_too_large", message="request body must be 10 MB or smaller",
                   max_bytes=MAX_AUDIO_BYTES), 413


# ── startup ────────────────────────────────────────────────────────────────
STT_MODEL, SUPPORTS_HOTWORDS = load_stt_model()
TTS_ENGINE = pick_tts_engine()

if __name__ == "__main__":
    log.info("speech service listening on http://%s:%d", HOST, PORT)
    app.run(host=HOST, port=PORT, threaded=True)
