"""Amazon Alexa custom-skill connector for Rasa 3.6 (voice phase).

Rasa input channel named "alexa", route POST /webhooks/alexa/webhook. The
skill's endpoint is https://<your-ngrok-domain>/webhooks/alexa/webhook (same
ngrok tunnel as Telegram, because every webhook goes to Rasa on 5005).

credentials.yml:
    addons.alexa_connector.AlexaInput:
      skill_id: "amzn1.ask.skill.xxxxxxxx"   # from the developer console
      verify_signature: true                  # Amazon request signature check

Mapping (Alexa -> Rasa):
    LaunchRequest                         -> "/start"
    CatchAllIntent {text}                 -> the spoken text
    BookAppointmentIntent                 -> "/book_appointment"
    CheckAppointmentIntent                -> "/check_appointment"
    CancelAppointmentIntent [{text}]      -> "/cancel_appointment" or "cancel appointment <text>"
    FindDoctorIntent [{text}]             -> "/find_doctor" or "find me a <text>"
    AMAZON.YesIntent / AMAZON.NoIntent    -> "/confirm" / "/deny"
    AMAZON.HelpIntent                     -> "/ask_bot_capabilities"
    AMAZON.FallbackIntent                 -> "/nlu_fallback" (bot's voice fallback)
    AMAZON.StopIntent / AMAZON.CancelIntent -> goodbye, session ends
    SessionEndedRequest                   -> empty 200, nothing sent to Rasa

sender_id is the Alexa userId (stable per Amazon account, so patient_name and
other slots carry over between sessions like on Telegram); the sessionId is
the fallback. Metadata: {"input_mode": "voice", "platform": "alexa"}.

Security (https://developer.amazon.com/en-US/docs/alexa/custom-skills/host-a-custom-skill-as-a-web-service.html):
    - skill_id must match session/context application.applicationId
    - request.timestamp within 150 s of now
    - Signature-256 + SignatureCertChainUrl verification with the
      `cryptography` package already in rasa_env (URL rules, certificate
      dates, SAN echo-api.amazon.com, chain to a trusted root via certifi,
      RSA PKCS1v15/SHA-256 over the raw body). Any failure -> HTTP 400.

Alexa waits at most 8 s for the response, so Rasa + actions must answer
quickly; no text-to-speech is involved (Alexa speaks the text itself).
"""
import asyncio
import base64
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Text, Tuple
from urllib.parse import urlparse

import aiohttp
from sanic import Blueprint, response
from sanic.request import Request
from sanic.response import HTTPResponse

from rasa.core.channels.channel import CollectingOutputChannel, InputChannel, UserMessage

from addons.speech_text import clean_transcript, to_speech_text

logger = logging.getLogger(__name__)

TIMESTAMP_TOLERANCE_SECONDS = 150
CERT_FETCH_TIMEOUT = 5.0
RASA_TURN_TIMEOUT = 6.5          # leave headroom under Alexa's 8 s limit
MAX_OUTPUT_SPEECH_CHARS = 7900   # Alexa limit is 8000

GOODBYE_TEXT = "Goodbye. Take care, and get well soon."
REPROMPT_TEXT = (
    "You can say: book an appointment, check my appointments, cancel an "
    "appointment, or find a doctor."
)
EMPTY_REPLY_TEXT = "Sorry, I have nothing to say to that. " + REPROMPT_TEXT
ERROR_TEXT = (
    "Sorry, the hospital assistant is not responding right now. Please try "
    "again in a moment."
)

# Intent name -> Rasa payload (used when the intent carries no text slot)
INTENT_PAYLOADS = {
    "BookAppointmentIntent": "/book_appointment",
    "CheckAppointmentIntent": "/check_appointment",
    "CancelAppointmentIntent": "/cancel_appointment",
    "FindDoctorIntent": "/find_doctor",
    "AMAZON.YesIntent": "/confirm",
    "AMAZON.NoIntent": "/deny",
    "AMAZON.HelpIntent": "/ask_bot_capabilities",
    "AMAZON.FallbackIntent": "/nlu_fallback",
    "AMAZON.NavigateHomeIntent": "/start",
}
# Intents with a {text} slot: how to rebuild a sentence from the slot value
INTENT_TEXT_TEMPLATES = {
    "CatchAllIntent": "{text}",
    "CancelAppointmentIntent": "cancel appointment {text}",
    "FindDoctorIntent": "find me a {text}",
}
END_SESSION_INTENTS = {"AMAZON.StopIntent", "AMAZON.CancelIntent"}


