"""Text helpers shared by the voice channels (Telegram, web widget, Alexa).

clean_transcript(): small, conservative cleanup of a speech-to-text result
before it goes to Rasa. Only used for voice input; typed text is never
touched.
"""
import logging
import re
from typing import Iterable, Optional, Text

logger = logging.getLogger(__name__)

# Fallback if actions.actions cannot be imported (it normally can: Rasa runs
# from the project root). Keep in sync with DOCTORS in actions/actions.py.
_FALLBACK_DOCTORS = ["Ahmed", "Aisha", "Sara", "Bilal", "Hassan", "Nida", "Kamran", "Zara"]


def known_doctor_names() -> list:
    """Last names ("Nida") of the doctors in actions/actions.py DOCTORS."""
    try:
        from actions.actions import DOCTORS  # same venv, no side effects

        names = []
        for info in DOCTORS.values():
            for doctor in info.get("doctors", []):
                names.append(re.sub(r"^dr\.?\s+", "", doctor, flags=re.I).strip())
        if names:
            return names
    except Exception as error:  # noqa: BLE001 - fall back to the static list
        logger.debug(f"Could not read DOCTORS from actions.actions: {error}")
    return list(_FALLBACK_DOCTORS)


_TRAILING_PUNCT = re.compile(r"[.?!]+$")
_SPOKEN_NUMBERS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
                   "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
                   "thirteen": "13", "fourteen": "14", "fifteen": "15", "sixteen": "16",
                   "seventeen": "17", "eighteen": "18", "nineteen": "19", "twenty": "20"}
# "A P T 3", "a.p.t. three", "apt three", "appointment number 3", "booking id 7"
_APT_RE = re.compile(
    r"\b(?:a\.?\s*p\.?\s*t\.?|apt|appointment(?:\s+(?:number|id))?|booking(?:\s+(?:number|id))?)"
    r"[\s-]*(\d+|" + "|".join(_SPOKEN_NUMBERS) + r")\b",
    re.IGNORECASE,
)


def _apt_replacement(match: "re.Match") -> str:
    number = match.group(1).lower()
    return "APT-" + _SPOKEN_NUMBERS.get(number, number)
_SHORT_MESSAGE_WORDS = 3

# Spoken dates and times as Whisper writes them (KI-10): "14 slash 0 1 slash
# 2027", "0 3 slash 0 2 slash 2027", "1030", "15 0 0".
_SLASH = r"\s*(?:slash|/)\s*"
_SPOKEN_DATE_RE = re.compile(
    r"\b(\d(?: ?\d)?)" + _SLASH + r"(\d(?: ?\d)?)" + _SLASH + r"(\d(?: ?\d){1,3})\b", re.IGNORECASE)
# The whole message is a time: three or four digits, spaces allowed, an
# optional "at" before and a.m./p.m. after. One or two digits stay as they
# are ("2" is a list choice).
_SPOKEN_TIME_RE = re.compile(
    r"^(at\s+)?((?:\d\s*){3,4}?)\s*(a\.?\s?m\.?|p\.?\s?m\.?)?[.!?]*$", re.IGNORECASE)


def _date_replacement(match: "re.Match") -> str:
    day, month, year = (re.sub(r"\s", "", g) for g in match.groups())
    if not (1 <= int(day) <= 31 and 1 <= int(month) <= 12):
        return match.group(0)
    return f"{int(day):02d}/{int(month):02d}/{year}"


def normalise_spoken_date(text: Optional[Text]) -> Text:
    """"14 slash 0 1 slash 2027" -> "14/01/2027"; other text unchanged."""
    return _SPOKEN_DATE_RE.sub(_date_replacement, text or "")


def normalise_spoken_time(text: Optional[Text]) -> Text:
    """A message that is only a time: "1030" -> "10:30", "15 0 0" -> "15:00",
    "930 p.m." -> "9:30 pm". Anything else is returned unchanged."""
    text = (text or "").strip()
    match = _SPOKEN_TIME_RE.match(text)
    if not match:
        return text
    digits = re.sub(r"\s", "", match.group(2))
    hour, minute = int(digits[:-2]), int(digits[-2:])
    if hour > 23 or minute > 59:
        return text
    ampm = re.sub(r"[^ap]", "", (match.group(3) or "").lower())
    return (match.group(1) or "") + f"{hour}:{minute:02d}" + (f" {ampm}m" if ampm else "")


