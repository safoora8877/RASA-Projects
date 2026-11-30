"""Telegram input channel that fixes "RuntimeError: Event loop is closed".

Rasa 3.6's TelegramInput creates one TelegramOutput (an aiogram Bot) in
blueprint() at startup and registers the webhook with asyncio.run(). That
asyncio.run() loop is closed straight afterwards, but the Bot's aiohttp
session stays bound to it, so every later request fails at
`await out_channel.get_me()`.

This channel creates a fresh TelegramOutput inside each request handler, so
its aiohttp session lives on Sanic's running loop, and closes that session
when the request is done. The handler logic is copied from
rasa/core/channels/telegram.py (Rasa 3.6.21, aiogram 2.15).

Startup webhook registration uses drop_pending_updates=True, so Telegram
discards messages queued while Rasa was down.

Network retries (for flaky connections to api.telegram.org):
- Startup webhook registration: 1 attempt + 3 retries. If all fail with a
  timeout/connection error, a WARNING is logged and the server still starts
  (with a static ngrok domain the webhook is usually already registered).
- Replies (every Telegram `send*` API call): 1 attempt + 2 retries on a
  timeout/connection error, then the error is logged and raised as before.

Voice notes (voice phase): a Telegram voice note or audio file is downloaded in
memory with the per-request bot, sent to the local speech service
(SPEECH_SERVICE_URL, default http://127.0.0.1:5070) for transcription, echoed
back as "I heard: ..." and then handled exactly like typed text, with
UserMessage metadata {"input_mode": "voice", ...}. Typed messages carry
{"input_mode": "text"} and button taps {"input_mode": "button"}. If the
speech service is down or hears nothing, the user gets a short text reply and
Rasa is not called. Updates are deduplicated by update_id (Telegram re-sends
an update when the webhook answers slowly, and voice handling is slower).

Use in credentials.yml as `addons.telegram_fixed.TelegramInputFixed:` and run
Rasa from the project root so the `addons` package is importable.
"""

import asyncio
import json
import logging
import os
from collections import deque
from typing import Any, Awaitable, Callable, Dict, Optional, Text, Tuple

import io

import aiohttp
from aiogram.types import InputFile, Message, Update
from aiogram.utils.exceptions import NetworkError, TelegramAPIError
from sanic import Blueprint, response
from sanic.request import Request
from sanic.response import HTTPResponse

from rasa.core.channels.channel import OutputChannel, UserMessage
from rasa.core.channels.telegram import TelegramInput, TelegramOutput
from rasa.shared.constants import INTENT_MESSAGE_PREFIX
from rasa.shared.core.constants import USER_INTENT_RESTART
from rasa.shared.exceptions import RasaException

from addons.speech_text import clean_transcript, to_speech_text

logger = logging.getLogger(__name__)

# Errors worth retrying: aiogram wraps every aiohttp.ClientError (connection
# refused/reset, DNS, "semaphore timeout") in NetworkError; an aiohttp request
# timeout surfaces as asyncio.TimeoutError.
RETRYABLE_ERRORS = (NetworkError, asyncio.TimeoutError)

WEBHOOK_RETRIES = 3        # extra attempts after the first one, at startup
WEBHOOK_RETRY_DELAY = 3.0  # seconds between startup attempts
SEND_RETRIES = 2           # extra attempts after the first one, per reply
SEND_RETRY_DELAY = 1.0     # seconds between reply attempts

# Voice notes. 127.0.0.1 rather than localhost: on Windows, localhost is tried
# over IPv6 first and costs about 2 s per request (measured on the development machine).
SPEECH_SERVICE_URL = os.environ.get("SPEECH_SERVICE_URL", "http://127.0.0.1:5070")
STT_TIMEOUT = 20.0          # seconds for the speech service to answer
VOICE_DOWNLOAD_TIMEOUT = 20  # seconds to fetch the voice file from Telegram
MAX_VOICE_SECONDS = 60       # same limit as the speech service
SEEN_UPDATE_IDS = 200        # how many recent update_ids to remember

# Voice replies: after a voice note, the turn's replies are also sent as ONE
# voice note (OGG/Opus from the speech service /tts). VOICE_REPLIES=false
# turns this off. TTS slower than TTS_TIMEOUT is skipped (text already went).
VOICE_REPLIES_ENABLED = os.environ.get("VOICE_REPLIES", "true").strip().lower() != "false"
TTS_TIMEOUT = 8.0

