"""Unit tests for the spoken-choice parsing helpers (voice phase, Prompt 3).

Run from the project root in rasa_env:  python -m pytest tests/test_selection.py -q
"""
import pytest

from actions.actions import (
    choose_option,
    match_options,
    parse_choice_number,
    resolve_from_list,
)
from addons.speech_text import clean_transcript

DOCTORS_GP = ["Dr. Hassan", "Dr. Nida"]
DOCTORS_CARDIO = ["Dr. Ahmed", "Dr. Aisha"]
SLOTS_NIDA = ["Thursday 10:00am", "Friday 9:00am", "Saturday 2:00pm"]
SLOTS_AHMED = ["Monday 10:00am", "Wednesday 2:00pm", "Friday 11:00am"]


# ── parse_choice_number ───────────────────────────────────────────────────
@pytest.mark.parametrize("text,expected", [
    ("1", 1), ("2", 2), ("3", 3), ("10", 10),
    ("one", 1), ("two", 2), ("three", 3), ("six", 6), ("seven", 7), ("ten", 10),
    ("number two", 2), ("number 2", 2), ("number one", 1), ("option 3", 3), ("option one", 1),
    ("the first one", 1), ("the second one", 2), ("the third one", 3),
    ("the first one please", 1), ("I'll go with the second one", 2), ("I pick the second one", 2),
    ("the 1st one", 1), ("the 2nd one", 2), ("the 3rd one", 3), ("4th", 4),
    ("Two.", 2), ("The second one.", 2), ("first please", 1),
    ("the last one", None),           # needs count
    ("yes", None), ("Dr. Nida", None), ("", None), (None, None),
    ("the one", None),                # pronoun, not the number
])
def test_parse_choice_number(text, expected):
    assert parse_choice_number(text) == expected


def test_last_one_uses_count():
    assert parse_choice_number("the last one", count=3) == 3
    assert parse_choice_number("last", count=2) == 2


# ── doctor matching ───────────────────────────────────────────────────────
@pytest.mark.parametrize("text,expected", [
    ("Dr. Nida", "Dr. Nida"), ("dr nida", "Dr. Nida"), ("nida", "Dr. Nida"),
    ("Nida.", "Dr. Nida"), ("doctor nida", "Dr. Nida"), ("Doctor Nida please", "Dr. Nida"),
    ("I'd like Hassan", "Dr. Hassan"), ("hassan", "Dr. Hassan"),
])
def test_doctor_text_matches(text, expected):
    assert match_options(text, DOCTORS_GP) == [expected]
    assert resolve_from_list(text, DOCTORS_GP) == expected
    assert choose_option(text, DOCTORS_GP) == (expected, [])


def test_doctor_number_and_ordinal():
    assert choose_option("2", DOCTORS_GP) == ("Dr. Nida", [])
    assert choose_option("the second one", DOCTORS_GP) == ("Dr. Nida", [])
    assert choose_option("the first one", DOCTORS_GP) == ("Dr. Hassan", [])
    assert choose_option("the last one", DOCTORS_GP) == ("Dr. Nida", [])
    assert choose_option("number two", DOCTORS_GP) == ("Dr. Nida", [])


def test_doctor_no_match():
    assert match_options("zara", DOCTORS_GP) == []
    assert choose_option("zara", DOCTORS_GP) == (None, [])
    assert choose_option("3", DOCTORS_GP) == (None, [])   # out of range
    assert choose_option("a", DOCTORS_CARDIO) == (None, [])  # no single-letter substring matches


# ── time-slot matching ────────────────────────────────────────────────────
@pytest.mark.parametrize("text,expected", [
    ("Thursday 10:00am", "Thursday 10:00am"),
    ("thursday 10:00 am", "Thursday 10:00am"),
    ("Thursday", "Thursday 10:00am"),
    ("Thursday at 10", "Thursday 10:00am"),
    ("Thursday ten am", "Thursday 10:00am"),
    ("Thursday at ten", "Thursday 10:00am"),
    ("thursday 10 o'clock", "Thursday 10:00am"),
    ("Thursday ten a m", "Thursday 10:00am"),
    ("Thursday 10am.", "Thursday 10:00am"),
    ("Friday 9", "Friday 9:00am"),
    ("friday, 9:00 am", "Friday 9:00am"),
    ("Saturday 2pm", "Saturday 2:00pm"),
    ("saturday at two", "Saturday 2:00pm"),
    ("Saturday at 2 p.m.", "Saturday 2:00pm"),
    ("2 pm", "Saturday 2:00pm"),           # time only, unique
    ("ten am", "Thursday 10:00am"),
    ("Thu 10am", "Thursday 10:00am"),
])
def test_slot_text_matches(text, expected):
    assert match_options(text, SLOTS_NIDA) == [expected]
    assert choose_option(text, SLOTS_NIDA) == (expected, [])


