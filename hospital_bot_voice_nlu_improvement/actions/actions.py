# actions/actions.py
#
# ══════════════════════════════════════════════════════════════════
# What's in this file, and which slots each action reads/sets
# ══════════════════════════════════════════════════════════════════
#
# Original symptom-first booking flow:
#   ActionRecommendDoctor   reads: symptom            sets: recommended_specialty,
#                                                            doctor_options, awaiting_selection
#   ActionShowSlots         reads: doctor_name,        sets: doctor_name (normalized to its
#                                  recommended_specialty   canonical "Dr. <Name>" form),
#                                                            time_options, awaiting_selection
#                           Resolves whatever the user typed ("dr nida", "Nida", "DR. HASSAN")
#                           against DOCTORS[specialty] via resolve_doctor_name() before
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
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Text

import requests
from dateutil import parser as dateutil_parser

from rasa_sdk import Action, Tracker
from rasa_sdk.executor import CollectingDispatcher
from rasa_sdk.events import ActionExecutionRejected, SlotSet, FollowupAction
from rasa_sdk.forms import FormValidationAction, ValidationAction

from addons.speech_text import normalise_spoken_date, normalise_spoken_time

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

    if response.status_code == 409:
        # Business conflict (e.g. already cancelled): the body says why, let
        # the caller tell the user instead of a generic API error.
        try:
            return response.json()
        except ValueError:
            return {"error": "conflict"}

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

# ── Symptom → Specialty mapping ─────────────────────────────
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

# Words users say instead of a raw digit when picking from a numbered list.
# Ordinals are checked before cardinals: in "the second one" the word "one"
# is a pronoun, not the number 1 (that mix-up made "the second one" pick
# option 1 before the voice phase).
ORDINAL_WORDS = {
    "first": 1, "1st": 1,
    "second": 2, "2nd": 2,
    "third": 3, "3rd": 3,
    "fourth": 4, "4th": 4,
    "fifth": 5, "5th": 5,
    "sixth": 6, "6th": 6,
    "seventh": 7, "7th": 7,
    "eighth": 8, "8th": 8,
    "ninth": 9, "9th": 9,
    "tenth": 10, "10th": 10,
}
NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def parse_choice_number(text: str, count: Optional[int] = None):
    """Pull a 1-based choice index out of free text.

    Accepts digits ("2", "option 3", "number 2"), ordinals ("the first one",
    "3rd"), number words ("two", "number two", "ten") and, when `count` (the
    list length) is given, "the last one". Spoken input often ends with
    punctuation ("Two."), which is ignored. Returns None when no choice is
    found; the caller checks the range.
    """
    text = re.sub(r"[^\w\s]", " ", (text or "").lower()).strip()
    if not text:
        return None
    digit_match = re.search(r"\b(\d+)\b", text)
    if digit_match:
        return int(digit_match.group(1))
    for word, num in ORDINAL_WORDS.items():
        if re.search(rf"\b{word}\b", text):
            return num
    if count and re.search(r"\blast\b", text):
        return count
    for word, num in NUMBER_WORDS.items():
        if word != "one" and re.search(rf"\b{word}\b", text):
            return num
    # "one" counts as the number 1 only on its own or right after
    # number/option/choice ("number one"), never as the pronoun in "the ... one".
    if re.fullmatch(r"(number|option|choice|no)?\s*one", text) or re.search(
        r"\b(number|option|choice)\s+one\b", text
    ):
        return 1
    return None


# ── Spoken-choice matching against the list the bot just showed ─────────
# Voice users say "doctor nida", "Thursday at ten", "thursday 10 o'clock" or
# "ten a m" rather than tapping. These helpers match such phrases against the
# current doctor_options / time_options text.
_SLOT_TIME_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$")
_TIME_SUFFIXES = ("am", "pm", "oclock")


def _normalize_words(text: str) -> List[str]:
    t = (text or "").lower()
    t = t.replace("o'clock", " oclock ").replace("o clock", " oclock ")
    # "a m", "a.m.", "p. m." -> "am"/"pm"
    t = re.sub(r"\b([ap])\s*\.?\s*m\b\.?", r"\1m", t)
    t = re.sub(r"[^\w\s:]", " ", t)
    return t.split()


def _parse_slot_option(option: str):
    """'Thursday 10:00am' -> (weekday index, hour, minute, 'am'/'pm') or None."""
    day, _, time_part = (option or "").strip().partition(" ")
    weekday = _weekday_index(day)
    match = _SLOT_TIME_RE.match(time_part.lower().replace(" ", ""))
    if weekday is None or not match:
        return None
    hour, minute, ampm = int(match.group(1)), int(match.group(2) or 0), match.group(3)
    return weekday, hour, minute, ampm


def _spoken_weekday(words: List[str]) -> Optional[int]:
    for word in words:
        index = _weekday_index(word)
        if index is not None:
            return index
    return None


def _spoken_time(words: List[str], has_weekday: bool):
    """Finds a time in spoken words: '10', '10:00', '10am', 'ten', 'ten am',
    '10 oclock'. A bare number only counts as a time next to a weekday or
    after 'at', so '2' or 'two' alone stays a list number. Returns
    (hour, minute or None, 'am'/'pm'/None) or None."""
    for i, word in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        prev = words[i - 1] if i > 0 else ""
        suffix = nxt if nxt in _TIME_SUFFIXES else None
        match = _SLOT_TIME_RE.match(word)
        if match and word[0].isdigit():
            hour, minute, ampm = int(match.group(1)), match.group(2), match.group(3)
            ampm = ampm or (suffix if suffix in ("am", "pm") else None)
            explicit = ":" in word or ampm or suffix == "oclock"
            if explicit or has_weekday or prev == "at":
                if 0 <= hour <= 23:
                    return hour, (int(minute) if minute is not None else None), ampm
            continue
        if word in NUMBER_WORDS or word in ("eleven", "twelve"):
            hour = NUMBER_WORDS.get(word) or (11 if word == "eleven" else 12)
            if suffix or (has_weekday and word != "one") or prev == "at":
                return hour, None, (suffix if suffix in ("am", "pm") else None)
    return None


def _match_time_option(words: List[str], option: str) -> bool:
    parsed = _parse_slot_option(option)
    if parsed is None:
        return False
    opt_weekday, opt_hour, opt_minute, opt_ampm = parsed
    weekday = _spoken_weekday(words)
    spoken = _spoken_time(words, weekday is not None)
    if weekday is None and spoken is None:
        return False
    if weekday is not None and weekday != opt_weekday:
        return False
    if spoken is None:
        return True  # weekday only: fine if it is unique (caller checks)
    hour, minute, ampm = spoken
    if ampm and opt_ampm and ampm != opt_ampm:
        return False
    if hour % 12 != opt_hour % 12 and hour != opt_hour:
        return False
    if minute is not None and minute != opt_minute:
        return False
    return True


def _match_doctor_option(words: List[str], option: str) -> bool:
    key = re.sub(r"^dr\.?\s+", "", (option or "").lower()).strip()
    return bool(key) and key in words


def match_options(raw_text: str, options: List[str]) -> List[str]:
    """All options the text plausibly refers to (doctor names with or without
    'Dr.', weekdays, weekday + time in loose spoken forms). An exact match
    (ignoring case, punctuation and spaces) wins outright. Two or more
    results mean the text was ambiguous and the caller should ask."""
    if not raw_text or not options:
        return []
    words = _normalize_words(raw_text)
    if not words:
        return []
    target = "".join(words).replace(":", "")
    for option in options:
        if re.sub(r"[^\w]", "", option.lower()) == target:
            return [option]
    matches = []
    for option in options:
        if _parse_slot_option(option) is not None:
            matched = _match_time_option(words, option)
        else:
            matched = _match_doctor_option(words, option)
        if matched:
            matches.append(option)
    return matches


