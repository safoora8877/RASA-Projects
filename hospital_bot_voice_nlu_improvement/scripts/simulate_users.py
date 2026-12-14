"""SIMULATED USERS: talks to the real running bot and records how well it
understood them.

The users are invented personas (sim/personas.yml) following written
scenarios (sim/scenarios/*.yml). This is not a study with real people; every
output file says so. Format and behaviour: sim/README.md.

Needs the bot running on its own ports with a fresh mock-API database
(docs/RUNNING.md, "User simulation"):
  Rasa, REST channel + --enable-api   http://localhost:5009
  action server                       http://localhost:5056
  mock hospital API                   http://localhost:8001
  speech service (voice scenarios)    http://127.0.0.1:5070

Run from the project folder:
  rasa_env\\Scripts\\python.exe scripts\\simulate_users.py --check          # validate + count, send nothing
  rasa_env\\Scripts\\python.exe scripts\\simulate_users.py --show 10        # print 10 sample scenarios
  rasa_env\\Scripts\\python.exe scripts\\simulate_users.py --results-dir results\\simulation\\round_0_model
  rasa_env\\Scripts\\python.exe scripts\\simulate_users.py                  # -> results\\simulation\\<model name>\\

Writes turns.jsonl, stats.json, scenarios_run.json and SUMMARY.md. Refuses to
overwrite an existing folder without --force.
"""
import argparse
import hashlib
import json
import random
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
SIM = ROOT / "sim"
SEED = 42
VOICE_SHARE = 0.35
MAX_USER_TURNS = 30          # per scenario, safety stop
MAX_UNPLANNED_PER_STATE = 2  # in a row, then the simulator stops answering that question
FALLBACK_INTENT = "nlu_fallback"

QUESTION_STATES = {
    "ask_symptoms", "pick_doctor", "pick_time", "confirm", "ask_name", "ask_doctor",
    "ask_date", "ask_time", "ask_appointment_id", "ask_specialty",
}
# Form slot -> the bot question that asks for it.
SLOT_QUESTION = {"patient_name": "ask_name", "appointment_date": "ask_date", "appointment_time": "ask_time",
                 "doctor_name": "ask_doctor", "feedback_comment": "feedback_comment"}
FORM_SLOTS = set(SLOT_QUESTION)
SMALL_TALK_MARKERS = {
    "greet": ["welcome", "assalam", "hi there", "hello"],
    "goodbye": ["get well soon", "take care", "goodbye", "speedy recovery"],
    "thank_you": ["you're very welcome", "anytime", "happy to help"],
    "bot_challenge": ["virtual assistant"],
    "ask_bot_capabilities": ["i can help you with"],
    "out_of_scope": ["only help with appointments"],
}
ORDINALS = ["first", "second", "third", "fourth", "fifth"]
DEFAULT_DATE, DEFAULT_TIME = "14/01/2027", "10:30"
DIRECTORY = {
    "Cardiologist": ["Dr. Ahmed", "Dr. Aisha"], "Dermatologist": ["Dr. Sara", "Dr. Bilal"],
    "General Physician": ["Dr. Hassan", "Dr. Nida"], "Orthopedic": ["Dr. Kamran"], "Psychiatrist": ["Dr. Zara"],
}
URGENT_SYMPTOMS = {"chest pain", "high blood pressure", "shortness of breath"}

# Bot problems found while building the simulator (docs/KNOWN_ISSUES.md).
# Each has a detector below, so every run counts them again.
KNOWN_ISSUES = {
    "KI-1": ("Booking confirmed with a doctor who does not exist", "action logic (triggered by speech recognition)", "high"),
    "KI-2": ("Urgent symptom answered with 'Your symptoms sound mild'", "NLU (symptom entity) + action logic (triage)", "high"),
    "KI-3": ("Yes-answer to 'Shall I confirm?' not understood as confirm", "NLU", "medium"),
    "KI-4": ("Symptom sent to the wrong specialty", "NLU (symptom entity) + action logic (symptom map)", "medium"),
    "KI-5": ("Spoken name transcribed wrongly", "speech recognition", "medium"),
    "KI-6": ("Whole sentence stored as the patient name", "action logic (form slot filling)", "medium"),
    "KI-7": ("Choice by position ('the frist one', 'the earliest one') not understood",
             "action logic (option parsing)", "low"),
}


# ── loading and checks ────────────────────────────────────────────────────

def load_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def scenario_files():
    return [SIM / "personas.yml"] + sorted((SIM / "scenarios").glob("*.yml"))


def scenario_set_hash():
    h = hashlib.sha256()
    for path in scenario_files():
        h.update(path.relative_to(ROOT).as_posix().encode())
        h.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


# Intents merged after the scenarios were written (the scenarios stay unchanged).
RENAMED_INTENTS = {"ask_available_doctors": "find_doctor"}


def rename_intents(node):
    if isinstance(node, dict):
        if node.get("intent") in RENAMED_INTENTS:
            node["intent"] = RENAMED_INTENTS[node["intent"]]
        node = list(node.values())
    if isinstance(node, list):
        for item in node:
            rename_intents(item)


def load_all():
    personas_file = load_yaml(SIM / "personas.yml")
    rename_intents(personas_file)
    personas = {p["id"]: p for p in personas_file["personas"]}
    defaults = personas_file.get("defaults") or {}
    scenarios = []
    for path in scenario_files()[1:]:
        doc = load_yaml(path)
        rename_intents(doc)
        for sc in doc["scenarios"]:
            sc["persona"] = doc["persona"]
            sc["file"] = path.name
            scenarios.append(sc)
    scenarios.sort(key=lambda s: s["id"])
    return personas, defaults, scenarios


def validate(personas, defaults, scenarios):
    """Returns (problems, unlabelled_count, turn_count)."""
    intents, entities = (lambda d: (set(d.get("intents") or []), set(d.get("entities") or [])))(
        load_yaml(ROOT / "domain.yml"))
    problems = []
    counts = Counter()

    def check_turn(where, turn):
        counts["turns"] += 1
        if "text" not in turn:
            problems.append(f"{where}: turn without text")
        if turn.get("type") == "form_answer":
            if turn.get("slot") not in FORM_SLOTS:
                problems.append(f"{where}: form_answer needs a slot from {sorted(FORM_SLOTS)}")
            if "intent" in turn:
                problems.append(f"{where}: form_answer must not have an intent")
            counts["form_answers"] += 1
        elif turn.get("intent") is None:
            counts["unlabelled"] += 1
            problems.append(f"{where}: no ground-truth intent ({turn.get('text')!r})")
        elif turn["intent"] not in intents:
            problems.append(f"{where}: unknown intent {turn['intent']!r}")
        for ent in turn.get("entities") or []:
            name = ent.get("entity")
            if name == "specialization":
                problems.append(f"{where}: use 'specialty', not 'specialization'")
            elif name not in entities:
                problems.append(f"{where}: unknown entity {name!r}")
            if "value" in ent or "span" not in ent:
                problems.append(f"{where}: entity needs 'span' (exact text) and optional 'canonical'")
            elif str(ent["span"]) not in str(turn.get("text", "")):
                problems.append(f"{where}: span {ent['span']!r} is not in the text {turn.get('text')!r}")

    for pid, p in personas.items():
        for state, replies in (p.get("replies") or {}).items():
            for r in replies:
                check_turn(f"persona {pid} reply {state}", r)
    for state, replies in defaults.items():
        for r in replies:
            check_turn(f"defaults {state}", r)
    seen = set()
    for sc in scenarios:
        if sc["id"] in seen:
            problems.append(f"duplicate scenario id {sc['id']}")
        seen.add(sc["id"])
        if sc["persona"] not in personas:
            problems.append(f"{sc['id']}: unknown persona {sc['persona']}")
        for state, replies in (sc.get("replies") or {}).items():
            if state not in QUESTION_STATES:
                problems.append(f"{sc['id']}: replies for unknown question {state!r}")
            for r in replies:
                check_turn(f"{sc['id']} reply {state}", r)
        for i, t in enumerate(sc["turns"]):
            check_turn(f"{sc['id']} turn {i + 1}", t)
            if t.get("when") and t["when"] not in QUESTION_STATES:
                problems.append(f"{sc['id']} turn {i + 1}: unknown when {t['when']!r}")
    return problems, counts


