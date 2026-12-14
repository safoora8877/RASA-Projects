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


def run_slot_validation(text, intent, form=None, slots=None):
    """What ValidateSlotMappings (runs on every message) sends and sets."""
    tracker = Tracker("u1", dict(slots or {}), {"text": text, "intent": {"name": intent}}, [], False, None,
                      {"name": form} if form else {}, "")
    dispatcher = CollectingDispatcher()
    domain = {"slots": {}, "forms": {}, "entities": [], "intents": []}
    events = asyncio.run(ValidateSlotMappings().run(dispatcher, tracker, domain))
    return [m.get("response") or m.get("text") for m in dispatcher.messages], events


# The model may not see a symptom in the message at all; the slot is set
# whatever the intent, and nothing is sent yet (KI-11: the "Urgent symptom"
# rules then run action_check_symptoms instead of the normal reply).
@pytest.mark.parametrize("text, intent, form", [
    ("saans lene mein mushkil", "nlu_fallback", None),
    ("saans nahi aa rahi", "bot_challenge", None),
    ("falij ka attack", "goodbye", None),
    ("I have chest pain", "describe_symptoms", None),
    ("I have chest pain", "describe_symptoms", "appointment_form"),
])
def test_serious_symptom_sets_urgent_slot_and_sends_nothing(text, intent, form):
    replies, events = run_slot_validation(text, intent, form)
    assert replies == []
    assert {"event": "slot", "timestamp": None, "name": "urgent_symptom", "value": True} in events


def test_urgent_slot_is_cleared_on_the_next_message():
    _, events = run_slot_validation("bye", "goodbye", slots={"urgent_symptom": True})
    assert [e["value"] for e in events if e.get("name") == "urgent_symptom"] == [None]
    _, events = run_slot_validation("bye", "goodbye")
    assert not [e for e in events if e.get("name") == "urgent_symptom"]


def test_button_payload_is_never_urgent():
    _, events = run_slot_validation('/find_doctor{"specialty":"chest pain"}', "find_doctor")
    assert not [e for e in events if e.get("name") == "urgent_symptom"]


def check_symptoms(text, slots, form=None, events=None):
    tracker = Tracker("u1", dict(slots), {"text": text}, list(events or []), False, None,
                      {"name": form} if form else {}, "")
    dispatcher = CollectingDispatcher()
    out = ActionCheckSymptoms().run(dispatcher, tracker, {})
    return [m.get("response") or m.get("text") for m in dispatcher.messages], out


def test_urgent_rule_sends_only_the_urgent_reply(monkeypatch):
    monkeypatch.setattr(actions, "api_post", lambda *a, **k: {"severity": "low"})
    # "falij ka attack" read as goodbye: symptoms slot holds an older, mild text.
    replies, events = check_symptoms("falij ka attack", {"urgent_symptom": True, "symptoms": "runny nose"})
    assert replies == ["utter_triage_urgent"]
    assert events == [actions.SlotSet("symptom_severity", "high")]


def test_urgent_rule_during_a_form_sends_only_the_urgent_reply():
    # The rule stops the form with action_deactivate_loop afterwards.
    replies, events = check_symptoms("I have chest pain", {"urgent_symptom": True}, form="appointment_form")
    assert replies == ["utter_triage_urgent"]
    assert events == [actions.SlotSet("symptom_severity", "high")]


def test_check_symptoms_reuses_severity_from_recommend_doctor(monkeypatch):
    calls = []
    monkeypatch.setattr(actions, "api_post", lambda *a, **k: calls.append(a) or {"severity": "low"})
    turn = [{"event": "user", "text": "I have a cold"},
            {"event": "slot", "name": "symptom_severity", "value": "medium"}]
    replies, events = check_symptoms("I have a cold", {"symptoms": "I have a cold"}, events=turn)
    assert calls == [] and events == [actions.SlotSet("symptom_severity", "medium")]


