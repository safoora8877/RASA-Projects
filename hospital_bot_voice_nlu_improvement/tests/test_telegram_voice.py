"""Unit tests for the Telegram voice-note branch in addons/telegram_fixed.py.

Run from the project root in rasa_env:  python -m pytest tests/test_telegram_voice.py -q

No network: the Telegram bot is a fake object and the speech service is a tiny
aiohttp server started inside each test on a free port.
"""
import asyncio
import io
import socket

import pytest
from aiogram.types import Message
from aiohttp import web

import addons.telegram_fixed as tf
from actions.actions import input_mode, is_voice


# ── fakes ─────────────────────────────────────────────────────────────────
class FakeOut:
    """Stands in for TelegramOutputRetry: records what the connector sends."""

    def __init__(self, audio=b"OggS fake opus bytes", download_error=None):
        self.audio = audio
        self.download_error = download_error
        self.texts = []
        self.actions = []
        self.downloads = []

    async def send_text_message(self, recipient_id, text, **kwargs):
        self.texts.append((recipient_id, text))

    async def send_chat_action(self, chat_id, action):
        self.actions.append(action)

    async def download_file_by_id(self, file_id, destination=None, timeout=30, **kwargs):
        self.downloads.append(file_id)
        if self.download_error:
            raise self.download_error
        return io.BytesIO(self.audio)


def voice_message(duration=3, kind="voice"):
    media = {"file_id": "AwAC_fake", "file_unique_id": "u1", "duration": duration,
             "mime_type": "audio/ogg"}
    data = {"message_id": 10, "date": 1700000000, "chat": {"id": 1, "type": "private"},
            "from": {"id": 1, "is_bot": False, "first_name": "Test"}, kind: media}
    return Message(**data)


def text_message(text="hello"):
    return Message(**{"message_id": 11, "date": 1700000000,
                      "chat": {"id": 1, "type": "private"}, "text": text})


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class FakeSpeechService:
    """Minimal /stt endpoint with a configurable answer; records the request."""

    def __init__(self, status=200, body=None):
        self.status = status
        self.body = body if body is not None else {
            "text": "I have a fever", "language": "en", "language_probability": 0.99,
            "avg_logprob": -0.1, "no_speech_prob": 0.01, "duration": 2.5, "processing_ms": 800}
        self.received = None
        self.runner = None
        self.port = free_port()

    async def stt(self, request):
        reader = await request.multipart()
        fields = {}
        while True:
            part = await reader.next()
            if part is None:
                break
            fields[part.name] = (part.filename, part.headers.get("Content-Type"), await part.read())
        self.received = fields
        return web.json_response(self.body, status=self.status)

    async def start(self):
        app = web.Application()
        app.router.add_post("/stt", self.stt)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", self.port).start()
        return f"http://127.0.0.1:{self.port}"

    async def stop(self):
        if self.runner:
            await self.runner.cleanup()


def connector():
    # The constructor does no network I/O; only blueprint() registers the webhook.
    return tf.TelegramInputFixed("123456:FAKE_TOKEN", "fake_bot", "https://example.invalid/webhooks/telegram/webhook")


def run_voice(monkeypatch, out, msg, service=None, url=None):
    async def go():
        base = url
        if service is not None:
            base = await service.start()
        monkeypatch.setattr(tf, "SPEECH_SERVICE_URL", base)
        try:
            return await connector()._voice_to_text(out, msg, 1)
        finally:
            if service is not None:
                await service.stop()
    return asyncio.run(go())


# ── voice branch ──────────────────────────────────────────────────────────
def test_voice_success_returns_transcript_and_metadata(monkeypatch):
    out = FakeOut()
    service = FakeSpeechService()
    result = run_voice(monkeypatch, out, voice_message(duration=3), service)

    assert result is not None
    text, metadata = result
    assert text == "I have a fever"
    assert metadata == {"input_mode": "voice", "stt_avg_logprob": -0.1,
                        "stt_language": "en", "voice_duration": 3}
    # typing indicator, download, echo
    assert out.actions == ["typing"]
    assert out.downloads == ["AwAC_fake"]
    assert out.texts == [(1, "I heard: I have a fever")]
    # the audio bytes reached the service in the "audio" multipart field, untouched
    filename, content_type, data = service.received["audio"]
    assert data == b"OggS fake opus bytes"
    assert content_type == "audio/ogg"
    assert service.received["language"][2] == b"en"