def voice_assignment(scenarios, seed, share):
    rng = random.Random(seed)
    ids = [s["id"] for s in scenarios]
    return set(rng.sample(ids, round(len(ids) * share)))


# ── text helpers ──────────────────────────────────────────────────────────

def fill(text, values):
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), str(text))


def has_placeholder(text):
    return bool(re.search(r"\{\w+\}", str(text)))


def norm(value):
    """Loose form used for doctor and patient names."""
    v = str(value or "").lower().strip()
    v = re.sub(r"^(dr\.?|doctor)\s*", "", v)
    v = re.sub(r"[^\w\s:/-]", " ", v)
    return re.sub(r"\s+", " ", v).strip()


def norm_span(value):
    """Exact-span comparison: only case, outer punctuation and spacing ignored."""
    v = re.sub(r"\s+", " ", str(value or "").strip().lower())
    return v.strip(" .,!?;:'\"")


def norm_slot(slot, value):
    if value is None:
        return None
    v = str(value).strip().lower()
    if slot == "appointment_date":
        nums = re.findall(r"\d+", v)
        return tuple(int(n) for n in nums[:3]) if len(nums) >= 3 else norm_span(v)
    if slot == "appointment_time":
        m = re.search(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", v)
        if not m:
            return norm_span(v)
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3) and m.group(3).startswith("p") and h < 12:
            h += 12
        if m.group(3) and m.group(3).startswith("a") and h == 12:
            h = 0
        return (h, mi)
    if slot == "feedback_comment":
        return norm_span(v)
    return norm(v)


def word_error_rate(ref, hyp):
    r, h = norm(ref).split(), norm(hyp).split()
    if not r:
        return 0.0 if not h else 1.0
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / len(r)


def merge_pieces(text, entities):
    """Joins predicted pieces of one entity that sit next to each other
    ("Dr" + "Nida" -> "Dr. Nida") and attaches the text span."""
    ents = sorted((dict(e) for e in entities if e.get("start") is not None), key=lambda e: e["start"])
    merged = []
    for e in ents:
        if merged and merged[-1]["entity"] == e["entity"] and 0 <= e["start"] - merged[-1]["end"] <= 2:
            merged[-1]["end"] = e["end"]
        else:
            merged.append(e)
    for e in merged:
        e["span"] = text[e["start"]:e["end"]]
    return merged


def compare_entities(gt, pred, text):
    """Span scoring. Returns counts for exact spans and for overlapping spans."""
    pred = merge_pieces(text, pred)
    low = text.lower()
    exact_left, overlap_left = list(pred), list(pred)
    tp = otp = 0
    for g in gt:
        hit = next((p for p in exact_left if p["entity"] == g["entity"]
                    and norm_span(p["span"]) == norm_span(g["span"])), None)
        if hit is not None:
            tp += 1
            exact_left.remove(hit)
        pos = low.find(str(g["span"]).lower())
        if pos >= 0:
            g_end = pos + len(str(g["span"]))
            ohit = next((p for p in overlap_left if p["entity"] == g["entity"]
                         and p["start"] < g_end and pos < p["end"]), None)
        else:
            ohit = hit if hit in overlap_left else None
        if ohit is not None:
            otp += 1
            overlap_left.remove(ohit)
    return {"tp": tp, "fp": len(exact_left), "fn": len(gt) - tp,
            "overlap_tp": otp, "overlap_fp": len(overlap_left), "overlap_fn": len(gt) - otp,
            "exact": tp == len(gt) and not exact_left, "pred_spans": [(p["entity"], p["span"]) for p in pred]}


# ── reading the bot ───────────────────────────────────────────────────────

STATE_PATTERNS = [
    # Not questions the simulator should answer (checked first: these texts
    # mention slots / symptoms in passing).
    ("idle", ["don't have a list of times", "don't have enough details to confirm"]),
    ("fallback", ["didn't quite catch that", "not sure i understood"]),
    ("feedback_comment", ["what went wrong?"]),
    ("ask_appointment_id", ["appointment id you'd like to cancel"]),
    ("ask_specialty", ["what specialty are you looking for"]),
    ("ask_name", ["name did you book under", "name should i book", "full name",
                  "didn't catch a name", "not a name"]),
    ("ask_date", ["what date works", "valid future date"]),
    ("ask_time", ["what time would you like", "didn't recognize that time", "choose a later time"]),
    ("ask_doctor", ["which doctor would you like to see"]),
    ("confirm", ["shall i go ahead", "shall i lock that in"]),
    ("pick_time", ["here are the available slots", "'s available slots", "which time works",
                   "pick another time slot", "type the day and time directly"]),
    ("pick_doctor", ["which doctor would you prefer", "full list of doctors", "just type the doctor's name",
                     "couldn't quite catch which doctor", "don't have a doctor named"]),
    ("ask_symptoms", ["describe your symptoms", "what symptoms are you experiencing",
                      "what's bothering you", "tell me a bit more"]),
]


def message_state(msg):
    text = (msg.get("text") or "").lower()
    for state, needles in STATE_PATTERNS:
        if any(n in text for n in needles):
            return state
    payloads = [str(b.get("payload", "")) for b in msg.get("buttons") or []]
    if payloads and all(p.isdigit() for p in payloads):
        return "pick_time"
    if payloads and all(p.startswith("Dr.") for p in payloads):
        return "pick_doctor"
    return None


def bot_state(messages):
    state = "idle"
    for m in messages:
        state = message_state(m) or state
    return state


def remember_options(messages, last_options):
    """Keeps the newest button list per question, so a re-ask without
    buttons ("Please pick a number between 1 and 3") still has options."""
    for m in messages:
        state = message_state(m)
        buttons = [b for b in m.get("buttons") or [] if not str(b.get("payload", "")).startswith("/feedback_")]
        if state and buttons:
            last_options[state] = [(b.get("title", ""), str(b.get("payload", ""))) for b in buttons]


def feedback_message(messages):
    for m in messages:
        if any(str(b.get("payload", "")).startswith("/feedback_") for b in m.get("buttons") or []):
            return m
    return None


