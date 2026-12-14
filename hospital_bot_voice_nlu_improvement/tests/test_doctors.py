"""Only doctors of this hospital are ever booked (KI-1).

Run from the project root in rasa_env:  python -m pytest tests/test_doctors.py -q
"""
from unittest.mock import patch

import pytest
from rasa_sdk import Tracker
from rasa_sdk.executor import CollectingDispatcher

from actions import actions as acts


def make_tracker(slots=None, text="", intent="select_doctor", mode="text", form=None, events=None):
    latest = {"text": text, "intent": {"name": intent}, "metadata": {"input_mode": mode}}
    return Tracker("u1", dict(slots or {}), latest, list(events or []), False, None,
                   {"name": form} if form else {}, "rest")


def slot_values(events):
    return {e["name"]: e["value"] for e in events if e.get("event") == "slot"}


@pytest.mark.parametrize("raw, expected", [
    ("Dr. Nida", "Dr. Nida"), ("dr nida", "Dr. Nida"), ("Nida", "Dr. Nida"), ("doctor NIDA.", "Dr. Nida"),
    ("Kamran", "Dr. Kamran"), ("Dr. Zara", "Dr. Zara"),
    ("Karen", None), ("Dr. Karen", None), ("", None), (None, None), ("Dr.", None), ("a", None),
])
def test_find_doctor(raw, expected):
    assert acts.find_doctor(raw) == expected


def test_every_doctor_has_a_specialty():
    for doctor in acts.all_doctors():
        assert doctor in acts.DOCTORS[acts.doctor_specialty(doctor)]["doctors"]


def test_unknown_doctor_in_show_slots_is_cleared_and_real_ones_shown():
    tracker = make_tracker({"doctor_name": "Karen", "recommended_specialty": "General Physician"},
                           text="Could I please see Dr. Karen?")
    dispatcher = CollectingDispatcher()
    events = acts.ActionShowSlots().run(dispatcher, tracker, {})
    message = dispatcher.messages[0]
    assert 'I don\'t have a doctor named "Karen"' in message["text"]
    assert [b["title"] for b in message["buttons"]] == ["Dr. Hassan", "Dr. Nida"]
    assert slot_values(events) == {"doctor_name": None, "doctor_options": ["Dr. Hassan", "Dr. Nida"],
                                   "awaiting_selection": "doctor"}


def test_unknown_doctor_without_specialty_lists_all_doctors():
    tracker = make_tracker({"doctor_name": "Dr. Karen"}, text="book with Dr. Karen")
    dispatcher = CollectingDispatcher()
    acts.ActionShowSlots().run(dispatcher, tracker, {})
    assert [b["title"] for b in dispatcher.messages[0]["buttons"]] == acts.all_doctors()


def test_real_doctor_of_another_specialty_is_used():
    tracker = make_tracker({"doctor_name": "Dr. Ahmed", "recommended_specialty": "General Physician"},
                           text="actually Dr. Ahmed")
    dispatcher = CollectingDispatcher()
    events = acts.ActionShowSlots().run(dispatcher, tracker, {})
    assert "available slots for Dr. Ahmed" in dispatcher.messages[0]["text"]
    assert slot_values(events)["recommended_specialty"] == "Cardiologist"


def test_doctor_named_with_no_specialty_yet_gets_slots():
    tracker = make_tracker({"doctor_name": "Ahmed"}, text="book with Dr. Ahmed")
    dispatcher = CollectingDispatcher()
    events = acts.ActionShowSlots().run(dispatcher, tracker, {})
    assert slot_values(events)["doctor_name"] == "Dr. Ahmed"


def test_confirm_never_books_an_unknown_doctor():
    # The KI-1 example: "Dr. Karen" stayed in the slot, then "yes" booked it.
    slots = {"doctor_name": "Karen", "appointment_date": "Thursday", "appointment_time": "morning",
             "patient_name": "Kamran Ali", "recommended_specialty": "General Physician"}
    dispatcher = CollectingDispatcher()
    with patch.object(acts, "api_post") as api:
        events = acts.ActionConfirmBooking().run(dispatcher, make_tracker(slots, "Yes, please do go ahead",
                                                                          "confirm"), {})
    api.assert_not_called()
    assert "Appointment Confirmed" not in dispatcher.messages[0]["text"]
    assert 'I don\'t have a doctor named "Karen"' in dispatcher.messages[0]["text"]
    assert slot_values(events)["doctor_name"] is None
    assert slot_values(events)["appointment_date"] is None and slot_values(events)["appointment_time"] is None