VOICE_TOO_LONG_TEXT = (
    "That voice message is longer than 60 seconds. Please send a shorter one "
    "or type your message."
)
VOICE_FAILED_TEXT = (
    "Sorry, I couldn't understand that voice message. Please try again or "
    "type your message."
)


def _describe(error: BaseException) -> Text:
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


class TelegramOutputRetry(TelegramOutput):
    """TelegramOutput that retries sends on timeout/connection errors.

    Every send_* helper (send_message, send_photo, ...) goes through aiogram's
    Bot.request(), so retrying there covers all replies. Only Telegram API
    methods starting with "send" are retried; get_me, set_webhook etc. behave
    as before. Requests that upload files are not retried, because file
    streams may already be consumed. name() is still "telegram".
    """

    async def request(
        self,
        method: Text,
        data: Optional[Dict] = None,
        files: Optional[Dict] = None,
        **kwargs: Any,
    ) -> Any:
        if not method.startswith("send") or files:
            return await super().request(method, data, files, **kwargs)

        attempts = 1 + SEND_RETRIES
        for attempt in range(1, attempts + 1):
            try:
                return await super().request(method, data, files, **kwargs)
            except RETRYABLE_ERRORS as error:
                if attempt == attempts:
                    logger.error(
                        f"Telegram {method} failed after {attempts} attempts "
                        f"(network error, giving up): {_describe(error)}"
                    )
                    raise
                logger.warning(
                    f"Telegram {method} attempt {attempt}/{attempts} failed "
                    f"({_describe(error)}); retrying in {SEND_RETRY_DELAY:g}s."
                )
                await asyncio.sleep(SEND_RETRY_DELAY)


class BufferedTelegramOutput(OutputChannel):
    """Collects a turn's bot messages instead of sending them.

    Used for voice turns: Rasa writes its replies here, then replay() sends
    them through the real Telegram channel in order, and the whole turn is
    turned into one voice note afterwards. name() stays "telegram" so the
    domain's `channel: telegram` response variants are still chosen. The
    raw message dicts are kept (button_type and other kwargs included), so
    replay() hands them to the real channel's send_response() unchanged.
    """

    @classmethod
    def name(cls) -> Text:
        return "telegram"

    def __init__(self) -> None:
        self.messages: list = []

    async def send_response(self, recipient_id: Text, message: Dict[Text, Any]) -> None:
        self.messages.append(dict(message))

    async def replay(self, real: OutputChannel, recipient_id: Text) -> None:
        for message in self.messages:
            await real.send_response(recipient_id, dict(message))


async def _close_bot_session(bot: TelegramOutput) -> None:
    """Closes the bot's aiohttp session if one was opened.

    Uses the private `_session` attribute on purpose: aiogram 2.15's
    `Bot.close()` is deprecated and its `session` property would open a new
    session just to close it.
    """
    session = getattr(bot, "_session", None)
    if session is not None and not session.closed:
        await session.close()