def booking_in(text):
    t = text or ""
    if "Appointment Confirmed" not in t and "You're all set" not in t:
        return None
    d = re.search(r"Doctor:\s*(.+)", t) or re.search(r"appointment with (.+?) on ", t)
    p = re.search(r"Patient:\s*(.+)", t) or re.search(r"You're all set, (.+?)!", t)
    return {"doctor": d.group(1).strip() if d else None, "patient": p.group(1).strip() if p else None}


def classify_answer(text):
    """What kind of final answer a message is, plus the details in it."""
    t = text or ""
    b = booking_in(t)
    if b:
        return {"kind": "book", **b}
    if "upcoming appointments" in t:
        return {"kind": "check", "text": t}
    c = re.search(r"(?:Appointment|with ID) (APT-\d+)", t)
    # Only results of a cancel request; "Your booking has been cancelled" after a
    # "no" to the confirmation question is not one.
    if c and ("cancelled" in t or "couldn't find an appointment" in t):
        return {"kind": "cancel", "id": c.group(1) if c else None,
                "ok": "has been cancelled" in t or "was already cancelled" in t}
    s = re.search(r"Available (.+?) doctors", t) or re.search(r"available (.+?) doctors right now", t)
    if s or "full list of doctors" in t:
        return {"kind": "find_doctor", "specialty": s.group(1) if s else None}
    return None


INTENT_TASK = {
    "book_appointment": "book", "describe_symptoms": "book", "select_doctor": "book",
    "select_time": "book", "select_option": "book", "confirm": "book",
    "check_appointment": "check", "cancel_appointment": "cancel",
    "find_doctor": "find_doctor", "ask_available_doctors": "find_doctor",
    "ask_available_slots": "ask_slots",
}


def known_doctor(name):
    return norm(name) in {norm(d) for docs in DIRECTORY.values() for d in docs}


# ── one scenario ──────────────────────────────────────────────────────────