def normalise_spoken_numbers(text: Optional[Text]) -> Text:
    """Spoken dates and times in the shape the forms accept (KI-10)."""
    return normalise_spoken_time(normalise_spoken_date(text))


def clean_transcript(text: Optional[Text], doctors: Optional[Iterable[Text]] = None) -> Text:
    """Normalises a spoken transcript so it reads like typed text.

    - trims whitespace
    - drops a trailing "." / "?" / "!" when the whole message is one to three
      words ("Yes." -> "Yes", "The second one." -> "The second one"); longer
      sentences keep their punctuation
    - "doctor <name>" -> "Dr. <name>" when <name> is a known doctor
      ("doctor nida" -> "Dr. Nida"), so the NLU sees the form it was trained
      on; unknown names are left alone
    - spoken dates and times: "14 slash 0 1 slash 2027" -> "14/01/2027",
      "1030" -> "10:30", "15 0 0" -> "15:00" (normalise_spoken_numbers)
    """
    if not text:
        return ""
    original = text
    cleaned = " ".join(text.split())

    # Spoken dates and times -> "14/01/2027", "10:30" (KI-10).
    cleaned = normalise_spoken_numbers(cleaned)
    if len(cleaned.split()) <= _SHORT_MESSAGE_WORDS:
        cleaned = _TRAILING_PUNCT.sub("", cleaned).strip()

    names = list(doctors) if doctors is not None else known_doctor_names()
    for name in names:
        pattern = re.compile(rf"\b(doctor|dr\.?)\s+{re.escape(name)}\b", re.IGNORECASE)
        cleaned = pattern.sub(f"Dr. {name}", cleaned)

    # Spoken booking IDs -> "APT-3" (what the bot prints and the NLU knows).
    cleaned = _APT_RE.sub(_apt_replacement, cleaned)
    # "my name is Ayesha Khan" -> "Ayesha Khan": a form's from_text mapping
    # takes the whole message as the name.
    cleaned = re.sub(r"^(?:my name is|the name is|book it under|put it under)\s+", "",
                     cleaned, flags=re.IGNORECASE)

    if cleaned != original:
        logger.debug(f"Transcript cleaned: {original!r} -> {cleaned!r}")
    return cleaned


# ── Spoken version of a bot turn (Telegram voice note, Alexa, web speaker) ──
from datetime import date as _date  # noqa: E402

_NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"]
_WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_WEEKDAY_RE = "|".join(_WEEKDAYS)


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _spoken_date(match: "re.Match") -> str:
    day, month, year = int(match.group(2)), int(match.group(3)), int(match.group(4))
    try:
        weekday = _WEEKDAYS[_date(year, month, day).weekday()]
    except ValueError:
        return match.group(0)
    return f"{weekday} the {_ordinal(day)} of {_MONTHS[month - 1]}"


def _spoken_clock(hour: int, minute: int, ampm: Optional[str]) -> str:
    if ampm is None:  # 24-hour "14:00"
        ampm = "pm" if hour >= 12 else "am"
        hour = hour % 12 or 12
    spoken_ampm = "a.m." if ampm.lower() == "am" else "p.m."
    if minute:
        return f"{hour}:{minute:02d} {spoken_ampm}"
    return f"{hour} {spoken_ampm}"


def _spoken_time_12h(match: "re.Match") -> str:
    return _spoken_clock(int(match.group(1)), int(match.group(2) or 0), match.group(3))


def _spoken_time_24h(match: "re.Match") -> str:
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return match.group(0)
    return _spoken_clock(hour, minute, None)


