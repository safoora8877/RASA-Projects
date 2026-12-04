"""Export simulated turns that need a human look into review/to_review.csv.

Selected rows (a row can match several reasons; it is written once):
  - intent turns where the predicted intent differs from the scripted ground truth
  - every nlu_fallback turn
  - every turn the simulated user rated with a thumbs-down (the rated turn,
    not the /feedback_negative button tap itself)
  - every form_answer turn whose slot was not filled with the expected value
  - a random 10% (fixed seed) of the remaining correctly predicted, typed or
    spoken (not button-tapped) intent turns, as a quality check of the labels

The CSV is UTF-8 with BOM so Excel opens it correctly. review/ is gitignored.
How to fill it in: docs/REVIEW_GUIDE.md.

Usage (from hospital_bot_voice_nlu_improvement/):
    rasa_env\\Scripts\\python.exe scripts\\export_for_review.py
    rasa_env\\Scripts\\python.exe scripts\\export_for_review.py --force   # overwrite an existing CSV
"""
import argparse
import csv
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TURNS = ROOT / "results" / "simulation" / "round_0_model" / "turns.jsonl"
DEFAULT_OUT = ROOT / "review" / "to_review.csv"
SEED = 42
SAMPLE_SHARE = 0.10

COLUMNS = [
    "id", "source", "scenario_id", "text", "original_text", "input_mode", "turn_type",
    "predicted_intent", "confidence", "predicted_entities",
    "ground_truth_intent", "ground_truth_spans", "ground_truth_canonical",
    "verdict", "correct_intent", "correct_entities",
]

REASONS = ["wrong_intent", "nlu_fallback", "thumbs_down", "form_slot_wrong", "random_check"]


def turn_id(t):
    return f"sim-{t['scenario']}-t{t['turn']}"


def fmt_pairs(pairs):
    return "; ".join(f"{name}={value}" for name, value in pairs)


def to_row(t):
    is_form = t["turn_type"] == "form_answer"
    if is_form:
        # For form answers the interesting part is the slot, not NLU entities.
        filled = t.get("form_filled_value")
        predicted_entities = fmt_pairs([(t["form_slot"], "" if filled is None else filled)])
        gt_spans = fmt_pairs([(t["form_slot"], t["form_expected"])])
        gt_canonical = ""
    else:
        predicted_entities = fmt_pairs((e["entity"], e["value"]) for e in t["pred_entities"])
        gt_spans = fmt_pairs((e["entity"], e["span"]) for e in t["gt_entities"])
        gt_canonical = fmt_pairs((e["entity"], e["canonical"])
                                 for e in t["gt_entities"] if e.get("canonical"))
    return {
        "id": turn_id(t),
        "source": "simulated",
        "scenario_id": t["scenario"],
        "text": t["text_sent"],
        "original_text": t["original_text"] or "",
        "input_mode": t["input_mode"],
        "turn_type": t["turn_type"],
        "predicted_intent": t["pred_intent"] or "",
        "confidence": "" if t["pred_confidence"] is None else t["pred_confidence"],
        "predicted_entities": predicted_entities,
        "ground_truth_intent": t["gt_intent"] or "",
        "ground_truth_spans": gt_spans,
        "ground_truth_canonical": gt_canonical,
        "verdict": "",
        "correct_intent": "",
        "correct_entities": "",
    }


def select(turns, seed, share):
    reasons = {}

    def mark(t, reason):
        reasons.setdefault(turn_id(t), []).append(reason)

    for t in turns:
        if t["turn_type"] == "feedback_tap":
            continue  # the button tap itself carries no text to review
        if t["turn_type"] == "intent" and t["intent_correct"] is False:
            mark(t, "wrong_intent")
        if t["pred_intent"] == "nlu_fallback":
            mark(t, "nlu_fallback")
        if t.get("feedback") == "negative":
            mark(t, "thumbs_down")
        if t["turn_type"] == "form_answer" and t.get("form_correct") is False:
            mark(t, "form_slot_wrong")

    pool = [t for t in turns
            if t["turn_type"] == "intent" and t["intent_correct"] is True
            and not t["tap"] and turn_id(t) not in reasons]
    n_sample = round(len(pool) * share)
    for t in random.Random(seed).sample(pool, n_sample):
        mark(t, "random_check")
    return reasons, len(pool), n_sample


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--turns", type=Path, default=DEFAULT_TURNS)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--share", type=float, default=SAMPLE_SHARE,
                    help="share of correctly predicted turns to sample (default 0.10)")
    ap.add_argument("--force", action="store_true", help="overwrite an existing CSV (loses review work)")
    args = ap.parse_args()

    if args.out.exists() and not args.force:
        sys.exit(f"{args.out} already exists (it may hold review work). Use --force to overwrite.")

    turns = [json.loads(line) for line in args.turns.open(encoding="utf-8") if line.strip()]
    ids = [turn_id(t) for t in turns]
    dupes = [i for i, c in Counter(ids).items() if c > 1]
    if dupes:
        sys.exit(f"duplicate turn ids: {dupes[:5]}")

    reasons, pool_size, n_sample = select(turns, args.seed, args.share)
    selected = [t for t in turns if turn_id(t) in reasons]  # keeps conversation order

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for t in selected:
            w.writerow(to_row(t))

    per_reason = Counter(r for rs in reasons.values() for r in rs)
    print(f"Wrote {len(selected)} rows to {args.out}")
    print(f"  source: simulated {len(selected)}")
    print("  by reason (a row can have several reasons):")
    for r in REASONS:
        print(f"    {r:16s} {per_reason[r]}")
    print(f"    (random_check: {n_sample} of {pool_size} correctly predicted, non-tap intent turns, seed {args.seed})")
    print("  by turn type: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter(t['turn_type'] for t in selected).items())))
    print("  by input mode: " + ", ".join(f"{k} {v}" for k, v in sorted(Counter(t['input_mode'] for t in selected).items())))
    multi = sum(len(rs) > 1 for rs in reasons.values())
    print(f"  rows with more than one reason: {multi}")
    vt = [t for t in selected if t["input_mode"] == "voice" and t["turn_type"] == "intent"]
    miss = sum(1 for t in vt for e in t["gt_entities"]
               if e["span"].lower() not in (t["text_sent"] or "").lower())
    print(f"  voice intent rows: {len(vt)}; ground-truth spans not found in their transcript: {miss}")


if __name__ == "__main__":
    main()
