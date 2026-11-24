"""Tests for speech_service/server.py (run in speech_env, from the project root):

    speech_env\\Scripts\\python -m pytest speech_service/tests -q

Importing server loads the Whisper model (a few seconds; downloads it on the
very first run). No audio is recorded: clips are generated in memory.
"""
import io
import os
import sys
import wave

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SERVICE_DIR = os.path.dirname(HERE)
PROJECT = os.path.dirname(SERVICE_DIR)
for p in (SERVICE_DIR, PROJECT):
    if p not in sys.path:
        sys.path.insert(0, p)

import server  # noqa: E402  (loads the STT model once)


@pytest.fixture(scope="module")
def client():
    server.app.config["TESTING"] = True
    return server.app.test_client()


def silence_wav(seconds, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok"
    assert body["stt_model"]
    assert body["tts_engine"] in ("piper", "pyttsx3", "edge-tts (online)")


def test_stt_rejects_audio_over_60_seconds(client):
    r = client.post("/stt", data={"audio": (io.BytesIO(silence_wav(70)), "long.wav")},
                    content_type="multipart/form-data")
    assert r.status_code == 413
    assert r.get_json()["error"] == "audio_too_long"


def test_stt_rejects_bodies_over_10_mb(client):
    r = client.post("/stt", data={"audio": (io.BytesIO(b"\x00" * (11 * 1024 * 1024)), "big.wav")},
                    content_type="multipart/form-data")
    assert r.status_code == 413
    assert r.get_json()["error"] == "audio_too_large"


def test_stt_silence_is_422_no_speech(client):
    r = client.post("/stt", data={"audio": (io.BytesIO(silence_wav(3)), "silence.wav")},
                    content_type="multipart/form-data")
    assert r.status_code == 422
    body = r.get_json()
    assert body["error"] == "no_speech"
    assert body["text"] == ""


def test_stt_missing_field_and_undecodable(client):
    assert client.post("/stt", data={}, content_type="multipart/form-data").status_code == 400
    r = client.post("/stt", data={"audio": (io.BytesIO(b"not audio at all"), "x.ogg")},
                    content_type="multipart/form-data")
    assert r.status_code == 400
    assert r.get_json()["error"] == "undecodable_audio"


def test_tts_formats(client):
    r = client.post("/tts", json={"text": "Your appointment is confirmed.", "format": "wav"})
    assert r.status_code == 200 and r.mimetype == "audio/wav" and r.data[:4] == b"RIFF"
    r = client.post("/tts", json={"text": "Your appointment is confirmed.", "format": "ogg_opus"})
    assert r.status_code == 200 and r.mimetype == "audio/ogg" and r.data[:4] == b"OggS"
    assert float(r.headers["X-Audio-Duration"]) > 0.5
    r = client.post("/tts", json={"text": "Hello.", "format": "mp3"})
    assert r.status_code == 200 and r.mimetype == "audio/mpeg"
    assert client.post("/tts", json={"text": "", "format": "wav"}).status_code == 400
    assert client.post("/tts", json={"text": "x", "format": "flac"}).status_code == 400


def test_tts_to_stt_round_trip(client):
    r = client.post("/tts", json={"text": "book an appointment with Doctor Nida", "format": "wav"})
    r = client.post("/stt", data={"audio": (io.BytesIO(r.data), "clip.wav")}, content_type="multipart/form-data")
    assert r.status_code == 200
    text = r.get_json()["text"].lower()
    assert "appointment" in text and "nida" in text


def test_speech_text_endpoint(client):
    messages = [{"text": "Here are the available slots for Dr. Nida.",
                 "buttons": [{"title": "Thursday 10:00am", "payload": "1"}, {"title": "Friday 9:00am", "payload": "2"}]}]
    r = client.post("/speech_text", json={"messages": messages})
    assert r.status_code == 200
    assert r.get_json()["text"] == ("Here are the available slots for Doctor Nida. "
                                    "Say one for Thursday 10 a.m., or two for Friday 9 a.m.")
    assert client.post("/speech_text", json={"x": 1}).status_code == 400


def test_cors_only_for_the_widget_origins(client):
    r = client.get("/health", headers={"Origin": "http://localhost:8080"})
    assert r.headers.get("Access-Control-Allow-Origin") == "http://localhost:8080"
    r = client.get("/health", headers={"Origin": "http://evil.example"})
    assert r.headers.get("Access-Control-Allow-Origin") is None
    r = client.options("/stt", headers={"Origin": "http://127.0.0.1:8080", "Access-Control-Request-Method": "POST"})
    assert r.headers.get("Access-Control-Allow-Origin") == "http://127.0.0.1:8080"
    assert "POST" in r.headers.get("Access-Control-Allow-Methods", "")