class Runner:
    def __init__(self, args, personas, defaults, voice_ids):
        self.args = args
        self.personas = personas
        self.defaults = defaults
        self.voice_ids = voice_ids
        self.http = requests.Session()

    # services
    def post_message(self, sender, text, mode):
        r = self.http.post(f"{self.args.rasa}/webhooks/rest/webhook", timeout=120, json={
            "sender": sender, "message": text,
            "metadata": {"input_mode": mode, "simulated": True}})
        r.raise_for_status()
        return r.json()

    def turn_from_tracker(self, sender):
        """The bot's parse of the latest message and the slots it set in reply."""
        r = self.http.get(f"{self.args.rasa}/conversations/{sender}/tracker",
                          params={"include_events": "AFTER_RESTART"}, timeout=60)
        r.raise_for_status()
        tracker = r.json()
        events = tracker.get("events") or []
        last_user = max((i for i, e in enumerate(events) if e.get("event") == "user"), default=-1)
        slots_set = {}
        for e in events[last_user + 1:]:
            if e.get("event") == "slot":
                slots_set[e.get("name")] = e.get("value")
        return tracker.get("latest_message") or {}, slots_set

    def speak_and_transcribe(self, text):
        t0 = time.time()
        wav = self.http.post(f"{self.args.speech}/tts", json={"text": text, "format": "wav"}, timeout=60)
        wav.raise_for_status()
        stt = self.http.post(f"{self.args.speech}/stt", timeout=120,
                             files={"audio": ("turn.wav", wav.content, "audio/wav")})
        body = stt.json() if stt.content else {}
        return (body.get("text") or "").strip() if stt.status_code == 200 else "", round(time.time() - t0, 2)

    def make_fixture(self, persona, fx):
        body = {"patient_name": fx.get("patient_name", persona["name"]), "doctor_name": fx["doctor"],
                "appointment_date": fx["date"], "appointment_time": fx["time"]}
        if fx.get("patient_id"):
            body["patient_id"] = fx["patient_id"]
        r = self.http.post(f"{self.args.api}/appointments", json=body, timeout=30)
        r.raise_for_status()
        return r.json()["appointment_id"]

    # judging
    def judge(self, answer, sc, persona, last_gt_intent, last_gt_entities, ctx):
        """True if this final answer is what the simulated user wanted."""
        if answer is None:
            return False
        target = sc.get("target") or {}
        if answer["kind"] == sc["goal"]:
            return self.goal_answer_ok(answer, sc["goal"], target, persona, ctx)
        asked = INTENT_TASK.get(last_gt_intent)
        if asked == answer["kind"]:
            wanted = {"specialty": next((e.get("canonical") or e.get("span") for e in last_gt_entities
                                         if e["entity"] == "specialty"), None)}
            return self.goal_answer_ok(answer, asked, wanted, persona, ctx)
        return False

    @staticmethod
    def goal_answer_ok(answer, kind, target, persona, ctx):
        if kind == "book":
            if norm(answer.get("patient")) != norm(persona["name"]):
                return False
            if target.get("doctor"):
                return norm(answer.get("doctor")) == norm(target["doctor"])
            if target.get("specialty"):
                return norm(answer.get("doctor")) in {norm(d) for d in DIRECTORY.get(target["specialty"], [])}
            return known_doctor(answer.get("doctor"))
        if kind == "check":
            return norm(target["doctor"]) in norm(answer.get("text")) if target.get("doctor") else True
        if kind == "cancel":
            return bool(answer.get("ok")) and answer.get("id") == ctx.get("appointment_id")
        if kind == "find_doctor":
            return norm(answer.get("specialty")) == norm(target["specialty"]) if target.get("specialty") else True
        return False

    # reply generation
    def reply_for(self, state, persona, sc, last_options, sent_turns, rng, ctx, voice):
        """An in-character answer to a question the script did not plan.

        Order: the scenario's own `replies` for this question; for a repeated
        symptoms question, the symptoms this user already described; then
        the persona's replies; then the shared defaults."""
        target = sc.get("target") or {}
        values = dict(ctx["values"])
        opts = last_options.get(state) or []
        chosen = None
        if state == "pick_doctor" and opts:
            chosen = next((i for i, (t, _) in enumerate(opts)
                           if target.get("doctor") and norm(t) == norm(target["doctor"])), 0)
            values.update(doctor=opts[chosen][0], doctor_short=opts[chosen][0].replace("Dr. ", ""))
        elif state == "pick_time" and opts:
            pref = (target.get("slot_day") or "").lower()
            chosen = next((i for i, (t, _) in enumerate(opts) if pref and t.lower().startswith(pref)), None)
            if chosen is None:
                chosen = rng.randrange(len(opts))
            day, _, tm = opts[chosen][0].partition(" ")
            values.update(slot_day=day, slot_time=tm)
        elif state == "ask_specialty" and opts:
            chosen = next((i for i, (t, _) in enumerate(opts) if norm(t) == norm(target.get("specialty"))), None)
        if chosen is not None:
            values.update(n=str(chosen + 1), ordinal=ORDINALS[chosen] if chosen < len(ORDINALS) else str(chosen + 1))
        # An empty value counts as unknown: a template that needs it is skipped,
        # so the user never sends an empty or half-filled message.
        values = {k: v for k, v in values.items() if v not in ("", None)}

        if (not voice and chosen is not None and state in ("pick_doctor", "pick_time", "ask_specialty")
                and rng.random() < float(persona.get("taps_buttons", 0))):
            title, payload = opts[chosen]
            if state == "pick_doctor":
                return {"text": payload, "intent": "select_doctor", "tap": True,
                        "entities": [{"entity": "doctor_name", "span": payload}]}
            if state == "pick_time":
                return {"text": payload, "intent": "select_option", "entities": [], "tap": True}
            # specialty payloads are /find_doctor{...}: no text span to extract
            return {"text": payload, "intent": "find_doctor", "entities": [], "tap": True}

        pools = [(sc.get("replies") or {}).get(state)]
        if state == "ask_symptoms":
            pools.append([t for t in sent_turns if t.get("intent") == "describe_symptoms"][-1:])
        pools += [(persona.get("replies") or {}).get(state), self.defaults.get(state)]
        for pool in pools:
            for tmpl in rng.sample(pool, len(pool)) if pool else []:
                text = fill(tmpl["text"], values)
                if has_placeholder(text):
                    continue  # a value this template needs is not known here
                reply = {k: v for k, v in tmpl.items() if k not in ("text", "entities")}
                reply["text"] = text
                if "value" in reply:
                    reply["value"] = fill(reply["value"], values)
                reply["entities"] = [f for f in ({k: fill(v, values) for k, v in e.items()}
                                                 for e in tmpl.get("entities") or [])
                                     if f.get("span") and not has_placeholder(f["span"])]
                reply["tap"] = False
                return reply
        return None

    def run(self, sc, number_in_persona):
        persona = self.personas[sc["persona"]]
        voice = sc["id"] in self.voice_ids
        rng = random.Random(f"{self.args.seed}-{sc['id']}")
        sender = f"sim_{sc['persona']}_{number_in_persona}"
        target = sc.get("target") or {}
        self.post_message(sender, "/restart", "text")

        fixtures = [self.make_fixture(persona, fx) for fx in sc.get("setup") or []]
        ctx = {"appointment_id": fixtures[0] if fixtures else None}
        ctx["values"] = {
            "name": persona["name"], "patient_id": persona.get("patient_id", ""),
            "appointment_id": ctx["appointment_id"] or "", "specialty": target.get("specialty", ""),
            "specialty_word": target.get("specialty_word") or (target.get("specialty") or "").lower(),
            "doctor": target.get("doctor", ""), "doctor_short": (target.get("doctor") or "").replace("Dr. ", ""),
            "date": target.get("date", DEFAULT_DATE), "time": target.get("time", DEFAULT_TIME),
        }

        records, all_bot = [], []
        pending = list(sc["turns"])
        msgs, state = [], "idle"
        streak = Counter()
        last_gt = (None, [])
        answers, seen_answers = [], []   # judged answers under feedback buttons / all final answers
        last_options, sent_turns = {}, []

        def send(turn, kind):
            nonlocal msgs, state, last_gt
            sent_turns.append(turn)
            original = fill(turn["text"], ctx["values"])
            if not original.strip() or has_placeholder(original):
                raise ValueError(f"{sc['id']}: refusing to send {original!r} (missing value)")
            gt_entities = [{k: fill(v, ctx["values"]) for k, v in e.items()} for e in turn.get("entities") or []]
            tap = bool(turn.get("tap")) or kind == "feedback_tap"
            mode, transcript, voice_secs, sent = "text", None, None, original
            if voice and not tap:
                transcript, voice_secs = self.speak_and_transcribe(original)
                if transcript:
                    mode, sent = "voice", transcript
                else:
                    kind = kind + "_retyped_after_empty_stt"
            state_before = state
            msgs = self.post_message(sender, sent, mode)
            parse, slots_set = self.turn_from_tracker(sender)
            all_bot.extend(msgs)
            # Every final answer counts for the goal, with or without feedback
            # buttons (the bot leaves them off while a selection is pending).
            seen_answers.extend(a for a in (classify_answer(m.get("text")) for m in msgs) if a)
            remember_options(msgs, last_options)
            state = bot_state(msgs) if msgs else state
            pred_intent = (parse.get("intent") or {}).get("name")
            turn_type = ("feedback_tap" if kind == "feedback_tap"
                         else "form_answer" if turn.get("type") == "form_answer" else "intent")
            gt_intent = turn.get("intent") if turn_type == "intent" else None
            rec = {
                "simulated": True, "sender": sender, "persona": sc["persona"], "scenario": sc["id"],
                "goal": sc["goal"], "turn": len(records) + 1, "kind": kind, "turn_type": turn_type,
                "tap": tap, "voice_scenario": voice, "input_mode": mode,
                "text_sent": sent, "original_text": original if transcript is not None else None,
                "transcript": transcript, "voice_seconds": voice_secs,
                "wer": round(word_error_rate(original, transcript), 4) if transcript else None,
                "bot_state_before": state_before,
                "gt_intent": gt_intent, "gt_entities": gt_entities,
                "pred_intent": pred_intent, "pred_confidence": (parse.get("intent") or {}).get("confidence"),
                "pred_entities": [{k: e.get(k) for k in ("entity", "value", "start", "end", "extractor")}
                                  for e in parse.get("entities") or []],
                "fallback": pred_intent == FALLBACK_INTENT,
                "intent_correct": (pred_intent == gt_intent) if turn_type == "intent" else None,
                "bot_replies": [m.get("text") for m in msgs if m.get("text")],
                "feedback": None,
            }
            if turn_type == "intent":
                rec["entity_score"] = compare_entities(gt_entities, rec["pred_entities"], sent)
            if turn_type == "form_answer":
                slot = turn["slot"]
                expected = fill(turn.get("value") or sent, ctx["values"]) if slot != "feedback_comment" else sent
                filled = slots_set.get(slot)
                rec.update(form_slot=slot, form_bot_asked=state_before == SLOT_QUESTION[slot],
                           form_expected=expected, form_filled_value=filled,
                           form_filled=filled is not None,
                           form_correct=filled is not None and norm_slot(slot, filled) == norm_slot(slot, expected))
            if gt_intent in SMALL_TALK_MARKERS:
                joined = " ".join(r for r in rec["bot_replies"]).lower()
                rec["small_talk_reply_ok"] = any(mk in joined for mk in SMALL_TALK_MARKERS[gt_intent])
            records.append(rec)
            if turn_type == "intent":
                last_gt = (gt_intent, gt_entities)
            return rec

        def handle_feedback(rec):
            fm = feedback_message(msgs)
            if fm is None:
                return
            answer = classify_answer(fm.get("text"))
            good = self.judge(answer, sc, persona, last_gt[0], last_gt[1], ctx)
            answers.append({"answer": answer, "good": good})
            rec["feedback"] = "positive" if good else "negative"
            tap = send({"text": "/feedback_positive" if good else "/feedback_negative",
                        "intent": "feedback_positive" if good else "feedback_negative"}, "feedback_tap")
            tap["feedback"] = rec["feedback"]
            if not good and state == "feedback_comment":
                pool = persona.get("feedback_comments") or [d["text"] for d in self.defaults["feedback_comment"]]
                send({"text": rng.choice(pool), "type": "form_answer", "slot": "feedback_comment"},
                     "feedback_comment")

        def goal_answered():
            """The bot already gave its final answer for the goal (right or
            wrong). The simulated user then makes no second attempt."""
            return any(a["kind"] == sc["goal"] for a in seen_answers)

        while len(records) < MAX_USER_TURNS:
            if pending:
                need = pending[0].get("when")
                if (need and state in QUESTION_STATES and state != need and not goal_answered()
                        and streak[state] < MAX_UNPLANNED_PER_STATE):
                    reply = self.reply_for(state, persona, sc, last_options, sent_turns, rng, ctx, voice)
                    if reply is not None:
                        streak[state] += 1
                        handle_feedback(send(reply, "unplanned"))
                        continue
                streak.clear()
                handle_feedback(send(pending.pop(0), "scripted"))
                continue
            if (not self.goal_done(sc, persona, seen_answers, all_bot, records, ctx) and not goal_answered()
                    and state in QUESTION_STATES and streak[state] < MAX_UNPLANNED_PER_STATE):
                reply = self.reply_for(state, persona, sc, last_options, sent_turns, rng, ctx, voice)
                if reply is not None:
                    streak[state] += 1
                    handle_feedback(send(reply, "unplanned"))
                    continue
            break

        summary = {"scenario": sc["id"], "persona": sc["persona"], "goal": sc["goal"], "sender": sender,
                   "voice": voice, "fixtures": fixtures, "user_turns": len(records),
                   "goal_success": self.goal_done(sc, persona, seen_answers, all_bot, records, ctx),
                   "hit_turn_limit": len(records) >= MAX_USER_TURNS}
        return records, summary

    def goal_done(self, sc, persona, answers, all_bot, records, ctx):
        goal, target = sc["goal"], sc.get("target") or {}
        if goal in ("book", "check", "cancel", "find_doctor"):
            return any(a["kind"] == goal and self.goal_answer_ok(a, goal, target, persona, ctx) for a in answers)
        if goal == "ask_slots":
            for m in all_bot:
                t = m.get("text") or ""
                hit = re.search(r"available slots for (Dr\. \w+)", t) or re.search(r"(Dr\. \w+)'s available slots", t)
                if hit and norm(hit.group(1)) == norm(target.get("doctor")):
                    return True
            return False
        if goal == "small_talk":
            checks = [r["small_talk_reply_ok"] for r in records if "small_talk_reply_ok" in r]
            return bool(checks) and all(checks)
        return False