def choose_option(raw_text: str, options: List[str]):
    """Resolve a reply against a shown list: text match first (doctor name,
    weekday/time), then number/ordinal. Returns (selected, ambiguous) where
    ambiguous lists the candidates when the text fits more than one option."""
    if not options:
        return None, []
    matches = match_options(raw_text, options)
    if len(matches) == 1:
        return matches[0], []
    if len(matches) > 1:
        return None, matches
    choice = parse_choice_number(raw_text, count=len(options))
    if choice and 1 <= choice <= len(options):
        return options[choice - 1], []
    return None, []


def _which_one_text(ambiguous: List[str], options: List[str]) -> str:
    numbered = [f"{options.index(o) + 1} for {o}" for o in ambiguous if o in options]
    names = " or ".join(ambiguous)
    return f"Did you mean {names}? Please say the number: {', '.join(numbered)}."


def format_doctor_directory(indent: str = "  ") -> str:
    lines = []
    for specialty, info in DOCTORS.items():
        lines.append(f"{indent}• {specialty}: {', '.join(info['doctors'])}")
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


# Feedback buttons (NLU-improvement phase). Shown only under a final answer
# (booking confirmed, appointment check, cancellation, find-doctor result).
# The payloads are intents, so they bypass NLU; there are no NLU examples
# for feedback_positive / feedback_negative on purpose.
FEEDBACK_BUTTONS = [
    {"title": "👍 Helpful", "payload": "/feedback_positive"},
    {"title": "👎 Not helpful", "payload": "/feedback_negative"},
]


def feedback_buttons(tracker: Tracker, clears_selection: bool = False) -> List[Dict[str, str]]:
    """The 👍 / 👎 buttons for a final answer, or [] when they must not show:
    on Alexa (no buttons), while a form is active, or while the bot is
    waiting for the user to pick a doctor or time (awaiting_selection).
    clears_selection=True for an action that itself ends the selection
    (action_confirm_booking resets awaiting_selection in the same turn)."""
    if tracker.get_latest_input_channel() == "alexa":
        return []
    if (tracker.active_loop or {}).get("name"):
        return []
    if tracker.get_slot("awaiting_selection") and not clears_selection:
        return []
    return [dict(button) for button in FEEDBACK_BUTTONS]


def is_telegram(tracker: Tracker) -> bool:
    return tracker.get_latest_input_channel() == "telegram"


def input_mode(tracker: Tracker) -> str:
    """How the latest user message arrived: "voice", "button" or "text".

    Connectors put {"input_mode": ...} into UserMessage metadata; Rasa 3.6
    copies that into UserUttered.parse_data["metadata"], which is what the SDK
    exposes as tracker.latest_message["metadata"]. Messages without metadata
    (rasa shell, REST without a metadata field) count as "text".
    """
    metadata = (tracker.latest_message or {}).get("metadata") or {}
    mode = metadata.get("input_mode") if isinstance(metadata, dict) else None
    return mode if mode in ("voice", "button", "text") else "text"


def is_voice(tracker: Tracker) -> bool:
    return input_mode(tracker) == "voice"


_SLASH_DATE_RE = re.compile(r"\b\d{2}/\d{2}/\d{4}\b")


def spoken_form_answer(tracker: Tracker, slot: Text) -> Optional[Text]:
    """
    KI-10: a date or time the user SAID, as Whisper wrote it ("14 slash 0 1
    slash 2027", "1030", "15 0 0"), in the shape the form reads
    ("14/01/2027", "10:30", "15:00"). Only for a voice answer to that very
    question; None when there is nothing to fix. Telegram and Alexa already
    clean the transcript (clean_transcript); the web widget and REST do not.
    """
    if not is_voice(tracker) or tracker.get_slot("requested_slot") != slot:
        return None
    text = str((tracker.latest_message or {}).get("text") or "").strip()
    if slot == "appointment_date":
        found = _SLASH_DATE_RE.search(normalise_spoken_date(text))
        return found.group(0) if found else None
    normal = normalise_spoken_time(text)
    if normal == text:
        return None
    return re.sub(r"^at\s+", "", normal, flags=re.IGNORECASE)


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


def resolve_doctor_name(raw_name: str, specialty: str) -> Optional[str]:
    """
    Match free-typed text like "dr nida", "Nida", "DR. HASSAN" against the
    canonical "Dr. <Name>" keys DOCTORS[specialty] stores slots under.
    Returns the canonical name, or None if nothing in that specialty's
    list plausibly matches (a genuinely unknown/mistyped doctor).
    """
    if not raw_name or specialty not in DOCTORS:
        return None

    def normalize(name: str) -> str:
        name = re.sub(r"[^a-z\s]", "", name.lower()).strip()
        return re.sub(r"^dr\s+", "", name).strip()

    target = normalize(raw_name)
    if not target:
        return None

    for doctor in DOCTORS[specialty]["doctors"]:
        doctor_normalized = normalize(doctor)
        if target == doctor_normalized or target in doctor_normalized:
            return doctor
    return None


def _doctor_key(name: Any) -> str:
    """'Dr. Nida', 'dr nida', 'Doctor NIDA.', 'Nida' -> 'nida'."""
    key = re.sub(r"[^a-z\s]", " ", str(name or "").lower())
    key = " ".join(key.split())
    return re.sub(r"^(?:dr|doctor)\s+", "", key).strip()


def all_doctors() -> List[str]:
    return [doctor for info in DOCTORS.values() for doctor in info["doctors"]]


def find_doctor(raw_name: Any) -> Optional[str]:
    """The canonical 'Dr. <Name>' of a doctor in DOCTORS (any specialty), or
    None when no doctor has that name. Only these names are ever booked
    (KI-1)."""
    key = _doctor_key(raw_name)
    if not key:
        return None
    return next((d for d in all_doctors() if _doctor_key(d) == key), None)


def doctor_name_in_text(value: Any, text: Any) -> Any:
    """The entity extractor often tags only "Dr" of "Dr. Karen". When the
    slot value is just a title, take the name after "Dr"/"Doctor" from the
    message text instead; otherwise return the value unchanged."""
    if _doctor_key(value) not in ("", "dr", "doctor"):
        return value
    match = re.search(r"\b(?:dr|doctor)\b[.,]?\s+([A-Za-z]+)", str(text or ""), re.I)
    return f"Dr. {match.group(1).capitalize()}" if match else value


def doctor_specialty(doctor: str) -> Optional[str]:
    return next((spec for spec, info in DOCTORS.items() if doctor in info["doctors"]), None)


def unknown_doctor_reply(dispatcher: CollectingDispatcher, tracker: Tracker, raw_name: Any,
                         specialty: Optional[str] = None, ask: bool = True) -> list:
    """Says there is no doctor with that name and shows the real ones as
    buttons (the specialty's doctors when one is known, else all). Clears
    doctor_name so it can never be booked (KI-1). ask=False inside
    appointment_form, which asks its own question next."""
    shown = DOCTORS[specialty]["doctors"] if specialty in DOCTORS else all_doctors()
    name = re.sub(r"^(?:dr\.?|doctor)\s+", "", str(raw_name or "").strip(), flags=re.I).strip(" .,!?")
    lines = (f"The {specialty} doctors are: {', '.join(shown)}." if specialty in DOCTORS
             else "Our doctors are:\n" + format_doctor_directory(indent="" if is_telegram(tracker) else "  "))
    text = f"I don't have a doctor named \"{name}\". {lines}"
    # Voice: a misheard name ("Karen") often sounds like one of ours (KI-9).
    alikes = sound_alike_doctors(name) if voice_conversation(tracker) else []
    if alikes:
        text += " Did you mean " + " or ".join(f"{d} ({doctor_specialty(d)})" for d in alikes) + "?"
        shown = alikes + [d for d in shown if d not in alikes]
    if ask:
        text += "\nWhich doctor would you prefer? Tap one below or type a name."
    dispatcher.utter_message(text=text, buttons=option_buttons(shown),
                             **({"button_type": "vertical"} if is_telegram(tracker) else {}))
    events = [SlotSet("doctor_name", None)]
    if ask:
        events += [SlotSet("doctor_options", shown), SlotSet("awaiting_selection", "doctor")]
    return events