def recommend(text, symptom, api_reply, monkeypatch):
    monkeypatch.setattr(actions, "api_post", lambda *a, **k: api_reply)
    tracker = Tracker("u1", {"symptoms": text, "symptom": symptom}, {"text": text}, [], False, None, {}, "")
    dispatcher = CollectingDispatcher()
    events = actions.ActionRecommendDoctor().run(dispatcher, tracker, {})
    return dispatcher.messages, events


def test_no_doctor_list_when_triage_says_high(monkeypatch):
    # Not in the urgent phrase list, but the /triage API calls it serious.
    messages, events = recommend("my headache is the worst of my life", "headache", {"severity": "high"}, monkeypatch)
    assert messages == []
    assert events == [actions.SlotSet("symptom_severity", "high")]


def test_doctor_list_still_shown_for_other_symptoms(monkeypatch):
    messages, events = recommend("I have a fever", "fever", {"severity": "medium"}, monkeypatch)
    assert "General Physician" in messages[0]["text"]
    assert actions.SlotSet("symptom_severity", "medium") in events


@pytest.mark.parametrize("validator, form, slot", [
    (actions.ValidateAppointmentForm, "appointment_form", "appointment_date"),
    (actions.ValidateConfirmBookingForm, "confirm_booking_form", "patient_name"),
    (actions.ValidateCheckAppointmentForm, "check_appointment_form", "patient_name"),
    (actions.ValidateFeedbackForm, "feedback_form", "feedback_comment"),
])
def test_form_rejects_an_urgent_turn_and_keeps_its_slots(validator, form, slot):
    text = "I have chest pain"
    events = [{"event": "slot", "name": slot, "value": None},
              {"event": "user", "text": text},
              {"event": "slot", "name": slot, "value": text}]
    tracker = Tracker("u1", {slot: text, "urgent_symptom": True, "requested_slot": slot}, {"text": text},
                      events, False, None, {"name": form}, "")
    domain = {"forms": {form: {"required_slots": [slot]}}, "slots": {}}
    dispatcher = CollectingDispatcher()
    out = asyncio.run(validator().run(dispatcher, tracker, domain))
    assert dispatcher.messages == []
    assert out[0]["event"] == "action_execution_rejected" and out[0]["name"] == form
    assert actions.SlotSet(slot, None) in out


def test_form_works_as_before_without_urgent_symptom():
    tracker = Tracker("u1", {"patient_name": "Ayesha Khan", "requested_slot": "patient_name"},
                      {"text": "Ayesha Khan"}, [], False, None, {"name": "confirm_booking_form"}, "")
    domain = {"forms": {"confirm_booking_form": {"required_slots": ["patient_name"]}},
              "slots": {"patient_name": {"type": "text", "mappings": [{"type": "from_text"}]}}}
    out = asyncio.run(actions.ValidateConfirmBookingForm().run(CollectingDispatcher(), tracker, domain))
    assert not [e for e in out if e["event"] == "action_execution_rejected"]


def test_rules_cover_every_intent_and_form():
    """Each "Urgent symptom" rule lists every intent a typed or spoken message
    can get (button-only intents excluded), and each form has its own rule."""
    with open(os.path.join(ROOT, "domain.yml"), encoding="utf-8") as f:
        domain = yaml.safe_load(f)
    with open(os.path.join(ROOT, "data", "rules.yml"), encoding="utf-8") as f:
        rules = [r for r in yaml.safe_load(f)["rules"] if r["rule"].startswith("Urgent symptom")]
    spoken = set(domain["intents"]) - {"start", "feedback_positive", "feedback_negative"} | {"nlu_fallback"}
    forms = {r["condition"][0]["active_loop"] for r in rules}
    assert forms == {None} | set(domain["forms"])
    for rule in rules:
        assert {step["intent"] for step in rule["steps"][0]["or"]} == spoken, rule["rule"]
        actions_run = [step["action"] for step in rule["steps"] if "action" in step]
        stop = ["action_deactivate_loop"] if rule["condition"][0]["active_loop"] else []
        assert actions_run == ["action_check_symptoms"] + stop, rule["rule"]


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
