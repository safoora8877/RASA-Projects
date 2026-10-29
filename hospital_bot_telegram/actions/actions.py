# actions/actions.py
#
# ══════════════════════════════════════════════════════════════════
# What's in this file, and which slots each action reads/sets
# ══════════════════════════════════════════════════════════════════
#
# Original symptom-first booking flow:
#   ActionRecommendDoctor   reads: symptom            sets: recommended_specialization,
#                                                            doctor_options, awaiting_selection
#   ActionShowSlots         reads: doctor_name,        sets: doctor_name (normalized to its
#                                  recommended_specialization   canonical "Dr. <Name>" form),
#                                                            time_options, awaiting_selection
#                           Resolves whatever the user typed ("dr nida", "Nida", "DR. HASSAN")
#                           against DOCTORS[specialization] via resolve_doctor_name() before
#                           doing the slots lookup - a raw string match used to throw a
#                           misleading "couldn't find slots" for any case/punctuation
#                           difference from the stored "Dr. Nida"-style key, even though the
#                           doctor was right there in the list just shown (fixed 2026-10-12).
#   ActionHandleSelection   reads: awaiting_selection, sets: doctor_name / appointment_date /
#                                  doctor_options, time_options   appointment_time / awaiting_selection
#                           Accepts a number/ordinal (parse_choice_number) OR the option's own
#                           text (resolve_from_list - also what makes a button click work, since
#                           clicking just re-sends that option's text as the next message) -
#                           previously only numbers worked despite the bot's own prompt inviting
#                           either (fixed 2026-10-12).
#   ActionConfirmBooking    reads: doctor_name, appointment_date,  sets: appointment_id,
#                                  appointment_time, patient_name        returning_patient,
#                                                                        (clears) doctor_options,
#                                                                        time_options, awaiting_selection
#                           Books for real via _book_real_appointment() (shared with
#                           ActionBookAppointment below) - POSTs to the mock API and persists a
#                           real APT-N appointment, instead of the old fabricated-and-never-
#                           stored booking ID. If patient_name isn't known yet, hands off to
#                           confirm_booking_form (FollowupAction) to collect it first, the same
#                           pattern used by action_check_appointment/check_appointment_form
#                           (fixed 2026-10-12 - see ISSUES_AND_FIXES.md).
#
# New: API-integrated actions + appointment_form (see the detailed comment
# block above that section, further down this file, for the full list).
#
# All external calls go through the api_get/api_post helpers below, which
# never raise: a failed call (timeout, connection error, non-200, bad JSON)
# is logged and returns None, and every action that calls them dispatches a
# friendly fallback message (utter_api_error, or a more specific one) rather
# than crashing or fabricating data.
# ══════════════════════════════════════════════════════════════════

import logging
import os
import re
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional, Text

import requests
from dateutil import parser as dateutil_parser

from rasa_sdk import Action, Tracker
from rasa_sdk.executor import CollectingDispatcher
from rasa_sdk.events import SlotSet, FollowupAction
from rasa_sdk.forms import FormValidationAction

logger = logging.getLogger(__name__)

# ── External hospital API configuration ──────────────────────────
# Placeholder base URL — swap this (via the HOSPITAL_API_BASE_URL env var,
# or by editing the default below) for the real endpoint once it exists.
# The auth token is NEVER hardcoded: it's read from HOSPITAL_API_KEY at
# call time. If it isn't set, requests still go out (useful against a local
# mock server that doesn't require auth) just without an Authorization header.
HOSPITAL_API_BASE_URL = os.environ.get("HOSPITAL_API_BASE_URL", "http://hospital-api.local")
API_TIMEOUT_SECONDS = 5