# ── Spoken doctor names (KI-9) ───────────────────────────────────────────
# Speech recognition turns "Dr. Zara" into "Dr. Sara" (also a real doctor)
# and "Dr. Kamran" into "Dr. Karen". In voice conversations the bot therefore
# asks which doctor was meant when a heard name sounds like more than one of
# ours, and reads the doctor back before any booking.
SOUND_ALIKE_MIN = 0.7


def _sound_key(word: str) -> str:
    """Rough sound of a name: z=s, c=k, y=i, double letters and a final h
    ignored ("Zarah" and "Sara" -> "sara")."""
    word = word.replace("z", "s").replace("c", "k").replace("y", "i")
    word = re.sub(r"(.)\1+", r"\1", word)
    return re.sub(r"h\b", "", word)


def sound_alike_doctors(raw_name: Any) -> List[str]:
    """Doctors whose name sounds like (or is) the heard name, in directory
    order. "Sara" -> [Dr. Sara, Dr. Zara]; "Karen" -> [Dr. Kamran];
    "Nida" -> [Dr. Nida]."""
    words = _doctor_key(raw_name).split()
    found = []
    for doctor in all_doctors():
        key = _doctor_key(doctor)
        # Close spelling, or the same rough sound ("Zara" = "Sara").
        if any(SequenceMatcher(None, w, key).ratio() >= SOUND_ALIKE_MIN or _sound_key(w) == _sound_key(key)
               for w in words):
            found.append(doctor)
    return found


def _event_input_mode(event: Dict[str, Any]) -> Optional[str]:
    for meta in (event.get("metadata"), (event.get("parse_data") or {}).get("metadata")):
        if isinstance(meta, dict) and meta.get("input_mode"):
            return meta["input_mode"]
    return None


def voice_conversation(tracker: Tracker) -> bool:
    """True if any user message of this conversation was spoken."""
    if is_voice(tracker):
        return True
    return any(e.get("event") == "user" and _event_input_mode(e) == "voice" for e in tracker.events or [])


def heard_doctor(tracker: Tracker) -> Optional[str]:
    """The doctor name in the latest message: the last doctor_name entity
    (a bare "Dr" completed from the text), else "Dr./Doctor <name>"."""
    message = tracker.latest_message or {}
    text = str(message.get("text") or "")
    if text.startswith("/"):
        return None
    values = [e.get("value") for e in message.get("entities") or [] if e.get("entity") == "doctor_name"]
    value = doctor_name_in_text(values[-1] if values else None, text)
    return value if _doctor_key(value) not in ("", "dr", "doctor") else None


def ask_which_doctor(dispatcher: CollectingDispatcher, tracker: Tracker, heard: Any,
                     candidates: List[str], ask: bool = True) -> list:
    """Asks which of the sound-alike doctors was meant, with one button each.
    A number answers it too (doctor_options + awaiting_selection), because
    saying the name again is likely to be misheard again."""
    heard_text = re.sub(r"^(?:dr\.?|doctor)\s+", "", str(heard or "").strip(), flags=re.I).strip(" .,!?")
    names = " or ".join(f"{d} ({doctor_specialty(d)})" for d in candidates)
    numbers = ", ".join(f"{i + 1} for {d}" for i, d in enumerate(candidates))
    text = (f"I heard \"{heard_text}\". " if heard_text else "") + f"Did you mean {names}?"
    text += ("\nWhich doctor would you prefer? Tap one below, or say the number: " if ask
             else "\nTap one below, or say the number: ") + numbers + "."
    dispatcher.utter_message(text=text, buttons=option_buttons(candidates),
                             **({"button_type": "vertical"} if is_telegram(tracker) else {}))
    return [SlotSet("doctor_name", None), SlotSet("doctor_options", candidates),
            SlotSet("awaiting_selection", "doctor")]


READBACK_QUESTION = "Shall I go ahead and confirm this appointment with {doctor}?"


def doctor_read_back_confirmed(tracker: Tracker, doctor: str) -> bool:
    """True if the bot asked READBACK_QUESTION for this doctor and the next
    user message was a yes (confirm), and the doctor has not changed since."""
    asked = confirmed = False
    question = READBACK_QUESTION.format(doctor=doctor)
    for event in tracker.events or []:
        kind = event.get("event")
        if kind == "bot" and question in str(event.get("text") or ""):
            asked, confirmed = True, False
        elif kind == "user" and asked:
            confirmed = ((event.get("parse_data") or {}).get("intent") or {}).get("name") == "confirm"
            asked = False
        elif kind == "slot" and event.get("name") == "doctor_name" and find_doctor(event.get("value")) != doctor:
            asked = confirmed = False
    return confirmed


def read_back_booking(dispatcher: CollectingDispatcher, tracker: Tracker, doctor: str,
                      when: str, patient_name: Optional[str] = None) -> None:
    """Voice only: names the doctor (with specialty) before booking and asks
    for a yes. The next "yes" runs action_confirm_booking, which books."""
    who = f" for {patient_name}" if patient_name else ""
    dispatcher.utter_message(
        text=f"Just to check: your appointment would be with {doctor} ({doctor_specialty(doctor)}) "
             f"on {when}{who}.\n" + READBACK_QUESTION.format(doctor=doctor),
        buttons=YES_NO_BUTTONS,
    )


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
    matches = match_options(raw_text, options)
    return matches[0] if len(matches) == 1 else None


