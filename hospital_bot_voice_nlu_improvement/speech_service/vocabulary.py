"""Vocabulary hints for speech recognition.

Copied by hand from DOCTORS in actions/actions.py so this service imports
nothing from Rasa or the action server (they live in a different venv).
KEEP IN SYNC: when a doctor or specialty is added or renamed in
actions/actions.py, update the lists below too, SEED_DOCTORS in
mock_api/server.py, and the CATCH_ALL slot values in alexa/interaction_model.json.
"""

DOCTOR_NAMES = [
    "Dr. Ahmed",
    "Dr. Aisha",
    "Dr. Sara",
    "Dr. Bilal",
    "Dr. Hassan",
    "Dr. Nida",
    "Dr. Kamran",
    "Dr. Zara",
]

SPECIALTIES = [
    "Cardiologist",
    "Dermatologist",
    "General Physician",
    "Orthopedic",
    "Psychiatrist",
]

DOMAIN_WORDS = [
    "appointment",
    "book an appointment",
    "cancel",
    "booking ID",
    "APT",
    "check my appointments",
    "find a doctor",
    "symptoms",
    "fever",
    "sore throat",
    "chest pain",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
]


def initial_prompt() -> str:
    """Natural-sounding text that primes Whisper with our vocabulary.

    Whisper treats initial_prompt as preceding transcript, so a sentence-like
    list works better than a bare word dump.
    """
    names = ", ".join(DOCTOR_NAMES)
    specs = ", ".join(SPECIALTIES)
    words = ", ".join(DOMAIN_WORDS)
    return (
        f"City Hospital assistant. Doctors: {names}. "
        f"Specialties: {specs}. Common phrases: {words}."
    )


def hotwords() -> str:
    """Space-separated hot words for faster-whisper versions that support them."""
    plain_names = [n.replace("Dr. ", "") for n in DOCTOR_NAMES]
    return " ".join(plain_names + SPECIALTIES + ["appointment", "cancel", "APT"])