# ── known-issue detectors ─────────────────────────────────────────────────

def detect_issues(turns, scenarios_by_id):
    """Counts each KNOWN_ISSUES entry. Returns {id: [occurrence, ...]}."""
    found = defaultdict(list)

    def hit(issue, t, detail):
        found[issue].append({"scenario": t["scenario"], "turn": t["turn"], "input_mode": t["input_mode"],
                             "text_sent": t["text_sent"], "detail": detail})

    for t in turns:
        replies = " | ".join(t["bot_replies"])
        target = scenarios_by_id[t["scenario"]].get("target") or {}
        b = booking_in(replies)
        if b and b["doctor"] and not known_doctor(b["doctor"]):
            hit("KI-1", t, f"booked with {b['doctor']!r}")
        symptoms = {norm_span(e.get("canonical") or e["span"]) for e in t["gt_entities"] if e["entity"] == "symptom"}
        if symptoms & URGENT_SYMPTOMS and "sound mild" in replies:
            hit("KI-2", t, f"symptom {sorted(symptoms & URGENT_SYMPTOMS)} called mild")
        if t["gt_intent"] == "confirm" and t["bot_state_before"] == "confirm" and t["pred_intent"] != "confirm":
            hit("KI-3", t, f"predicted {t['pred_intent']}")
        rec = re.search(r"recommend seeing an? (.+?)\.", replies)
        if (t["gt_intent"] in ("describe_symptoms", "book_appointment") and symptoms and rec
                and target.get("specialty") and norm(rec.group(1)) != norm(target["specialty"])):
            hit("KI-4", t, f"sent to {rec.group(1)}, expected {target['specialty']}")
        if t.get("form_slot") == "patient_name":
            if t["input_mode"] == "voice" and norm(t["text_sent"]) != norm(t["original_text"]):
                hit("KI-5", t, f"said {t['original_text']!r}, transcribed {t['text_sent']!r}")
            elif (t["input_mode"] == "text" and not t["form_correct"] and t["form_filled"]
                  and norm(t["form_filled_value"]) == norm(t["text_sent"])):
                hit("KI-6", t, f"stored {t['form_filled_value']!r}, name is {t['form_expected']!r}")
        # Only choices by position ("the first one", "the earliest one") while the bot
        # was showing that list; asking again for a day/time that is not offered is correct.
        if (t["gt_intent"] == "select_option" and t["bot_state_before"] in ("pick_doctor", "pick_time")
                and not t["text_sent"].strip().isdigit() and "please pick a number between" in replies.lower()):
            hit("KI-7", t, "bot asked for a number again")
    return found


# ── statistics ────────────────────────────────────────────────────────────

def ratio(a, b):
    return a / b if b else None


def f1(p, r):
    return None if p is None or r is None else (2 * p * r / (p + r) if p + r else 0.0)


def turn_stats(turns):
    ev = [t for t in turns if t["turn_type"] == "intent"]
    per_intent = defaultdict(lambda: [0, 0])
    confusions = Counter()
    for t in ev:
        per_intent[t["gt_intent"]][0] += 1
        per_intent[t["gt_intent"]][1] += int(t["intent_correct"])
        if not t["intent_correct"]:
            confusions[f"{t['gt_intent']} -> {t['pred_intent']}"] += 1
    s = Counter()
    for t in ev:
        for k in ("tp", "fp", "fn", "overlap_tp", "overlap_fp", "overlap_fn"):
            s[k] += t["entity_score"][k]
    p, r = ratio(s["tp"], s["tp"] + s["fp"]), ratio(s["tp"], s["tp"] + s["fn"])
    op, orr = ratio(s["overlap_tp"], s["overlap_tp"] + s["overlap_fp"]), ratio(s["overlap_tp"], s["overlap_tp"] + s["overlap_fn"])
    with_ents = [t for t in ev if t["gt_entities"] or t["entity_score"]["pred_spans"]]
    # Form answers are scored only when the bot had actually asked that question.
    forms = [t for t in turns if t["turn_type"] == "form_answer" and t["form_bot_asked"]]
    per_slot = defaultdict(lambda: [0, 0, 0])
    for t in forms:
        per_slot[t["form_slot"]][0] += 1
        per_slot[t["form_slot"]][1] += int(t["form_filled"])
        per_slot[t["form_slot"]][2] += int(t["form_correct"])
    st = [t for t in turns if "small_talk_reply_ok" in t]
    nlu = [t for t in turns if t["turn_type"] != "feedback_tap"]
    return {
        "user_turns": len(turns),
        "intent_turns": len(ev),
        "form_answer_turns": len(forms),
        "feedback_taps": sum(t["turn_type"] == "feedback_tap" for t in turns),
        "intent_correct": sum(int(t["intent_correct"]) for t in ev),
        "intent_accuracy": ratio(sum(int(t["intent_correct"]) for t in ev), len(ev)),
        "per_intent": {k: {"turns": v[0], "correct": v[1], "accuracy": ratio(v[1], v[0])}
                       for k, v in sorted(per_intent.items())},
        "top_confusions": confusions.most_common(15),
        "fallback_turns": sum(int(t["fallback"]) for t in ev),
        "fallback_rate": ratio(sum(int(t["fallback"]) for t in ev), len(ev)),
        "fallback_rate_all_typed_or_spoken_turns": ratio(sum(int(t["fallback"]) for t in nlu), len(nlu)),
        "entity_span_true_positives": s["tp"], "entity_span_false_positives": s["fp"],
        "entity_span_false_negatives": s["fn"],
        "entity_span_precision": p, "entity_span_recall": r, "entity_span_f1": f1(p, r),
        "entity_overlap_precision": op, "entity_overlap_recall": orr, "entity_overlap_f1": f1(op, orr),
        "entity_turns": len(with_ents),
        "entity_turns_exact": sum(int(t["entity_score"]["exact"]) for t in with_ents),
        "entity_turn_exact_rate": ratio(sum(int(t["entity_score"]["exact"]) for t in with_ents), len(with_ents)),
        "form_answers_sent_when_not_asked": sum(t["turn_type"] == "form_answer" and not t["form_bot_asked"]
                                                for t in turns),
        "form_answers_filled": sum(int(t["form_filled"]) for t in forms),
        "form_answers_correct": sum(int(t["form_correct"]) for t in forms),
        "form_answer_accuracy": ratio(sum(int(t["form_correct"]) for t in forms), len(forms)),
        "form_answers_per_slot": {k: {"turns": v[0], "filled": v[1], "correct": v[2], "accuracy": ratio(v[2], v[0])}
                                  for k, v in sorted(per_slot.items())},
        "small_talk_turns": len(st),
        "small_talk_replies_ok": sum(int(t["small_talk_reply_ok"]) for t in st),
    }