def test_audio_file_is_handled_like_a_voice_note(monkeypatch):
    out = FakeOut()
    service = FakeSpeechService(body={"text": "Doctor Nida", "language": "en",
                                      "avg_logprob": -0.2, "processing_ms": 500})
    result = run_voice(monkeypatch, out, voice_message(duration=2, kind="audio"), service)
    # clean_transcript turns the spoken "Doctor Nida" into the NLU's "Dr. Nida"
    assert result[0] == "Dr. Nida"
    assert out.texts == [(1, "I heard: Dr. Nida")]


def test_no_speech_422_gives_friendly_text_and_no_rasa_call(monkeypatch):
    out = FakeOut()
    service = FakeSpeechService(status=422, body={"error": "no_speech", "text": ""})
    result = run_voice(monkeypatch, out, voice_message(), service)
    assert result is None
    assert out.texts == [(1, tf.VOICE_FAILED_TEXT)]


def test_speech_service_down_never_raises(monkeypatch):
    out = FakeOut()
    result = run_voice(monkeypatch, out, voice_message(), url=f"http://127.0.0.1:{free_port()}")
    assert result is None
    assert out.texts == [(1, tf.VOICE_FAILED_TEXT)]


def test_service_error_500_gives_friendly_text(monkeypatch):
    out = FakeOut()
    service = FakeSpeechService(status=500, body={"error": "boom"})
    result = run_voice(monkeypatch, out, voice_message(), service)
    assert result is None
    assert out.texts == [(1, tf.VOICE_FAILED_TEXT)]


def test_too_long_voice_rejected_before_download(monkeypatch):
    out = FakeOut()
    service = FakeSpeechService()
    result = run_voice(monkeypatch, out, voice_message(duration=61), service)
    assert result is None
    assert out.texts == [(1, tf.VOICE_TOO_LONG_TEXT)]
    assert out.downloads == []
    assert service.received is None


def test_download_failure_gives_friendly_text(monkeypatch):
    out = FakeOut(download_error=RuntimeError("Telegram said no"))
    service = FakeSpeechService()
    result = run_voice(monkeypatch, out, voice_message(), service)
    assert result is None
    assert out.texts == [(1, tf.VOICE_FAILED_TEXT)]
    assert service.received is None


def test_failed_fallback_send_is_swallowed(monkeypatch):
    class BrokenOut(FakeOut):
        async def send_text_message(self, recipient_id, text, **kwargs):
            raise RuntimeError("Chat not found")

    out = BrokenOut()
    result = run_voice(monkeypatch, out, voice_message(), url=f"http://127.0.0.1:{free_port()}")
    assert result is None  # no exception escaped


# ── message classification ────────────────────────────────────────────────
def test_is_voice_classification():
    assert tf.TelegramInputFixed._is_voice(voice_message()) is True
    assert tf.TelegramInputFixed._is_voice(voice_message(kind="audio")) is True
    assert tf.TelegramInputFixed._is_voice(text_message()) is False
    assert tf.TelegramInputFixed._is_voice(None) is False
    # text messages still take the text path
    assert tf.TelegramInputFixed._is_user_message(text_message()) is True
    assert tf.TelegramInputFixed._is_user_message(voice_message()) is False


# ── update_id deduplication ───────────────────────────────────────────────
def test_duplicate_update_ids_are_detected_and_bounded():
    c = connector()
    assert c._is_duplicate_update(100) is False
    assert c._is_duplicate_update(100) is True
    assert c._is_duplicate_update(101) is False
    assert c._is_duplicate_update(None) is False
    for i in range(1000, 1000 + tf.SEEN_UPDATE_IDS):
        c._is_duplicate_update(i)
    # 100 and 101 fell out of the window; recent ones are still known
    assert c._is_duplicate_update(100) is False
    assert c._is_duplicate_update(1000 + tf.SEEN_UPDATE_IDS - 1) is True
    assert len(c._seen_update_set) == tf.SEEN_UPDATE_IDS


# ── actions helpers ───────────────────────────────────────────────────────
class FakeTracker:
    def __init__(self, metadata):
        self.latest_message = {"text": "hi", "intent": {"name": "greet"}, "metadata": metadata}


def test_input_mode_and_is_voice_from_metadata():
    assert input_mode(FakeTracker({"input_mode": "voice"})) == "voice"
    assert is_voice(FakeTracker({"input_mode": "voice"})) is True
    assert input_mode(FakeTracker({"input_mode": "button"})) == "button"
    assert input_mode(FakeTracker({"input_mode": "text"})) == "text"
    assert input_mode(FakeTracker({})) == "text"
    assert input_mode(FakeTracker(None)) == "text"
    assert input_mode(FakeTracker({"input_mode": "weird"})) == "text"
    assert is_voice(FakeTracker({})) is False


