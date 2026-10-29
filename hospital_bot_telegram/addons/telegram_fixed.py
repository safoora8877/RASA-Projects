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

Use in credentials.yml as `addons.telegram_fixed.TelegramInputFixed:` and run
Rasa from the project root so the `addons` package is importable.
"""

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Dict, Optional, Text

from aiogram.types import Update
from aiogram.utils.exceptions import NetworkError, TelegramAPIError
from sanic import Blueprint, response
from sanic.request import Request
from sanic.response import HTTPResponse

from rasa.core.channels.channel import UserMessage
from rasa.core.channels.telegram import TelegramInput, TelegramOutput
from rasa.shared.constants import INTENT_MESSAGE_PREFIX
from rasa.shared.core.constants import USER_INTENT_RESTART
from rasa.shared.exceptions import RasaException

logger = logging.getLogger(__name__)

# Errors worth retrying: aiogram wraps every aiohttp.ClientError (connection
# refused/reset, DNS, "semaphore timeout") in NetworkError; an aiohttp request
# timeout surfaces as asyncio.TimeoutError.
RETRYABLE_ERRORS = (NetworkError, asyncio.TimeoutError)

WEBHOOK_RETRIES = 3        # extra attempts after the first one, at startup
WEBHOOK_RETRY_DELAY = 3.0  # seconds between startup attempts
SEND_RETRIES = 2           # extra attempts after the first one, per reply
SEND_RETRY_DELAY = 1.0     # seconds between reply attempts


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
                credentials = await out_channel.get_me()
                if not credentials.username == self.verify:
                    logger.debug("Invalid access token, check it matches Telegram")
                    return response.text("failed")

                if self._is_button(update):
                    msg = update.callback_query.message
                    text = update.callback_query.data
                    await self._answer_button_tap(out_channel, update.callback_query.id)
                elif self._is_edited_message(update):
                    msg = update.edited_message
                    text = update.edited_message.text
                else:
                    msg = update.message
                    if self._is_user_message(msg):
                        text = msg.text.replace("/bot", "")
                    elif self._is_location(msg):
                        text = '{{"lng":{0}, "lat":{1}}}'.format(
                            msg.location.longitude, msg.location.latitude
                        )
                    else:
                        return response.text("success")
                sender_id = msg.chat.id
                metadata = self.get_metadata(request)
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
