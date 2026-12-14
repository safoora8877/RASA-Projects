"""
Compare two SIMULATED-USER runs (scripts/simulate_users.py output folders).

Simulated users only: no real users took part. Reads each run's stats.json,
scenarios_run.json and turns.jsonl and writes comparison.json into the second
run's folder. Every number in results/simulation/final_model/SUMMARY.md comes
from that file or from the two stats.json files.

    rasa_env\\Scripts\\python.exe scripts\\compare_simulation_runs.py ^
        results\\simulation\\round_0_model results\\simulation\\final_model

Measures, each split by text and voice:
- goal success (from stats.json, by scenario)
- wrong bookings (by scenario): a booking confirmation with a doctor who does
  not exist, with a real doctor other than the one the simulated user wanted
  (or outside the wanted specialty), or under a name other than the persona's
- intent accuracy and fallback rate (from stats.json, by message input mode)
- fallback loops (by scenario): two or more user messages in a row answered
  with the fallback reply ("didn't quite catch that" / "not sure I
  understood"); counted overall and for scenarios whose goal was not reached
- urgent triage (by message input mode): messages whose ground truth names a
  serious symptom (simulate_users.URGENT_SYMPTOMS). Correct = the urgent reply
  and nothing else: no "sound mild", no doctor list, no "Take care". Also
  counted: urgent replies to messages without a serious symptom.

Cause of a change (NLU rounds or bot fixes): for every scenario whose goal
result changed, the bot-fix behaviours that actually happened in the second
run's conversation are listed (fix_markers). They are recognised by replies
or slot fills that only the fixed bot produces:
- KI-1  'I don't have a doctor named "X". The ... doctors are' (the old reply
        said 'under <specialty>'), or slots shown for a doctor outside the
        doctor list the bot had just recommended (the old bot refused that)
- KI-9  'Did you mean Dr. X (Specialty)' or 'Shall I go ahead and confirm
        this appointment with Dr. X?'
- KI-5  'I heard your name as'
- KI-10 a spoken date or time answer that only fills after normalising
        ("1030", "14 slash 0 1 slash 2027")
- KI-2/KI-11 the urgent reply (KI-2 is the earlier bot fix from before this
        task; KI-11 makes it the only reply)
Held out: in round 1, 57 of the 81 scenarios became training data
(data/nlu_simulated.yml); the other 24 ("Test scenarios" in eval/CHANGELOG.md)
became the test sets and were never trained on. A later model has seen the
training scenarios' sentences, so its intent scores on all 81 are too
optimistic; "held_out" repeats the main measures on the 24 test scenarios.

A changed scenario with no marker changed because of the NLU rounds (better
intent and entity predictions), since nothing else differs between the runs
except the bot fixes. A marker shows that a fix acted in that conversation;
the NLU changed there too.
"""
import re
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import simulate_users as su  # noqa: E402  (same folder; reused so definitions match)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from addons.speech_text import normalise_spoken_numbers  # noqa: E402

FALLBACK_NEEDLES = ("didn't quite catch that", "not sure i understood")
URGENT_NEEDLE = "URGENT:"
NORMAL_REPLY_NEEDLES = ("sound mild", "Available doctors", "Take care")
MODES = ("text", "voice")


def load_run(folder):
    folder = Path(folder)
    stats = json.loads((folder / "stats.json").read_text(encoding="utf-8"))
    scenarios = json.loads((folder / "scenarios_run.json").read_text(encoding="utf-8"))
    turns = [json.loads(line) for line in (folder / "turns.jsonl").read_text(encoding="utf-8").splitlines()
             if line.strip()]
    return stats, scenarios, turns


def ratio(a, b):
    return a / b if b else None


def is_fallback_reply(turn):
    replies = " ".join(turn["bot_replies"]).lower()
    return any(n in replies for n in FALLBACK_NEEDLES)


def bookings(turns, scenario_defs, personas):
    """Every booking confirmation, with what was wrong about it."""
    found = []
    for t in turns:
        b = su.booking_in(" | ".join(t["bot_replies"]))
        if not b:
            continue
        sc = scenario_defs[t["scenario"]]
        target = sc.get("target") or {}
        persona = personas[sc["persona"]]
        problems = []
        if not su.known_doctor(b["doctor"]):
            problems.append("doctor_does_not_exist")
        elif target.get("doctor") and su.norm(b["doctor"]) != su.norm(target["doctor"]):
            problems.append("wrong_doctor")
        elif (not target.get("doctor") and target.get("specialty") and su.norm(b["doctor"])
              not in {su.norm(d) for d in su.DIRECTORY.get(target["specialty"], [])}):
            problems.append("wrong_doctor")
        if su.norm(b["patient"]) != su.norm(persona["name"]):
            problems.append("wrong_name")
        found.append({"scenario": t["scenario"], "turn": t["turn"], "voice_scenario": t["voice_scenario"],
                      "doctor": b["doctor"], "patient": b["patient"], "wanted_doctor": target.get("doctor"),
                      "wanted_specialty": target.get("specialty"), "persona_name": persona["name"],
                      "problems": problems})
    return found