def goal_stats(summaries):
    by_goal = defaultdict(lambda: [0, 0])
    for s in summaries:
        by_goal[s["goal"]][0] += 1
        by_goal[s["goal"]][1] += int(s["goal_success"])
    ok = sum(int(s["goal_success"]) for s in summaries)
    return {"scenarios": len(summaries), "goal_success": ok, "goal_success_rate": ratio(ok, len(summaries)),
            "by_goal": {g: {"scenarios": v[0], "success": v[1], "rate": ratio(v[1], v[0])}
                        for g, v in sorted(by_goal.items())}}


def feedback_stats(turns):
    taps = [t for t in turns if t["turn_type"] == "feedback_tap"]
    return {"positive": sum(t["feedback"] == "positive" for t in taps),
            "negative": sum(t["feedback"] == "negative" for t in taps),
            "comments": sum(t["kind"] == "feedback_comment" for t in turns)}


def build_stats(turns, summaries, meta, issues):
    by_mode = {m: [t for t in turns if t["input_mode"] == m] for m in ("text", "voice")}
    voiced = [t for t in turns if t["wer"] is not None]
    return {
        "label": "SIMULATED USERS - not real users, not a user study",
        "meta": meta,
        "nlu_by_input_mode": {"all": turn_stats(turns), "text": turn_stats(by_mode["text"]),
                              "voice": turn_stats(by_mode["voice"])},
        "nlu_by_turn_kind": {"scripted": turn_stats([t for t in turns if t["kind"] == "scripted"]),
                             "unplanned": turn_stats([t for t in turns if t["kind"] == "unplanned"])},
        "goals": {"all": goal_stats(summaries),
                  "text_scenarios": goal_stats([s for s in summaries if not s["voice"]]),
                  "voice_scenarios": goal_stats([s for s in summaries if s["voice"]])},
        "feedback": {"all": feedback_stats(turns),
                     "text_scenarios": feedback_stats([t for t in turns if not t["voice_scenario"]]),
                     "voice_scenarios": feedback_stats([t for t in turns if t["voice_scenario"]])},
        "speech": {"voiced_turns": len(voiced),
                   "mean_word_error_rate": ratio(sum(t["wer"] for t in voiced), len(voiced)),
                   "empty_transcripts_retyped": sum("_retyped_after_empty_stt" in t["kind"] for t in turns)},
        "known_issues": {k: {"title": KNOWN_ISSUES[k][0], "category": KNOWN_ISSUES[k][1],
                             "severity": KNOWN_ISSUES[k][2], "occurrences": len(issues.get(k, [])),
                             "text": sum(o["input_mode"] == "text" for o in issues.get(k, [])),
                             "voice": sum(o["input_mode"] == "voice" for o in issues.get(k, [])),
                             "scenarios": sorted({o["scenario"] for o in issues.get(k, [])}),
                             "examples": issues.get(k, [])[:3]}
                         for k in KNOWN_ISSUES},
        "scenarios_hit_turn_limit": [s["scenario"] for s in summaries if s["hit_turn_limit"]],
    }


# ── SUMMARY.md ────────────────────────────────────────────────────────────

def f3(x):
    return "n/a" if x is None else f"{x:.3f}"


