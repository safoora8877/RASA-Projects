"""Misheard doctor names in voice conversations (KI-9): a name that sounds
like two of our doctors is asked about, and the doctor is read back before
any booking.

Run from the project root in rasa_env:  python -m pytest tests/test_voice_doctors.py -q
"""
from unittest.mock import patch

import pytest
from rasa_sdk import Tracker
from rasa_sdk.executor import CollectingDispatcher

from actions import actions as acts


def user(text, intent, mode="voice"):
    return {"event": "user", "text": text, "parse_data": {"intent": {"name": intent}},
            "metadata": {"input_mode": mode}}


def bot(text):
    return {"event": "bot", "text": text}


def make_tracker(slots=None, text="", intent="select_doctor", mode="voice", entities=None,
                 form=None, events=None):
    latest = {"text": text, "intent": {"name": intent}, "entities": entities or [],
              "metadata": {"input_mode": mode}}
    events = list(events or []) + [user(text, intent, mode)]
    return Tracker("u1", dict(slots or {}), latest, events, False, None,
                   {"name": form} if form else {}, "rest")


def slot_values(events):
    return {e["name"]: e["value"] for e in events if e.get("event") == "slot"}


@pytest.mark.parametrize("heard, expected", [
    ("Sara", ["Dr. Sara", "Dr. Zara"]), ("Dr. Zara", ["Dr. Sara", "Dr. Zara"]), ("Sarah", ["Dr. Sara", "Dr. Zara"]),
    ("Karen", ["Dr. Kamran"]), ("Nada", ["Dr. Nida"]), ("Nida", ["Dr. Nida"]), ("Ahmad", ["Dr. Ahmed"]),
    ("Hasan", ["Dr. Hassan"]), ("Bilal", ["Dr. Bilal"]), ("Hamza", []), ("", []), (None, []),
])
def test_sound_alike_doctors(heard, expected):
    assert acts.sound_alike_doctors(heard) == expected


def test_spoken_sara_is_asked_about_not_guessed():
    # nadia_formal_3: "Dr. Zara" was transcribed as "Dr. Sara".
    tracker = make_tracker({"doctor_name": "Sara"}, "Good afternoon, kindly book me in with Dr. Sara.",
                           entities=[{"entity": "doctor_name", "value": "Sara"}])
    dispatcher = CollectingDispatcher()
    events = acts.ActionShowSlots().run(dispatcher, tracker, {})
    message = dispatcher.messages[0]
    assert "Dr. Sara (Dermatologist) or Dr. Zara (Psychiatrist)" in message["text"]
    assert "1 for Dr. Sara, 2 for Dr. Zara" in message["text"]
    assert [b["title"] for b in message["buttons"]] == ["Dr. Sara", "Dr. Zara"]
    assert slot_values(events) == {"doctor_name": None, "doctor_options": ["Dr. Sara", "Dr. Zara"],
                                   "awaiting_selection": "doctor"}


def test_typed_sara_is_not_asked_about():
    tracker = make_tracker({"doctor_name": "Dr. Sara"}, "Dr. Sara", mode="text")
    dispatcher = CollectingDispatcher()
    events = acts.ActionShowSlots().run(dispatcher, tracker, {})
    assert slot_values(events)["doctor_name"] == "Dr. Sara"


def test_spoken_karen_suggests_kamran_first():
    tracker = make_tracker({"doctor_name": "Dr", "recommended_specialty": "General Physician"},
                           "Could I please see Dr. Karen?")
    dispatcher = CollectingDispatcher()
    acts.ActionShowSlots().run(dispatcher, tracker, {})
    message = dispatcher.messages[0]
    assert 'I don\'t have a doctor named "Karen"' in message["text"]
    assert "Did you mean Dr. Kamran (Orthopedic)?" in message["text"]
    assert [b["title"] for b in message["buttons"]] == ["Dr. Kamran", "Dr. Hassan", "Dr. Nida"]