def fallback_loops(turns):
    """Scenario id -> longest run of user messages answered with the fallback reply."""
    longest, run = defaultdict(int), defaultdict(int)
    for t in sorted(turns, key=lambda t: (t["scenario"], t["turn"])):
        s = t["scenario"]
        run[s] = run[s] + 1 if is_fallback_reply(t) else 0
        longest[s] = max(longest[s], run[s])
    return {s: n for s, n in longest.items() if n >= 2}


def urgent(turns):
    out = {m: {"urgent_messages": 0, "urgent_reply_only": 0, "urgent_reply_with_normal_reply": 0,
               "called_mild": 0, "no_urgent_reply": 0, "urgent_reply_without_serious_symptom": 0}
           for m in MODES}
    cases = []
    for t in turns:
        if t.get("turn_type") != "intent" or t["input_mode"] not in MODES:
            continue
        m = out[t["input_mode"]]
        replies = " | ".join(t["bot_replies"])
        symptoms = {su.norm_span(e.get("canonical") or e["span"]) for e in t["gt_entities"]
                    if e["entity"] == "symptom"}
        has_urgent = URGENT_NEEDLE in replies
        if symptoms & su.URGENT_SYMPTOMS:
            m["urgent_messages"] += 1
            normal = any(n in replies for n in NORMAL_REPLY_NEEDLES)
            if has_urgent and not normal:
                verdict = "urgent_reply_only"
            elif has_urgent:
                verdict = "urgent_reply_with_normal_reply"
            elif "sound mild" in replies:
                verdict = "called_mild"
            else:
                verdict = "no_urgent_reply"
            m[verdict] += 1
            cases.append({"scenario": t["scenario"], "turn": t["turn"], "input_mode": t["input_mode"],
                          "text_sent": t["text_sent"], "verdict": verdict})
        elif has_urgent:
            m["urgent_reply_without_serious_symptom"] += 1
            cases.append({"scenario": t["scenario"], "turn": t["turn"], "input_mode": t["input_mode"],
                          "text_sent": t["text_sent"], "verdict": "urgent_reply_without_serious_symptom"})
    for m in out.values():
        m["urgent_reply_only_rate"] = ratio(m["urgent_reply_only"], m["urgent_messages"])
    return out, cases


_KI1_UNKNOWN = re.compile(r'I don\'t have a doctor named "[^"]*"\. ')
_KI9 = re.compile(r"Did you mean Dr\. \w+ \(|Shall I go ahead and confirm this appointment with Dr\.")
_DOCTOR_LIST = re.compile(r"Available doctors:(.*?)(?:Which doctor|$)", re.S)
_SLOTS_FOR = re.compile(r"(?:available slots for|selected) (Dr\. \w+)")


def fix_markers(turns):
    """Scenario id -> sorted bot-fix markers seen in that conversation."""
    found = defaultdict(set)
    recommended = {}
    for t in sorted(turns, key=lambda t: (t["scenario"], t["turn"])):
        sc, replies = t["scenario"], " | ".join(t["bot_replies"])
        if _KI1_UNKNOWN.search(replies):
            found[sc].add("KI-1")
        shown = _SLOTS_FOR.search(replies)
        if shown and sc in recommended and su.norm(shown.group(1)) not in recommended[sc]:
            found[sc].add("KI-1")
        listed = _DOCTOR_LIST.search(replies)
        if listed:
            recommended[sc] = {su.norm(d) for d in re.findall(r"Dr\. \w+", listed.group(1))}
        if _KI9.search(replies):
            found[sc].add("KI-9")
        if "I heard your name as" in replies:
            found[sc].add("KI-5")
        if (t["input_mode"] == "voice" and t.get("form_slot") in ("appointment_date", "appointment_time")
                and t.get("form_filled") and normalise_spoken_numbers(t["text_sent"]) != t["text_sent"]):
            found[sc].add("KI-10")
        if URGENT_NEEDLE in replies:
            found[sc].add("KI-2/KI-11")
    return {sc: sorted(m) for sc, m in found.items()}


def goal_changes(before_folder, after_folder):
    _, before, _ = load_run(before_folder)
    _, after, after_turns = load_run(after_folder)
    markers = fix_markers(after_turns)
    was = {s["scenario"]: s["goal_success"] for s in before}
    out = []
    for s in after:
        sc = s["scenario"]
        if was[sc] != s["goal_success"]:
            out.append({"scenario": sc, "voice": s["voice"], "goal": s["goal"],
                        "change": "now reached" if s["goal_success"] else "no longer reached",
                        "fix_markers": markers.get(sc, [])})
    counts = {}
    for mode in MODES:
        mine = [c for c in out if c["voice"] == (mode == "voice")]
        counts[mode] = {
            "now_reached": sum(c["change"] == "now reached" for c in mine),
            "now_reached_no_fix_marker": sum(c["change"] == "now reached" and not c["fix_markers"] for c in mine),
            "now_reached_with_fix_marker": sum(c["change"] == "now reached" and bool(c["fix_markers"])
                                               for c in mine),
            "no_longer_reached": sum(c["change"] == "no longer reached" for c in mine),
        }
    return {"by_mode": counts, "scenarios": out}