# ── request verification helpers (pure functions, unit-tested) ───────────
def validate_cert_url(url: Optional[Text]) -> bool:
    """SignatureCertChainUrl rules: https, host s3.amazonaws.com, path starts
    with /echo.api/ (case-sensitive), port 443 if given, after normalising
    dot segments and duplicate slashes."""
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if (parsed.hostname or "").lower() != "s3.amazonaws.com":
        return False
    if parsed.port not in (None, 443):
        return False
    path = re.sub(r"/{2,}", "/", parsed.path)
    segments: List[Text] = []
    for seg in path.split("/"):
        if seg == "..":
            if segments:
                segments.pop()
        elif seg and seg != ".":
            segments.append(seg)
    normalised = "/" + "/".join(segments)
    return normalised.startswith("/echo.api/")


def timestamp_is_fresh(timestamp: Optional[Text], now: Optional[float] = None,
                       tolerance: int = TIMESTAMP_TOLERANCE_SECONDS) -> bool:
    """request.timestamp (ISO 8601, e.g. 2026-11-14T10:00:00Z) within tolerance."""
    if not timestamp:
        return False
    try:
        ts = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    current = now if now is not None else time.time()
    return abs(current - ts.timestamp()) <= tolerance


def application_id(payload: Dict[Text, Any]) -> Optional[Text]:
    session_app = ((payload.get("session") or {}).get("application") or {}).get("applicationId")
    context_app = (((payload.get("context") or {}).get("System") or {}).get("application") or {}).get("applicationId")
    return session_app or context_app


def verify_signature(body: bytes, signature_b64: Optional[Text], cert_chain_pem: bytes,
                     trusted_roots_pem: Optional[bytes] = None,
                     now: Optional[datetime] = None) -> Tuple[bool, Text]:
    """Checks the Amazon signature over the raw body.

    cert_chain_pem: the PEM chain downloaded from SignatureCertChainUrl
    (signing certificate first). trusted_roots_pem: PEM bundle of trusted
    roots (default: certifi's bundle). Returns (ok, reason).
    """
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
    except ImportError as error:  # pragma: no cover - cryptography is in rasa_env
        return False, f"cryptography not available: {error}"

    if not signature_b64:
        return False, "missing Signature-256 header"
    try:
        signature = base64.b64decode(signature_b64, validate=True)
    except (ValueError, TypeError):
        return False, "Signature-256 is not valid base64"
    try:
        chain = x509.load_pem_x509_certificates(cert_chain_pem)
    except ValueError as error:
        return False, f"certificate chain could not be parsed: {error}"
    if not chain:
        return False, "empty certificate chain"
    signing_cert, intermediates = chain[0], chain[1:]

    current = now or datetime.now(timezone.utc)
    not_before = getattr(signing_cert, "not_valid_before_utc", None) or signing_cert.not_valid_before.replace(tzinfo=timezone.utc)
    not_after = getattr(signing_cert, "not_valid_after_utc", None) or signing_cert.not_valid_after.replace(tzinfo=timezone.utc)
    if not (not_before <= current <= not_after):
        return False, "signing certificate is not valid at this time"

    try:
        sans = signing_cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = sans.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        names = []
    if "echo-api.amazon.com" not in names:
        return False, "echo-api.amazon.com missing from the certificate SANs"

    # Chain to a trusted root (cryptography >= 43 verification API).
    try:
        from cryptography.x509.verification import PolicyBuilder, Store

        if trusted_roots_pem is None:
            import certifi

            with open(certifi.where(), "rb") as f:
                trusted_roots_pem = f.read()
        roots = x509.load_pem_x509_certificates(trusted_roots_pem)
        builder = PolicyBuilder().store(Store(roots))
        if now is not None:
            builder = builder.time(now)
        verifier = builder.build_server_verifier(x509.DNSName("echo-api.amazon.com"))
        verifier.verify(signing_cert, intermediates)
    except ImportError:
        logger.warning("cryptography.x509.verification not available: chain to a trusted root NOT checked.")
    except Exception as error:  # noqa: BLE001 - any verification failure rejects
        return False, f"certificate chain not trusted: {type(error).__name__}: {error}"

    try:
        signing_cert.public_key().verify(signature, body, padding.PKCS1v15(), hashes.SHA256())
    except Exception as error:  # noqa: BLE001 - InvalidSignature or key type mismatch
        return False, f"signature does not match the request body ({type(error).__name__})"
    return True, "ok"