def test_confirm_books_the_canonical_name():
    slots = {"doctor_name": "nida", "appointment_date": "17/12/2099", "appointment_time": "10:00am",
             "patient_name": "Ayesha Khan"}
    dispatcher = CollectingDispatcher()
    with patch.object(acts, "api_post", return_value={"appointment_id": "APT-3"}) as api:
        acts.ActionConfirmBooking().run(dispatcher, make_tracker(slots, "yes", "confirm"), {})
    assert api.call_args[0][1]["doctor_name"] == "Dr. Nida"
    assert "Doctor: Dr. Nida" in dispatcher.messages[-1]["text"]


def test_form_submit_never_books_an_unknown_doctor():
    slots = {"doctor_name": "Dr. Karen", "appointment_date": "17/12/2099", "appointment_time": "10:00",
             "patient_name": "Ayesha Khan"}
    with patch.object(acts, "api_post") as api:
        acts.ActionBookAppointment().run(CollectingDispatcher(), make_tracker(slots, "10:00"), {})
    api.assert_not_called()


def test_last_guard_before_the_api():
    with patch.object(acts, "api_post") as api:
        result = acts._book_real_appointment(CollectingDispatcher(), "Ayesha Khan", "Karen", "17/12/2099", "10:00")
    assert result is None
    api.assert_not_called()


@pytest.mark.parametrize("value, expected", [("Dr. Karen", None), ("doctor nida", "Dr. Nida"), ("Zara", "Dr. Zara")])
def test_appointment_form_accepts_only_real_doctors(value, expected):
    dispatcher = CollectingDispatcher()
    result = acts.ValidateAppointmentForm().validate_doctor_name(
        value, dispatcher, make_tracker({"requested_slot": "doctor_name"}, value, form="appointment_form"), {})
    assert result == {"doctor_name": expected}
    if expected is None:
        assert "don't have a doctor named" in dispatcher.messages[0]["text"]
        assert "Which doctor would you prefer" not in dispatcher.messages[0]["text"]  # the form asks next


def test_choosing_from_a_mixed_list_uses_that_doctors_specialty():
    slots = {"awaiting_selection": "doctor", "doctor_options": ["Dr. Hassan", "Dr. Ahmed"],
             "recommended_specialty": "General Physician"}
    dispatcher = CollectingDispatcher()
    events = acts.ActionHandleSelection().run(dispatcher, make_tracker(slots, "2", "select_option"), {})
    values = slot_values(events)
    assert values["doctor_name"] == "Dr. Ahmed" and values["recommended_specialty"] == "Cardiologist"
    assert values["time_options"] == acts.DOCTORS["Cardiologist"]["slots"]["Dr. Ahmed"]


@pytest.mark.parametrize("value, text, expected", [
    ("Dr", "Could I please see Dr. Karen?", "Dr. Karen"),
    ("Dr", "book with doctor nida please", "Dr. Nida"),
    ("Nida", "Dr. Hassan or Nida", "Nida"),       # a real name is kept as tagged
    ("Dr", "yes", "Dr"),                           # nothing better in the text
])
def test_title_only_entity_takes_the_name_from_the_text(value, text, expected):
    assert acts.doctor_name_in_text(value, text) == expected


def test_unknown_doctor_reply_names_the_doctor_not_the_title():
    tracker = make_tracker({"doctor_name": "Dr", "recommended_specialty": "General Physician"},
                           text="Could I please see Dr. Karen?")
    dispatcher = CollectingDispatcher()
    acts.ActionShowSlots().run(dispatcher, tracker, {})
    assert dispatcher.messages[0]["text"].startswith('I don\'t have a doctor named "Karen".')


def test_title_only_entity_still_finds_a_real_doctor():
    tracker = make_tracker({"doctor_name": "Dr", "recommended_specialty": "General Physician"},
                           text="Dr. Nida please")
    dispatcher = CollectingDispatcher()
    events = acts.ActionShowSlots().run(dispatcher, tracker, {})
    assert slot_values(events)["doctor_name"] == "Dr. Nida"