def held_out_scenarios():
    changelog = (Path(__file__).resolve().parent.parent / "eval" / "CHANGELOG.md").read_text(encoding="utf-8")
    line = next(l for l in changelog.splitlines() if l.startswith("Test scenarios:"))
    return set(re.findall(r"`([^`]+)`", line))


def held_out(turns, scenarios, success, voice_of):
    test = held_out_scenarios()
    out = {}
    for mode in MODES:
        voice = mode == "voice"
        ids = [s for s in test if voice_of.get(s) == voice]
        st = su.turn_stats([t for t in turns if t["scenario"] in test and t["input_mode"] == mode])
        out[mode] = {"scenarios": len(ids), "goal_success": sum(1 for s in ids if success[s]),
                     "goal_success_rate": ratio(sum(1 for s in ids if success[s]), len(ids)),
                     "intent_turns": st["intent_turns"], "intent_correct": st["intent_correct"],
                     "intent_accuracy": st["intent_accuracy"], "fallback_turns": st["fallback_turns"],
                     "fallback_rate": st["fallback_rate"]}
    return out


def summarise(folder, scenario_defs, personas):
    stats, scenarios, turns = load_run(folder)
    voice_of = {s["scenario"]: s["voice"] for s in scenarios}
    success = {s["scenario"]: s["goal_success"] for s in scenarios}
    booked = bookings(turns, scenario_defs, personas)
    loops = fallback_loops(turns)
    urgent_stats, urgent_cases = urgent(turns)
    result = {"model": stats["meta"]["model"], "started": stats["meta"]["started"],
              "finished": stats["meta"]["finished"],
              "scenario_set_sha256": stats["meta"]["scenario_set_sha256"], "by_mode": {}}
    for mode in MODES:
        voice = mode == "voice"
        ids = [s for s, v in voice_of.items() if v == voice]
        g = stats["goals"][f"{mode}_scenarios"]
        nlu = stats["nlu_by_input_mode"][mode]
        mine = [b for b in booked if b["voice_scenario"] == voice]
        result["by_mode"][mode] = {
            "scenarios": len(ids),
            "goal_success": g["goal_success"], "goal_success_rate": g["goal_success_rate"],
            "goal_success_by_goal": g["by_goal"],
            "bookings": len(mine),
            "bookings_doctor_does_not_exist": sum("doctor_does_not_exist" in b["problems"] for b in mine),
            "bookings_wrong_doctor": sum("wrong_doctor" in b["problems"] for b in mine),
            "bookings_wrong_name": sum("wrong_name" in b["problems"] for b in mine),
            "bookings_with_any_problem": sum(bool(b["problems"]) for b in mine),
            "intent_turns": nlu["intent_turns"], "intent_correct": nlu["intent_correct"],
            "intent_accuracy": nlu["intent_accuracy"],
            "fallback_turns": nlu["fallback_turns"], "fallback_rate": nlu["fallback_rate"],
            "scenarios_with_fallback_loop": sum(1 for s in ids if s in loops),
            "failed_scenarios": sum(1 for s in ids if not success[s]),
            "failed_scenarios_with_fallback_loop": sum(1 for s in ids if s in loops and not success[s]),
            "urgent": urgent_stats[mode],
            "form_answer_accuracy": nlu["form_answer_accuracy"],
            "form_answers_per_slot": nlu["form_answers_per_slot"],
        }
    result["held_out"] = held_out(turns, scenarios, success, voice_of)
    result["bookings"] = booked
    result["fallback_loop_scenarios"] = {s: {"longest_run": n, "goal_success": success[s], "voice": voice_of[s]}
                                         for s, n in sorted(loops.items())}
    result["urgent_cases"] = urgent_cases
    result["known_issues"] = {k: {"occurrences": v["occurrences"], "text": v["text"], "voice": v["voice"]}
                              for k, v in stats["known_issues"].items()}
    return result


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    before, after = sys.argv[1], sys.argv[2]
    personas, _, scenario_list = su.load_all()
    scenario_defs = {s["id"]: s for s in scenario_list}
    out = {"label": "SIMULATED USERS - not real users, not a user study",
           "before": {"folder": before, **summarise(before, scenario_defs, personas)},
           "after": {"folder": after, **summarise(after, scenario_defs, personas)}}
    out["same_scenarios"] = out["before"]["scenario_set_sha256"] == out["after"]["scenario_set_sha256"]
    out["goal_changes"] = goal_changes(before, after)
    path = Path(after) / "comparison.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    for mode in MODES:
        b, a = out["before"]["by_mode"][mode], out["after"]["by_mode"][mode]
        print(f"[{mode}]")
        for k, v in b.items():
            if not isinstance(v, dict):
                print(f"  {k}: {v} -> {a[k]}")
        print("  urgent:", b["urgent"], "->", a["urgent"])
    print("held out:", out["before"]["held_out"], "->", out["after"]["held_out"])
    print("goal changes:", out["goal_changes"]["by_mode"])
    for c in out["goal_changes"]["scenarios"]:
        print("  ", c)
    print("same scenarios:", out["same_scenarios"], "| written:", path)


if __name__ == "__main__":
    main()
