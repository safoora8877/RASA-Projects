"""Turn the reviewed simulated turns into training and test data.

Uses ALL simulated intent turns (form answers and button taps are never NLU
data). Verdicts come from review/to_review_filled.csv; turns that are not in
that file get the same rules from scripts/fill_review.py.

  data/nlu_simulated.yml   training (text and voice transcripts)
  eval/sim_test.yml        test, typed turns
  eval/voice_test.yml      test, Whisper transcripts; test_only turns are
                           flagged with the metadata asr_garbled
  eval/CHANGELOG.md        what was imported

The split is by scenario (one conversation is never in both train and test),
70/30, seed 42. Scenarios with test_only turns always go to the test side; the
remaining test scenarios are drawn from the typed ones.

Sentences already in data/ or eval/test_nlu.yml are left out. A sentence in
both splits stays in the test set only.

Usage (from hospital_bot_voice_nlu_improvement/):
    rasa_env\\Scripts\\python.exe scripts\\import_reviewed.py --dry-run
    rasa_env\\Scripts\\python.exe scripts\\import_reviewed.py [--force]
"""
import argparse
import csv
import datetime
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from evaluate import DATA_DIR, EVAL_DIR, ROOT, TEST_SET, nlu_examples, normalise  # noqa: E402
from export_for_review import DEFAULT_TURNS, to_row, turn_id  # noqa: E402
from fill_review import OUT as REVIEWED, judge, parse_pairs  # noqa: E402

TRAIN_OUT = DATA_DIR / "nlu_simulated.yml"
SIM_TEST = EVAL_DIR / "sim_test.yml"
VOICE_TEST = EVAL_DIR / "voice_test.yml"
CHANGELOG = EVAL_DIR / "CHANGELOG.md"
CHANGELOG_HEADING = "## round_1: simulated-user data"
SEED = 42
TEST_SHARE = 0.30
GARBLED = "asr_garbled"


def annotate(text, entities):
    """Mark the exact entity spans in the text in Rasa's [span](entity) form."""
    found = []
    for name, span in entities:
        if name == "specialization":
            name = "specialty"
        for m in re.finditer(r"(?<!\w)" + re.escape(span) + r"(?!\w)", text, re.IGNORECASE):
            if all(m.end() <= s or m.start() >= e for s, e, _ in found):
                found.append((m.start(), m.end(), name))
                break
        else:
            sys.exit(f"entity {name}={span!r} not found in {text!r}")
    for start, end, name in sorted(found, reverse=True):
        text = f"{text[:start]}[{text[start:end]}]({name}){text[end:]}"
    return text


def load_items():
    turns = [json.loads(line) for line in DEFAULT_TURNS.open(encoding="utf-8") if line.strip()]
    with REVIEWED.open(encoding="utf-8-sig", newline="") as f:
        reviewed = {r["id"]: r for r in csv.DictReader(f)}
    items, log = [], Counter()
    for t in turns:
        if t["turn_type"] != "intent":
            log["not NLU data (form answers, feedback taps)"] += 1
            continue
        if t["tap"]:
            log["not NLU data (button taps)"] += 1
            continue
        row = reviewed.get(turn_id(t))
        if row is None:
            row = to_row(t)
            row["verdict"], row["correct_entities"], _ = judge(row)
        verdict = row["verdict"] or "ok"
        log[f"verdict {verdict}"] += 1
        if verdict == "skip":
            continue
        entities = row["correct_entities"].strip() or row["ground_truth_spans"]
        entities = [] if entities == "none" else parse_pairs(entities)
        items.append({
            "scenario": t["scenario"], "voice": t["input_mode"] == "voice",
            "voice_scenario": t["voice_scenario"], "garbled": verdict == "test_only",
            "intent": row["correct_intent"].strip() or row["ground_truth_intent"],
            "text": annotate(t["text_sent"], entities), "key": normalise(t["text_sent"]),
        })
    return items, log, {t["scenario"]: t["voice_scenario"] for t in turns}


def split(items, scenarios):
    pinned = {i["scenario"] for i in items if i["garbled"]}
    n_test = round(len(scenarios) * TEST_SHARE)
    pool = sorted(s for s, voice in scenarios.items() if not voice and s not in pinned)
    return pinned | set(random.Random(SEED).sample(pool, n_test - len(pinned))), pinned


def dedupe(items, taken, label, log):
    kept, seen = [], set()
    for i in items:
        for name, keys in taken:
            if i["key"] in keys:
                log[f"{label}: removed, already in {name}"] += 1
                break
        else:
            if i["key"] in seen:
                log[f"{label}: removed, duplicate within the set"] += 1
                continue
            seen.add(i["key"])
            kept.append(i)
    return kept