# ── voice replies (Prompt 4): text first, then ONE voice note ─────────────
class OrderedOut(FakeOut):
    """Records send_response / send_voice calls in order."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls = []

    async def send_response(self, recipient_id, message):
        self.calls.append(("response", dict(message)))

    async def send_voice(self, chat_id, voice, **kwargs):
        data = voice.file.read() if hasattr(voice, "file") else voice
        self.calls.append(("voice", data))


class FakeTTSService(FakeSpeechService):
    def __init__(self, status=200, audio=b"OggS fake voice", delay=0.0):
        super().__init__()
        self.tts_status = status
        self.audio = audio
        self.delay = delay
        self.tts_requests = []

    async def tts(self, request):
        self.tts_requests.append(await request.json())
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.tts_status != 200:
            return web.json_response({"error": "tts_failed"}, status=self.tts_status)
        return web.Response(body=self.audio, content_type="audio/ogg")

    async def start(self):
        app = web.Application()
        app.router.add_post("/stt", self.stt)
        app.router.add_post("/tts", self.tts)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", self.port).start()
        return f"http://127.0.0.1:{self.port}"


URGENT = "URGENT: this sounds serious. Please go to the nearest emergency room."
DOCTOR_MSG = {"text": "Which doctor would you prefer? Tap one below or type a name.",
              "buttons": [{"title": "Dr. Hassan", "payload": "Dr. Hassan"},
                          {"title": "Dr. Nida", "payload": "Dr. Nida"}],
              "button_type": "vertical"}


async def fake_rasa(message):
    """Stands in for Rasa: writes two replies to the message's output channel."""
    out = message.output_channel
    assert out.name() == "telegram"          # channel-specific responses still apply
    await out.send_response(message.sender_id, {"text": URGENT})
    await out.send_response(message.sender_id, dict(DOCTOR_MSG))


def run_turn(monkeypatch, out, service=None, url=None, text="I have chest pain"):
    async def go():
        base = url
        if service is not None:
            base = await service.start()
        monkeypatch.setattr(tf, "SPEECH_SERVICE_URL", base)
        try:
            await connector()._run_voice_turn(fake_rasa, out, text, 1, {"input_mode": "voice"})
        finally:
            if service is not None:
                await service.stop()
    asyncio.run(go())


def test_voice_turn_sends_text_first_then_one_voice_note(monkeypatch):
    out = OrderedOut()
    service = FakeTTSService()
    run_turn(monkeypatch, out, service)

    kinds = [c[0] for c in out.calls]
    assert kinds == ["response", "response", "voice"]
    # text replies are replayed unchanged, button_type included
    assert out.calls[0][1] == {"text": URGENT}
    assert out.calls[1][1]["buttons"] == DOCTOR_MSG["buttons"]
    assert out.calls[1][1]["button_type"] == "vertical"
    # one voice note with the TTS bytes
    assert out.calls[2][1] == b"OggS fake voice"
    assert out.actions == ["record_voice"]
    # the spoken text was built with to_speech_text (buttons -> spoken list, no "Tap")
    spoken = service.tts_requests[0]
    assert spoken["format"] == "ogg_opus"
    assert "You can say: Doctor Hassan, or Doctor Nida." in spoken["text"]
    assert "Tap" not in spoken["text"]
    assert spoken["text"].startswith("URGENT")


def test_tts_failure_skips_voice_note_but_text_went_out(monkeypatch):
    out = OrderedOut()
    run_turn(monkeypatch, out, FakeTTSService(status=500))
    assert [c[0] for c in out.calls] == ["response", "response"]


def test_tts_service_down_skips_voice_note(monkeypatch):
    out = OrderedOut()
    run_turn(monkeypatch, out, url=f"http://127.0.0.1:{free_port()}")
    assert [c[0] for c in out.calls] == ["response", "response"]
    assert out.calls[0][1] == {"text": URGENT}   # urgent text always delivered


def test_slow_tts_is_skipped_after_timeout(monkeypatch):
    monkeypatch.setattr(tf, "TTS_TIMEOUT", 0.3)
    out = OrderedOut()
    run_turn(monkeypatch, out, FakeTTSService(delay=1.0))
    assert [c[0] for c in out.calls] == ["response", "response"]


def test_voice_upload_failure_is_swallowed(monkeypatch):
    class NoVoiceOut(OrderedOut):
        async def send_voice(self, chat_id, voice, **kwargs):
            raise RuntimeError("Chat not found")

    out = NoVoiceOut()
    run_turn(monkeypatch, out, FakeTTSService())       # must not raise
    assert [c[0] for c in out.calls] == ["response", "response"]