def test_slot_numbers_still_work_and_are_not_times():
    assert choose_option("2", SLOTS_NIDA) == ("Friday 9:00am", [])
    assert choose_option("two", SLOTS_NIDA) == ("Friday 9:00am", [])
    assert choose_option("the second one", SLOTS_NIDA) == ("Friday 9:00am", [])
    assert choose_option("the last one", SLOTS_NIDA) == ("Saturday 2:00pm", [])
    assert choose_option("option 3", SLOTS_NIDA) == ("Saturday 2:00pm", [])
    assert choose_option("number one", SLOTS_NIDA) == ("Thursday 10:00am", [])
    assert choose_option("Two.", SLOTS_NIDA) == ("Friday 9:00am", [])


def test_slot_mismatches():
    assert match_options("Thursday 11am", SLOTS_NIDA) == []     # wrong hour
    assert match_options("Thursday 10pm", SLOTS_NIDA) == []     # wrong half of the day
    assert match_options("Monday", SLOTS_NIDA) == []            # no such day
    assert choose_option("Monday 10:00am", SLOTS_NIDA) == (None, [])
    assert choose_option("4", SLOTS_NIDA) == (None, [])
    assert choose_option("yes", SLOTS_NIDA) == (None, [])


def test_ambiguous_slot_asks_instead_of_guessing():
    slots = ["Monday 10:00am", "Monday 2:00pm", "Friday 11:00am"]
    assert match_options("Monday", slots) == ["Monday 10:00am", "Monday 2:00pm"]
    assert choose_option("Monday", slots) == (None, ["Monday 10:00am", "Monday 2:00pm"])
    # adding the time resolves it
    assert choose_option("Monday at two", slots) == ("Monday 2:00pm", [])
    assert choose_option("monday 10", slots) == ("Monday 10:00am", [])
    # "10" matches a 10 am slot on two days: ambiguous
    two_tens = ["Monday 10:00am", "Thursday 10:00am"]
    assert choose_option("ten am", two_tens) == (None, two_tens)


def test_ambiguous_doctor_asks():
    assert choose_option("Ahmed or Aisha", DOCTORS_CARDIO) == (None, DOCTORS_CARDIO)


# ── clean_transcript ──────────────────────────────────────────────────────
DOCS = ["Ahmed", "Aisha", "Sara", "Bilal", "Hassan", "Nida", "Kamran", "Zara"]


@pytest.mark.parametrize("text,expected", [
    ("Yes.", "Yes"),
    ("No.", "No"),
    ("The second one.", "The second one"),
    ("Yes, book it!", "Yes, book it"),
    ("  the first one?  ", "the first one"),
    ("I have a fever and a sore throat.", "I have a fever and a sore throat."),  # > 3 words: kept
    ("doctor nida", "Dr. Nida"),
    ("Doctor Nida.", "Dr. Nida"),
    ("book an appointment with doctor nida", "book an appointment with Dr. Nida"),
    ("Book an appointment with Dr. Nida.", "Book an appointment with Dr. Nida."),
    ("doctor who", "doctor who"),              # unknown name untouched
    ("Thursday at ten.", "Thursday at ten"),
    # KI-10: spoken dates and times as Whisper writes them
    ("1030", "10:30"),
    ("15 0 0", "15:00"),
    ("10 30.", "10:30"),
    ("930 p.m.", "9:30 pm"),
    ("14 slash 0 1 slash 2027", "14/01/2027"),
    ("0 3 slash 0 2 slash 2027.", "03/02/2027"),
    ("On 14 slash 0 1 slash 2027 please.", "On 14/01/2027 please"),  # now 3 words
    ("2", "2"),                                # a list choice, not a time
    ("12", "12"),
    ("2560", "2560"),                          # not a valid time: untouched
    ("99 slash 1 slash 2027", "99 slash 1 slash 2027"),
    ("I have 2 kids", "I have 2 kids"),
    ("P1001", "P1001"),
    ("", ""), (None, ""),
])
def test_clean_transcript(text, expected):
    assert clean_transcript(text, DOCS) == expected


def test_clean_transcript_uses_real_doctor_list():
    assert clean_transcript("doctor kamran") == "Dr. Kamran"