def write_summary(path, stats, name):
    a, tx, vo = (stats["nlu_by_input_mode"][k] for k in ("all", "text", "voice"))
    g, fb, sp, m = stats["goals"], stats["feedback"], stats["speech"], stats["meta"]
    L = [f"# Simulated-user run: {name}", "",
         "> **SIMULATED USERS.** Every conversation here was produced by `scripts/simulate_users.py` "
         "playing invented personas (`sim/personas.yml`) through written scenarios (`sim/scenarios/`). "
         "No real users took part. The numbers describe how the bot handles these test conversations, "
         "not how real patients would experience it.", "",
         f"- Model: `{m['model']}`",
         f"- Run {m['started']} to {m['finished']}, seed {m['seed']}; {m['scenarios']} scenarios from "
         f"{m['personas']} personas, {m['voice_scenarios']} of them spoken (voice share setting {m['voice_share']}).",
         f"- Scenario set fingerprint (SHA-256 of `sim/`): `{m['scenario_set_sha256'][:16]}…`; rerun the same "
         "set against a later model with `scripts/simulate_users.py --results-dir results/simulation/<model>`.",
         "- Metric values are rounded to 3 decimals here; `stats.json` has the full values. Counts are exact.",
         "", "## What the numbers mean", "",
         "- **Intent accuracy**: of the user messages that have a correct intent written down, how many the "
         "bot classified as that intent. Answers typed into a form (a name, a date, a feedback comment) have "
         "no intent; they are scored separately as form answers.",
         "- **Fallback rate**: how often the bot was too unsure and fell back to \"I didn't understand\" "
         "(`nlu_fallback`), out of the messages with a ground-truth intent.",
         "- **Entity span precision / recall / F1**: an entity counts as right only if the bot marked exactly "
         "the same words as the ground truth (ignoring capital letters and outer punctuation), with the same "
         "entity type. Precision = how many of the bot's entities were right; recall = how many of the real "
         "entities it found; F1 combines both. The looser *overlap* score also accepts a span that only "
         "partly covers the right words (for example \"knees\" for \"knees have been aching\"). Canonical "
         "values (\"bukhar\" -> fever) are stored in `turns.jsonl` for a later synonym evaluation but not scored here.",
         "- **Form answer accuracy**: when the bot asked for something in a form (name, date, time, feedback "
         "comment), did it fill that slot with the right value. A planned answer sent while the bot was not "
         "asking (because an earlier message was misunderstood) is counted separately and not scored.",
         "- **Goal success**: whether the simulated user got what they came for (a booking with the right "
         "doctor and name, the right appointment shown or cancelled, the right specialty list, the slots of "
         "the right doctor, sensible small-talk replies).",
         "- **Text vs voice**: voice turns were spoken with Piper and transcribed with faster-whisper through "
         "the speech service, so they include speech-recognition mistakes.",
         "", "## Language understanding", "",
         "| | All | Text | Voice |", "|---|---:|---:|---:|"]

    def row(label, key, fmt=f3):
        L.append(f"| {label} | {fmt(a[key])} | {fmt(tx[key])} | {fmt(vo[key])} |")

    def frac(ok, n):
        return f"| {{}} | {a[ok]} / {a[n]} | {tx[ok]} / {tx[n]} | {vo[ok]} / {vo[n]} |"
    row("User turns sent", "user_turns", str)
    row("Turns with a ground-truth intent", "intent_turns", str)
    row("Intent accuracy", "intent_accuracy")
    row("Fallback rate", "fallback_rate")
    row("Entity span precision", "entity_span_precision")
    row("Entity span recall", "entity_span_recall")
    row("Entity span F1", "entity_span_f1")
    row("Entity overlap F1 (looser)", "entity_overlap_f1")
    L.append(frac("entity_turns_exact", "entity_turns").format("Turns where all entity spans were exactly right"))
    L.append(frac("small_talk_replies_ok", "small_talk_turns").format("Small-talk turns answered sensibly"))
    L += ["", "### Per intent (correct / turns, accuracy)", "", "| Intent | All | Text | Voice |", "|---|---:|---:|---:|"]

    def cell(block, intent):
        v = block["per_intent"].get(intent)
        return "-" if not v else f"{v['correct']} / {v['turns']} ({f3(v['accuracy'])})"
    for intent in a["per_intent"]:
        L.append(f"| {intent} | {cell(a, intent)} | {cell(tx, intent)} | {cell(vo, intent)} |")
    L += ["", "### Most common mix-ups (ground truth -> bot's guess, count)", ""]
    L += [f"- `{pair}`: {n}" for pair, n in a["top_confusions"]]
    L += ["", "## Form answers", "",
          "| | All | Text | Voice |", "|---|---:|---:|---:|"]
    row("Form answers given when the bot asked", "form_answer_turns", str)
    row("Planned form answers sent although the bot was not asking (not scored)",
        "form_answers_sent_when_not_asked", str)
    L.append(frac("form_answers_filled", "form_answer_turns").format("Slot filled at all"))
    L.append(frac("form_answers_correct", "form_answer_turns").format("Slot filled with the right value"))
    row("Form answer accuracy", "form_answer_accuracy")
    for slot, v in a["form_answers_per_slot"].items():
        t = tx["form_answers_per_slot"].get(slot, {"correct": 0, "turns": 0})
        w = vo["form_answers_per_slot"].get(slot, {"correct": 0, "turns": 0})
        L.append(f"| `{slot}` right value | {v['correct']} / {v['turns']} | {t['correct']} / {t['turns']} | "
                 f"{w['correct']} / {w['turns']} |")
    L += ["", "## Goals", "", "| | All scenarios | Text scenarios | Voice scenarios |", "|---|---:|---:|---:|"]
    ga, gt_, gv = g["all"], g["text_scenarios"], g["voice_scenarios"]
    L.append(f"| Goal reached | {ga['goal_success']} / {ga['scenarios']} ({f3(ga['goal_success_rate'])}) | "
             f"{gt_['goal_success']} / {gt_['scenarios']} ({f3(gt_['goal_success_rate'])}) | "
             f"{gv['goal_success']} / {gv['scenarios']} ({f3(gv['goal_success_rate'])}) |")
    for goal, v in ga["by_goal"].items():
        t = gt_["by_goal"].get(goal, {"success": 0, "scenarios": 0})
        w = gv["by_goal"].get(goal, {"success": 0, "scenarios": 0})
        L.append(f"| {goal} | {v['success']} / {v['scenarios']} | {t['success']} / {t['scenarios']} | "
                 f"{w['success']} / {w['scenarios']} |")
    L += ["", "## Feedback buttons (pressed automatically)", "",
          "The simulator pressed 👍 when the answer under the buttons was what the user wanted (checked "
          "against the scenario's goal and ground truth) and 👎 otherwise, then typed a short comment.", "",
          "| | All | Text scenarios | Voice scenarios |", "|---|---:|---:|---:|",
          f"| 👍 Helpful | {fb['all']['positive']} | {fb['text_scenarios']['positive']} | {fb['voice_scenarios']['positive']} |",
          f"| 👎 Not helpful | {fb['all']['negative']} | {fb['text_scenarios']['negative']} | {fb['voice_scenarios']['negative']} |",
          f"| Comments after 👎 | {fb['all']['comments']} | {fb['text_scenarios']['comments']} | {fb['voice_scenarios']['comments']} |",
          "", "## Known bot issues seen in this run", "",
          "Details, examples and categories: [`docs/KNOWN_ISSUES.md`](../../../docs/KNOWN_ISSUES.md). Counted "
          "automatically by the simulator's detectors; not fixed yet on purpose.", "",
          "| ID | Issue | Category | Severity | Times seen (text / voice) | Scenarios |",
          "|---|---|---|---|---:|---:|"]
    for k, v in stats["known_issues"].items():
        L.append(f"| {k} | {v['title']} | {v['category']} | {v['severity']} | "
                 f"{v['occurrences']} ({v['text']} / {v['voice']}) | {len(v['scenarios'])} |")
    L += ["", "## Speech", "",
          f"- Spoken turns: {sp['voiced_turns']}; average word error rate of the transcripts "
          f"(0 = perfect): {f3(sp['mean_word_error_rate'])}.",
          f"- Spoken turns where the speech service returned nothing (sent as typed text instead): "
          f"{sp['empty_transcripts_retyped']}."]
    if stats["scenarios_hit_turn_limit"]:
        L.append(f"- Scenarios stopped at the turn limit: {', '.join(stats['scenarios_hit_turn_limit'])}.")
    L += ["", "## Limits of this run", "",
          "- The users are simulated: their messages were written by the developer (personas and scenarios) "
          "and chosen by a seeded random generator. They do not show how often real patients use each "
          "phrasing, language or channel.",
          "- Spoken turns use one synthetic English voice (Piper) and the English speech model; Roman Urdu "
          "spoken this way is far harder to transcribe than it would be from a native speaker.",
          "- Ground truth was written by one person; some labels (for example whether \"skin\" is a "
          "specialty) are judgement calls, agreed with the project owner.",
          "- Weekday slots (\"Thursday 10:00am\") resolve to dates relative to the day of the run, so bot "
          "replies differ in their dates between runs.",
          "- Typed turns give the same results on every run with the same model. Spoken turns do not: speech "
          "synthesis and recognition produce slightly different transcripts each run, so voice numbers vary "
          "between runs of the same model; compare voice results across models with that in mind.", ""]
    path.write_text("\n".join(L), encoding="utf-8")


# ── main ──────────────────────────────────────────────────────────────────

