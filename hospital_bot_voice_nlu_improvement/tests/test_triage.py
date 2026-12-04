"""Serious symptoms always get the emergency advice, never "mild" (KI-2).

Run from the project root in rasa_env:  python -m pytest tests/test_triage.py -q
"""
import asyncio
import os

import pytest
import yaml
from rasa_sdk import Tracker
from rasa_sdk.executor import CollectingDispatcher

from actions import actions
from actions.actions import ActionCheckSymptoms, ValidateSlotMappings, is_urgent_symptom

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

URGENT = [
    # chest pain
    "I have chest pain", "there is a sharp pain in my chest", "my chest hurts a lot",
    "My chest feels tight", "chest mein pain hota hai jab main seedhiyan chadta hoon",
    "seene mein dard hai", "mere seenay me bohat tez dard ho raha hai", "sine main dard",
    "dard ho raha hai seene mein", "chaati mein dard hai", "dil ka daura",
    # shortness of breath
    "shortness of breath", "I feel short of breath", "I can't breathe", "I can’t breathe",
    "cant breathe properly", "I have trouble breathing", "it is hard to breathe",
    "saans lene mein mushkil", "saans lene mein takleef ho rahi hai", "saans nahi aa rahi",
    "meri saans phool rahi hai", "mushkil se saans aa rahi hai", "saas lene mein mushkil",
    # fainting
    "I fainted this morning", "my father passed out", "she lost consciousness", "I feel faint",
    "ammi behosh ho gayi hain", "abbu be hosh ho gaye",
    # severe bleeding
    "severe bleeding", "he is bleeding heavily", "the bleeding won't stop", "I am losing a lot of blood",
    "bohat khoon beh raha hai", "khoon ruk nahi raha", "khoon nahi ruk raha",
    "the blood is not stopping", "severe blood loss",
    # stroke signs
    "I think it is a stroke", "his face is drooping", "her speech is slurred",
    "my left arm is numb", "I can't feel my left arm", "weakness on one side of my body",
    "falij ka attack", "chehra tedha ho gaya hai", "jism ki ek taraf sunn ho gayi hai",
]

NOT_URGENT = [
    "I have a runny nose", "I have a fever and a sore throat", "my knee hurts", "BACK PAIN. NEED DOCTOR TODAY.",
    "mujhe bukhar hai", "kamar mein dard hai", "sar mein dard", "pait mein dard aur ulti",
    "khansi ruk nahi rahi", "gale mein dard", "there is a faint rash on my arm", "khoon ki kami hai",
    "chakkar aa rahe hain", "neend nahi aati",
]


def run_triage(monkeypatch, text, api_reply):
    monkeypatch.setattr(actions, "api_post", lambda *args, **kwargs: api_reply)
    tracker = Tracker("u1", {"symptoms": text}, {"text": text}, [], False, None, {}, "")
    dispatcher = CollectingDispatcher()
    events = ActionCheckSymptoms().run(dispatcher, tracker, {})
    return [m["response"] for m in dispatcher.messages], events[0]["value"]


# The API saying "low" and the API being down (None) must both end in "urgent".
@pytest.mark.parametrize("api_reply", [{"severity": "low"}, None])
@pytest.mark.parametrize("text", URGENT)
def test_serious_symptoms_are_always_urgent(monkeypatch, text, api_reply):
    assert run_triage(monkeypatch, text, api_reply) == (["utter_triage_urgent"], "high")


def replies_before_the_policies(text, intent, form=None):
    """What ValidateSlotMappings (runs on every message) sends."""
    tracker = Tracker("u1", {}, {"text": text, "intent": {"name": intent}}, [], False, None,
                      {"name": form} if form else {}, "")
    dispatcher = CollectingDispatcher()
    domain = {"slots": {}, "forms": {}, "entities": [], "intents": []}
    asyncio.run(ValidateSlotMappings().run(dispatcher, tracker, domain))
    return [m["response"] for m in dispatcher.messages]


# The model may not see a symptom in the message at all.
@pytest.mark.parametrize("text, intent, form", [
    ("saans lene mein mushkil", "nlu_fallback", None),
    ("saans nahi aa rahi", "bot_challenge", None),
    ("falij ka attack", "goodbye", None),
    ("I have chest pain", "describe_symptoms", "appointment_form"),
])
def test_urgent_when_triage_does_not_run(text, intent, form):
    assert replies_before_the_policies(text, intent, form) == ["utter_triage_urgent"]


def test_urgent_reply_is_not_sent_twice_or_without_reason():
    assert replies_before_the_policies("I have chest pain", "describe_symptoms") == []
    assert replies_before_the_policies("bye", "goodbye") == []


@pytest.mark.parametrize("text", NOT_URGENT)
def test_other_symptoms_are_not_urgent(text):
    assert not is_urgent_symptom(text)


def test_mild_symptoms_still_get_home_care(monkeypatch):
    assert run_triage(monkeypatch, "I have a runny nose", {"severity": "low"}) == (["utter_triage_homecare"], "low")


def test_urgent_reply_names_emergency_room_and_1122():
    with open(os.path.join(ROOT, "domain.yml"), encoding="utf-8") as f:
        replies = yaml.safe_load(f)["responses"]["utter_triage_urgent"]
    for reply in replies:
        assert "emergency room" in reply["text"] and "1122" in reply["text"]
