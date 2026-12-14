"""patient_name must not take a yes/no answer as the name (2026-11-24).

Seen on Telegram: "Yes, book it" was tapped, then a late voice reply
"Yeah, sure confirm it." arrived and was booked as the patient's name.

Run from the project root in rasa_env:  python -m pytest tests/test_name_answer.py -q
"""
import pytest
from rasa_sdk import Tracker
from rasa_sdk.executor import CollectingDispatcher

from actions.actions import (
    ValidateAppointmentForm,
    ValidateConfirmBookingForm,
    looks_like_yes_no,
)


@pytest.mark.parametrize("text", [
    "Yeah, sure confirm it.", "yes", "Yes please", "ok", "Sure, go ahead",
    "confirm", "yes book it", "No", "no thanks", "Okay, that's fine.",
])
def test_yes_no_answers_are_not_names(text):
    assert looks_like_yes_no(text)


@pytest.mark.parametrize("text", [
    "Ayesha Khan", "my name is Sara", "Safoora Ishtiaq", "Sure Khan", "Noor",
    "Bilal", "", "   ",
])
def test_real_names_pass(text):
    assert not looks_like_yes_no(text)


def tracker(text, mode="voice"):
    return Tracker("u1", {}, {"text": text, "metadata": {"input_mode": mode}},
                   [], False, None, {"name": "confirm_booking_form"}, "")


@pytest.mark.parametrize("form", [ValidateConfirmBookingForm(), ValidateAppointmentForm()])
def test_form_reasks_on_yes_and_accepts_a_name(form):
    d = CollectingDispatcher()
    assert form.validate_patient_name("Yeah, sure confirm it.", d, tracker("Yeah, sure confirm it."), {}) \
        == {"patient_name": None}
    assert d.messages[0]["text"] == "That sounded like a yes or no, not a name."

    # A typed name is taken as it is. (A spoken one is read back first,
    # KI-5: tests/test_name_readback.py.)
    d = CollectingDispatcher()
    assert form.validate_patient_name("Ayesha Khan", d, tracker("Ayesha Khan", mode="text"), {}) == {
        "patient_name": "Ayesha Khan", "patient_name_input_mode": "text", "heard_name": None, "name_readback": None}
    assert d.messages == []


def test_form_names():
    assert ValidateConfirmBookingForm().name() == "validate_confirm_booking_form"