class TelegramInputFixed(TelegramInput):
    """Telegram input channel with a per-request output channel."""

    @classmethod
    def name(cls) -> Text:
        # Same name as the stock channel: keeps the webhook path at
        # /webhooks/telegram/webhook and input_channel == "telegram" for the
        # actions' is_telegram() check.
        return "telegram"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Recent update_ids, newest last. The deque bounds the memory, the set
        # makes the lookup O(1).
        self._seen_update_ids: deque = deque(maxlen=SEEN_UPDATE_IDS)
        self._seen_update_set: set = set()
        # chat id -> Event of the voice reply still being prepared for that
        # chat. Setting the Event drops that voice note (see _send_voice_reply).
        self._pending_voice: Dict[Any, asyncio.Event] = {}

    @staticmethod
    def _chat_id_of(update: Update) -> Any:
        """Chat id of a message, edited message or button tap, else None."""
        for msg in (
            getattr(update, "message", None),
            getattr(update, "edited_message", None),
            getattr(getattr(update, "callback_query", None), "message", None),
        ):
            chat = getattr(msg, "chat", None)
            if chat is not None and getattr(chat, "id", None) is not None:
                return chat.id
        return None

    def _drop_stale_voice(self, chat_id: Any) -> None:
        """The user sent something new: a voice reply still being prepared
        for an earlier question would arrive after their answer and confuse
        the conversation, so it is not sent."""
        pending = self._pending_voice.get(chat_id)
        if pending is not None and not pending.is_set():
            pending.set()

    def _is_duplicate_update(self, update_id: Optional[int]) -> bool:
        """Remembers update_id and tells whether it was seen before.

        Telegram re-delivers an update when the webhook doesn't answer fast
        enough; with voice notes (download + transcription) that happens more
        often than with text. A repeat is answered "success" without being
        processed again.
        """
        if update_id is None:
            return False
        if update_id in self._seen_update_set:
            return True
        if len(self._seen_update_ids) == self._seen_update_ids.maxlen:
            self._seen_update_set.discard(self._seen_update_ids[0])
        self._seen_update_ids.append(update_id)
        self._seen_update_set.add(update_id)
        return False

    @staticmethod
    def _is_voice(message: Optional[Message]) -> bool:
        """True for a voice note or an audio file without a text caption body."""
        return (
            message is not None
            and message.text is None
            and (message.voice is not None or message.audio is not None)
        )

    @staticmethod
    async def _safe_send_text(
        out_channel: TelegramOutput, sender_id: Any, text: Text
    ) -> None:
        """Sends a plain text reply; logs instead of raising if it fails."""
        try:
            await out_channel.send_text_message(sender_id, text)
        except Exception as error:  # noqa: BLE001 - the fallback must never crash the handler
            logger.warning(f"Could not send voice fallback text: {_describe(error)}")

    async def _voice_to_text(
        self, out_channel: TelegramOutput, msg: Message, sender_id: Any
    ) -> Optional[Tuple[Text, Dict[Text, Any]]]:
        """Downloads a voice note, transcribes it, echoes the transcript.

        Returns (transcript, metadata) on success. Returns None when the
        message was rejected or could not be transcribed; the user has then
        already been told so in text, and Rasa must not be called. Nothing is
        written to disk and nothing can raise out of here.
        """
        media = msg.voice or msg.audio
        duration = getattr(media, "duration", None) or 0
        if duration > MAX_VOICE_SECONDS:
            logger.info(f"Voice message of {duration}s rejected (limit {MAX_VOICE_SECONDS}s).")
            await self._safe_send_text(out_channel, sender_id, VOICE_TOO_LONG_TEXT)
            return None

        try:
            await asyncio.wait_for(
                out_channel.send_chat_action(sender_id, "typing"), timeout=3
            )
        except Exception as error:  # noqa: BLE001 - cosmetic
            logger.debug(f"Could not send typing action: {_describe(error)}")

        try:
            audio = await out_channel.download_file_by_id(
                media.file_id, timeout=VOICE_DOWNLOAD_TIMEOUT
            )
            audio_bytes = audio.getvalue() if hasattr(audio, "getvalue") else audio.read()
        except Exception as error:  # noqa: BLE001
            logger.warning(f"Could not download Telegram voice file: {_describe(error)}")
            await self._safe_send_text(out_channel, sender_id, VOICE_FAILED_TEXT)
            return None

        result = await self._transcribe(audio_bytes, getattr(media, "mime_type", None))
        if not result or not result.get("text"):
            await self._safe_send_text(out_channel, sender_id, VOICE_FAILED_TEXT)
            return None

        transcript = clean_transcript(result["text"])
        if not transcript:
            await self._safe_send_text(out_channel, sender_id, VOICE_FAILED_TEXT)
            return None
        logger.info(
            f"Voice note transcribed: {duration}s audio, "
            f"{result.get('processing_ms')} ms, {len(transcript.split())} words."
        )
        await self._safe_send_text(out_channel, sender_id, f"I heard: {transcript}")
        metadata = {
            "input_mode": "voice",
            "stt_avg_logprob": result.get("avg_logprob"),
            "stt_language": result.get("language"),
            "voice_duration": duration,
        }
        return transcript, metadata

    async def _run_voice_turn(
        self,
        on_new_message: Callable[[UserMessage], Awaitable[Any]],
        out_channel: TelegramOutput,
        text: Text,
        sender_id: Any,
        metadata: Dict[Text, Any],
    ) -> None:
        """Voice turn: collect Rasa's replies, send them as text (buttons
        unchanged), then send ONE voice note with the spoken version.

        Text always goes first, so an urgent triage message is delivered even
        if text-to-speech fails or is slow. Speech synthesis starts before the
        texts are sent, so the voice note follows them as soon as possible.
        If the user sends anything else before the voice note is ready, the
        voice note is dropped (it would answer an old question). Errors in
        the text replies propagate like before (handled by the caller); the
        voice note is best effort and never raises.
        """
        buffer = BufferedTelegramOutput()
        await on_new_message(
            UserMessage(
                text, buffer, sender_id, input_channel=self.name(), metadata=metadata
            )
        )
        stale = asyncio.Event()
        self._pending_voice[sender_id] = stale
        try:
            audio_task = self._start_speech(buffer.messages)
            try:
                await buffer.replay(out_channel, sender_id)
            except BaseException:
                if audio_task is not None:
                    audio_task.cancel()
                raise
            await self._send_voice_reply(out_channel, sender_id, audio_task, stale)
        finally:
            if self._pending_voice.get(sender_id) is stale:
                del self._pending_voice[sender_id]

    def _start_speech(self, messages: list) -> Optional["asyncio.Task"]:
        """Starts text-to-speech for the turn's messages in the background.
        None when there is nothing to say."""
        try:
            spoken = to_speech_text(messages)
        except Exception as error:  # noqa: BLE001
            logger.warning(f"Could not build spoken text: {_describe(error)}")
            return None
        if not spoken:
            return None
        return asyncio.ensure_future(self._text_to_speech(spoken))

    async def _send_voice_reply(
        self,
        out_channel: TelegramOutput,
        sender_id: Any,
        audio_task: Optional["asyncio.Task"],
        stale: Optional[asyncio.Event] = None,
    ) -> bool:
        """Sends the voice note made by audio_task (OGG/Opus bytes or None).
        Returns True if sent. Skips silently (WARNING in the log) on TTS
        failure, a TTS slower than TTS_TIMEOUT, or a Telegram upload error,
        and drops the note (INFO) when `stale` is set before it is ready."""
        if audio_task is None:
            return False
        try:
            await asyncio.wait_for(
                out_channel.send_chat_action(sender_id, "record_voice"), timeout=3
            )
        except Exception as error:  # noqa: BLE001 - cosmetic
            logger.debug(f"Could not send record_voice action: {_describe(error)}")

        if stale is not None:
            stale_wait = asyncio.ensure_future(stale.wait())
            await asyncio.wait({audio_task, stale_wait}, return_when=asyncio.FIRST_COMPLETED)
            stale_wait.cancel()
            if stale.is_set():
                audio_task.cancel()
                logger.info("Voice reply dropped: the user already sent a new message.")
                return False
        try:
            audio = await audio_task
        except Exception as error:  # noqa: BLE001 - _text_to_speech never raises; belt and braces
            logger.warning(f"Text-to-speech failed: {_describe(error)}")
            return False
        if audio is None:
            return False
        try:
            voice = InputFile(io.BytesIO(audio), filename="reply.ogg")
            await out_channel.send_voice(sender_id, voice)
            logger.info(f"Voice reply sent ({len(audio)} bytes).")
            return True
        except Exception as error:  # noqa: BLE001 - text already went out
            logger.warning(f"Could not send the voice reply: {_describe(error)}")
            return False

    @staticmethod
    async def _text_to_speech(text: Text) -> Optional[bytes]:
        """OGG/Opus bytes from the speech service, or None (logged) on any
        failure or when it takes longer than TTS_TIMEOUT."""
        url = SPEECH_SERVICE_URL.rstrip("/") + "/tts"
        try:
            timeout = aiohttp.ClientTimeout(total=TTS_TIMEOUT)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    url, json={"text": text, "format": "ogg_opus"}
                ) as resp:
                    if resp.status != 200:
                        body = await resp.text()
                        logger.warning(f"TTS returned {resp.status}: {body[:200]}")
                        return None
                    audio = await resp.read()
                    if not audio:
                        logger.warning("TTS returned an empty body.")
                        return None
                    return audio
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            logger.warning(f"TTS unavailable or too slow at {url}: {_describe(error)}")
            return None
        except Exception as error:  # noqa: BLE001
            logger.warning(f"TTS failed: {_describe(error)}")
            return None

    @staticmethod
    async def _transcribe(
        audio_bytes: bytes, mime_type: Optional[Text]
    ) -> Optional[Dict[Text, Any]]:
        """POSTs the audio to the speech service. None on any failure."""
        form = aiohttp.FormData()
        form.add_field(
            "audio",
            audio_bytes,
            filename="voice.ogg",
            content_type=mime_type or "audio/ogg",
        )
        form.add_field("language", "en")
        url = SPEECH_SERVICE_URL.rstrip("/") + "/stt"
        try:
            timeout = aiohttp.ClientTimeout(total=STT_TIMEOUT)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, data=form) as resp:
                    body = await resp.json(content_type=None)
                    if resp.status == 200:
                        return body
                    logger.info(
                        f"Speech service returned {resp.status}: "
                        f"{body.get('error') if isinstance(body, dict) else body}"
                    )
                    return None
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
            logger.warning(
                f"Speech service unavailable at {url}: {_describe(error)}"
            )
            return None
        except Exception as error:  # noqa: BLE001 - never crash the webhook handler
            logger.warning(f"Speech-to-text failed: {_describe(error)}")
            return None

    def _new_output_channel(self) -> TelegramOutput:
        """Creates a Bot bound to the event loop that is running now."""
        return TelegramOutputRetry(self.access_token)

    def _register_webhook(self) -> None:
        """Registers the webhook once at startup, like the stock channel.

        The temporary Bot's session is closed inside the same asyncio.run()
        loop, so nothing is left bound to a closed loop.

        Timeouts/connection errors are retried WEBHOOK_RETRIES times. If they
        all fail, a WARNING is logged and startup continues. Any other
        Telegram error (e.g. invalid token) still stops startup, as before.
        """

        async def _set() -> bool:
            bot = self._new_output_channel()
            attempts = 1 + WEBHOOK_RETRIES
            try:
                for attempt in range(1, attempts + 1):
                    try:
                        # drop_pending_updates: Telegram discards messages queued
                        # while Rasa was down, so old messages aren't replayed.
                        await bot.set_webhook(
                            url=self.webhook_url, drop_pending_updates=True
                        )
                        if attempt > 1:
                            logger.info(
                                f"Telegram webhook set on attempt {attempt}/{attempts}."
                            )
                        return True
                    except RETRYABLE_ERRORS as error:
                        if attempt == attempts:
                            logger.warning(
                                f"Could not set the Telegram webhook after "
                                f"{attempts} attempts ({_describe(error)}). "
                                f"Starting the server anyway: a webhook already "
                                f"registered for {self.webhook_url} keeps working. "
                                f"If messages don't arrive, restart Rasa once the "
                                f"network is stable, or open "
                                f"/webhooks/telegram/set_webhook on this server."
                            )
                            return False
                        logger.warning(
                            f"Setting the Telegram webhook failed on attempt "
                            f"{attempt}/{attempts} ({_describe(error)}); "
                            f"retrying in {WEBHOOK_RETRY_DELAY:g}s."
                        )
                        await asyncio.sleep(WEBHOOK_RETRY_DELAY)
                return False
            finally:
                await _close_bot_session(bot)
                # Let the SSL transport finish closing before asyncio.run()
                # closes this loop; otherwise Windows prints a harmless
                # "Exception ignored ... RuntimeError: Event loop is closed".
                await asyncio.sleep(0.25)

        try:
            asyncio.run(_set())
        except TelegramAPIError as error:
            raise RasaException(
                "Failed to set channel webhook: " + str(error)
            ) from error

    @staticmethod
    async def _answer_button_tap(out_channel: TelegramOutput, callback_query_id: Text) -> None:
        """Acknowledges a button tap so Telegram stops the loading spinner.

        The stock connector never does this, so the spinner keeps going
        until the reply arrives; on a slow connection people tap again,
        which sends the same button a second time (seen live 2026-10-29).
        Best effort: one quick attempt, never blocks or breaks the reply.
        """
        try:
            await asyncio.wait_for(
                out_channel.answer_callback_query(callback_query_id), timeout=3
            )
        except Exception as error:  # noqa: BLE001 - cosmetic call, never fatal
            logger.debug(f"Could not answer Telegram button tap: {_describe(error)}")

    @staticmethod
    async def _remove_buttons(out_channel: TelegramOutput, chat_id: Any, message_id: Any) -> None:
        """Removes the inline keyboard from the message whose button was just
        tapped (editMessageReplyMarkup with no markup), so old buttons stop
        being clickable. One attempt, short timeout, never fatal; the actions'
        repeated-tap handling stays as the safety net (fix 2026-11-14)."""
        if chat_id is None or message_id is None:
            return
        try:
            await asyncio.wait_for(
                out_channel.edit_message_reply_markup(
                    chat_id=chat_id, message_id=message_id, reply_markup=None
                ),
                timeout=3,
            )
        except Exception as error:  # noqa: BLE001 - cosmetic, never fatal
            logger.debug(f"Could not remove old Telegram buttons: {_describe(error)}")

    def get_output_channel(self) -> TelegramOutput:
        """Returns a new output channel without touching the webhook."""
        return self._new_output_channel()

    def blueprint(
        self, on_new_message: Callable[[UserMessage], Awaitable[Any]]
    ) -> Blueprint:
        telegram_webhook = Blueprint("telegram_webhook", __name__)
        self._register_webhook()

        @telegram_webhook.route("/", methods=["GET"])
        async def health(_: Request) -> HTTPResponse:
            return response.json({"status": "ok"})

        @telegram_webhook.route("/set_webhook", methods=["GET", "POST"])
        async def set_webhook(_: Request) -> HTTPResponse:
            out_channel = self._new_output_channel()
            try:
                s = await out_channel.set_webhook(self.webhook_url)
            finally:
                await _close_bot_session(out_channel)
            if s:
                logger.info("Webhook Setup Successful")
                return response.text("Webhook setup successful")
            else:
                logger.warning("Webhook Setup Failed")
                return response.text("Invalid webhook")

        @telegram_webhook.route("/webhook", methods=["GET", "POST"])
        async def message(request: Request) -> Any:
            if request.method != "POST":
                # Same as the stock handler: GET returns nothing useful.
                return response.text("")

            out_channel = self._new_output_channel()
            try:
                request_dict = request.json
                if isinstance(request_dict, Text):
                    request_dict = json.loads(request_dict)
                update = Update(**request_dict)
                if self._is_duplicate_update(update.update_id):
                    logger.info(f"Ignoring repeated Telegram update {update.update_id}.")
                    return response.text("success")
                # Anything new from this chat makes a voice reply that is
                # still being prepared out of date.
                self._drop_stale_voice(self._chat_id_of(update))
                credentials = await out_channel.get_me()
                if not credentials.username == self.verify:
                    logger.debug("Invalid access token, check it matches Telegram")
                    return response.text("failed")

                input_mode = "text"
                extra_metadata: Dict[Text, Any] = {}
                if self._is_button(update):
                    msg = update.callback_query.message
                    text = update.callback_query.data
                    input_mode = "button"
                    await self._answer_button_tap(out_channel, update.callback_query.id)
                    await self._remove_buttons(
                        out_channel, getattr(msg.chat, "id", None), getattr(msg, "message_id", None)
                    )
                elif self._is_edited_message(update):
                    msg = update.edited_message
                    text = update.edited_message.text
                else:
                    msg = update.message
                    if self._is_user_message(msg):
                        text = msg.text.replace("/bot", "")
                    elif self._is_voice(msg):
                        voice = await self._voice_to_text(out_channel, msg, msg.chat.id)
                        if voice is None:
                            return response.text("success")
                        text, extra_metadata = voice
                        input_mode = "voice"
                    elif self._is_location(msg):
                        text = '{{"lng":{0}, "lat":{1}}}'.format(
                            msg.location.longitude, msg.location.latitude
                        )
                    else:
                        return response.text("success")
                sender_id = msg.chat.id
                metadata = dict(self.get_metadata(request) or {})
                metadata["input_mode"] = input_mode
                metadata.update(extra_metadata)
                try:
                    if text == (INTENT_MESSAGE_PREFIX + USER_INTENT_RESTART):
                        await on_new_message(
                            UserMessage(
                                text,
                                out_channel,
                                sender_id,
                                input_channel=self.name(),
                                metadata=metadata,
                            )
                        )
                        await on_new_message(
                            UserMessage(
                                "/start",
                                out_channel,
                                sender_id,
                                input_channel=self.name(),
                                metadata=metadata,
                            )
                        )
                    elif input_mode == "voice" and VOICE_REPLIES_ENABLED:
                        await self._run_voice_turn(
                            on_new_message, out_channel, text, sender_id, metadata
                        )
                    else:
                        await on_new_message(
                            UserMessage(
                                text,
                                out_channel,
                                sender_id,
                                input_channel=self.name(),
                                metadata=metadata,
                            )
                        )
                except Exception as e:
                    logger.error(f"Exception when trying to handle message.{e}")
                    logger.debug(e, exc_info=True)
                    if self.debug_mode:
                        raise

                return response.text("success")
            finally:
                await _close_bot_session(out_channel)

        return telegram_webhook