@pytest.mark.parametrize("text, expected", [("two", "Dr. Zara"), ("the second one", "Dr. Zara"), ("1", "Dr. Sara")])
def test_which_doctor_question_answered_by_number(text, expected):
    slots = {"awaiting_selection": "doctor", "doctor_options": ["Dr. Sara", "Dr. Zara"]}
    events = acts.ActionHandleSelection().run(CollectingDispatcher(), make_tracker(slots, text, "select_option"), {})
    values = slot_values(events)
    assert values["doctor_name"] == expected
    assert values["recommended_specialty"] == acts.doctor_specialty(expected)


def test_saying_the_sound_alike_name_again_asks_again():
    slots = {"awaiting_selection": "doctor", "doctor_options": ["Dr. Sara", "Dr. Zara"]}
    tracker = make_tracker(slots, "Dr. Sara, please.", "select_doctor",
                           entities=[{"entity": "doctor_name", "value": "Dr. Sara"}])
    dispatcher = CollectingDispatcher()
    events = acts.ActionHandleSelection().run(dispatcher, tracker, {})
    assert "Did you mean" in dispatcher.messages[0]["text"] and slot_values(events)["doctor_name"] is None


def test_heard_name_close_to_one_doctor_is_taken():
    slots = {"awaiting_selection": "doctor", "doctor_options": ["Dr. Hassan", "Dr. Nida"]}
    tracker = make_tracker(slots, "doctor Nada", "select_option", entities=[{"entity": "doctor_name", "value": "Nada"}])
    events = acts.ActionHandleSelection().run(CollectingDispatcher(), tracker, {})
    assert slot_values(events)["doctor_name"] == "Dr. Nida"


def test_time_choice_in_voice_reads_the_doctor_back():
    slots = {"awaiting_selection": "time", "doctor_name": "Dr. Zara",
             "time_options": acts.DOCTORS["Psychiatrist"]["slots"]["Dr. Zara"]}
    dispatcher = CollectingDispatcher()
    acts.ActionHandleSelection().run(dispatcher, make_tracker(slots, "two", "select_option"), {})
    texts = " ".join(m["text"] for m in dispatcher.messages)
    assert "with Dr. Zara (Psychiatrist)" in texts
    assert acts.READBACK_QUESTION.format(doctor="Dr. Zara") in texts


def test_time_choice_in_text_is_unchanged():
    slots = {"awaiting_selection": "time", "doctor_name": "Dr. Zara",
             "time_options": acts.DOCTORS["Psychiatrist"]["slots"]["Dr. Zara"]}
    dispatcher = CollectingDispatcher()
    acts.ActionHandleSelection().run(dispatcher, make_tracker(slots, "2", "select_option", mode="text"), {})
    assert dispatcher.messages[-1]["text"] == "Shall I go ahead and confirm this appointment?"


BOOKING = {"doctor_name": "Dr. Zara", "appointment_date": "16/12/2099", "appointment_time": "10:00am"}


def test_voice_confirm_without_read_back_reads_back_and_does_not_book():
    dispatcher = CollectingDispatcher()
    slots = dict(BOOKING, doctor_name="nida")
    with patch.object(acts, "api_post") as api:
        events = acts.ActionConfirmBooking().run(dispatcher, make_tracker(slots, "yes", "confirm"), {})
    api.assert_not_called()
    text = dispatcher.messages[0]["text"]
    assert "Dr. Nida (General Physician)" in text and acts.READBACK_QUESTION.format(doctor="Dr. Nida") in text
    assert [b["payload"] for b in dispatcher.messages[0]["buttons"]] == ["/confirm", "/deny"]
    assert slot_values(events)["doctor_name"] == "Dr. Nida"


def test_voice_confirm_after_read_back_goes_on_to_book():
    earlier = [bot("Just to check: ...\n" + acts.READBACK_QUESTION.format(doctor="Dr. Zara"))]
    slots = dict(BOOKING, patient_name="Hira Shah")
    dispatcher = CollectingDispatcher()
    with patch.object(acts, "api_post", return_value={"appointment_id": "APT-4"}) as api:
        acts.ActionConfirmBooking().run(dispatcher, make_tracker(slots, "yes", "confirm", events=earlier), {})
    assert api.call_args[0][1]["doctor_name"] == "Dr. Zara"