# ── Action 1: Recommend doctor based on symptom ──────────────────
class ActionRecommendDoctor(Action):

    def name(self) -> str:
        return "action_recommend_doctor"  # must match domain.yml exactly

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> list:

        symptom = tracker.get_slot("symptom")

        # Triage first: when it says "high" (the /triage API can call a
        # symptom serious that is_urgent_symptom does not know), the urgent
        # reply that action_check_symptoms sends next must be the only reply,
        # without a doctor list or a question before it (KI-11). The
        # severity is stored, so action_check_symptoms does not ask again.
        triage_text = symptoms_text_for_triage(tracker)
        severity_events = []
        if triage_text.strip():
            severity = triage_severity(triage_text)
            severity_events = [SlotSet("symptom_severity", severity)]
            if severity == "high":
                return severity_events

        if not symptom:
            dispatcher.utter_message(
                text="I'm sorry to hear you're not feeling well. Could you tell me "
                     "a bit more - for example, do you have a fever, chest pain, "
                     "a headache, or something else?"
            )
            return severity_events

        # Match symptom to specialty
        specialty = None
        for key in SYMPTOM_MAP:
            if key.lower() in symptom.lower():
                specialty = SYMPTOM_MAP[key]
                break

        # Default to General Physician if no match found
        if not specialty:
            specialty = "General Physician"

        # Get list of available doctors for that specialty
        available_doctors = DOCTORS[specialty]["doctors"]
        doctors_list = "\n".join(
            [f"  {i+1}. {doc}" for i, doc in enumerate(available_doctors)]
        )

        if is_telegram(tracker):
            # Buttons replace the numbered list on Telegram; vertical layout
            # so labels aren't truncated on a phone.
            dispatcher.utter_message(
                text=f"I'm sorry to hear that. Based on your symptoms, I'd recommend seeing "
                     f"a {specialty}.\n"
                     f"Which doctor would you prefer? Tap one below or type a name.",
                buttons=option_buttons(available_doctors),
                button_type="vertical",
            )
        else:
            dispatcher.utter_message(
                text=f"I'm sorry to hear that. Based on your symptoms, I'd recommend seeing "
                     f"a {specialty}.\n\n"
                     f"Available doctors:\n{doctors_list}\n\n"
                     f"Which doctor would you prefer? Tap one below, type a name, or just the number.",
                buttons=option_buttons(available_doctors),
            )

        return severity_events + [
            SlotSet("recommended_specialty", specialty),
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
        specialty = tracker.get_slot("recommended_specialty")

        # Spoken input can name two doctors from the list just shown ("Ahmed
        # or Aisha"); the entity extractor then picks one at random. Ask
        # instead of guessing (voice phase).
        doctor_options = tracker.get_slot("doctor_options") or []
        user_text = tracker.latest_message.get("text", "") or ""
        if doctor_options and not user_text.startswith("/"):
            ambiguous = match_options(user_text, doctor_options)
            if len(ambiguous) > 1:
                dispatcher.utter_message(text=_which_one_text(ambiguous, doctor_options))
                return [SlotSet("doctor_name", None), SlotSet("awaiting_selection", "doctor")]

        if not user_text.startswith("/"):
            doctor_name = doctor_name_in_text(doctor_name, user_text)
        if doctor_name and is_voice(tracker) and not user_text.startswith("/"):
            # A spoken name that sounds like two of our doctors (Sara/Zara)
            # is never guessed (KI-9).
            alikes = sound_alike_doctors(doctor_name)
            if len(alikes) > 1:
                return ask_which_doctor(dispatcher, tracker, doctor_name, alikes)
        if not doctor_name:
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
        # all. A real doctor of another specialty (or with no specialty
        # chosen yet: "book with Dr. Ahmed") is used as named.
        canonical_name = (
            resolve_doctor_name(doctor_name, specialty) if specialty in DOCTORS else None
        ) or find_doctor(doctor_name)

        if canonical_name is None:
            # Not a doctor of this hospital: never keep the name (KI-1).
            return unknown_doctor_reply(dispatcher, tracker, doctor_name, specialty)

        specialty = doctor_specialty(canonical_name)
        specialty_doctors = DOCTORS[specialty]
        time_slots = specialty_doctors["slots"][canonical_name]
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
            SlotSet("recommended_specialty", specialty),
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
        user_text = tracker.latest_message.get("text", "") or ""
        latest_intent = (tracker.latest_message.get("intent") or {}).get("name")

        def pick(options: List[str]) -> Optional[str]:
            # Unique text match (name, weekday, weekday + time) first, then a
            # number/ordinal. Ambiguous text counts as no pick here.
            selected, _ambiguous = choose_option(user_text, options)
            return selected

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
            heard = heard_doctor(tracker) if is_voice(tracker) else None
            if heard:
                # A spoken doctor name (KI-9): ask when it sounds like two of
                # ours, take the one it sounds like otherwise ("Nada" -> Nida).
                alikes = sound_alike_doctors(heard)
                if len(alikes) > 1:
                    return ask_which_doctor(dispatcher, tracker, heard, alikes)
                selected, ambiguous = (alikes[0], []) if alikes else choose_option(user_text, options)
            else:
                selected, ambiguous = choose_option(user_text, options)
            if ambiguous:
                dispatcher.utter_message(text=_which_one_text(ambiguous, options))
                return []
            if not selected:
                dispatcher.utter_message(
                    text=f"Please pick a number between 1 and {len(options)}, "
                         f"or just type the doctor's name."
                )
                return []

            doctor_name = find_doctor(selected) or selected
            specialty = doctor_specialty(doctor_name) or tracker.get_slot("recommended_specialty")
            time_slots = DOCTORS.get(specialty, {}).get("slots", {}).get(doctor_name, [])

            dispatcher.utter_message(text=f"Great choice! You've selected {doctor_name}.")

            events = [
                SlotSet("doctor_name", doctor_name),
                SlotSet("recommended_specialty", specialty),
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
            selected, ambiguous = choose_option(user_text, options)
            if ambiguous:
                dispatcher.utter_message(text=_which_one_text(ambiguous, options))
                return _clear_entity_filled_slots(tracker)
            if not selected:
                dispatcher.utter_message(
                    text=f"Please pick a number between 1 and {len(options)}, "
                         f"or type the day and time directly."
                )
                return _clear_entity_filled_slots(tracker)

            chosen_slot = selected
            day_part, time_part = chosen_slot.split(" ", 1)
            # Store the real next-future date (DD/MM/YYYY), not the bare day
            # name, so booking, confirmation and "check" all agree on it.
            resolved = resolve_appointment_date(day_part, time_part)
            date_value = resolved.strftime("%d/%m/%Y") if resolved else day_part
            shown = f"{describe_date(resolved)} at {time_part}" if resolved else chosen_slot

            doctor = find_doctor(tracker.get_slot("doctor_name"))
            if doctor and voice_conversation(tracker):
                # Voice: read the doctor back before the yes that books (KI-9).
                shown = f"{shown} with {doctor} ({doctor_specialty(doctor)})"
                question = READBACK_QUESTION.format(doctor=doctor)
            else:
                question = "Shall I go ahead and confirm this appointment?"
            if is_telegram(tracker):
                dispatcher.utter_message(
                    text=f"Perfect - {shown} it is!\n{question}",
                    buttons=YES_NO_BUTTONS,
                )
            else:
                dispatcher.utter_message(text=f"Perfect - {shown} it is!")
                dispatcher.utter_message(text=question)

            return [
                SlotSet("appointment_date", date_value),
                SlotSet("appointment_time", time_part),
                SlotSet("awaiting_selection", None),
            ]

        if latest_intent == "select_time":
            # A typed/spoken slot ("Monday 10:00am") with no slot list shown
            # yet. Before the voice phase this intent only ran
            # utter_confirm_booking, so "yes" then failed for lack of a
            # date/time; now it is routed here (see rules.yml).
            dispatcher.utter_message(
                text="I don't have a list of times for you yet. Tell me your symptoms "
                     "or which doctor you'd like, and I'll show you the available slots."
            )
            return _clear_entity_filled_slots(tracker)

        dispatcher.utter_message(
            text="Sorry, I'm not sure what that number refers to. Could you tell me your "
                 "symptoms, or which doctor/time you'd like?"
        )
        return []


def _clear_entity_filled_slots(tracker: Tracker) -> list:
    """Undo appointment_date/appointment_time values that the latest
    message's entities just wrote (from_entity mappings run before the
    action), when the message could not be matched to a real slot. Leaves
    slots alone if they hold something else."""
    entity_values = {
        e.get("entity"): str(e.get("value"))
        for e in (tracker.latest_message.get("entities") or [])
    }
    events = []
    for slot in ("appointment_date", "appointment_time"):
        value = tracker.get_slot(slot)
        if value is not None and str(value) == entity_values.get(slot):
            events.append(SlotSet(slot, None))
    return events


# ── Global slot validation (action_validate_slot_mappings) ───────────────
# Fixes the carried-over bug "a patient name containing a doctor's name
# overwrites doctor_name" ("Sara Khan", "Bilal Tg", "Bilquis Ahmad"): the
# doctor_name slot's from_entity mapping fires in every turn, including the
# one where a form asked for the patient's name. Rasa 3.6 runs this action
# right after action_extract_slots for every user message (when it is listed
# in the domain) with the freshly extracted values applied; returning the
# previous value reverts the overwrite.
_DOCTOR_CHOICE_INTENTS = {
    "select_doctor", "book_appointment", "ask_available_slots",
    "cancel_appointment", "find_doctor",
}


def _previous_slot_value(tracker: Tracker, slot_name: str) -> Any:
    """Value a slot had before the latest user message (from the event log)."""
    events = list(tracker.events or [])
    last_user = max((i for i, e in enumerate(events) if e.get("event") == "user"), default=-1)
    for event in reversed(events[:last_user] if last_user >= 0 else events):
        if event.get("event") == "slot" and event.get("name") == slot_name:
            return event.get("value")
    return None


def urgent_message(tracker: Tracker) -> bool:
    """True if the latest user message names a serious symptom. Button
    payloads ("/confirm", "/feedback_negative") never do."""
    text = str((tracker.latest_message or {}).get("text") or "")
    return not text.startswith("/") and is_urgent_symptom(text)


class ValidateSlotMappings(ValidationAction):
    """Runs after slot extraction on every turn; only doctor_name is checked.

    Also sets urgent_symptom for a message that names a serious symptom, and
    clears it on the next message. It sends nothing itself: the "Urgent
    symptom ..." rules then run action_check_symptoms INSTEAD of the normal
    reply (KI-11; before that fix this action sent the urgent reply and the
    normal reply still followed).
    """

    async def run(self, dispatcher: CollectingDispatcher, tracker: Tracker, domain: Dict) -> List[Dict[str, Any]]:
        events = await super().run(dispatcher, tracker, domain)
        if urgent_message(tracker):
            events.append(SlotSet("urgent_symptom", True))
        elif tracker.get_slot("urgent_symptom") is not None:
            events.append(SlotSet("urgent_symptom", None))
        if tracker.get_slot("name_readback") and not (tracker.active_loop or {}).get("name"):
            # A name read-back left open when its form stopped (KI-5).
            events += [SlotSet("heard_name", None), SlotSet("name_readback", None)]
        return events

    async def required_slots(self, domain_slots: List[Text], dispatcher: CollectingDispatcher,
                             tracker: Tracker, domain: Dict) -> List[Text]:
        # doctor_name has a form-conditioned mapping, so the SDK leaves it out
        # of the global list; we want exactly this slot and nothing else (the
        # others would only produce "no validation method" warnings).
        return ["doctor_name"]

    def validate_doctor_name(self, slot_value: Any, dispatcher: CollectingDispatcher,
                             tracker: Tracker, domain: Dict) -> Dict[Text, Any]:
        previous = _previous_slot_value(tracker, "doctor_name")
        active_loop = (tracker.active_loop or {}).get("name")
        requested = tracker.get_slot("requested_slot")
        latest_intent = (tracker.latest_message.get("intent") or {}).get("name")

        if active_loop and requested in ("patient_name", "feedback_comment"):
            # The message IS the patient's name (or a feedback comment that
            # may mention a doctor); never let it pick a doctor.
            logger.info("doctor_name: kept %r, ignored %r extracted from the name answer", previous, slot_value)
            return {"doctor_name": previous}
        if active_loop and requested == "doctor_name":
            return {"doctor_name": slot_value}
        if previous and slot_value != previous and latest_intent not in _DOCTOR_CHOICE_INTENTS:
            # A doctor was already chosen and this message is not about
            # choosing one (e.g. a name mentioned in passing): keep the choice.
            logger.info("doctor_name: kept %r, ignored %r from intent %s", previous, slot_value, latest_intent)
            return {"doctor_name": previous}
        return {"doctor_name": slot_value}


# ── Feedback (rule "Handle negative feedback") ───────────────────────────
class ActionFeedbackNegative(Action):
    """Handles a 👎 tap.

    No form active: clears feedback_comment (so a second 👎 in the same
    conversation asks again; the earlier comment stays in the tracker
    store's event history) and starts feedback_form, which asks "What went
    wrong?" and stores the next message.

    Another form active (an old 👎 tapped while the bot waits for a name):
    a short apology only; that form then asks its own question again, so
    the booking or lookup is not interrupted.

    feedback_form itself active: nothing; the form asks again."""

    def name(self) -> str:
        return "action_feedback_negative"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> list:
        active = (tracker.active_loop or {}).get("name")
        if active == "feedback_form":
            return []
        if active:
            dispatcher.utter_message(response="utter_feedback_after_form")
            return []
        return [SlotSet("feedback_comment", None), FollowupAction("feedback_form")]


# ── Voice-aware fallback (rule "Fallback on confusion") ──────────────────
class ActionFallbackReply(Action):
    """utter_default for typed input; a voice-specific hint for spoken input
    (speech recognition errors look like nonsense to the NLU, so tell the
    user what phrases work instead of 'I didn't understand')."""

    def name(self) -> str:
        return "action_fallback_reply"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> list:
        if is_voice(tracker):
            dispatcher.utter_message(response="utter_voice_fallback")
        else:
            dispatcher.utter_message(response="utter_default")
        return []


def _voice_name_hint(tracker: Tracker, appointment_id: str) -> str:
    """Names from speech are often misspelled. When the patient name was
    spoken, add one line telling the user how to fix it."""
    # How the name itself arrived (set by validate_name_answer); since the
    # read-back (KI-5) the latest message can be a spoken "yes" after a
    # typed name.
    mode = tracker.get_slot("patient_name_input_mode")
    spoken = mode == "voice" if mode else is_voice(tracker)
    if not spoken:
        return ""
    return (
        f"If your name is spelled wrong, type 'cancel appointment {appointment_id}' "
        f"and book again by typing your name."
    )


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
    # Last guard before the API: never book a doctor who is not in DOCTORS
    # (KI-1). The callers check first and explain; this only refuses.
    if find_doctor(doctor_name) is None:
        logger.error("refused to book unknown doctor %r", doctor_name)
        dispatcher.utter_message(
            text=f"Sorry, I can't book with \"{doctor_name}\": that is not one of our doctors."
        )
        return None
    doctor_name = find_doctor(doctor_name)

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

        # Only a doctor of this hospital is ever booked (KI-1: a misheard
        # "Dr. Karen" used to stay in doctor_name and get booked). The time
        # was picked for that name, so it is cleared too.
        canonical = find_doctor(doctor)
        if canonical is None:
            return unknown_doctor_reply(
                dispatcher, tracker, doctor, tracker.get_slot("recommended_specialty")
            ) + [SlotSet("appointment_date", None), SlotSet("appointment_time", None)]
        doctor = canonical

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

        # Voice: never book a doctor that was not read back and confirmed
        # (KI-9). A doctor that sounds like another one of ours is asked
        # about first (the time was picked for the name as heard).
        if voice_conversation(tracker) and not doctor_read_back_confirmed(tracker, doctor):
            alikes = sound_alike_doctors(doctor)
            if len(alikes) > 1:
                return ask_which_doctor(dispatcher, tracker, None, alikes) + [
                    SlotSet("appointment_date", None), SlotSet("appointment_time", None)]
            read_back_booking(dispatcher, tracker, doctor, f"{shown_date} at {appointment_time}")
            return [SlotSet("doctor_name", doctor), SlotSet("appointment_date", appointment_date)]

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

        # The name was given in the message that completed confirm_booking_form,
        # i.e. the latest message, so is_voice(tracker) tells how it arrived.
        name_hint = _voice_name_hint(tracker, appointment_id)
        feedback = feedback_buttons(tracker, clears_selection=True)
        if telegram:
            # Single newlines: one Telegram message instead of three.
            dispatcher.utter_message(
                text=f"✅ Appointment Confirmed!\n"
                     f"Patient: {patient_name}\n"
                     f"Doctor: {doctor}\n"
                     f"Date/Time: {shown_date} at {appointment_time}\n"
                     f"Booking ID: {appointment_id}\n"
                     f"Please arrive 10 minutes early. Get well soon!"
                     + (f"\n{name_hint}" if name_hint else ""),
                buttons=feedback,
            )
        else:
            dispatcher.utter_message(
                text=f"✅ Appointment Confirmed!\n\n"
                     f"  Patient: {patient_name}\n"
                     f"  Doctor: {doctor}\n"
                     f"  Date/Time: {shown_date} at {appointment_time}\n"
                     f"  Booking ID: {appointment_id}\n\n"
                     f"Please arrive 10 minutes early. Get well soon!"
                     + (f"\n\n{name_hint}" if name_hint else ""),
                buttons=feedback,
            )

        return [
            SlotSet("returning_patient", True),
            SlotSet("appointment_id", appointment_id),
            SlotSet("patient_name_input_mode", tracker.get_slot("patient_name_input_mode") or input_mode(tracker)),
            SlotSet("doctor_name", doctor),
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
#                             Serious symptoms (is_urgent_symptom) are always
#                             high. Everything else: POST /triage ; falls back
#                             to a local keyword heuristic if the API call
#                             fails. Dispatches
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

# Urgent keywords and patterns are checked before the /triage API call, so the
# API can never call a serious symptom mild (KI-2). SCHEDULE_SYMPTOM_KEYWORDS
# are only consulted if that call fails.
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

# Serious symptoms in free text, English and Roman Urdu. Matched against
# lowercase words without punctuation or apostrophes ("can't" -> "cant").
# _GAP allows up to three words in between: "seene mein bohat tez dard".
_GAP = r" (?:\w+ ){0,3}"
_CHEST = r"(?:chest|s(?:ee|i)n(?:e|a|ay|ey)|ch+a+ti)"
_CHEST_PAIN = (r"(?:pains?|painful|hurts?|hurting|ach(?:e|es|ing)|tight\w*|pressure|heav(?:y|iness)"
               r"|dard|takl[ie]+f|dabao|bojh|ghutan)")
_BREATH = r"(?:breath|breathe|breathing)"
_SAANS = r"(?:sa+ns|sans)"
_HARD = r"(?:mushk[ia]l|takl[ie]+f|dushwari|dikkat|masla|problem)"
_NOT = r"(?:nahi|nahin|nai|nhi)"
_BLOOD = r"(?:khoon|khon|khun)"
_WEAK = r"(?:numb\w*|weak\w*|paraly\w*|droop\w*|sunn?|kamzor\w*)"
_ONE_SIDE = r"(?:(?:one|left|right) (?:side|arm|leg)|(?:ek|aik) (?:taraf|hissa|side|ba+zu|ha+th))"

URGENT_SYMPTOM_PATTERNS = [re.compile(r"\b(?:" + p + r")\b") for p in (
    # chest pain
    _CHEST + _GAP + _CHEST_PAIN,
    _CHEST_PAIN + _GAP + _CHEST,
    r"dil ka (?:daura|dora)",
    # shortness of breath
    r"short(?:ness)? of breath|breathless\w*|gasping|dam ghut\w*",
    r"(?:trouble|difficult|difficulty|problems?|hard|struggling|unable|cant|cannot|can not|not able)"
    + _GAP + _BREATH,
    r"breathing" + _GAP + r"(?:problems?|difficult|difficulty|trouble|issues?)",
    _SAANS + _GAP + r"(?:" + _HARD + r"|" + _NOT + r"|ph(?:oo|u)l\w*|ruk\w*|band|atak\w*|ghut\w*)",
    _HARD + _GAP + _SAANS,
    r"saa?s lene" + _GAP + _HARD,
    # fainting
    r"fainted|fainting|faints|(?:feel|feeling|felt|to|will|i) faint",
    r"(?:pass|passed|passing|black|blacked|blacking) out|collapsed",
    r"(?:lost|lose|losing|loss of) consciousness",
    r"(?:be|bay) ?hosh\w*",
    # severe bleeding
    r"(?:severe|severely|heavy|heavily|badly|profusely|lot|lots|cant stop|too much)" + _GAP + r"bleed(?:ing)?",
    r"bleeding" + _GAP + r"(?:heavily|badly|profusely|severely|lot|too much|wont stop|not stopping|nonstop)",
    r"(?:lost|losing|vomiting|coughing)" + _GAP + r"blood|blood loss|blood" + _GAP + r"(?:not stopping|wont stop)",
    _BLOOD + _GAP + r"(?:beh|bah|nikal|ruk)\w*(?: " + _NOT + r")?|" + _BLOOD + r" ki ulti\w*",
    r"bleeding" + _GAP + r"ruk\w*",
    # stroke signs
    r"(?:face|mouth)" + _GAP + r"droop\w*|droop(?:y|ing)" + _GAP + r"(?:face|mouth)",
    r"slurr(?:ed|ing)|(?:cant|cannot|trouble|difficulty) (?:speak|speaking)",
    _ONE_SIDE + _GAP + _WEAK,
    _WEAK + _GAP + _ONE_SIDE,
    r"(?:cant|cannot) (?:feel|move)" + _GAP + _ONE_SIDE,
    r"paralysis|paralysed|paralyzed|fa+lij|la[kq]wa",
    r"(?:chehra|mu+n?h|moo?nh)" + _GAP + r"(?:te[rd]+h?a|latak\w*)",
    r"z[ua]ba+n" + _GAP + r"(?:la[rd]+kh?a\w*)|bola " + _NOT + r" ja\w*",
)]


def is_urgent_symptom(text: str) -> bool:
    """True if the text names a symptom that needs emergency care."""
    lowered = (text or "").lower().replace("\u2019", "'")
    if any(keyword in lowered for keyword in URGENT_SYMPTOM_KEYWORDS):
        return True
    words = " ".join(re.sub(r"[^\w\s]", " ", lowered.replace("'", "")).split())
    return any(pattern.search(words) for pattern in URGENT_SYMPTOM_PATTERNS)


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

        feedback = feedback_buttons(tracker)
        if not appointments:
            dispatcher.utter_message(
                text=f"I don't see any upcoming appointments for {lookup_label}.",
                buttons=feedback,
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
                text="Here are your upcoming appointments:\n" + "\n".join(tg_lines),
                buttons=feedback,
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
            text="Here are your upcoming appointments:\n\n" + "\n".join(lines),
            buttons=feedback,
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

        # validate_appointment_form already rejects unknown doctors; checked
        # again here because a booking must never name one (KI-1).
        canonical = find_doctor(doctor_name)
        if canonical is None:
            return unknown_doctor_reply(dispatcher, tracker, doctor_name)
        doctor_name = canonical

        if voice_conversation(tracker) and not doctor_read_back_confirmed(tracker, doctor_name):
            # Voice: read everything back first (KI-9). The "yes" goes to
            # action_confirm_booking (rule "Finalize booking on confirm"),
            # which books with these slots.
            resolved = resolve_appointment_date(appointment_date, appointment_time)
            shown = describe_date(resolved) if resolved else appointment_date
            read_back_booking(dispatcher, tracker, doctor_name, f"{shown} at {appointment_time}", patient_name)
            return [SlotSet("doctor_name", doctor_name)]

        # _book_real_appointment (shared with the legacy flow's
        # ActionConfirmBooking) does the POST, the utter_api_error fallback
        # on failure, and sends the "appointment_confirmed" custom payload
        # web/index.html reads to offer generating an appointment card.
        appointment_id = _book_real_appointment(
            dispatcher, patient_name, doctor_name, appointment_date, appointment_time,
            send_card=not is_telegram(tracker),
        )
        if appointment_id is None:
            return []

        # The plain-text confirmation (with its channel and spoken-name
        # variants) is sent from here, so the feedback buttons sit under it.
        # It used to be a separate utter_appointment_confirmed step in the
        # "Submit appointment form" rule. appointment_id is passed in because
        # the slot is only set by the events returned below.
        dispatcher.utter_message(
            response="utter_appointment_confirmed",
            appointment_id=appointment_id,
            doctor_name=doctor_name,
            buttons=feedback_buttons(tracker),
        )

        return [
            SlotSet("returning_patient", True),
            SlotSet("appointment_id", appointment_id),
            SlotSet("doctor_name", doctor_name),
        ]


def normalize_appointment_id(value: Any) -> str:
    """'apt 3', 'a p t 3', 'Apt-3', 'APT3' -> 'APT-3'. Anything else is
    returned stripped and upper-cased."""
    text = str(value or "").strip()
    match = re.fullmatch(r"(?i)\s*a\s*\.?\s*p\s*\.?\s*t\s*\.?[\s-]*(\d+)\s*", text)
    if match:
        return f"APT-{int(match.group(1))}"
    return text.upper()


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

        # Spoken or loosely typed IDs: "apt 3", "a p t 3", "Apt-3" -> "APT-3".
        appointment_id = normalize_appointment_id(appointment_id)

        result = api_post(f"/appointments/{appointment_id}/cancel")
        if result is None:
            dispatcher.utter_message(response="utter_api_error")
            return []

        if isinstance(result, dict) and result.get("error") == "already_cancelled":
            dispatcher.utter_message(
                text=f"Appointment {appointment_id} was already cancelled.",
                buttons=feedback_buttons(tracker),
            )
            return [SlotSet("appointment_id", None)]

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
                 f"Let me know if you'd like to book a new one.",
            buttons=feedback_buttons(tracker),
        )
        return [SlotSet("appointment_id", None)]


class ActionFindDoctor(Action):

    def name(self) -> Text:
        return "action_find_doctor"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> List[Dict[str, Any]]:

        specialty = tracker.get_slot("specialty")
        message = tracker.latest_message or {}
        if (message.get("intent") or {}).get("name") == "find_doctor" and not any(
            e.get("entity") == "specialty" for e in message.get("entities") or []
        ):
            specialty = None  # named earlier, not in this request
        telegram = is_telegram(tracker)
        bullet = "• " if telegram else "  • "
        if not specialty:
            # "find me a doctor" or "which doctors are available", no specialty
            # named: show the full list and offer the specialties as buttons. The
            # "/find_doctor{...}" payloads set the specialty entity directly,
            # no NLU guess. Longest is 45 bytes, under Telegram's 64-byte limit.
            # Voice channels speak the titles ("You can say: Cardiologist, ...").
            buttons = []
            for spec in DOCTORS:
                payload = f'/find_doctor{{"specialty":"{spec}"}}'
                if len(payload.encode("utf-8")) <= TELEGRAM_CALLBACK_DATA_LIMIT:
                    buttons.append({"title": spec, "payload": payload})
            gap = "\n" if telegram else "\n\n"  # Telegram splits at blank lines
            dispatcher.utter_message(
                text=f"Here's our full list of doctors:{gap}"
                     f"{format_doctor_directory(indent='' if telegram else '  ')}{gap}"
                     "What specialty are you looking for? Tap one below or type it.",
                buttons=buttons,
                button_type="vertical",
            )
            return []

        result = api_get("/doctors", params={"specialty": specialty})
        feedback = feedback_buttons(tracker)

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
                         + "\n".join(f"{bullet}{n}" for n in names),
                    buttons=feedback,
                )
            else:
                dispatcher.utter_message(
                    text=f"I couldn't find any available {specialty} doctors right now.",
                    buttons=feedback,
                )
            return []

        # API unreachable — fall back to the local directory (top of this
        # file) so the bot still answers something useful instead of just
        # erroring out.
        logger.warning(
            "action_find_doctor: hospital API unavailable, "
            "falling back to local DOCTORS directory"
        )
        matched_specialty = None
        for key in DOCTORS:
            if key.lower() == specialty.lower() or specialty.lower() in key.lower():
                matched_specialty = key
                break

        if matched_specialty:
            names = DOCTORS[matched_specialty]["doctors"]
            dispatcher.utter_message(
                text="(Our live system is unreachable right now - showing offline results.)\n"
                     f"Available {matched_specialty} doctors:\n"
                     + "\n".join(f"{bullet}{n}" for n in names),
                buttons=feedback,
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

        urgent_turn = bool(tracker.get_slot("urgent_symptom"))
        if urgent_turn:
            # Run by an "Urgent symptom ..." rule in place of the normal reply.
            severity = "high"
        else:
            # action_recommend_doctor runs first in the describe_symptoms rule
            # and has already asked /triage in this turn.
            severity = _slot_set_this_turn(tracker, "symptom_severity")
        if severity is None:
            symptoms_text = symptoms_text_for_triage(tracker)
            if not symptoms_text.strip():
                # Nothing to triage yet - action_recommend_doctor (which runs
                # right before this in the same rule) already asked for details.
                return []
            severity = triage_severity(symptoms_text)

        # During a form, the rule "Urgent symptom stops <form>" runs
        # action_deactivate_loop right after this action.
        events = [SlotSet("symptom_severity", severity)]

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

        return events

    @staticmethod
    def _local_triage(symptoms_text: str) -> str:
        return local_triage(symptoms_text)


def local_triage(symptoms_text: str) -> str:
    """Keyword triage used when the /triage API is unreachable."""
    text = symptoms_text.lower()
    if is_urgent_symptom(text):
        return "high"
    if any(keyword in text for keyword in SCHEDULE_SYMPTOM_KEYWORDS):
        return "medium"
    return "low"


def symptoms_text_for_triage(tracker: Tracker) -> str:
    """The text triage looks at: the symptoms slot (the whole describe_symptoms
    message), else the symptom entity, else the latest message."""
    value = (
        tracker.get_slot("symptoms")
        or tracker.get_slot("symptom")
        or tracker.latest_message.get("text", "")
    )
    if isinstance(value, list):
        return ", ".join(str(s) for s in value)
    return str(value or "")


def triage_severity(symptoms_text: str) -> str:
    """"low", "medium" or "high". Serious symptoms are always "high" and never
    left to the API (KI-2); otherwise POST /triage, or the local keywords
    when the API is down or answers something unusable."""
    if is_urgent_symptom(symptoms_text):
        return "high"
    result = api_post("/triage", {"symptoms": symptoms_text})
    if isinstance(result, dict):
        candidate = str(result.get("severity", "")).lower()
        if candidate in ("low", "medium", "high"):
            return candidate
    if result is None:
        logger.warning("/triage API unavailable, using local keyword heuristic")
    return local_triage(symptoms_text)


def _slot_set_this_turn(tracker: Tracker, slot_name: str) -> Any:
    """Value an action gave the slot since the latest user message, or None."""
    for event in reversed(tracker.events or []):
        if event.get("event") == "user":
            return None
        if event.get("event") == "slot" and event.get("name") == slot_name:
            return event.get("value")
    return None


# Words that make up a yes/no/confirm answer. A reply made only of these is
# an answer to an earlier question (typically "Shall I confirm?" spoken
# after the Yes button was already tapped), never a person's name.
_NOT_A_NAME_WORDS = {
    "yes", "yeah", "yea", "yep", "yup", "ya", "sure", "ok", "okay", "alright",
    "all", "right", "fine", "correct", "confirm", "confirmed", "it", "please",
    "go", "ahead", "do", "that", "this", "book", "the", "appointment", "of",
    "course", "absolutely", "definitely", "sounds", "good", "great", "perfect",
    "thanks", "thank", "you", "no", "nope", "nah", "cancel", "dont", "don't",
    "not", "now", "and", "just", "so", "a", "an", "that's", "thats", "it's",
    "its", "i", "i'm", "want", "would", "like", "to", "is", "be", "can",
    "mean", "said", "already", "booked",
}


def looks_like_yes_no(text: Any) -> bool:
    """True when the text is only yes/no/confirm words ("Yeah, sure confirm
    it.", "yes please", "no"), so it must not be stored as a patient name."""
    words = re.findall(r"[a-z']+", str(text or "").lower())
    return bool(words) and all(w in _NOT_A_NAME_WORDS for w in words)


_NO_WORDS = {"no", "nope", "nah", "not", "dont", "don't", "wrong", "cancel"}


def is_yes_answer(text: Any) -> bool:
    """"yes", "yeah that's right", the /confirm button."""
    text = str(text or "").strip()
    if text.startswith("/"):
        return text == "/confirm"
    words = re.findall(r"[a-z']+", text.lower())
    return looks_like_yes_no(text) and not any(w in _NO_WORDS for w in words)


def is_no_answer(text: Any) -> bool:
    text = str(text or "").strip()
    if text.startswith("/"):
        return text == "/deny"
    words = re.findall(r"[a-z']+", text.lower())
    return (any(w in _NO_WORDS for w in words)
            and all(w in _NOT_A_NAME_WORDS or w in _NO_WORDS for w in words))


# Intents that are never a name: during a name read-back such a message is
# not taken as a new name ("Thank you so much dear" was stored as one).
_NOT_A_NAME_INTENTS = {"thank_you", "goodbye", "greet"}


def _latest_intent(tracker: Tracker) -> Optional[str]:
    return ((tracker.latest_message or {}).get("intent") or {}).get("name")


def _accepted_name(name: str, mode: str) -> Dict[str, Any]:
    # Remember how the name arrived: utter_appointment_confirmed has a
    # variant with a spelling hint for names that came from speech.
    return {"patient_name": name, "patient_name_input_mode": mode,
            "heard_name": None, "name_readback": None}


def validate_name_answer(slot_value: Any, dispatcher: CollectingDispatcher,
                         tracker: Tracker) -> Dict[str, Any]:
    """Shared patient_name check for the three forms that ask for a name.

    A spoken name is read back first (KI-5: "Hira Shah" was transcribed as
    "Here are Shaw" and booked like that): the name goes to heard_name, and
    the form's question becomes 'I heard your name as "...". Shall I go
    ahead ...? Say yes, or type your name if it is spelled wrong.' Then a
    yes keeps the heard name, a typed name replaces it, and the same name
    spoken again is kept (some voice channels cannot type)."""
    text = str(slot_value or "").strip()
    heard = tracker.get_slot("heard_name") if tracker.get_slot("name_readback") else None
    if heard:
        # The NLU's confirm/deny counts too: "Why, yes, obviously" and
        # "Confirmed, please proceed" are yes-answers with extra words, and
        # were stored as the name before (final simulation run 1).
        intent = _latest_intent(tracker)
        if is_yes_answer(text) or (intent == "confirm" and not is_no_answer(text)):
            return _accepted_name(heard, "voice")
        if is_no_answer(text) or intent == "deny":
            # The form then asks its normal name question again.
            dispatcher.utter_message(text="No problem - please type your name, or say it again.")
            return {"patient_name": None, "heard_name": None, "name_readback": None}
        if intent in _NOT_A_NAME_INTENTS:
            # Keep the read-back: the form asks the same question again.
            return {"patient_name": None}
    if not text:
        dispatcher.utter_message(
            text="I didn't catch a name - could you tell me your full name?"
        )
        return {"patient_name": None}
    if looks_like_yes_no(text) or text.startswith("/"):
        # The form asks for the name again right after this line.
        dispatcher.utter_message(text="That sounded like a yes or no, not a name.")
        return {"patient_name": None}
    if is_voice(tracker):
        name = text.strip(" .,!?")
        if heard and _doctor_key(name) == _doctor_key(heard):
            return _accepted_name(heard, "voice")  # the same name said again
        return {"patient_name": None, "heard_name": name, "name_readback": True}
    return _accepted_name(text, input_mode(tracker))


class UrgentFormMixin:
    """Mixed into the four form validation actions (not an Action itself, so
    the action server does not register it).

    In a turn with a serious symptom (urgent_symptom, set by
    action_validate_slot_mappings) the form must not take the message as
    its answer and must not ask its question again: the urgent reply alone
    is sent (KI-11). The form is rejected (ActionExecutionRejected), so the
    "Urgent symptom stops <form>" rule runs action_check_symptoms, which
    sends the urgent reply and stops the form. Slots this message filled are
    put back to their earlier values ("I have chest pain" is not a name).
    """

    async def run(self, dispatcher: CollectingDispatcher, tracker: Tracker,
                  domain: Dict) -> List[Dict[str, Any]]:
        if not tracker.get_slot("urgent_symptom"):
            return await super().run(dispatcher, tracker, domain)
        events = [ActionExecutionRejected(self.form_name()),
                  SlotSet("heard_name", None), SlotSet("name_readback", None)]
        form = (domain.get("forms") or {}).get(self.form_name()) or {}
        for slot in form.get("required_slots") or []:
            previous = _previous_slot_value(tracker, slot)
            if tracker.get_slot(slot) != previous:
                events.append(SlotSet(slot, previous))
        return events


class ValidateCheckAppointmentForm(UrgentFormMixin, FormValidationAction):
    def name(self) -> Text:
        return "validate_check_appointment_form"

    def validate_patient_name(self, slot_value: Any, dispatcher: CollectingDispatcher,
                              tracker: Tracker, domain: dict) -> Dict[str, Any]:
        return validate_name_answer(slot_value, dispatcher, tracker)


class ValidateFeedbackForm(UrgentFormMixin, FormValidationAction):
    def name(self) -> Text:
        return "validate_feedback_form"


class ValidateConfirmBookingForm(UrgentFormMixin, FormValidationAction):
    """confirm_booking_form (symptom-first flow) asks only for the name."""

    def name(self) -> Text:
        return "validate_confirm_booking_form"

    def validate_patient_name(
        self, slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict,
    ) -> Dict[str, Any]:
        return validate_name_answer(slot_value, dispatcher, tracker)


class ValidateAppointmentForm(UrgentFormMixin, FormValidationAction):

    def name(self) -> Text:
        return "validate_appointment_form"

    def validate_patient_name(
        self, slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict,
    ) -> Dict[str, Any]:
        return validate_name_answer(slot_value, dispatcher, tracker)

    def validate_doctor_name(
        self, slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict,
    ) -> Dict[str, Any]:
        if not slot_value or not str(slot_value).strip():
            dispatcher.utter_message(text="Which doctor would you like to see?")
            return {"doctor_name": None}
        text = str(tracker.latest_message.get("text") or "")
        slot_value = doctor_name_in_text(slot_value, text)
        options = tracker.get_slot("doctor_options") or []
        if tracker.get_slot("awaiting_selection") == "doctor" and options and find_doctor(slot_value) is None:
            # The answer to "Did you mean Dr. Sara or Dr. Zara?" by number.
            number = parse_choice_number(text, count=len(options))
            if number and 1 <= number <= len(options):
                return {"doctor_name": options[number - 1], "awaiting_selection": None}
        if is_voice(tracker) and not text.startswith("/"):
            alikes = sound_alike_doctors(slot_value)
            if len(alikes) > 1:
                # Spoken name that sounds like two of our doctors (KI-9);
                # the form then asks "Which doctor would you like to see?".
                events = ask_which_doctor(dispatcher, tracker, slot_value, alikes, ask=False)
                return {e["name"]: e["value"] for e in events}
        doctor = find_doctor(slot_value)
        if doctor is None:
            # Not a doctor of this hospital (KI-1): say so, show the real
            # ones; the form then asks "Which doctor would you like to see?".
            unknown_doctor_reply(dispatcher, tracker, slot_value, ask=False)
            return {"doctor_name": None}
        if tracker.get_slot("awaiting_selection") == "doctor":
            return {"doctor_name": doctor, "awaiting_selection": None}
        return {"doctor_name": doctor}

    def validate_appointment_date(
        self, slot_value: Any,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: dict,
    ) -> Dict[str, Any]:
        # A spoken date ("14 slash 0 1 slash 2027") is read as the user meant
        # it, whatever the entity extractor tagged (KI-10).
        slot_value = spoken_form_answer(tracker, "appointment_date") or slot_value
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
        # A spoken time ("1030", "15 0 0") is read as the user meant it (KI-10).
        slot_value = spoken_form_answer(tracker, "appointment_time") or slot_value
        parsed_time = _parse_time(str(slot_value))
        if parsed_time is None and tracker.get_slot("requested_slot") == "appointment_time":
            # The entity extractor sometimes tags only a piece of the time
            # ("PM" out of "2:00 PM"), and from_entity wins over from_text.
            # The whole answer is in the message text, so try that too.
            parsed_time = _parse_time(str(tracker.latest_message.get("text", "")).strip())
        if parsed_time is None:
            if tracker.get_slot("requested_slot") != "appointment_time":
                # A stray appointment_time entity from an answer to another
                # question (e.g. a date tagged as a time): drop it quietly,
                # the form will ask for the time in its turn.
                return {"appointment_time": None}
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