# ── Alexa response building ──────────────────────────────────────────────
def build_response(speech: Text, end_session: bool = False, reprompt: Optional[Text] = REPROMPT_TEXT,
                   card_text: Optional[Text] = None) -> Dict[Text, Any]:
    speech = (speech or "").strip() or EMPTY_REPLY_TEXT
    if len(speech) > MAX_OUTPUT_SPEECH_CHARS:
        cut = speech[:MAX_OUTPUT_SPEECH_CHARS]
        speech = cut[: cut.rfind(". ") + 1] if ". " in cut else cut
    body: Dict[Text, Any] = {
        "version": "1.0",
        "response": {
            "outputSpeech": {"type": "PlainText", "text": speech},
            "shouldEndSession": bool(end_session),
        },
    }
    if not end_session and reprompt:
        body["response"]["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": reprompt}}
    if card_text:
        body["response"]["card"] = {"type": "Simple", "title": "City Hospital", "content": card_text[:7000]}
    return body


def rasa_text_for(payload: Dict[Text, Any]) -> Tuple[Optional[Text], bool]:
    """(text to send to Rasa or None, end_session). None text with
    end_session=True means: say goodbye without asking Rasa."""
    request = payload.get("request") or {}
    rtype = request.get("type")
    if rtype == "LaunchRequest":
        return "/start", False
    if rtype == "SessionEndedRequest":
        return None, True
    if rtype != "IntentRequest":
        return None, False
    intent = request.get("intent") or {}
    name = intent.get("name") or ""
    slots = intent.get("slots") or {}
    slot_text = ((slots.get("text") or {}).get("value") or "").strip()

    if name in END_SESSION_INTENTS:
        return "/goodbye", True
    if name in INTENT_TEXT_TEMPLATES and slot_text:
        return clean_transcript(INTENT_TEXT_TEMPLATES[name].format(text=slot_text)), False
    if name in INTENT_PAYLOADS:
        return INTENT_PAYLOADS[name], False
    if name == "CatchAllIntent":
        return "/nlu_fallback", False
    logger.info(f"Unknown Alexa intent {name!r}; treated as fallback.")
    return "/nlu_fallback", False


def card_text_for(messages: List[Dict[Text, Any]]) -> Text:
    lines = []
    for message in messages:
        if message.get("text"):
            lines.append(message["text"])
        for button in message.get("buttons") or []:
            lines.append("- " + str(button.get("title", "")))
    return "\n".join(lines).strip()


class AlexaOutput(CollectingOutputChannel):
    @classmethod
    def name(cls) -> Text:
        return "alexa"