def spoken_text(text: Optional[Text], add_period: bool = True) -> Text:
    """Rewrites one bot message so a TTS voice reads it naturally.

    add_period=False for fragments such as button titles (no sentence end
    is added, so "10 a.m." keeps its final dot untouched)."""
    if not text:
        return ""
    t = text
    t = t.replace("✅", " ").replace("•", " ").replace("**", "").replace("`", "")
    # UI hints that make no sense when spoken
    t = re.sub(r"Tap one below[^.!?\n]*[.!?]?", "", t)
    t = re.sub(r"\(keep it to check or cancel later\)", "", t)
    t = t.replace("Date/Time:", "Date and time:").replace("e.g.", "for example")
    # The spelling hint says "type ..."; spoken channels should say "say ..."
    t = t.replace("type 'cancel appointment", "say 'cancel appointment").replace("by typing your name", "by saying your name")
    # Booking IDs: APT-3 -> A P T 3
    t = re.sub(r"\bAPT-?(\d+)\b", lambda m: "A P T " + " ".join(m.group(1)), t)
    # Dates: (Thursday) 05/11/2026 -> Thursday the 5th of November
    t = re.sub(rf"(?:({_WEEKDAY_RE})\s+)?\b(\d{{1,2}})/(\d{{1,2}})/(\d{{4}})\b", _spoken_date, t)
    # Times: 10:00am / 2 pm / 10:30 AM -> 10 a.m. / 2 p.m. / 10:30 a.m.
    t = re.sub(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|AM|PM)\b\.?", _spoken_time_12h, t)
    # 24-hour times from the booking form: 14:00 -> 2 p.m.
    t = re.sub(r"\b(\d{1,2}):(\d{2})\b(?!\s*[ap]\.m\.)", _spoken_time_24h, t)
    # Dr. -> Doctor
    t = re.sub(r"\bDr\.?\s+", "Doctor ", t)
    # line breaks become sentence breaks
    lines = [ln.strip() for ln in t.splitlines()]
    pieces = []
    for ln in lines:
        if not ln:
            continue
        if add_period and not re.search(r"[.!?:,]$", ln):
            ln += "."
        pieces.append(ln)
    t = " ".join(pieces)
    t = re.sub(r"\s+([.,!?])", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return t


# Buttons that only work as a tap (their payload is an intent with no NLU
# examples, so saying the title would not trigger it). Never spoken.
TAP_ONLY_PAYLOAD_PREFIXES = ("/feedback_",)


def spoken_buttons(buttons: list) -> Text:
    """Turns a button row into a spoken list of what the user can say."""
    buttons = [
        b for b in buttons or []
        if not str(b.get("payload", "")).startswith(TAP_ONLY_PAYLOAD_PREFIXES)
    ]
    if not buttons:
        return ""
    titles = [spoken_text(b.get("title", ""), add_period=False) for b in buttons]
    payloads = [str(b.get("payload", "")) for b in buttons]
    if payloads and all(p.isdigit() for p in payloads) and len(payloads) <= 10:
        parts = [f"{_NUMBER_WORDS[int(p)]} for {title}" for p, title in zip(payloads, titles)]
        return _end_sentence("Say " + _join_or(parts))
    if set(payloads) == {"/confirm", "/deny"}:
        return "Say yes to book it, or no."
    return _end_sentence("You can say: " + _join_or(titles))


def _end_sentence(text: Text) -> Text:
    """Adds a final period unless the text already ends one ("2 p.m.")."""
    return text if re.search(r"[.!?]$", text) else text + "."


def _join_or(items: list) -> Text:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return f"{items[0]}, or {items[1]}"
    return ", ".join(items[:-1]) + f", or {items[-1]}"


MAX_SPOKEN_CHARS = 1500


def to_speech_text(messages: list) -> Text:
    """Spoken version of a whole bot turn.

    `messages` are Rasa bot messages as dicts (keys text, buttons, custom,
    image ...), in order. The "I heard: ..." echo, ✅ and • are dropped,
    buttons become a spoken list, "Dr." becomes "Doctor", "10:00am" becomes
    "10 a.m.", "05/11/2026" becomes "Thursday the 5th of November" and
    "APT-3" is spelled "A P T 3".
    """
    parts = []
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        text = message.get("text") or ""
        if text.strip().lower().startswith("i heard:"):
            continue
        spoken = spoken_text(text)
        spoken_list = spoken_buttons(message.get("buttons") or [])
        if spoken_list:
            spoken = (spoken + " " if spoken else "") + spoken_list
        if spoken:
            parts.append(spoken)
    result = re.sub(r"\s{2,}", " ", " ".join(parts)).strip()
    if len(result) > MAX_SPOKEN_CHARS:
        cut = result[:MAX_SPOKEN_CHARS]
        result = cut[: cut.rfind(". ") + 1] if ". " in cut else cut
    return result