def _auth_headers() -> Dict[str, str]:
    """Build request headers, attaching a bearer token if one is configured."""
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("HOSPITAL_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def api_get(endpoint: str, params: Optional[Dict[str, Any]] = None) -> Optional[Any]:
    """
    GET <HOSPITAL_API_BASE_URL><endpoint>.

    Returns the parsed JSON body on a 200 response, or None on any failure
    (timeout, connection error, non-200 status, non-JSON body) — every
    failure is logged here so callers don't each need their own try/except.
    Callers should treat None as "couldn't reach the hospital system" and
    show a friendly fallback instead of crashing.
    """
    url = f"{HOSPITAL_API_BASE_URL}{endpoint}"
    try:
        response = requests.get(
            url, headers=_auth_headers(), params=params, timeout=API_TIMEOUT_SECONDS
        )
    except requests.exceptions.Timeout:
        logger.error("Hospital API GET %s timed out after %ss", url, API_TIMEOUT_SECONDS)
        return None
    except requests.exceptions.RequestException as exc:
        logger.error("Hospital API GET %s failed: %s", url, exc)
        return None

    if response.status_code != 200:
        logger.error(
            "Hospital API GET %s returned status %s: %s",
            url, response.status_code, response.text[:500],
        )
        return None

    try:
        return response.json()
    except ValueError:
        logger.error("Hospital API GET %s returned a non-JSON body", url)
        return None


def api_post(endpoint: str, payload: Optional[Dict[str, Any]] = None) -> Optional[Any]:
    """
    POST <HOSPITAL_API_BASE_URL><endpoint> with a JSON payload.
    Same success/failure contract as api_get: parsed JSON on success
    (200/201), None (logged) on any failure.
    """
    url = f"{HOSPITAL_API_BASE_URL}{endpoint}"
    try:
        response = requests.post(
            url, headers=_auth_headers(), json=payload or {}, timeout=API_TIMEOUT_SECONDS
        )
    except requests.exceptions.Timeout:
        logger.error("Hospital API POST %s timed out after %ss", url, API_TIMEOUT_SECONDS)
        return None
    except requests.exceptions.RequestException as exc:
        logger.error("Hospital API POST %s failed: %s", url, exc)
        return None

    if response.status_code not in (200, 201):
        logger.error(
            "Hospital API POST %s returned status %s: %s",
            url, response.status_code, response.text[:500],
        )
        return None

    try:
        return response.json()
    except ValueError:
        logger.error("Hospital API POST %s returned a non-JSON body", url)
        return None


def format_date(date_str: str) -> str:
    """
    Normalize a date string to DD/MM/YYYY.

    Accepts most formats dateutil can parse (ISO, "25 Dec 2026",
    "12/25/2026", "tomorrow" won't parse but "25/12/2026" will, etc.).
    Returns the original string unchanged if it can't be parsed, rather
    than raising — callers decide whether that's fatal.
    """
    if not date_str:
        return date_str
    try:
        parsed = dateutil_parser.parse(str(date_str), dayfirst=True, fuzzy=True)
        return parsed.strftime("%d/%m/%Y")
    except (ValueError, OverflowError, TypeError) as exc:
        logger.warning("Could not parse date '%s': %s", date_str, exc)
        return date_str


def _parse_time(time_str: str):
    """
    Parse a time string like '14:30', '2:30 PM', '2:30pm', '9am' into a
    datetime.time, or return None if it doesn't look like a recognizable
    time at all (used by ValidateAppointmentForm.validate_appointment_time).
    """
    if not time_str:
        return None
    candidate = str(time_str).strip()
    known_formats = ["%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p", "%H.%M"]
    for fmt in known_formats:
        try:
            return datetime.strptime(candidate.upper(), fmt).time()
        except ValueError:
            continue
    # Loose fallback for shapes like "9:00 am" that don't hit an exact
    # strptime format — restricted to a time-shaped regex first so we don't
    # accidentally accept e.g. a bare date string as a "time".
    if re.match(r"^\d{1,2}[:.]\d{2}\s*(am|pm|AM|PM)?$", candidate):
        try:
            return dateutil_parser.parse(candidate).time()
        except (ValueError, OverflowError):
            return None
    return None


# ── Resolving slot dates to real calendar dates (fixed 2026-10-29) ──
# Doctor slots are stored as "<Weekday> <time>" ("Thursday 10:00am"). The
# day name used to be stored as-is and only turned into a date at booking
# time by dateutil, which maps a bare weekday to the CURRENT week's
# occurrence - so "Thursday 10:00am" picked on Thursday at 6:31 PM was booked
# for that same morning, already in the past. These helpers always resolve a
# weekday to the next occurrence that is still in the future.
WEEKDAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAY_ABBREVIATIONS = {
    "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3,
    "fri": 4, "sat": 5, "sun": 6,
}


def _weekday_index(text: str) -> Optional[int]:
    word = re.sub(r"[^a-z]", "", (text or "").lower())
    if word in WEEKDAY_NAMES:
        return WEEKDAY_NAMES.index(word)
    return WEEKDAY_ABBREVIATIONS.get(word)


def resolve_appointment_date(
    date_str: Any, time_str: Any = None, now: Optional[datetime] = None
) -> Optional[date]:
    """
    Turn a slot date into a real calendar date, or None if it can't be read.

    - A weekday name ("Thursday") becomes its next occurrence. Today counts
      only if the given time hasn't passed yet; with no time, today counts.
    - "today" / "tomorrow" are understood.
    - Anything else goes through dateutil (day first, e.g. 05/11/2026).
    """
    if not date_str:
        return None
    now = now or datetime.now()
    raw = str(date_str).strip()
    slot_time = _parse_time(str(time_str)) if time_str else None

    weekday = _weekday_index(raw)
    if weekday is not None:
        days_ahead = (weekday - now.weekday()) % 7
        resolved = now.date() + timedelta(days=days_ahead)
        if days_ahead == 0 and slot_time is not None and datetime.combine(resolved, slot_time) <= now:
            resolved += timedelta(days=7)
        return resolved
    if raw.lower() == "today":
        return now.date()
    if raw.lower() == "tomorrow":
        return now.date() + timedelta(days=1)
    try:
        return dateutil_parser.parse(raw, dayfirst=True, fuzzy=True).date()
    except (ValueError, OverflowError, TypeError):
        return None


def appointment_datetime(
    date_str: Any, time_str: Any, now: Optional[datetime] = None
) -> Optional[datetime]:
    """Date + time of an appointment. Unknown time counts as end of day."""
    resolved = resolve_appointment_date(date_str, time_str, now)
    if resolved is None:
        return None
    slot_time = _parse_time(str(time_str)) if time_str else None
    return datetime.combine(resolved, slot_time or time(23, 59))


def describe_date(value: date) -> str:
    """'Thursday 05/11/2026' - weekday plus the actual date."""
    return f"{value.strftime('%A')} {value.strftime('%d/%m/%Y')}"


def _same_slot(option: str, appointment_date: Any, appointment_time: Any) -> bool:
    """True if a "<Weekday> <time>" option is the slot already chosen."""
    if not option or not appointment_date or not appointment_time or " " not in option:
        return False
    day_part, time_part = option.split(" ", 1)
    if time_part.strip().lower() != str(appointment_time).strip().lower():
        return False
    resolved = resolve_appointment_date(day_part, time_part)
    return resolved is not None and resolved == resolve_appointment_date(appointment_date)

# ── Doctor database ──────────────────────────────────────────────
# In a real system this would connect to an actual database
DOCTORS = {
    "Cardiologist": {
        "doctors": ["Dr. Ahmed", "Dr. Aisha"],
        "slots": {
            "Dr. Ahmed": ["Monday 10:00am", "Wednesday 2:00pm", "Friday 11:00am"],
            "Dr. Aisha": ["Tuesday 9:00am", "Thursday 3:00pm", "Saturday 10:00am"]
        }
    },
    "Dermatologist": {
        "doctors": ["Dr. Sara", "Dr. Bilal"],
        "slots": {
            "Dr. Sara": ["Monday 11:00am", "Wednesday 4:00pm"],
            "Dr. Bilal": ["Tuesday 10:00am", "Friday 2:00pm"]
        }
    },
    "General Physician": {
        "doctors": ["Dr. Hassan", "Dr. Nida"],
        "slots": {
            "Dr. Hassan": ["Monday 9:00am", "Tuesday 11:00am", "Wednesday 1:00pm"],
            "Dr. Nida": ["Thursday 10:00am", "Friday 9:00am", "Saturday 2:00pm"]
        }
    },
    "Orthopedic": {
        "doctors": ["Dr. Kamran"],
        "slots": {
            "Dr. Kamran": ["Tuesday 2:00pm", "Thursday 11:00am", "Saturday 9:00am"]
        }
    },
    "Psychiatrist": {
        "doctors": ["Dr. Zara"],
        "slots": {
            "Dr. Zara": ["Monday 3:00pm", "Wednesday 10:00am", "Friday 4:00pm"]
        }
    }
}

# ── Symptom → Specialization mapping ─────────────────────────────
SYMPTOM_MAP = {
    "chest pain": "Cardiologist",
    "heart palpitations": "Cardiologist",
    "shortness of breath": "Cardiologist",
    "high blood pressure": "Cardiologist",
    "fever": "General Physician",
    "flu": "General Physician",
    "headache": "General Physician",
    "stomach hurts": "General Physician",
    "diabetes": "General Physician",
    "skin rash": "Dermatologist",
    "acne": "Dermatologist",
    "back is hurting": "Orthopedic",
    "joint pain": "Orthopedic",
    "knee hurts": "Orthopedic",
    "knee pain": "Orthopedic",
    "broken bone": "Orthopedic",
    "anxious": "Psychiatrist",
    "stressed": "Psychiatrist",
    "depression": "Psychiatrist",
    "migraines": "Psychiatrist",
    "cough": "General Physician",
    "dizzy": "General Physician",
    "sore throat": "General Physician",
    "vomiting": "General Physician",
    "nausea": "General Physician",
    "diarrhea": "General Physician",
    "runny nose": "General Physician",
    "tired all the time": "General Physician",
    "vision is blurry": "General Physician",
    "blurred vision": "General Physician",
    "can't see properly": "General Physician"
}

# Words users say instead of a raw digit when picking from a numbered list
ORDINAL_WORDS = {
    "first": 1, "one": 1, "1st": 1,
    "second": 2, "two": 2, "2nd": 2,
    "third": 3, "three": 3, "3rd": 3,
    "fourth": 4, "four": 4, "4th": 4,
    "fifth": 5, "five": 5, "5th": 5,
}


def parse_choice_number(text: str):
    """Pull a 1-based choice index out of free text like '2', 'the first one', 'number two'."""
    text = (text or "").lower()
    digit_match = re.search(r"\d+", text)
    if digit_match:
        return int(digit_match.group())
    for word, num in ORDINAL_WORDS.items():
        if re.search(rf"\b{word}\b", text):
            return num
    return None


def format_doctor_directory(indent: str = "  ") -> str:
    lines = []
    for specialization, info in DOCTORS.items():
        lines.append(f"{indent}• {specialization}: {', '.join(info['doctors'])}")
    return "\n".join(lines)


# ── Channel helpers (Telegram phase) ─────────────────────────────
# Rasa's Telegram connector sends every blank-line-separated paragraph of a
# plain-text message as a SEPARATE Telegram message, ignores `custom`
# (json_message) payloads that aren't Telegram API calls, and shows Markdown
# literally. Actions use these helpers to send compact, text-only output on
# Telegram while keeping the web widget's output (REST channel) unchanged.
TELEGRAM_CALLBACK_DATA_LIMIT = 64  # bytes - Telegram's callback_data limit

YES_NO_BUTTONS = [
    {"title": "Yes, book it", "payload": "/confirm"},
    {"title": "No", "payload": "/deny"},
]


def is_telegram(tracker: Tracker) -> bool:
    return tracker.get_latest_input_channel() == "telegram"


def option_buttons(options: List[str], numbered: bool = False) -> List[Dict[str, str]]:
    """
    One button per option, titled with the option's text.

    Payload is the option's own text by default (doctor buttons: classified
    as select_doctor, same as typing the name). With numbered=True, or when
    the text exceeds Telegram's 64-byte callback_data limit, the payload is
    the option's 1-based number instead: classified as select_option and
    resolved by action_handle_selection against doctor_options/time_options.
    Time-slot buttons use numbered=True because a clicked "Monday 10:00am"
    is classified as select_time without its date/time entities extracted,
    so the confirm step had no date/time to book (found 2026-10-20).
    """
    buttons = []
    for i, option in enumerate(options):
        fits = len(option.encode("utf-8")) <= TELEGRAM_CALLBACK_DATA_LIMIT
        payload = option if fits and not numbered else str(i + 1)
        buttons.append({"title": option, "payload": payload})
    return buttons


def resolve_doctor_name(raw_name: str, specialization: str) -> Optional[str]:
    """
    Match free-typed text like "dr nida", "Nida", "DR. HASSAN" against the
    canonical "Dr. <Name>" keys DOCTORS[specialization] stores slots under.
    Returns the canonical name, or None if nothing in that specialization's
    list plausibly matches (a genuinely unknown/mistyped doctor).
    """
    if not raw_name or specialization not in DOCTORS:
        return None

    def normalize(name: str) -> str:
        name = re.sub(r"[^a-z\s]", "", name.lower()).strip()
        return re.sub(r"^dr\s+", "", name).strip()

    target = normalize(raw_name)
    if not target:
        return None

    for doctor in DOCTORS[specialization]["doctors"]:
        doctor_normalized = normalize(doctor)
        if target == doctor_normalized or target in doctor_normalized:
            return doctor
    return None


def resolve_from_list(raw_text: str, options: List[str]) -> Optional[str]:
    """
    Match free text against a list of options already shown to the user
    (doctor names or time slots) - exact match first, then a punctuation-
    AND-whitespace-insensitive comparison (so "friday, 9:00 am" matches
    "Friday 9:00am" despite the comma and extra space). Used by
    ActionHandleSelection as a fallback alongside parse_choice_number, so a
    shown numbered list can always be answered either by number, by typing
    the option itself, or by clicking a button (a click just re-sends the
    option's own text as the next message, so it goes through this same
    path).
    """
    if not raw_text or not options:
        return None

    def normalize(text: str) -> str:
        return re.sub(r"[^\w]", "", text.lower())

    target = normalize(raw_text)
    if not target:
        return None

    for option in options:
        option_normalized = normalize(option)
        if target == option_normalized or target in option_normalized or option_normalized in target:
            return option
    return None


# ── Action 1: Recommend doctor based on symptom ──────────────────
class ActionRecommendDoctor(Action):

    def name(self) -> str:
        return "action_recommend_doctor"  # must match domain.yml exactly

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> list:

        symptom = tracker.get_slot("symptom")
        latest_intent = tracker.latest_message.get("intent", {}).get("name")

        if not symptom:
            if latest_intent == "ask_available_doctors":
                # User asked for the doctor list directly, with no symptom
                # mentioned yet — show the full directory instead of just
                # repeating "tell me your symptoms".
                if is_telegram(tracker):
                    # Single newlines only - one Telegram message, not three.
                    dispatcher.utter_message(
                        text="Here's our full list of doctors:\n"
                             f"{format_doctor_directory(indent='')}\n"
                             "Tell me your symptoms and I can recommend the right one, "
                             "or just tell me which doctor you'd like to see."
                    )
                else:
                    dispatcher.utter_message(
                        text="Here's our full list of doctors:\n\n"
                             f"{format_doctor_directory()}\n\n"
                             "Tell me your symptoms and I can recommend the right one, "
                             "or just tell me which doctor you'd like to see."
                    )
            else:
                dispatcher.utter_message(
                    text="I'm sorry to hear you're not feeling well. Could you tell me "
                         "a bit more - for example, do you have a fever, chest pain, "
                         "a headache, or something else?"
                )
            return []

        # Match symptom to specialization
        specialization = None
        for key in SYMPTOM_MAP:
            if key.lower() in symptom.lower():
                specialization = SYMPTOM_MAP[key]
                break

        # Default to General Physician if no match found
        if not specialization:
            specialization = "General Physician"

        # Get list of available doctors for that specialization
        available_doctors = DOCTORS[specialization]["doctors"]
        doctors_list = "\n".join(
            [f"  {i+1}. {doc}" for i, doc in enumerate(available_doctors)]
        )

        if is_telegram(tracker):
            # Buttons replace the numbered list on Telegram; vertical layout
            # so labels aren't truncated on a phone.
            dispatcher.utter_message(
                text=f"I'm sorry to hear that. Based on your symptoms, I'd recommend seeing "
                     f"a {specialization}.\n"
                     f"Which doctor would you prefer? Tap one below or type a name.",
                buttons=option_buttons(available_doctors),
                button_type="vertical",
            )
        else:
            dispatcher.utter_message(
                text=f"I'm sorry to hear that. Based on your symptoms, I'd recommend seeing "
                     f"a {specialization}.\n\n"
                     f"Available doctors:\n{doctors_list}\n\n"
                     f"Which doctor would you prefer? Tap one below, type a name, or just the number.",
                buttons=option_buttons(available_doctors),
            )

        return [
            SlotSet("recommended_specialization", specialization),
            SlotSet("doctor_options", available_doctors),
            SlotSet("awaiting_selection", "doctor"),
        ]


# ── Action 2: Show available time slots for chosen doctor ─────────
class ActionShowSlots(Action):

    def name(self) -> str:
        return "action_show_slots"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> list:

        doctor_name = tracker.get_slot("doctor_name")
        specialization = tracker.get_slot("recommended_specialization")

        if not doctor_name or not specialization:
            dispatcher.utter_message(
                text="I couldn't quite catch which doctor you meant. Could you say the "
                     "doctor's name, or pick a number from the list I showed you?"
            )
            return []

        # doctor_name as typed (e.g. "dr nida") rarely matches the exact
        # "Dr. Nida" key this dict is stored under - resolve it first rather
        # than doing a raw dict lookup, which used to throw KeyError for any
        # case/punctuation difference and then claim (misleadingly) that the
        # doctor had no slots, when really the doctor just wasn't found at
        # all. select_doctor/ask_available_doctors already showed the user a
        # real list a moment earlier, so an exact match is the fast path.
        specialization_doctors = DOCTORS.get(specialization, {})
        canonical_name = (
            doctor_name if doctor_name in specialization_doctors.get("slots", {})
            else resolve_doctor_name(doctor_name, specialization)
        )

        if canonical_name is None:
            available = ", ".join(specialization_doctors.get("doctors", []))
            dispatcher.utter_message(
                text=f"I don't have a doctor named \"{doctor_name}\" under {specialization}. "
                     f"The doctors I have are: {available}."
            )
            return []

        time_slots = specialization_doctors["slots"][canonical_name]
        slots_list = "\n".join(
            [f"  {i+1}. {slot}" for i, slot in enumerate(time_slots)]
        )
        if is_telegram(tracker):
            dispatcher.utter_message(
                text=f"Here are the available slots for {canonical_name}.\n"
                     f"Which time works for you? Tap one below or type it.",
                buttons=option_buttons(time_slots, numbered=True),
                button_type="vertical",
            )
        else:
            dispatcher.utter_message(
                text=f"Here are the available slots for {canonical_name}:\n\n"
                     f"{slots_list}\n\n"
                     f"Which time works for you? Tap one below, type it directly, or just the number.",
                buttons=option_buttons(time_slots, numbered=True),
            )
        return [
            SlotSet("doctor_name", canonical_name),
            SlotSet("time_options", time_slots),
            SlotSet("awaiting_selection", "time"),
        ]


# ── Action 3: Resolve a bare number/ordinal reply ("2", "the first one") ──
class ActionHandleSelection(Action):

    def name(self) -> str:
        return "action_handle_selection"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> list:

        awaiting = tracker.get_slot("awaiting_selection")
        user_text = tracker.latest_message.get("text", "")
        choice = parse_choice_number(user_text)

        def pick(options: List[str]) -> Optional[str]:
            by_number = options[choice - 1] if choice and 1 <= choice <= len(options) else None
            return by_number or resolve_from_list(user_text, options)

        if awaiting not in ("doctor", "time"):
            # Nothing is being chosen right now. This is almost always a
            # second tap on an older button: Telegram keeps old buttons
            # clickable, and a slow reply makes people tap twice (seen live
            # 2026-10-29: two separate "1" taps 5 s apart, the second one
            # answered with "not sure what that number refers to"). Resolve
            # it against the most recent list instead of failing.
            time_options = tracker.get_slot("time_options") or []
            doctor_options = tracker.get_slot("doctor_options") or []
            if time_options and pick(time_options):
                if _same_slot(
                    pick(time_options),
                    tracker.get_slot("appointment_date"),
                    tracker.get_slot("appointment_time"),
                ):
                    return []  # repeated tap on the slot already chosen
                awaiting = "time"  # a different slot: the user changed their mind
            elif doctor_options and pick(doctor_options):
                if pick(doctor_options) == tracker.get_slot("doctor_name"):
                    return []  # repeated tap on the doctor already chosen
                awaiting = "doctor"

        if awaiting == "doctor":
            options = tracker.get_slot("doctor_options") or []
            # Tries a number/ordinal first, then falls back to matching the
            # raw text against the options themselves - this is also what
            # makes a button click (which just re-sends its own label as
            # the next message) work, and fixes a real reported bug where
            # typing the option's text directly ("friday, 9:00 am") was
            # rejected with "please pick a number" even though the bot's
            # own prompt invited exactly that.
            selected = options[choice - 1] if choice and 1 <= choice <= len(options) else None
            if not selected:
                selected = resolve_from_list(user_text, options)
            if not selected:
                dispatcher.utter_message(
                    text=f"Please pick a number between 1 and {len(options)}, "
                         f"or just type the doctor's name."
                )
                return []

            doctor_name = selected
            specialization = tracker.get_slot("recommended_specialization")
            time_slots = DOCTORS.get(specialization, {}).get("slots", {}).get(doctor_name, [])

            dispatcher.utter_message(text=f"Great choice! You've selected {doctor_name}.")

            events = [
                SlotSet("doctor_name", doctor_name),
                SlotSet("awaiting_selection", None),
            ]

            if time_slots:
                slots_list = "\n".join(
                    f"  {i+1}. {slot}" for i, slot in enumerate(time_slots)
                )
                if is_telegram(tracker):
                    dispatcher.utter_message(
                        text=f"Here are {doctor_name}'s available slots.\n"
                             f"Which time works for you? Tap one below or type it.",
                        buttons=option_buttons(time_slots, numbered=True),
                        button_type="vertical",
                    )
                else:
                    dispatcher.utter_message(
                        text=f"Here are {doctor_name}'s available slots:\n\n{slots_list}\n\n"
                             f"Which time works for you? Tap one below, type it, or just the number.",
                        buttons=option_buttons(time_slots, numbered=True),
                    )
                events.append(SlotSet("time_options", time_slots))
                events.append(SlotSet("awaiting_selection", "time"))

            return events

        elif awaiting == "time":
            options = tracker.get_slot("time_options") or []
            selected = options[choice - 1] if choice and 1 <= choice <= len(options) else None
            if not selected:
                selected = resolve_from_list(user_text, options)
            if not selected:
                dispatcher.utter_message(
                    text=f"Please pick a number between 1 and {len(options)}, "
                         f"or type the day and time directly."
                )
                return []

            chosen_slot = selected
            day_part, time_part = chosen_slot.split(" ", 1)
            # Store the real next-future date (DD/MM/YYYY), not the bare day
            # name, so booking, confirmation and "check" all agree on it.
            resolved = resolve_appointment_date(day_part, time_part)
            date_value = resolved.strftime("%d/%m/%Y") if resolved else day_part
            shown = f"{describe_date(resolved)} at {time_part}" if resolved else chosen_slot

            if is_telegram(tracker):
                dispatcher.utter_message(
                    text=f"Perfect - {shown} it is!\n"
                         f"Shall I go ahead and confirm this appointment?",
                    buttons=YES_NO_BUTTONS,
                )
            else:
                dispatcher.utter_message(text=f"Perfect - {shown} it is!")
                dispatcher.utter_message(text="Shall I go ahead and confirm this appointment?")

            return [
                SlotSet("appointment_date", date_value),
                SlotSet("appointment_time", time_part),
                SlotSet("awaiting_selection", None),
            ]

        dispatcher.utter_message(
            text="Sorry, I'm not sure what that number refers to. Could you tell me your "
                 "symptoms, or which doctor/time you'd like?"
        )
        return []


def _book_real_appointment(
    dispatcher: CollectingDispatcher,
    patient_name: str,
    doctor_name: str,
    appointment_date: str,
    appointment_time: str,
    send_card: bool = True,
) -> Optional[str]:
    """
    Shared by ActionBookAppointment (appointment_form) and
    ActionConfirmBooking (legacy symptom-first flow) - both now end in a
    REAL POST /appointments, so either path produces a persisted, real
    APT-N booking instead of the legacy flow's old fabricated-and-never-
    stored booking ID. Also sends the structured "appointment_confirmed"
    custom payload web/index.html reads to offer generating an appointment
    card. Returns the real appointment_id on success; on any failure (API
    unreachable, or a malformed response with no id) dispatches
    utter_api_error itself and returns None, so callers just check for None.

    send_card=False skips the custom payload (callers pass it on Telegram,
    which drops non-Telegram custom payloads; the booking ID is shown in
    the confirmation text there instead).
    """
    # Weekday names resolve to their next future date (see
    # resolve_appointment_date); anything unreadable is passed on as before.
    resolved = resolve_appointment_date(appointment_date, appointment_time)
    appointment_date = resolved.strftime("%d/%m/%Y") if resolved else format_date(appointment_date)
    payload = {
        "patient_name": patient_name,
        "doctor_name": doctor_name,
        "appointment_date": appointment_date,
        "appointment_time": appointment_time,
    }
    result = api_post("/appointments", payload)
    appointment_id = (
        (result.get("appointment_id") or result.get("id")) if isinstance(result, dict) else None
    )
    if not appointment_id:
        dispatcher.utter_message(response="utter_api_error")
        return None
    appointment_id = str(appointment_id)

    if not send_card:
        return appointment_id

    dispatcher.utter_message(json_message={
        "type": "appointment_confirmed",
        "appointment_id": appointment_id,
        "patient_name": patient_name,
        "doctor_name": doctor_name,
        "appointment_date": format_date(appointment_date),
        "appointment_time": appointment_time,
    })
    return appointment_id


# ── Action 4: Confirm and finalize the booking (legacy symptom-first flow) ──
class ActionConfirmBooking(Action):

    def name(self) -> str:
        return "action_confirm_booking"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> list:

        doctor = tracker.get_slot("doctor_name")
        appointment_date = tracker.get_slot("appointment_date")
        appointment_time = tracker.get_slot("appointment_time")
        patient_name = tracker.get_slot("patient_name")

        # Never fabricate a booking if we're missing required details —
        # this guards against a mis-detected "confirm" intent (or a user
        # saying "yes"/"ok" out of context) creating a fake confirmation.
        missing = []
        if not doctor:
            missing.append("a doctor")
        if not appointment_date or not appointment_time:
            missing.append("a date and time")

        if missing:
            dispatcher.utter_message(
                text="I don't have enough details to confirm an appointment yet - "
                     f"I still need {' and '.join(missing)}. Could you tell me your "
                     "symptoms so I can find you a doctor, or let me know which "
                     "doctor and time you'd like?"
            )
            return []

        # Turn the slot date into the real date (a weekday name becomes its
        # next future occurrence) and refuse anything already in the past,
        # e.g. a slot picked a while ago whose time has since gone by.
        resolved_date = resolve_appointment_date(appointment_date, appointment_time)
        when = appointment_datetime(appointment_date, appointment_time)
        if when is not None and when <= datetime.now():
            dispatcher.utter_message(
                text=f"Sorry, {describe_date(resolved_date)} at {appointment_time} is already "
                     f"in the past. Please pick another time slot."
            )
            return [
                SlotSet("appointment_date", None),
                SlotSet("appointment_time", None),
            ]
        if resolved_date is not None:
            appointment_date = resolved_date.strftime("%d/%m/%Y")
        shown_date = describe_date(resolved_date) if resolved_date else appointment_date

        # Need a name before actually booking - can't just ask in plain
        # text and hope the reply gets captured (patient_name's from_text
        # mapping requires an active form, same reasoning as
        # check_appointment_form). confirm_booking_form asks for it, then
        # the "Submit confirm_booking_form" rule re-runs this same action,
        # which will then take the real-booking branch below instead of
        # landing here again.
        if not patient_name:
            return [
                SlotSet("appointment_date", appointment_date),
                FollowupAction("confirm_booking_form"),
            ]

        telegram = is_telegram(tracker)
        appointment_id = _book_real_appointment(
            dispatcher, patient_name, doctor, appointment_date, appointment_time,
            send_card=not telegram,
        )
        if appointment_id is None:
            return []

        if telegram:
            # Single newlines: one Telegram message instead of three.
            dispatcher.utter_message(
                text=f"✅ Appointment Confirmed!\n"
                     f"Patient: {patient_name}\n"
                     f"Doctor: {doctor}\n"
                     f"Date/Time: {shown_date} at {appointment_time}\n"
                     f"Booking ID: {appointment_id}\n"
                     f"Please arrive 10 minutes early. Get well soon!"
            )
        else:
            dispatcher.utter_message(
                text=f"✅ Appointment Confirmed!\n\n"
                     f"  Patient: {patient_name}\n"
                     f"  Doctor: {doctor}\n"
                     f"  Date/Time: {shown_date} at {appointment_time}\n"
                     f"  Booking ID: {appointment_id}\n\n"
                     f"Please arrive 10 minutes early. Get well soon!"
            )

        return [
            SlotSet("returning_patient", True),
            SlotSet("appointment_id", appointment_id),
            SlotSet("appointment_date", appointment_date),
            SlotSet("doctor_options", None),
            SlotSet("time_options", None),
            SlotSet("awaiting_selection", None),
        ]


# ══════════════════════════════════════════════════════════════════
# NEW: API-integrated custom actions + appointment_form validation
#
#   ActionCheckAppointment    reads: patient_id, patient_name
#                             sets:  returning_patient
#                             GET  /patients/{patient_id}/appointments, or
#                             GET  /appointments?patient_name=... if only a
#                             name is known. If NEITHER slot is set, hands
#                             off to check_appointment_form (FollowupAction)
#                             to actually collect patient_name - a bare
#                             "what's your name" question can't be answered
#                             outside a form (see data/rules.yml/domain.yml
#                             for why a raw text reply needs a form to be
#                             captured at all). Also sends a structured
#                             `custom` payload (type: "appointment_list") so
#                             web/index.html can render the results as a
#                             card instead of (or alongside) the plain-text
#                             summary.
#
#   ActionBookAppointment     reads: patient_name, doctor_name,
#                                    appointment_date, appointment_time
#                             sets:  appointment_id, returning_patient
#                             POST /appointments via the shared
#                             _book_real_appointment() helper (also used by
#                             the legacy flow's ActionConfirmBooking)
#                             (this is also appointment_form's submit action —
#                             see "Submit appointment form" in data/rules.yml)
#
#   ActionCancelAppointment   reads: appointment_id
#                             sets:  appointment_id (cleared on success)
#                             POST /appointments/{appointment_id}/cancel
#
#   ActionFindDoctor          reads: specialty
#                             sets:  nothing (informational only)
#                             GET  /doctors?specialty=... ; falls back to the
#                             local DOCTORS directory (top of this file) if
#                             the API call fails, so the bot still answers
#                             something useful offline
#
#   ActionCheckSymptoms       reads: symptoms (falls back to the legacy
#                                    `symptom` slot, then the raw message)
#                             sets:  symptom_severity (low/medium/high)
#                             POST /triage ; falls back to a local keyword
#                             heuristic if the API call fails. Dispatches
#                             utter_triage_urgent/schedule/homecare based on
#                             the result.
#
#   ValidateAppointmentForm   FormValidationAction for appointment_form.
#                             Validates appointment_date (must parse and not
#                             be in the past) and appointment_time (must be
#                             a recognizable HH:MM / H:MM AM-PM format); on
#                             failure, sets the slot back to None and
#                             dispatches a clear re-prompt so the form asks
#                             again. Also does a light non-empty check on
#                             patient_name/doctor_name.
# ══════════════════════════════════════════════════════════════════

# Symptom keywords used by ActionCheckSymptoms's local fallback heuristic,
# only consulted if the /triage API call fails. Deliberately conservative:
# anything that isn't recognizably urgent or "needs scheduling" defaults to
# home-care advice, not the other way around.
URGENT_SYMPTOM_KEYWORDS = [
    "chest pain", "can't breathe", "cannot breathe", "difficulty breathing",
    "severe bleeding", "heavy bleeding", "unconscious", "unresponsive",
    "seizure", "severe pain", "heart attack", "stroke", "not breathing",
    "suicidal", "severe allergic", "choking", "high blood pressure",
]
SCHEDULE_SYMPTOM_KEYWORDS = [
    "fever", "persistent", "days", "weeks", "worsening", "won't go away",
    "keeps coming back", "infection", "rash", "migraine", "recurring",
]


class ActionCheckAppointment(Action):

    def name(self) -> Text:
        return "action_check_appointment"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> List[Dict[str, Any]]:

        # Prefer patient_id (exact match against /patients/<id>/appointments);
        # appointment_form never collects one, so fall back to patient_name
        # (/appointments?patient_name=...) for anything booked that way.
        patient_id = tracker.get_slot("patient_id")
        patient_name = tracker.get_slot("patient_name")

        if not patient_id and not patient_name:
            # Can't just ask in plain text and hope the reply gets captured -
            # patient_name's only text-filling slot mapping requires an
            # active form (see domain.yml). check_appointment_form asks
            # "what name did you book under?" and, once filled, the "Submit
            # check_appointment_form" rule (data/rules.yml) re-runs this
            # same action - which will then take the patient_name branch
            # below instead of landing here again.
            return [FollowupAction("check_appointment_form")]

        if patient_id:
            result = api_get(f"/patients/{patient_id}/appointments")
            lookup_label = f"patient ID {patient_id}"
        else:
            result = api_get("/appointments", params={"patient_name": patient_name})
            lookup_label = patient_name

        if result is None:
            dispatcher.utter_message(response="utter_api_error")
            return []

        appointments = result.get("appointments") if isinstance(result, dict) else result
        appointments = appointments or []

        # Only appointments still ahead of us count as "upcoming" (the API
        # returns every booked one, past ones included). Unreadable dates are
        # kept rather than silently hidden. Sorted by real date/time - the
        # API sorts DD/MM/YYYY strings alphabetically, which is wrong.
        now = datetime.now()
        dated = [
            (appointment_datetime(a.get("appointment_date"), a.get("appointment_time")), a)
            for a in appointments if isinstance(a, dict)
        ]
        dated = [(when, a) for when, a in dated if when is None or when > now]
        dated.sort(key=lambda pair: (pair[0] is None, pair[0] or now))
        appointments = [a for _, a in dated]

        if not appointments:
            dispatcher.utter_message(
                text=f"I don't see any upcoming appointments for {lookup_label}."
            )
            return [SlotSet("returning_patient", True)]

        if is_telegram(tracker):
            # No cards on Telegram: one compact message, with each booking ID
            # (needed to cancel) in the text itself.
            tg_lines = []
            for appt in appointments:
                appt_id = appt.get("appointment_id") or appt.get("id") or "-"
                doctor = appt.get("doctor_name", "your doctor")
                appt_date = format_date(appt.get("appointment_date", ""))
                appt_time = appt.get("appointment_time", "")
                tg_lines.append(f"• {appt_id}: {doctor} on {appt_date} at {appt_time}")
            dispatcher.utter_message(
                text="Here are your upcoming appointments:\n" + "\n".join(tg_lines)
            )
            return [SlotSet("returning_patient", True)]

        # Structured payload for web/index.html to render as a card (one row
        # per appointment) - sent alongside, not instead of, the plain-text
        # summary below, so rasa shell / any non-JS client still gets a
        # useful answer.
        dispatcher.utter_message(json_message={
            "type": "appointment_list",
            "patient_label": lookup_label,
            "appointments": appointments,
        })

        lines = []
        for appt in appointments:
            doctor = appt.get("doctor_name", "your doctor")
            appt_date = format_date(appt.get("appointment_date", ""))
            appt_time = appt.get("appointment_time", "")
            lines.append(f"  • {doctor} on {appt_date} at {appt_time}")

        dispatcher.utter_message(
            text="Here are your upcoming appointments:\n\n" + "\n".join(lines)
        )
        return [SlotSet("returning_patient", True)]


class ActionBookAppointment(Action):

    def name(self) -> Text:
        return "action_book_appointment"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> List[Dict[str, Any]]:

        patient_name = tracker.get_slot("patient_name")
        doctor_name = tracker.get_slot("doctor_name")
        appointment_date = tracker.get_slot("appointment_date")
        appointment_time = tracker.get_slot("appointment_time")

        # Same guard-rail philosophy as the legacy ActionConfirmBooking:
        # never call the booking API, let alone claim success, with
        # incomplete details.
        missing = [
            label for label, value in [
                ("your name", patient_name),
                ("a doctor", doctor_name),
                ("a date", appointment_date),
                ("a time", appointment_time),
            ]
            if not value
        ]
        if missing:
            dispatcher.utter_message(
                text=f"I still need {', '.join(missing)} before I can book this appointment."
            )
            return []

        # _book_real_appointment (shared with the legacy flow's
        # ActionConfirmBooking) does the POST, the utter_api_error fallback
        # on failure, and sends the "appointment_confirmed" custom payload
        # web/index.html reads to offer generating an appointment card -
        # the plain-text confirmation itself still comes from the separate
        # utter_appointment_confirmed step in the same rule (rules.yml).
        appointment_id = _book_real_appointment(
            dispatcher, patient_name, doctor_name, appointment_date, appointment_time,
            send_card=not is_telegram(tracker),
        )
        if appointment_id is None:
            return []

        return [
            SlotSet("returning_patient", True),
            SlotSet("appointment_id", appointment_id),
        ]


class ActionCancelAppointment(Action):

    def name(self) -> Text:
        return "action_cancel_appointment"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> List[Dict[str, Any]]:

        appointment_id = tracker.get_slot("appointment_id")
        if not appointment_id:
            dispatcher.utter_message(
                text="Sure - what's the appointment ID you'd like to cancel?"
            )
            return []

        result = api_post(f"/appointments/{appointment_id}/cancel")
        if result is None:
            dispatcher.utter_message(response="utter_api_error")
            return []

        # A real backend can tell "unreachable" apart from "no such
        # appointment" - only the first case is utter_api_error territory.
        if isinstance(result, dict) and result.get("cancelled") is False:
            dispatcher.utter_message(
                text=f"I couldn't find an appointment with ID {appointment_id}. "
                     f"Could you double-check the ID?"
            )
            return []

        dispatcher.utter_message(
            text=f"Appointment {appointment_id} has been cancelled. "
                 f"Let me know if you'd like to book a new one."
        )
        return [SlotSet("appointment_id", None)]


class ActionFindDoctor(Action):

    def name(self) -> Text:
        return "action_find_doctor"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> List[Dict[str, Any]]:

        specialty = tracker.get_slot("specialty")
        telegram = is_telegram(tracker)
        bullet = "• " if telegram else "  • "
        if not specialty and telegram:
            # "/find_doctor{...}" payloads set the specialty entity directly,
            # no NLU guess. Longest is 45 bytes, under the 64-byte limit.
            buttons = []
            for spec in DOCTORS:
                payload = f'/find_doctor{{"specialty":"{spec}"}}'
                if len(payload.encode("utf-8")) <= TELEGRAM_CALLBACK_DATA_LIMIT:
                    buttons.append({"title": spec, "payload": payload})
            dispatcher.utter_message(
                text="What specialty are you looking for? Tap one below or type it.",
                buttons=buttons,
                button_type="vertical",
            )
            return []
        if not specialty:
            dispatcher.utter_message(
                text="What specialty are you looking for? "
                     "e.g. Cardiologist, Dermatologist, Orthopedic..."
            )
            return []

        result = api_get("/doctors", params={"specialty": specialty})

        if result is not None:
            doctors = result.get("doctors") if isinstance(result, dict) else result
            doctors = doctors or []
            if doctors:
                names = [
                    d.get("name", str(d)) if isinstance(d, dict) else str(d)
                    for d in doctors
                ]
                dispatcher.utter_message(
                    text=f"Available {specialty} doctors:\n"
                         + "\n".join(f"{bullet}{n}" for n in names)
                )
            else:
                dispatcher.utter_message(
                    text=f"I couldn't find any available {specialty} doctors right now."
                )
            return []

        # API unreachable — fall back to the local directory (top of this
        # file) so the bot still answers something useful instead of just
        # erroring out.
        logger.warning(
            "action_find_doctor: hospital API unavailable, "
            "falling back to local DOCTORS directory"
        )
        matched_specialization = None
        for key in DOCTORS:
            if key.lower() == specialty.lower() or specialty.lower() in key.lower():
                matched_specialization = key
                break

        if matched_specialization:
            names = DOCTORS[matched_specialization]["doctors"]
            dispatcher.utter_message(
                text="(Our live system is unreachable right now - showing offline results.)\n"
                     f"Available {matched_specialization} doctors:\n"
                     + "\n".join(f"{bullet}{n}" for n in names)
            )
        else:
            dispatcher.utter_message(response="utter_api_error")
        return []


def _doctor_options_offered_this_turn(tracker: Tracker) -> bool:
    """True if an action since the latest user message set doctor_options."""
    for event in reversed(tracker.events):
        if event.get("event") == "user":
            return False
        if event.get("event") == "slot" and event.get("name") == "doctor_options" and event.get("value"):
            return True
    return False


class ActionCheckSymptoms(Action):

    def name(self) -> Text:
        return "action_check_symptoms"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> List[Dict[str, Any]]:

        symptoms_value = (
            tracker.get_slot("symptoms")
            or tracker.get_slot("symptom")
            or tracker.latest_message.get("text", "")
        )

        if isinstance(symptoms_value, list):
            symptoms_text = ", ".join(str(s) for s in symptoms_value)
        else:
            symptoms_text = str(symptoms_value or "")

        if not symptoms_text.strip():
            # Nothing to triage yet - action_recommend_doctor (which runs
            # right before this in the same rule) already asked for details.
            return []

        result = api_post("/triage", {"symptoms": symptoms_text})
        severity = None
        if result is not None and isinstance(result, dict):
            candidate = str(result.get("severity", "")).lower()
            if candidate in ("low", "medium", "high"):
                severity = candidate

        if severity is None:
            if result is None:
                logger.warning(
                    "action_check_symptoms: /triage API unavailable, "
                    "using local keyword heuristic"
                )
            severity = self._local_triage(symptoms_text)

        if severity == "high":
            dispatcher.utter_message(response="utter_triage_urgent")
        elif severity == "medium":
            # utter_triage_schedule asks "Would you like me to help you book
            # one?" - redundant (and confusing) when action_recommend_doctor
            # has just shown the doctor buttons in this same turn, which is
            # the case on every describe_symptoms turn with a recognised
            # symptom. Only say it when no doctor list was offered.
            if not _doctor_options_offered_this_turn(tracker):
                dispatcher.utter_message(response="utter_triage_schedule")
        else:
            dispatcher.utter_message(response="utter_triage_homecare")

        return [SlotSet("symptom_severity", severity)]

    @staticmethod
    def _local_triage(symptoms_text: str) -> str:
        text = symptoms_text.lower()
        if any(keyword in text for keyword in URGENT_SYMPTOM_KEYWORDS):
            return "high"
        if any(keyword in text for keyword in SCHEDULE_SYMPTOM_KEYWORDS):
            return "medium"
        return "low"


class ValidateAppointmentForm(FormValidationAction):

    def name(self) -> Text:
        return "validate_appointment_form"

    def validate_patient_name(
        self, slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict,
    ) -> Dict[str, Any]:
        if not slot_value or not str(slot_value).strip():
            dispatcher.utter_message(
                text="I didn't catch a name - could you tell me your full name?"
            )
            return {"patient_name": None}
        return {"patient_name": str(slot_value).strip()}

    def validate_doctor_name(
        self, slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict,
    ) -> Dict[str, Any]:
        if not slot_value or not str(slot_value).strip():
            dispatcher.utter_message(text="Which doctor would you like to see?")
            return {"doctor_name": None}
        return {"doctor_name": str(slot_value).strip()}

    def validate_appointment_date(
        self, slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict,
    ) -> Dict[str, Any]:
        # Weekday names ("Thursday") become their next occurrence (today
        # included; the time check below rejects a time already gone today).
        resolved = resolve_appointment_date(slot_value)
        if resolved is None or resolved < date.today():
            dispatcher.utter_message(response="utter_invalid_appointment_date")
            return {"appointment_date": None}

        return {"appointment_date": resolved.strftime("%d/%m/%Y")}

    def validate_appointment_time(
        self, slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict,
    ) -> Dict[str, Any]:
        parsed_time = _parse_time(str(slot_value))
        if parsed_time is None:
            dispatcher.utter_message(response="utter_invalid_appointment_time")
            return {"appointment_time": None}

        # Booking today? The time must still be ahead of us.
        chosen_date = resolve_appointment_date(tracker.get_slot("appointment_date"))
        now = datetime.now()
        if chosen_date == now.date() and parsed_time <= now.time():
            dispatcher.utter_message(
                text="That time has already passed today. Please choose a later time, "
                     "e.g. 4:30 PM."
            )
            return {"appointment_time": None}
        return {"appointment_time": parsed_time.strftime("%H:%M")}
