# actions/actions.py

import random
import re

from rasa_sdk import Action, Tracker
from rasa_sdk.executor import CollectingDispatcher
from rasa_sdk.events import SlotSet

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


def format_doctor_directory() -> str:
    lines = []
    for specialization, info in DOCTORS.items():
        lines.append(f"  • {specialization}: {', '.join(info['doctors'])}")
    return "\n".join(lines)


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

        dispatcher.utter_message(
            text=f"I'm sorry to hear that. Based on your symptoms, I'd recommend seeing "
                 f"a **{specialization}**.\n\n"
                 f"Available doctors:\n{doctors_list}\n\n"
                 f"Which doctor would you prefer? You can type a name or just the number."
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

        # Get slots for the chosen doctor
        try:
            time_slots = DOCTORS[specialization]["slots"][doctor_name]
            slots_list = "\n".join(
                [f"  {i+1}. {slot}" for i, slot in enumerate(time_slots)]
            )
            dispatcher.utter_message(
                text=f"Here are the available slots for {doctor_name}:\n\n"
                     f"{slots_list}\n\n"
                     f"Which time works for you? You can type it directly or just the number."
            )
            return [
                SlotSet("time_options", time_slots),
                SlotSet("awaiting_selection", "time"),
            ]
        except KeyError:
            dispatcher.utter_message(
                text=f"Sorry, I couldn't find slots for {doctor_name}. Please try another doctor."
            )
            return []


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

        if awaiting == "doctor":
            options = tracker.get_slot("doctor_options") or []
            if not choice or choice < 1 or choice > len(options):
                dispatcher.utter_message(
                    text=f"Please pick a number between 1 and {len(options)}, "
                         f"or just type the doctor's name."
                )
                return []

            doctor_name = options[choice - 1]
            specialization = tracker.get_slot("recommended_specialization")
            time_slots = DOCTORS.get(specialization, {}).get("slots", {}).get(doctor_name, [])

            dispatcher.utter_message(text=f"Great choice! You've selected **{doctor_name}**.")

            events = [
                SlotSet("doctor_name", doctor_name),
                SlotSet("awaiting_selection", None),
            ]

            if time_slots:
                slots_list = "\n".join(
                    f"  {i+1}. {slot}" for i, slot in enumerate(time_slots)
                )
                dispatcher.utter_message(
                    text=f"Here are {doctor_name}'s available slots:\n\n{slots_list}\n\n"
                         f"Which time works for you?"
                )
                events.append(SlotSet("time_options", time_slots))
                events.append(SlotSet("awaiting_selection", "time"))

            return events

        elif awaiting == "time":
            options = tracker.get_slot("time_options") or []
            if not choice or choice < 1 or choice > len(options):
                dispatcher.utter_message(
                    text=f"Please pick a number between 1 and {len(options)}, "
                         f"or type the day and time directly."
                )
                return []

            chosen_slot = options[choice - 1]
            date_part, time_part = chosen_slot.split(" ", 1)

            dispatcher.utter_message(text=f"Perfect - {chosen_slot} it is!")
            dispatcher.utter_message(text="Shall I go ahead and confirm this appointment?")

            return [
                SlotSet("appointment_date", date_part),
                SlotSet("appointment_time", time_part),
                SlotSet("awaiting_selection", None),
            ]

        dispatcher.utter_message(
            text="Sorry, I'm not sure what that number refers to. Could you tell me your "
                 "symptoms, or which doctor/time you'd like?"
        )
        return []


# ── Action 4: Confirm and finalize the booking ────────────────────
class ActionConfirmBooking(Action):

    def name(self) -> str:
        return "action_confirm_booking"

    def run(self, dispatcher: CollectingDispatcher,
            tracker: Tracker,
            domain: dict) -> list:

        # Retrieve all stored slot values
        doctor = tracker.get_slot("doctor_name")
        date = tracker.get_slot("appointment_date")
        time = tracker.get_slot("appointment_time")

        # Never fabricate a booking if we're missing required details —
        # this guards against a mis-detected "confirm" intent (or a user
        # saying "yes"/"ok" out of context) creating a fake confirmation.
        missing = []
        if not doctor:
            missing.append("a doctor")
        if not date or not time:
            missing.append("a date and time")

        if missing:
            dispatcher.utter_message(
                text="I don't have enough details to confirm an appointment yet - "
                     f"I still need {' and '.join(missing)}. Could you tell me your "
                     "symptoms so I can find you a doctor, or let me know which "
                     "doctor and time you'd like?"
            )
            return []

        # Generate a random booking ID (in real system, this would be from DB)
        booking_id = random.randint(1000, 9999)

        dispatcher.utter_message(
            text=f"✅ Appointment Confirmed!\n\n"
                 f"  Doctor: {doctor}\n"
                 f"  Date/Time: {date} at {time}\n"
                 f"  Booking ID: #{booking_id}\n\n"
                 f"Please arrive 10 minutes early. Get well soon!"
        )

        return [
            SlotSet("doctor_options", None),
            SlotSet("time_options", None),
            SlotSet("awaiting_selection", None),
        ]
