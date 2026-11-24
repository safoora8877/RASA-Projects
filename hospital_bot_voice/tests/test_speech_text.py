"""Unit tests for addons/speech_text.py to_speech_text (voice phase, Prompt 4).

Run from the project root in rasa_env:  python -m pytest tests/test_speech_text.py -q
"""
import pytest

from addons.speech_text import spoken_buttons, spoken_text, to_speech_text

DOCTOR_BUTTONS = [{"title": "Dr. Hassan", "payload": "Dr. Hassan"},
                  {"title": "Dr. Nida", "payload": "Dr. Nida"}]
SLOT_BUTTONS = [{"title": "Thursday 10:00am", "payload": "1"},
                {"title": "Friday 9:00am", "payload": "2"},
                {"title": "Saturday 2:00pm", "payload": "3"}]
YES_NO = [{"title": "Yes, book it", "payload": "/confirm"}, {"title": "No", "payload": "/deny"}]
MENU = [{"title": "Book an appointment", "payload": "/book_appointment"},
        {"title": "Check my appointments", "payload": "/check_appointment"},
        {"title": "Cancel an appointment", "payload": "/cancel_appointment"},
        {"title": "Find a doctor", "payload": "/find_doctor"}]


def test_buttons_become_spoken_lists():
    assert spoken_buttons(DOCTOR_BUTTONS) == "You can say: Doctor Hassan, or Doctor Nida."
    assert spoken_buttons(SLOT_BUTTONS) == (
        "Say one for Thursday 10 a.m., two for Friday 9 a.m., or three for Saturday 2 p.m.")
    assert spoken_buttons(YES_NO) == "Say yes to book it, or no."
    assert spoken_buttons(MENU) == (
        "You can say: Book an appointment, Check my appointments, Cancel an appointment, or Find a doctor.")
    assert spoken_buttons([]) == ""


@pytest.mark.parametrize("text,expected", [
    ("Dr. Nida", "Doctor Nida."),
    ("Great choice! You've selected Dr. Nida.", "Great choice! You've selected Doctor Nida."),
    ("Thursday 10:00am", "Thursday 10 a.m."),
    ("Friday 9:00am", "Friday 9 a.m."),
    ("Saturday 2:00pm", "Saturday 2 p.m."),
    ("at 10:30 AM", "at 10:30 a.m."),
    ("Perfect - Thursday 05/11/2026 at 10:00am it is!", "Perfect - Thursday the 5th of November at 10 a.m. it is!"),
    ("on 16/11/2026 at 14:00 is confirmed.", "on Monday the 16th of November at 2 p.m. is confirmed."),
    ("on 01/12/2026 at 09:00", "on Tuesday the 1st of December at 9 a.m."),
    ("Booking ID: APT-3", "Booking ID: A P T 3."),
    ("type 'cancel appointment APT-12' and", "say 'cancel appointment A P T 1 2' and."),
    ("✅ Appointment Confirmed!", "Appointment Confirmed!"),
    ("  • Dr. Nida on 19/11/2026 at 10:00am", "Doctor Nida on Thursday the 19th of November at 10 a.m."),
    ("Which doctor would you prefer? Tap one below or type a name.", "Which doctor would you prefer?"),
    ("Here are the available slots for Dr. Nida.\nWhich time works for you? Tap one below or type it.",
     "Here are the available slots for Doctor Nida. Which time works for you?"),
    ("Booking ID: APT-3 (keep it to check or cancel later).", "Booking ID: A P T 3."),
    ("If your name is spelled wrong, type 'cancel appointment APT-2' and book again by typing your name.",
     "If your name is spelled wrong, say 'cancel appointment A P T 2' and book again by saying your name."),
    ("", ""), (None, ""),
])
def test_spoken_text(text, expected):
    assert spoken_text(text) == expected


def test_full_turn_telegram_confirmation():
    messages = [{"text": "✅ Appointment Confirmed!\nPatient: Ayesha Khan\nDoctor: Dr. Nida\n"
                         "Date/Time: Thursday 19/11/2026 at 10:00am\nBooking ID: APT-3\n"
                         "Please arrive 10 minutes early. Get well soon!"}]
    assert to_speech_text(messages) == (
        "Appointment Confirmed! Patient: Ayesha Khan. Doctor: Doctor Nida. "
        "Date and time: Thursday the 19th of November at 10 a.m. Booking ID: A P T 3. "
        "Please arrive 10 minutes early. Get well soon!")


def test_full_turn_with_buttons_and_echo_dropped():
    messages = [
        {"text": "I heard: I have a fever"},
        {"text": "I'm sorry to hear that. Based on your symptoms, I'd recommend seeing a General Physician.\n"
                 "Which doctor would you prefer? Tap one below or type a name.",
         "buttons": DOCTOR_BUTTONS, "button_type": "vertical"},
        {"text": "Your symptoms sound mild. Rest, stay hydrated, and monitor how you feel."},
    ]
    assert to_speech_text(messages) == (
        "I'm sorry to hear that. Based on your symptoms, I'd recommend seeing a General Physician. "
        "Which doctor would you prefer? You can say: Doctor Hassan, or Doctor Nida. "
        "Your symptoms sound mild. Rest, stay hydrated, and monitor how you feel.")


def test_slot_turn_and_yes_no_turn():
    assert to_speech_text([{"text": "Here are the available slots for Dr. Nida.\nWhich time works for you? "
                                    "Tap one below or type it.", "buttons": SLOT_BUTTONS}]) == (
        "Here are the available slots for Doctor Nida. Which time works for you? "
        "Say one for Thursday 10 a.m., two for Friday 9 a.m., or three for Saturday 2 p.m.")
    assert to_speech_text([{"text": "Perfect - Thursday 19/11/2026 at 10:00am it is!\n"
                                    "Shall I go ahead and confirm this appointment?", "buttons": YES_NO}]) == (
        "Perfect - Thursday the 19th of November at 10 a.m. it is! "
        "Shall I go ahead and confirm this appointment? Say yes to book it, or no.")


def test_custom_only_and_empty_turns_give_nothing():
    assert to_speech_text([{"custom": {"type": "appointment_list"}}]) == ""
    assert to_speech_text([]) == ""
    assert to_speech_text(None) == ""
    assert to_speech_text([{"text": "I heard: hello"}]) == ""


def test_long_turn_is_cut_at_a_sentence():
    long = [{"text": "This is a sentence. " * 200}]
    spoken = to_speech_text(long)
    assert len(spoken) <= 1500
    assert spoken.endswith(".")