def test_read_back_is_remembered_after_the_name_form():
    earlier = [bot(acts.READBACK_QUESTION.format(doctor="Dr. Zara")), user("yes", "confirm"),
               bot("Great! What name should I book this appointment under?")]
    tracker = make_tracker(dict(BOOKING, patient_name="Hira Shah"), "Hira Shah", "nlu_fallback", events=earlier)
    assert acts.doctor_read_back_confirmed(tracker, "Dr. Zara")


@pytest.mark.parametrize("after", [
    [user("no", "deny")],                                                   # not a yes
    [user("yes", "confirm"), {"event": "slot", "name": "doctor_name", "value": "Dr. Sara"}],  # doctor changed
])
def test_read_back_not_confirmed(after):
    events = [bot(acts.READBACK_QUESTION.format(doctor="Dr. Zara"))] + after
    tracker = Tracker("u1", {}, {}, events, False, None, {}, "rest")
    assert not acts.doctor_read_back_confirmed(tracker, "Dr. Zara")


def test_voice_confirm_with_a_sound_alike_doctor_asks_which():
    # hira_rambler_1: "Dr. Zara" heard as "Sara" in an earlier message, then "yes".
    slots = dict(BOOKING, doctor_name="Sara", patient_name="Hira Shah")
    dispatcher = CollectingDispatcher()
    with patch.object(acts, "api_post") as api:
        events = acts.ActionConfirmBooking().run(dispatcher, make_tracker(slots, "Yeah, okay, let's do it.",
                                                                          "confirm"), {})
    api.assert_not_called()
    assert "Dr. Sara (Dermatologist) or Dr. Zara (Psychiatrist)" in dispatcher.messages[0]["text"]
    assert slot_values(events)["appointment_time"] is None


def test_text_confirm_books_without_read_back():
    slots = dict(BOOKING, patient_name="Ayesha Khan")
    with patch.object(acts, "api_post", return_value={"appointment_id": "APT-5"}) as api:
        acts.ActionConfirmBooking().run(CollectingDispatcher(), make_tracker(slots, "yes", "confirm", mode="text"), {})
    api.assert_called_once()


def test_voice_form_reads_back_before_booking():
    slots = {"doctor_name": "Dr. Kamran", "appointment_date": "25/12/2099", "appointment_time": "10:30",
             "patient_name": "Hamza Tariq"}
    dispatcher = CollectingDispatcher()
    with patch.object(acts, "api_post") as api:
        acts.ActionBookAppointment().run(dispatcher, make_tracker(slots, "10:30", "select_time"), {})
    api.assert_not_called()
    text = dispatcher.messages[0]["text"]
    assert "Dr. Kamran (Orthopedic)" in text and "for Hamza Tariq" in text
    assert acts.READBACK_QUESTION.format(doctor="Dr. Kamran") in text


def test_voice_form_asks_which_and_takes_the_number():
    dispatcher = CollectingDispatcher()
    form = acts.ValidateAppointmentForm()
    result = form.validate_doctor_name("Dr. Sara", dispatcher, make_tracker(
        {"requested_slot": "doctor_name"}, "book me with Dr. Sara", "book_appointment", form="appointment_form"), {})
    assert result == {"doctor_name": None, "doctor_options": ["Dr. Sara", "Dr. Zara"], "awaiting_selection": "doctor"}
    assert "Which doctor would you prefer" not in dispatcher.messages[0]["text"]  # the form asks next
    result = form.validate_doctor_name("two", CollectingDispatcher(), make_tracker(
        {"requested_slot": "doctor_name", "awaiting_selection": "doctor", "doctor_options": ["Dr. Sara", "Dr. Zara"]},
        "two", "select_option", form="appointment_form"), {})
    assert result == {"doctor_name": "Dr. Zara", "awaiting_selection": None}


def test_voice_conversation_seen_in_earlier_messages():
    tracker = make_tracker({}, "yes", "confirm", mode="text", events=[user("I have a fever", "describe_symptoms")])
    assert acts.voice_conversation(tracker)
    assert not acts.voice_conversation(make_tracker({}, "yes", "confirm", mode="text"))