def test_buffered_channel_keeps_messages_and_name():
    buf = tf.BufferedTelegramOutput()
    asyncio.run(buf.send_response(1, {"text": "hi", "buttons": [], "button_type": "vertical"}))
    assert buf.name() == "telegram"
    assert buf.messages == [{"text": "hi", "buttons": [], "button_type": "vertical"}]


def test_voice_replies_flag_parsing(monkeypatch):
    import importlib
    monkeypatch.setenv("VOICE_REPLIES", "false")
    mod = importlib.reload(tf)
    try:
        assert mod.VOICE_REPLIES_ENABLED is False
    finally:
        monkeypatch.delenv("VOICE_REPLIES", raising=False)
        importlib.reload(tf)
    assert tf.VOICE_REPLIES_ENABLED is True


# ── old buttons removed after a tap (Prompt 7, fix 3) ─────────────────────
def test_remove_buttons_calls_edit_message_reply_markup_once():
    class EditOut(FakeOut):
        def __init__(self):
            super().__init__()
            self.edits = []

        async def edit_message_reply_markup(self, chat_id=None, message_id=None, reply_markup=None, **kw):
            self.edits.append((chat_id, message_id, reply_markup))

    out = EditOut()
    asyncio.run(tf.TelegramInputFixed._remove_buttons(out, 1, 42))
    assert out.edits == [(1, 42, None)]
    asyncio.run(tf.TelegramInputFixed._remove_buttons(out, None, 42))   # nothing to edit
    assert len(out.edits) == 1


def test_remove_buttons_failure_is_swallowed():
    class BrokenEdit(FakeOut):
        async def edit_message_reply_markup(self, **kw):
            raise RuntimeError("message is not modified")

    asyncio.run(tf.TelegramInputFixed._remove_buttons(BrokenEdit(), 1, 42))   # must not raise


# ── stale voice replies are dropped (2026-11-24) ──────────────────────────
def test_tts_starts_before_texts_are_sent(monkeypatch):
    """Speech synthesis runs while the texts go out, not after."""
    service = FakeTTSService()

    class SlowTextOut(OrderedOut):
        async def send_response(self, recipient_id, message):
            await asyncio.sleep(0.2)
            # by the time the first text is out, the TTS request has arrived
            self.calls.append(("response", dict(message), len(service.tts_requests)))

    out = SlowTextOut()
    run_turn(monkeypatch, out, service)
    assert [c[0] for c in out.calls] == ["response", "response", "voice"]
    assert out.calls[0][2] == 1


def test_new_message_drops_pending_voice_note(monkeypatch):
    out = OrderedOut()
    service = FakeTTSService(delay=0.5)
    conn = connector()

    async def go():
        monkeypatch.setattr(tf, "SPEECH_SERVICE_URL", await service.start())
        try:
            turn = asyncio.ensure_future(
                conn._run_voice_turn(fake_rasa, out, "hi", 7, {"input_mode": "voice"}))
            await asyncio.sleep(0.2)              # texts sent, TTS still busy
            assert 7 in conn._pending_voice
            conn._drop_stale_voice(8)             # another chat: no effect
            conn._drop_stale_voice(7)             # the user answered already
            await turn
        finally:
            await service.stop()

    asyncio.run(go())
    assert [c[0] for c in out.calls] == ["response", "response"]   # no stale voice note
    assert conn._pending_voice == {}


def test_pending_voice_is_cleared_after_normal_turn(monkeypatch):
    out = OrderedOut()
    conn = connector()

    async def go():
        service = FakeTTSService()
        monkeypatch.setattr(tf, "SPEECH_SERVICE_URL", await service.start())
        try:
            await conn._run_voice_turn(fake_rasa, out, "hi", 7, {"input_mode": "voice"})
        finally:
            await service.stop()

    asyncio.run(go())
    assert [c[0] for c in out.calls] == ["response", "response", "voice"]
    assert conn._pending_voice == {}
    conn._drop_stale_voice(7)                     # nothing pending: no error


def test_chat_id_of_message_and_button_tap():
    from types import SimpleNamespace as NS
    chat = NS(id=55)
    assert tf.TelegramInputFixed._chat_id_of(NS(message=NS(chat=chat))) == 55
    assert tf.TelegramInputFixed._chat_id_of(
        NS(message=None, edited_message=None, callback_query=NS(message=NS(chat=chat)))) == 55
    assert tf.TelegramInputFixed._chat_id_of(NS(message=None)) is None
