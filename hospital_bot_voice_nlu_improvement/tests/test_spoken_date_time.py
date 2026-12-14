"""Spoken dates and times in voice answers to the booking form (KI-10):
"1030" -> 10:30, "15 0 0" -> 15:00, "14 slash 0 1 slash 2027" -> 14/01/2027.

Run from the project root in rasa_env:  python -m pytest tests/test_spoken_date_time.py -q
"""
from datetime import date

import pytest
from rasa_sdk import Tracker
from rasa_sdk.executor import CollectingDispatcher

from actions import actions as acts

NEXT_YEAR = date.today().year + 1


def make_tracker(text, requested_slot, mode="voice", slots=None):
    latest = {"text": text, "intent": {"name": "inform"}, "entities": [],
              "metadata": {"input_mode": mode}}
    slots = dict(slots or {}, requested_slot=requested_slot)
    return Tracker("u1", slots, latest, [], False, None, {"name": "appointment_form"}, "rest")


def validate(slot, value, tracker):
    form = acts.ValidateAppointmentForm()
    method = getattr(form, f"validate_{slot}")
    dispatcher = CollectingDispatcher()
    return method(value, dispatcher, tracker, {}), dispatcher.messages


@pytest.mark.parametrize("spoken, expected", [
    (f"14 slash 0 1 slash {NEXT_YEAR}", f"14/01/{NEXT_YEAR}"),
    (f"0 3 slash 0 2 slash {NEXT_YEAR}.", f"03/02/{NEXT_YEAR}"),
    (f"On 14 slash 1 slash {NEXT_YEAR}, please.", f"14/01/{NEXT_YEAR}"),
])
def test_spoken_date_fills_the_slot(spoken, expected):
    tracker = make_tracker(spoken, "appointment_date")
    # from_text puts the raw transcript in the slot; an entity may tag less.
    for slot_value in (spoken, "14"):
        result, messages = validate("appointment_date", slot_value, tracker)
        assert result == {"appointment_date": expected}
        assert messages == []


@pytest.mark.parametrize("spoken, typed", [
    ("1030", "10:30"), ("15 0 0", "15:00"), ("at 1030", "10:30"), ("930 p.m.", "9:30 pm"),
])
def test_spoken_time_fills_the_slot(spoken, typed):
    slots = {"appointment_date": f"14/01/{NEXT_YEAR}"}
    result, messages = validate("appointment_time", spoken, make_tracker(spoken, "appointment_time", slots=slots))
    # The same slot value as when the user types the time.
    expected, _ = validate("appointment_time", typed, make_tracker(typed, "appointment_time", "text", slots))
    assert result["appointment_time"] and result == expected
    assert messages == []


def test_typed_text_is_not_rewritten():
    # Typed answers go through the form exactly as before.
    tracker = make_tracker(f"14 slash 0 1 slash {NEXT_YEAR}", "appointment_date", mode="text")
    assert acts.spoken_form_answer(tracker, "appointment_date") is None


def test_only_the_question_asked_is_rewritten():
    tracker = make_tracker("1030", "appointment_date")
    assert acts.spoken_form_answer(tracker, "appointment_time") is None


def test_spoken_past_date_is_still_refused():
    tracker = make_tracker("14 slash 0 1 slash 2020", "appointment_date")
    result, messages = validate("appointment_date", "14 slash 0 1 slash 2020", tracker)
    assert result == {"appointment_date": None}
    assert messages and messages[0]["response"] == "utter_invalid_appointment_date"
