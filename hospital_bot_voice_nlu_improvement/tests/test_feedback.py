"""Feedback buttons (👍 / 👎) under final answers.

Run from the project root in rasa_env:  python -m pytest tests/test_feedback.py -q
"""
from unittest.mock import patch

import pytest
from rasa_sdk import Tracker
from rasa_sdk.executor import CollectingDispatcher

import actions.actions as acts
from actions.actions import (
    FEEDBACK_BUTTONS,
    ActionBookAppointment,
    ActionCancelAppointment,
    ActionFindDoctor,
    ActionFeedbackNegative,
    feedback_buttons,
)
from addons.speech_text import spoken_buttons, to_speech_text

PAYLOADS = ["/feedback_positive", "/feedback_negative"]


def tracker(channel="rest", slots=None, active_loop=None, mode="text"):
    events = [{"event": "user", "text": "hi", "input_channel": channel}]
    return Tracker("u1", slots or {}, {"text": "hi", "metadata": {"input_mode": mode}},
                   events, False, None, active_loop or {}, "action_listen")


def payloads(buttons):
    return [b["payload"] for b in buttons]


# ── when the buttons show ───────────────────────────────────────────────

@pytest.mark.parametrize("channel", ["rest", "telegram", "cmdline"])
def test_buttons_on_button_channels(channel):
    assert payloads(feedback_buttons(tracker(channel))) == PAYLOADS


def test_titles():
    assert [b["title"] for b in FEEDBACK_BUTTONS] == ["👍 Helpful", "👎 Not helpful"]


def test_no_buttons_on_alexa():
    assert feedback_buttons(tracker("alexa")) == []


def test_no_buttons_during_a_form():
    assert feedback_buttons(tracker(active_loop={"name": "appointment_form"})) == []


def test_no_buttons_while_waiting_for_a_selection():
    assert feedback_buttons(tracker(slots={"awaiting_selection": "doctor"})) == []
    # ...unless the action itself ends the selection (booking confirmed)
    t = tracker(slots={"awaiting_selection": "time"})
    assert payloads(feedback_buttons(t, clears_selection=True)) == PAYLOADS


def test_buttons_are_copies():
    feedback_buttons(tracker())[0]["title"] = "changed"
    assert FEEDBACK_BUTTONS[0]["title"] == "👍 Helpful"


# ── actions attach them to the final answer ─────────────────────────────

def test_cancel_result_has_buttons():
    d = CollectingDispatcher()
    t = tracker(slots={"appointment_id": "APT-3"})
    with patch.object(acts, "api_post", return_value={"cancelled": True}):
        ActionCancelAppointment().run(d, t, {})
    assert payloads(d.messages[-1]["buttons"]) == PAYLOADS


def test_cancel_question_has_no_buttons():
    d = CollectingDispatcher()
    ActionCancelAppointment().run(d, tracker(), {})
    assert d.messages[-1]["buttons"] == []


def test_find_doctor_result_has_buttons_but_specialty_question_does_not():
    d = CollectingDispatcher()
    with patch.object(acts, "api_get", return_value={"doctors": [{"name": "Dr. Ahmed"}]}):
        ActionFindDoctor().run(d, tracker(slots={"specialty": "Cardiologist"}), {})
    assert payloads(d.messages[-1]["buttons"]) == PAYLOADS

    d = CollectingDispatcher()
    ActionFindDoctor().run(d, tracker(), {})
    assert not any(b["payload"] in PAYLOADS for b in d.messages[-1]["buttons"])


def test_find_doctor_on_alexa_has_no_feedback_buttons():
    d = CollectingDispatcher()
    with patch.object(acts, "api_get", return_value={"doctors": [{"name": "Dr. Ahmed"}]}):
        ActionFindDoctor().run(d, tracker("alexa", slots={"specialty": "Cardiologist"}), {})
    assert d.messages[-1]["buttons"] == []


def test_book_appointment_sends_confirmation_with_buttons():
    d = CollectingDispatcher()
    slots = {"patient_name": "Test Patient", "doctor_name": "Dr. Ahmed",
             "appointment_date": "25/12/2099", "appointment_time": "10:00"}
    with patch.object(acts, "api_post", return_value={"appointment_id": "APT-7"}):
        events = ActionBookAppointment().run(d, tracker(slots=slots), {})
    confirmation = d.messages[-1]
    assert confirmation["response"] == "utter_appointment_confirmed"
    assert confirmation["appointment_id"] == "APT-7"
    assert payloads(confirmation["buttons"]) == PAYLOADS
    assert {"event": "slot", "timestamp": None, "name": "appointment_id", "value": "APT-7"} in events


# ── 👎 tap ────────────────────────────────────────────────────────────────

def test_negative_feedback_starts_the_comment_form():
    d = CollectingDispatcher()
    events = ActionFeedbackNegative().run(d, tracker(), {})
    assert events == [
        {"event": "slot", "timestamp": None, "name": "feedback_comment", "value": None},
        {"event": "followup", "timestamp": None, "name": "feedback_form"},
    ]
    assert d.messages == []


def test_old_negative_tap_during_another_form_does_not_interrupt_it():
    d = CollectingDispatcher()
    events = ActionFeedbackNegative().run(
        d, tracker(active_loop={"name": "confirm_booking_form"}), {})
    assert events == []
    assert [m["response"] for m in d.messages] == ["utter_feedback_after_form"]


def test_negative_tap_during_the_comment_form_does_nothing():
    d = CollectingDispatcher()
    assert ActionFeedbackNegative().run(
        d, tracker(active_loop={"name": "feedback_form"}), {}) == []
    assert d.messages == []


# ── voice: the tap-only buttons are never spoken ────────────────────────

def test_feedback_buttons_are_not_spoken():
    assert spoken_buttons(FEEDBACK_BUTTONS) == ""
    spoken = to_speech_text([{"text": "Appointment APT-3 has been cancelled.",
                              "buttons": FEEDBACK_BUTTONS}])
    assert spoken == "Appointment A P T 3 has been cancelled."
    assert "helpful" not in spoken.lower()


def test_other_buttons_still_spoken():
    buttons = [{"title": "Cardiologist", "payload": "/find_doctor"}] + FEEDBACK_BUTTONS
    assert spoken_buttons(buttons) == "You can say: Cardiologist."
