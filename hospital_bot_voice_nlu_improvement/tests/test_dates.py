"""Unit tests for the date/time helpers in actions/actions.py.

Run from the project root in rasa_env:  python -m pytest tests/test_dates.py -q
"""
from datetime import date, datetime, time

import pytest

from actions.actions import (
    _parse_time,
    _same_slot,
    appointment_datetime,
    describe_date,
    format_date,
    normalize_appointment_id,
    resolve_appointment_date,
)

THU_MORNING = datetime(2026, 11, 12, 9, 0)      # a Thursday, before 10am
THU_EVENING = datetime(2026, 11, 12, 18, 31)    # the live-test case from 2026-10-29


# ── resolve_appointment_date ──────────────────────────────────────────────
def test_weekday_today_counts_if_time_not_passed():
    assert resolve_appointment_date("Thursday", "10:00am", THU_MORNING) == date(2026, 11, 12)


def test_weekday_rolls_to_next_week_if_time_passed_today():
    assert resolve_appointment_date("Thursday", "10:00am", THU_EVENING) == date(2026, 11, 19)


def test_weekday_without_time_is_today_on_that_weekday():
    assert resolve_appointment_date("Thursday", None, THU_EVENING) == date(2026, 11, 12)


@pytest.mark.parametrize("day,expected", [
    ("Friday", date(2026, 11, 13)), ("Saturday", date(2026, 11, 14)), ("Monday", date(2026, 11, 16)),
    ("wednesday", date(2026, 11, 18)), ("thu", date(2026, 11, 12)), ("Fri.", date(2026, 11, 13)),
])
def test_other_weekdays_resolve_forward(day, expected):
    assert resolve_appointment_date(day, "10:00am", THU_MORNING) == expected


def test_today_tomorrow_and_explicit_dates():
    assert resolve_appointment_date("today", None, THU_MORNING) == date(2026, 11, 12)
    assert resolve_appointment_date("tomorrow", None, THU_MORNING) == date(2026, 11, 13)
    assert resolve_appointment_date("25/12/2026", None, THU_MORNING) == date(2026, 12, 25)
    assert resolve_appointment_date("05/11/2026", None, THU_MORNING) == date(2026, 11, 5)   # day first
    assert resolve_appointment_date("2026-12-25", None, THU_MORNING) == date(2026, 12, 25)


def test_unreadable_dates_give_none():
    assert resolve_appointment_date("garbage", None, THU_MORNING) is None
    assert resolve_appointment_date("", None, THU_MORNING) is None
    assert resolve_appointment_date(None, None, THU_MORNING) is None


# ── appointment_datetime / describe_date ──────────────────────────────────
def test_appointment_datetime_combines_date_and_time():
    assert appointment_datetime("Thursday", "10:00am", THU_EVENING) == datetime(2026, 11, 19, 10, 0)
    assert appointment_datetime("19/11/2026", "2:30 PM", THU_EVENING) == datetime(2026, 11, 19, 14, 30)
    # unknown time counts as end of day; unreadable date is None
    assert appointment_datetime("19/11/2026", "ten", THU_EVENING) == datetime(2026, 11, 19, 23, 59)
    assert appointment_datetime("garbage", "10:00am", THU_EVENING) is None


def test_describe_date():
    assert describe_date(date(2026, 11, 5)) == "Thursday 05/11/2026"
    assert describe_date(date(2026, 11, 16)) == "Monday 16/11/2026"


# ── _same_slot (uses the real clock, so derive the expected date) ─────────
def test_same_slot_matches_only_the_chosen_slot():
    chosen = resolve_appointment_date("Thursday", "10:00am").strftime("%d/%m/%Y")
    assert _same_slot("Thursday 10:00am", chosen, "10:00am") is True
    assert _same_slot("Thursday 10:00am", chosen, "9:00am") is False
    assert _same_slot("Friday 9:00am", chosen, "10:00am") is False
    assert _same_slot("Thursday 10:00am", None, "10:00am") is False
    assert _same_slot("", chosen, "10:00am") is False


# ── format_date / _parse_time ────────────────────────────────────────────
def test_format_date_normalises_to_dd_mm_yyyy():
    assert format_date("2026-12-25") == "25/12/2026"
    assert format_date("25 Dec 2026") == "25/12/2026"
    assert format_date("25/12/2026") == "25/12/2026"
    assert format_date("not a date at all") == "not a date at all"
    assert format_date("") == ""


@pytest.mark.parametrize("text,expected", [
    ("14:30", time(14, 30)), ("2:30 PM", time(14, 30)), ("2:30pm", time(14, 30)),
    ("9am", time(9, 0)), ("10:00am", time(10, 0)), ("10:00 AM", time(10, 0)), ("9:00 am", time(9, 0)),
    ("PM", None), ("ten", None), ("", None), ("25/12/2026", None),
])
def test_parse_time(text, expected):
    assert _parse_time(text) == expected


# ── normalize_appointment_id ──────────────────────────────────────────────
@pytest.mark.parametrize("raw,expected", [
    ("APT-3", "APT-3"), ("apt-3", "APT-3"), ("apt 3", "APT-3"), ("APT3", "APT-3"),
    ("a p t 3", "APT-3"), ("A.P.T. 12", "APT-12"), ("A1234", "A1234"), (" apt-7 ", "APT-7"),
])
def test_normalize_appointment_id(raw, expected):
    assert normalize_appointment_id(raw) == expected
