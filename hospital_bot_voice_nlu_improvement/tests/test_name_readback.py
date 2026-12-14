"""A spoken patient name is read back before it is used (KI-5).

"Hira Shah" was transcribed as "Here are Shaw." and booked like that. Now
the form keeps the heard name in heard_name and asks again with a read-back
question; yes keeps it, a typed name replaces it.

Run from the project root in rasa_env:  python -m pytest tests/test_name_readback.py -q
"""
import asyncio
import os

import pytest
import yaml
from rasa_sdk import Tracker
from rasa_sdk.executor import CollectingDispatcher

from actions import actions as acts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORMS = [acts.ValidateConfirmBookingForm(), acts.ValidateAppointmentForm(), acts.ValidateCheckAppointmentForm()]


def tracker(text, mode="voice", heard=None, form="confirm_booking_form", intent=None):
    slots = {"heard_name": heard, "name_readback": True if heard else None, "requested_slot": "patient_name"}
    latest = {"text": text, "metadata": {"input_mode": mode}}
    if intent:
        latest["intent"] = {"name": intent}
    return Tracker("u1", slots, latest, [], False, None, {"name": form}, "")


def answer(form, text, mode="voice", heard=None, intent=None):
    dispatcher = CollectingDispatcher()
    result = form.validate_patient_name(text, dispatcher, tracker(text, mode, heard, intent=intent), {})
    return result, [m.get("text") for m in dispatcher.messages]


@pytest.mark.parametrize("form", FORMS)
def test_spoken_name_is_read_back_not_used(form):
    result, messages = answer(form, "Here are Shaw.")
    assert result == {"patient_name": None, "heard_name": "Here are Shaw", "name_readback": True}
    assert messages == []  # the form's own question is the read-back (domain.yml)


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("yes", ["yes", "Yes.", "yeah that's right", "/confirm", "Okay, sure."])
def test_yes_keeps_the_heard_name(form, yes):
    result, _ = answer(form, yes, heard="Here are Shaw")
    assert result == {"patient_name": "Here are Shaw", "patient_name_input_mode": "voice",
                      "heard_name": None, "name_readback": None}


@pytest.mark.parametrize("form", FORMS)
def test_typed_name_replaces_the_heard_one(form):
    result, _ = answer(form, "Hira Shah", mode="text", heard="Here are Shaw")
    assert result == {"patient_name": "Hira Shah", "patient_name_input_mode": "text",
                      "heard_name": None, "name_readback": None}


@pytest.mark.parametrize("form", FORMS)
def test_no_asks_for_the_name_again(form):
    result, messages = answer(form, "no", heard="Here are Shaw")
    assert result == {"patient_name": None, "heard_name": None, "name_readback": None}
    assert messages == ["No problem - please type your name, or say it again."]


# Answers from the first final simulation run that were stored as the name.
@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("yes", ["Why, yes, obviously.", "Confirmed, please proceed.",
                                 "Yes please, that would be very kind of you."])
def test_a_yes_the_nlu_calls_confirm_keeps_the_heard_name(form, yes):
    result, _ = answer(form, yes, heard="Imren Koreshi", intent="confirm")
    assert result == {"patient_name": "Imren Koreshi", "patient_name_input_mode": "voice",
                      "heard_name": None, "name_readback": None}


@pytest.mark.parametrize("form", FORMS)
def test_a_no_the_nlu_calls_deny_asks_again(form):
    result, _ = answer(form, "Absolutely not, that's someone else.", heard="Raisier be gone", intent="deny")
    assert result == {"patient_name": None, "heard_name": None, "name_readback": None}


@pytest.mark.parametrize("form", FORMS)
@pytest.mark.parametrize("intent", ["thank_you", "goodbye", "greet"])
def test_thanks_is_not_taken_as_a_new_name(form, intent):
    # The read-back stays, so the form asks the same question again.
    result, _ = answer(form, "Thank you so much, dear, you have been very helpful.",
                       heard="Raisier be gone", intent=intent)
    assert result == {"patient_name": None}


def test_the_same_name_spoken_again_is_kept():
    result, _ = answer(acts.ValidateConfirmBookingForm(), "Here are Shaw.", heard="Here are Shaw")
    assert result["patient_name"] == "Here are Shaw"


def test_a_different_spoken_name_is_read_back_again():
    result, _ = answer(acts.ValidateConfirmBookingForm(), "Hira Shah", heard="Here are Shaw")
    assert result == {"patient_name": None, "heard_name": "Hira Shah", "name_readback": True}


def test_yes_without_a_read_back_is_still_not_a_name():
    result, messages = answer(acts.ValidateConfirmBookingForm(), "yes")
    assert result == {"patient_name": None}
    assert messages == ["That sounded like a yes or no, not a name."]


@pytest.mark.parametrize("text, yes, no", [
    ("yes", True, False), ("no", False, True), ("no, that's wrong", False, True),
    ("/confirm", True, False), ("/deny", False, True), ("Hira Shah", False, False),
])
def test_yes_and_no_answers(text, yes, no):
    assert acts.is_yes_answer(text) is yes and acts.is_no_answer(text) is no


def test_every_name_question_has_a_read_back_variant():
    with open(os.path.join(ROOT, "domain.yml"), encoding="utf-8") as f:
        responses = yaml.safe_load(f)["responses"]
    for name in ("utter_ask_patient_name", "utter_ask_confirm_booking_form_patient_name",
                 "utter_ask_check_appointment_form_patient_name"):
        variant = responses[name][0]
        assert variant["condition"] == [{"type": "slot", "name": "name_readback", "value": True}]
        assert "{heard_name}" in variant["text"] and "type your name" in variant["text"]
        # Also the simulator's cue for a yes/no question.
        assert "Shall I go ahead" in variant["text"]
        assert variant["buttons"] == [{"title": "Yes, that's right", "payload": "/confirm"}]
        assert "condition" not in responses[name][1]


def test_stale_read_back_is_cleared_outside_forms():
    t = Tracker("u1", {"heard_name": "Here are Shaw", "name_readback": True},
                {"text": "hi", "intent": {"name": "greet"}}, [], False, None, {}, "")
    domain = {"slots": {}, "forms": {}, "entities": [], "intents": []}
    events = asyncio.run(acts.ValidateSlotMappings().run(CollectingDispatcher(), t, domain))
    assert {(e["name"], e["value"]) for e in events} >= {("heard_name", None), ("name_readback", None)}


@pytest.mark.parametrize("mode, hint", [("text", False), ("voice", True)])
def test_spelling_hint_follows_how_the_name_arrived(mode, hint):
    # The latest message is a spoken "yes"; the name itself was typed or spoken.
    t = Tracker("u1", {"patient_name_input_mode": mode}, {"text": "yes", "metadata": {"input_mode": "voice"}},
                [], False, None, {}, "")
    assert bool(acts._voice_name_hint(t, "APT-5")) is hint