def to_yaml(items, header):
    lines = [f"# {h}" for h in header] + ["", 'version: "3.1"', "", "nlu:"]
    groups = defaultdict(list)
    for i in items:
        groups[(i["garbled"], i["intent"])].append(i["text"])
    for (garbled, intent), texts in sorted(groups.items()):
        lines.append(f"  - intent: {intent}")
        if garbled:
            lines += ["    metadata:", f"      {GARBLED}: true"]
        lines.append("    examples: |")
        lines += [f"      - {text}" for text in texts] + [""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="show the counts, write nothing")
    ap.add_argument("--force", action="store_true", help="overwrite files from an earlier import")
    args = ap.parse_args()

    existing = [p for p in (TRAIN_OUT, SIM_TEST, VOICE_TEST) if p.exists()]
    if existing and not (args.force or args.dry_run):
        sys.exit(f"already imported: {[p.name for p in existing]}. Use --force to overwrite.")

    items, log, scenarios = load_items()
    test_scenarios, pinned = split(items, scenarios)

    data_keys = {normalise(text) for p in DATA_DIR.rglob("*.yml") if p != TRAIN_OUT
                 for _, text in nlu_examples(p)}
    test_keys = {normalise(text) for _, text in nlu_examples(TEST_SET)}
    original = [("data/", data_keys), ("eval/test_nlu.yml", test_keys)]

    test = [i for i in items if i["scenario"] in test_scenarios]
    sim = dedupe([i for i in test if not i["voice"]], original, "sim_test", log)
    voice = dedupe([i for i in test if i["voice"]], original, "voice_test", log)
    train = dedupe([i for i in items if i["scenario"] not in test_scenarios],
                   original + [("the new test sets", {i["key"] for i in sim + voice})], "train", log)

    labels = defaultdict(set)
    for i in train + sim + voice:
        labels[i["key"]].add(i["intent"])
    conflicts = {k: sorted(v) for k, v in labels.items() if len(v) > 1}

    sets = {"data/nlu_simulated.yml": train, "eval/sim_test.yml": sim, "eval/voice_test.yml": voice}
    report = [f"- Scenarios: {len(scenarios) - len(test_scenarios)} train, {len(test_scenarios)} test "
              f"({len(pinned)} of them because they contain `test_only` turns), seed {SEED}."]
    report += [f"- `{name}`: {len(v)} examples ({sum(i['voice'] for i in v)} from voice)"
               + (f", {sum(i['garbled'] for i in v)} flagged `{GARBLED}`" if name.endswith("voice_test.yml") else "")
               + "." for name, v in sets.items()]
    report += [f"- {k}: {v}" for k, v in sorted(log.items())]
    intents = sorted({i["intent"] for v in sets.values() for i in v})
    counts = {name: Counter(i["intent"] for i in v) for name, v in sets.items()}
    report += ["", "| Intent | " + " | ".join(sets) + " |", "|---|" + "---:|" * len(sets)]
    report += [f"| {n} | " + " | ".join(str(counts[s][n]) for s in sets) + " |" for n in intents]
    print("\n".join(report))
    print("\nsame sentence, different intents:", conflicts or "none")

    if args.dry_run:
        print("\nDry run: nothing written.")
        return

    source = "SIMULATED users (results/simulation/round_0_model), made by scripts/import_reviewed.py."
    TRAIN_OUT.write_text(to_yaml(train, ["Training data from " + source]), encoding="utf-8")
    SIM_TEST.write_text(to_yaml(sim, ["Test set, typed turns from " + source,
                                      "Never train on this file."]), encoding="utf-8")
    VOICE_TEST.write_text(to_yaml(voice, ["Test set, spoken turns (Whisper transcripts) from " + source,
                                          f"{GARBLED}: unrecognisable transcript or misheard doctor's name.",
                                          "Never train on this file."]), encoding="utf-8")
    changelog = CHANGELOG.read_text(encoding="utf-8").split(CHANGELOG_HEADING)[0].rstrip()
    CHANGELOG.write_text(
        f"{changelog}\n\n{CHANGELOG_HEADING}\n\n"
        f"{datetime.date.today().isoformat()}, `scripts/import_reviewed.py`. `eval/test_nlu.yml` was not changed.\n\n"
        + "\n".join(report) + "\n\nTest scenarios: " + ", ".join(f"`{s}`" for s in sorted(test_scenarios)) + "\n",
        encoding="utf-8")
    print("\nWrote", ", ".join(sets), "and eval/CHANGELOG.md")


if __name__ == "__main__":
    main()
