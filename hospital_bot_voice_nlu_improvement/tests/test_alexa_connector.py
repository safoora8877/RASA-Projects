"""Unit tests for addons/alexa_connector.py with fake Alexa requests.

Run from the project root in rasa_env:  python -m pytest tests/test_alexa_connector.py -q
"""
import asyncio
import base64
import datetime as dt
import time

import pytest

import addons.alexa_connector as ac
from addons.speech_text import clean_transcript

SKILL = "amzn1.ask.skill.11111111-2222-3333-4444-555555555555"


def envelope(request, app_id=SKILL, user_id="amzn1.ask.account.USER1", session_id="amzn1.echo-api.session.S1",
             timestamp=None):
    request = dict(request)
    request.setdefault("requestId", "amzn1.echo-api.request.R1")
    request.setdefault("locale", "en-US")
    request.setdefault("timestamp", timestamp or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    return {
        "version": "1.0",
        "session": {"new": True, "sessionId": session_id, "application": {"applicationId": app_id},
                    "user": {"userId": user_id}},
        "context": {"System": {"application": {"applicationId": app_id}, "user": {"userId": user_id}}},
        "request": request,
    }


def intent(name, text=None):
    req = {"type": "IntentRequest", "intent": {"name": name, "confirmationStatus": "NONE"}}
    if text is not None:
        req["intent"]["slots"] = {"text": {"name": "text", "value": text, "confirmationStatus": "NONE"}}
    return req


# ── request mapping ───────────────────────────────────────────────────────
@pytest.mark.parametrize("request_,expected", [
    ({"type": "LaunchRequest"}, ("/start", False)),
    ({"type": "SessionEndedRequest", "reason": "USER_INITIATED"}, (None, True)),
    (intent("AMAZON.YesIntent"), ("/confirm", False)),
    (intent("AMAZON.NoIntent"), ("/deny", False)),
    (intent("AMAZON.HelpIntent"), ("/ask_bot_capabilities", False)),
    (intent("AMAZON.FallbackIntent"), ("/nlu_fallback", False)),
    (intent("AMAZON.StopIntent"), ("/goodbye", True)),
    (intent("AMAZON.CancelIntent"), ("/goodbye", True)),
    (intent("BookAppointmentIntent"), ("/book_appointment", False)),
    (intent("CheckAppointmentIntent"), ("/check_appointment", False)),
    (intent("CancelAppointmentIntent"), ("/cancel_appointment", False)),
    (intent("CancelAppointmentIntent", "a p t three"), ("cancel appointment APT-3", False)),
    (intent("CancelAppointmentIntent", "apt 3"), ("cancel appointment APT-3", False)),
    (intent("CancelAppointmentIntent", "appointment 3"), ("cancel appointment APT-3", False)),
    (intent("FindDoctorIntent"), ("/find_doctor", False)),
    (intent("FindDoctorIntent", "cardiologist"), ("find me a cardiologist", False)),
    (intent("CatchAllIntent", "I have a fever and a sore throat"), ("I have a fever and a sore throat", False)),
    (intent("CatchAllIntent", "doctor nida"), ("Dr. Nida", False)),
    (intent("CatchAllIntent", "the second one"), ("the second one", False)),
    (intent("CatchAllIntent", "my name is ayesha khan"), ("ayesha khan", False)),
    (intent("CatchAllIntent"), ("/nlu_fallback", False)),       # empty slot
    (intent("SomethingUnknownIntent"), ("/nlu_fallback", False)),
])
def test_rasa_text_for(request_, expected):
    assert ac.rasa_text_for(envelope(request_)) == expected


@pytest.mark.parametrize("spoken,expected", [
    ("A P T 3", "APT-3"), ("a p t three", "APT-3"), ("apt three", "APT-3"), ("apt 12", "APT-12"),
    ("appointment 3", "APT-3"), ("appointment number three", "APT-3"), ("booking id 7", "APT-7"),
    ("cancel a. p. t. three", "cancel APT-3"), ("cancel appointment APT-3", "cancel appointment APT-3"),
    ("book an appointment", "book an appointment"),          # no number: untouched
    ("my name is Ayesha Khan", "Ayesha Khan"), ("The name is Hamza Tariq.", "Hamza Tariq."),
])
def test_clean_transcript_ids_and_names(spoken, expected):
    assert clean_transcript(spoken, []) == expected


# ── verification helpers ──────────────────────────────────────────────────
@pytest.mark.parametrize("url,ok", [
    ("https://s3.amazonaws.com/echo.api/echo-api-cert.pem", True),
    ("https://s3.amazonaws.com:443/echo.api/echo-api-cert.pem", True),
    ("https://s3.amazonaws.com/echo.api/../echo.api/echo-api-cert.pem", True),
    ("https://S3.AMAZONAWS.COM/echo.api/cert.pem", True),
    ("http://s3.amazonaws.com/echo.api/echo-api-cert.pem", False),
    ("https://notamazon.com/echo.api/echo-api-cert.pem", False),
    ("https://s3.amazonaws.com/EcHo.aPi/echo-api-cert.pem", False),
    ("https://s3.amazonaws.com:563/echo.api/echo-api-cert.pem", False),
    ("https://s3.amazonaws.com/invalid.path/echo-api-cert.pem", False),
    ("https://s3.amazonaws.com/echo.api/../invalid.path/cert.pem", False),
    ("", False), (None, False),
])
def test_validate_cert_url(url, ok):
    assert ac.validate_cert_url(url) is ok


def test_timestamp_window():
    now = time.time()
    fresh = dt.datetime.fromtimestamp(now - 60, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = dt.datetime.fromtimestamp(now - 400, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    future = dt.datetime.fromtimestamp(now + 400, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert ac.timestamp_is_fresh(fresh, now) is True
    assert ac.timestamp_is_fresh(old, now) is False
    assert ac.timestamp_is_fresh(future, now) is False
    assert ac.timestamp_is_fresh("garbage", now) is False
    assert ac.timestamp_is_fresh(None, now) is False


def _make_chain(san="echo-api.amazon.com", expired=False):
    """Self-made root + signing cert, so the full verification path (dates,
    SAN, chain to a trusted root, RSA signature) runs offline."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.x509.oid import NameOID

    now = dt.datetime.now(dt.timezone.utc)
    root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test Root")])
    root = (x509.CertificateBuilder().subject_name(root_name).issuer_name(root_name)
            .public_key(root_key.public_key()).serial_number(1)
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()), critical=False)
            .sign(root_key, hashes.SHA256()))
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nb = now - dt.timedelta(days=10 if expired else 1)
    na = now - dt.timedelta(days=1) if expired else now + dt.timedelta(days=30)
    leaf = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "echo-api.amazon.com")]))
            .issuer_name(root_name).public_key(leaf_key.public_key()).serial_number(2)
            .not_valid_before(nb).not_valid_after(na)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(san)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=False, crl_sign=False,
                                         content_commitment=False, key_encipherment=True, data_encipherment=False,
                                         key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), critical=False)
            .sign(root_key, hashes.SHA256()))
    chain_pem = leaf.public_bytes(serialization.Encoding.PEM) + root.public_bytes(serialization.Encoding.PEM)
    roots_pem = root.public_bytes(serialization.Encoding.PEM)

    def sign(body: bytes) -> str:
        return base64.b64encode(leaf_key.sign(body, padding.PKCS1v15(), hashes.SHA256())).decode()

    return chain_pem, roots_pem, sign


def test_signature_verification_accepts_valid_and_rejects_tampered():
    chain, roots, sign = _make_chain()
    body = b'{"version":"1.0","request":{"type":"LaunchRequest"}}'
    ok, reason = ac.verify_signature(body, sign(body), chain, trusted_roots_pem=roots)
    assert ok, reason
    ok, reason = ac.verify_signature(body + b" ", sign(body), chain, trusted_roots_pem=roots)
    assert not ok and "signature" in reason
    ok, reason = ac.verify_signature(body, "not-base64!!", chain, trusted_roots_pem=roots)
    assert not ok
    ok, reason = ac.verify_signature(body, None, chain, trusted_roots_pem=roots)
    assert not ok


def test_signature_verification_rejects_wrong_san_expired_and_untrusted_root():
    chain, roots, sign = _make_chain(san="evil.example.com")
    body = b"{}"
    ok, reason = ac.verify_signature(body, sign(body), chain, trusted_roots_pem=roots)
    assert not ok and "SAN" in reason
    chain, roots, sign = _make_chain(expired=True)
    ok, reason = ac.verify_signature(body, sign(body), chain, trusted_roots_pem=roots)
    assert not ok and "valid" in reason
    chain, roots, sign = _make_chain()
    _other_chain, other_roots, _s = _make_chain()
    ok, reason = ac.verify_signature(body, sign(body), chain, trusted_roots_pem=other_roots)
    assert not ok and "trusted" in reason


def test_check_request_skill_id_timestamp_and_disabled_signature():
    conn = ac.AlexaInput(skill_id=SKILL, verify_signature=False)
    ok, reason = asyncio.run(conn.check_request(b"{}", {}, envelope({"type": "LaunchRequest"})))
    assert ok, reason
    ok, reason = asyncio.run(conn.check_request(b"{}", {}, envelope({"type": "LaunchRequest"}, app_id="amzn1.ask.skill.other")))
    assert not ok and "applicationId" in reason
    ok, reason = asyncio.run(conn.check_request(b"{}", {}, envelope({"type": "LaunchRequest"}, timestamp="2020-01-01T00:00:00Z")))
    assert not ok and "timestamp" in reason
    strict = ac.AlexaInput(skill_id=SKILL, verify_signature=True)
    ok, reason = asyncio.run(strict.check_request(b"{}", {"SignatureCertChainUrl": "http://evil/x", "Signature-256": "AA=="},
                                                  envelope({"type": "LaunchRequest"})))
    assert not ok and "SignatureCertChainUrl" in reason
    # placeholder skill id -> not checked (dev), with a warning
    lax = ac.AlexaInput(skill_id="amzn1.ask.skill.YOUR-SKILL-ID", verify_signature=False)
    ok, _ = asyncio.run(lax.check_request(b"{}", {}, envelope({"type": "LaunchRequest"}, app_id="whatever")))
    assert ok


# ── a whole turn with a fake Rasa ─────────────────────────────────────────
def fake_rasa_factory(replies, seen):
    async def on_new_message(message):
        seen.append(message)
        for reply in replies:
            await message.output_channel.send_response(message.sender_id, dict(reply))
    return on_new_message


def run(conn, payload, on_new_message):
    return asyncio.run(conn.handle_envelope(payload, on_new_message))


def test_launch_request_sends_start_and_speaks_menu():
    seen = []
    replies = [{"text": "Assalam o Alaikum! I'm City Hospital's virtual assistant. What would you like to do?",
                "buttons": [{"title": "Book an appointment", "payload": "/book_appointment"},
                            {"title": "Find a doctor", "payload": "/find_doctor"}]}]
    conn = ac.AlexaInput(skill_id=SKILL, verify_signature=False)
    out = run(conn, envelope({"type": "LaunchRequest"}), fake_rasa_factory(replies, seen))

    assert seen[0].text == "/start"
    assert seen[0].sender_id == "amzn1.ask.account.USER1"
    assert seen[0].input_channel == "alexa"
    assert seen[0].metadata["input_mode"] == "voice" and seen[0].metadata["platform"] == "alexa"
    assert seen[0].output_channel.name() == "alexa"
    assert out["version"] == "1.0"
    assert out["response"]["shouldEndSession"] is False
    assert out["response"]["outputSpeech"]["type"] == "PlainText"
    assert "You can say: Book an appointment, or Find a doctor." in out["response"]["outputSpeech"]["text"]
    assert out["response"]["reprompt"]["outputSpeech"]["text"] == ac.REPROMPT_TEXT
    assert out["response"]["card"]["type"] == "Simple"


def test_catch_all_text_reaches_rasa_and_ids_are_spelled():
    seen = []
    replies = [{"text": "✅ Appointment Confirmed!\nBooking ID: APT-3\nDoctor: Dr. Nida"}]
    conn = ac.AlexaInput(skill_id=SKILL, verify_signature=False)
    out = run(conn, envelope(intent("CatchAllIntent", "my name is ayesha khan")), fake_rasa_factory(replies, seen))
    assert seen[0].text == "ayesha khan"
    speech = out["response"]["outputSpeech"]["text"]
    assert "A P T 3" in speech and "Doctor Nida" in speech and "✅" not in speech


def test_stop_intent_says_goodbye_and_ends_session():
    seen = []
    conn = ac.AlexaInput(skill_id=SKILL, verify_signature=False)
    out = run(conn, envelope(intent("AMAZON.StopIntent")), fake_rasa_factory([{"text": "Goodbye! Take care."}], seen))
    assert seen[0].text == "/goodbye"
    assert out["response"]["shouldEndSession"] is True
    assert "reprompt" not in out["response"]
    assert out["response"]["outputSpeech"]["text"] == "Goodbye! Take care."
    # no reply from Rasa -> default goodbye
    out = run(conn, envelope(intent("AMAZON.CancelIntent")), fake_rasa_factory([], []))
    assert out["response"]["outputSpeech"]["text"] == ac.GOODBYE_TEXT


def test_session_ended_returns_none_and_skips_rasa():
    seen = []
    conn = ac.AlexaInput(skill_id=SKILL, verify_signature=False)
    out = run(conn, envelope({"type": "SessionEndedRequest", "reason": "USER_INITIATED"}), fake_rasa_factory([], seen))
    assert out is None and seen == []


def test_rasa_failure_and_empty_reply_are_spoken_gracefully():
    conn = ac.AlexaInput(skill_id=SKILL, verify_signature=False)

    async def boom(message):
        raise RuntimeError("action server down")

    out = run(conn, envelope(intent("AMAZON.YesIntent")), boom)
    assert out["response"]["outputSpeech"]["text"] == ac.ERROR_TEXT
    out = run(conn, envelope(intent("AMAZON.YesIntent")), fake_rasa_factory([], []))
    assert out["response"]["outputSpeech"]["text"] == ac.EMPTY_REPLY_TEXT


def test_slow_rasa_hits_the_timeout(monkeypatch):
    monkeypatch.setattr(ac, "RASA_TURN_TIMEOUT", 0.2)
    conn = ac.AlexaInput(skill_id=SKILL, verify_signature=False)

    async def slow(message):
        await asyncio.sleep(1.0)

    out = run(conn, envelope(intent("AMAZON.YesIntent")), slow)
    assert out["response"]["outputSpeech"]["text"] == ac.ERROR_TEXT


def test_build_response_limits():
    out = ac.build_response("x. " * 5000, False)
    assert len(out["response"]["outputSpeech"]["text"]) <= ac.MAX_OUTPUT_SPEECH_CHARS
    out = ac.build_response("", True)
    assert out["response"]["outputSpeech"]["text"] == ac.EMPTY_REPLY_TEXT