class AlexaInput(InputChannel):
    """Rasa input channel for an Alexa custom skill with its own HTTPS endpoint."""

    @classmethod
    def name(cls) -> Text:
        return "alexa"

    @classmethod
    def from_credentials(cls, credentials: Optional[Dict[Text, Any]]) -> InputChannel:
        credentials = credentials or {}
        return cls(
            skill_id=credentials.get("skill_id"),
            verify_signature=credentials.get("verify_signature", True),
        )

    def __init__(self, skill_id: Optional[Text] = None, verify_signature: Any = True) -> None:
        self.skill_id = (skill_id or "").strip()
        if not self.skill_id or "YOUR" in self.skill_id.upper():
            logger.warning(
                "Alexa connector: skill_id is not set (placeholder). The application id "
                "of incoming requests will NOT be checked. Fill skill_id in credentials.yml."
            )
            self.skill_id = ""
        self.verify_signature = str(verify_signature).strip().lower() not in ("false", "0", "no")
        if not self.verify_signature:
            logger.warning("Alexa connector: signature verification is OFF (verify_signature: false). Dev/test only.")
        self._cert_cache: Dict[Text, Tuple[float, bytes]] = {}

    # ── certificate download (cached) ──
    async def fetch_cert_chain(self, url: Text) -> Optional[bytes]:
        cached = self._cert_cache.get(url)
        if cached and time.time() - cached[0] < 3600:
            return cached[1]
        try:
            timeout = aiohttp.ClientTimeout(total=CERT_FETCH_TIMEOUT)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        logger.warning(f"Alexa certificate download returned {resp.status}")
                        return None
                    pem = await resp.read()
        except (aiohttp.ClientError, asyncio.TimeoutError) as error:
            logger.warning(f"Alexa certificate download failed: {error}")
            return None
        self._cert_cache[url] = (time.time(), pem)
        return pem

    async def check_request(self, body: bytes, headers: Dict[Text, Text], payload: Dict[Text, Any]) -> Tuple[bool, Text]:
        """skill id, timestamp and (optionally) signature. (ok, reason)."""
        app_id = application_id(payload)
        if self.skill_id and app_id != self.skill_id:
            return False, "applicationId does not match skill_id"
        if not timestamp_is_fresh((payload.get("request") or {}).get("timestamp")):
            return False, "request timestamp missing or older than 150 s"
        if not self.verify_signature:
            return True, "signature check disabled"
        cert_url = headers.get("signaturecertchainurl") or headers.get("SignatureCertChainUrl")
        signature = headers.get("signature-256") or headers.get("Signature-256")
        if not validate_cert_url(cert_url):
            return False, "invalid SignatureCertChainUrl"
        pem = await self.fetch_cert_chain(cert_url)
        if pem is None:
            return False, "certificate chain could not be downloaded"
        return verify_signature(body, signature, pem)

    # ── the turn itself (no Sanic objects, unit-tested) ──
    async def handle_envelope(
        self, payload: Dict[Text, Any], on_new_message: Callable[[UserMessage], Awaitable[Any]]
    ) -> Optional[Dict[Text, Any]]:
        """Runs one Alexa request through Rasa. Returns the Alexa response
        body, or None for SessionEndedRequest (empty 200)."""
        request = payload.get("request") or {}
        if request.get("type") == "SessionEndedRequest":
            logger.info(f"Alexa session ended: {request.get('reason')}")
            return None

        text, end_session = rasa_text_for(payload)
        session = payload.get("session") or {}
        sender_id = ((session.get("user") or {}).get("userId")) or session.get("sessionId") or "alexa-unknown"
        metadata = {"input_mode": "voice", "platform": "alexa",
                    "alexa_intent": ((request.get("intent") or {}).get("name")),
                    "locale": request.get("locale")}

        if text is None:
            return build_response(GOODBYE_TEXT if end_session else EMPTY_REPLY_TEXT, end_session)

        collector = AlexaOutput()
        try:
            await asyncio.wait_for(
                on_new_message(UserMessage(text, collector, sender_id, input_channel=self.name(), metadata=metadata)),
                timeout=RASA_TURN_TIMEOUT,
            )
        except asyncio.TimeoutError:
            logger.error("Alexa turn: Rasa took longer than %.1f s; answering with an apology.", RASA_TURN_TIMEOUT)
            return build_response(ERROR_TEXT, False)
        except Exception as error:  # noqa: BLE001
            logger.error(f"Alexa turn failed: {type(error).__name__}: {error}")
            logger.debug(error, exc_info=True)
            return build_response(ERROR_TEXT, False)

        messages = collector.messages
        speech = to_speech_text(messages)
        if end_session:
            speech = speech or GOODBYE_TEXT
        logger.info(
            f"Alexa turn: intent={metadata['alexa_intent']} text={text!r} -> "
            f"{len(messages)} message(s), {len(speech)} chars, end={end_session}"
        )
        return build_response(speech, end_session, card_text=card_text_for(messages) or None)

    # ── Sanic routes ──
    def blueprint(self, on_new_message: Callable[[UserMessage], Awaitable[Any]]) -> Blueprint:
        alexa_webhook = Blueprint("alexa_webhook", __name__)

        @alexa_webhook.route("/", methods=["GET"])
        async def health(_: Request) -> HTTPResponse:
            return response.json({"status": "ok", "skill_id_set": bool(self.skill_id),
                                  "verify_signature": self.verify_signature})

        @alexa_webhook.route("/webhook", methods=["POST"])
        async def webhook(request: Request) -> HTTPResponse:
            body = request.body or b""
            try:
                payload = json.loads(body.decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("not an object")
            except (ValueError, UnicodeDecodeError):
                return response.json({"error": "invalid JSON"}, status=400)

            ok, reason = await self.check_request(body, dict(request.headers), payload)
            if not ok:
                logger.warning(f"Alexa request rejected: {reason}")
                return response.json({"error": reason}, status=400)

            result = await self.handle_envelope(payload, on_new_message)
            if result is None:
                return response.text("", status=200)
            return response.json(result)

        return alexa_webhook