def show_samples(scenarios, personas, voice_ids, n, seed):
    # Own random stream (not the voice-assignment one), spread over goals.
    rng = random.Random(f"{seed}-show")
    by_goal = defaultdict(list)
    for sc in rng.sample(scenarios, len(scenarios)):
        by_goal[sc["goal"]].append(sc)
    picked = []
    while len(picked) < min(n, len(scenarios)):
        for goal in sorted(by_goal):
            if by_goal[goal] and len(picked) < n:
                picked.append(by_goal[goal].pop())
    for sc in sorted(picked, key=lambda s: s["id"]):
        p = personas[sc["persona"]]
        print(f"=== {sc['id']}  persona={sc['persona']} ({p['style']})  goal={sc['goal']}  "
              f"{'VOICE' if sc['id'] in voice_ids else 'text'}")
        for key in ("target", "setup"):
            if sc.get(key):
                print(f"    {key}: {sc[key]}")
        for t in sc["turns"]:
            ents = ", ".join(f"{e['entity']}={e['span']!r}" + (f"->{e['canonical']}" if e.get("canonical") else "")
                             for e in t.get("entities") or [])
            when = f"[after bot asks: {t['when']}] " if t.get("when") else ""
            label = (f"form_answer {t['slot']}={t.get('value')}" if t.get("type") == "form_answer"
                     else f"intent={t.get('intent')}")
            print(f"    USER {when}{t['text']!r}\n         {label}  entities=[{ents}]")
        print()


def main():
    ap = argparse.ArgumentParser(description="Simulated users against the running bot.")
    ap.add_argument("--results-dir", help="output folder (default results/simulation/<model name>)")
    ap.add_argument("--rasa", default="http://localhost:5009")
    ap.add_argument("--actions", default="http://localhost:5056")
    ap.add_argument("--api", default="http://localhost:8001")
    ap.add_argument("--speech", default="http://127.0.0.1:5070")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--voice-share", type=float, default=VOICE_SHARE)
    ap.add_argument("--only", help="comma-separated scenario ids (for debugging)")
    ap.add_argument("--force", action="store_true", help="overwrite an existing results folder")
    ap.add_argument("--allow-used-db", action="store_true",
                    help="run even if the mock API already has bookings for the personas")
    ap.add_argument("--show", type=int, metavar="N", help="print N sample scenarios and exit")
    ap.add_argument("--check", action="store_true", help="validate personas/scenarios and exit")
    ap.add_argument("--rescore", metavar="DIR",
                    help="recompute stats.json, known_issues.json and SUMMARY.md from DIR/turns.jsonl (sends nothing)")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    personas, defaults, scenarios = load_all()
    if args.rescore:
        out = Path(args.rescore)
        turns = [json.loads(line) for line in (out / "turns.jsonl").open(encoding="utf-8")]
        summaries = json.loads((out / "scenarios_run.json").read_text(encoding="utf-8"))
        meta = json.loads((out / "stats.json").read_text(encoding="utf-8"))["meta"]
        issues = detect_issues(turns, {s["id"]: s for s in scenarios})
        stats = build_stats(turns, summaries, meta, issues)
        (out / "stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")
        (out / "known_issues.json").write_text(json.dumps(issues, indent=2, ensure_ascii=False), encoding="utf-8")
        write_summary(out / "SUMMARY.md", stats, out.name)
        print(f"Rescored {out}")
        return 0
    problems, counts = validate(personas, defaults, scenarios)
    voice_ids = voice_assignment(scenarios, args.seed, args.voice_share)
    scripted = sum(len(s["turns"]) for s in scenarios)
    forms = sum(t.get("type") == "form_answer" for s in scenarios for t in s["turns"])
    print(f"{len(personas)} personas, {len(scenarios)} scenarios, {scripted} scripted user turns "
          f"({scripted - forms} with an intent, {forms} form answers), {len(voice_ids)} voice scenarios.")
    print(f"Unlabelled non-form turns (scenarios + reply pools): {counts['unlabelled']}")
    if problems:
        print("Problems:\n  " + "\n  ".join(problems))
        return 1
    if args.check:
        return 0
    if args.show:
        show_samples(scenarios, personas, voice_ids, args.show, args.seed)
        return 0

    run_list = scenarios
    if args.only:
        wanted = set(args.only.split(","))
        run_list = [s for s in scenarios if s["id"] in wanted]
        if wanted - {s["id"] for s in run_list}:
            print(f"Unknown scenario ids: {sorted(wanted - {s['id'] for s in run_list})}")
            return 1

    services = [("Rasa (--enable-api)", f"{args.rasa}/status"), ("action server", f"{args.actions}/health"),
                ("mock API", f"{args.api}/health")]
    if any(s["id"] in voice_ids for s in run_list):
        services.append(("speech service", f"{args.speech}/health"))
    for label, url in services:
        try:
            requests.get(url, timeout=5).raise_for_status()
        except Exception as error:  # noqa: BLE001
            print(f"{label} not reachable at {url}: {error}")
            return 1
    model = requests.get(f"{args.rasa}/status", timeout=5).json().get("model_file") or "unknown-model"
    model_name = Path(model).name.replace(".tar.gz", "")

    used = [p["name"] for p in personas.values()
            if requests.get(f"{args.api}/appointments", params={"patient_name": p["name"]}, timeout=10)
            .json().get("appointments")]
    if used and not args.allow_used_db:
        print(f"The mock API already has bookings for {used}. Start it on a fresh HOSPITAL_DB_PATH "
              "(or pass --allow-used-db).")
        return 1

    out = Path(args.results_dir) if args.results_dir else ROOT / "results" / "simulation" / model_name
    if out.exists() and not args.force:
        print(f"{out} exists; use --force to overwrite.")
        return 1
    out.mkdir(parents=True, exist_ok=True)

    runner = Runner(args, personas, defaults, voice_ids)
    meta = {"label": "SIMULATED USERS", "started": datetime.now().isoformat(timespec="seconds"),
            "seed": args.seed, "voice_share": args.voice_share, "model": model_name,
            "scenario_set_sha256": scenario_set_hash(),
            "personas": len({s["persona"] for s in run_list}), "scenarios": len(run_list),
            "voice_scenarios": sum(s["id"] in voice_ids for s in run_list), "only": args.only}
    all_turns, summaries = [], []
    with (out / "turns.jsonl").open("w", encoding="utf-8") as fh:
        for sc in run_list:
            turns, summary = runner.run(sc, int(sc["id"].rsplit("_", 1)[1]))
            for t in turns:
                fh.write(json.dumps(t, ensure_ascii=False) + "\n")
            fh.flush()
            all_turns += turns
            summaries.append(summary)
            print(f"{sc['id']:<24} {'voice' if summary['voice'] else 'text '} turns={summary['user_turns']:>2} "
                  f"goal={'OK' if summary['goal_success'] else 'NO'}")
    meta["finished"] = datetime.now().isoformat(timespec="seconds")
    issues = detect_issues(all_turns, {s["id"]: s for s in scenarios})
    stats = build_stats(all_turns, summaries, meta, issues)
    (out / "stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "scenarios_run.json").write_text(json.dumps(summaries, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "known_issues.json").write_text(json.dumps(issues, indent=2, ensure_ascii=False), encoding="utf-8")
    write_summary(out / "SUMMARY.md", stats, out.name)
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
