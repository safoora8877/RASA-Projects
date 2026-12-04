"""Fill the verdict columns of review/to_review.csv from explicit rules.

Reads review/to_review.csv (never changed) and writes
  review/to_review_filled.csv           the rows with verdicts (gitignored)
  review/REVIEW_LOG.md                  rules, counts, row lists (gitignored)
  results/round_1/review_summary.md     rules and counts without message text

Rules, first match wins:
  form_answer  verdict ok, never NLU data
  test_only    unrecognisable voice transcript (TEST_ONLY lists), or a doctor's
               name misheard as another name
  skip         intent ambiguous even for a human (SKIP list)
  fix          entity corrected (FIXES), or a ground-truth span that is missing
               from the text (dropped) or written differently (text's spelling)
  ok           everything else

Usage (from hospital_bot_voice_nlu_improvement/):
    rasa_env\\Scripts\\python.exe scripts\\fill_review.py
    rasa_env\\Scripts\\python.exe scripts\\fill_review.py --force   # overwrites manual changes
"""
import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "review" / "to_review.csv"
OUT = ROOT / "review" / "to_review_filled.csv"
LOG = ROOT / "review" / "REVIEW_LOG.md"
SUMMARY = ROOT / "results" / "round_1" / "review_summary.md"

TEST_ONLY = """
bilal_urdu_1-t2 bilal_urdu_1-t3 bilal_urdu_3-t1 bilal_urdu_3-t4 bilal_urdu_4-t1 hamza_mix_3-t2
kiran_urdu_typos_2-t2 kiran_urdu_typos_2-t3 kiran_urdu_typos_2-t5 tariq_elderly_urdu_1-t2
tariq_elderly_urdu_1-t3 tariq_elderly_urdu_1-t4 tariq_elderly_urdu_1-t7 tariq_elderly_urdu_1-t8
tariq_elderly_urdu_1-t11 tariq_elderly_urdu_4-t1 raza_skeptic_4-t2 ali_student_4-t3
maryam_caregiver_2-t3
""".split()

# Voice turns that are not in to_review.csv; scripts/import_reviewed.py uses them.
TEST_ONLY_OUTSIDE_CSV = """
bilal_urdu_1-t1 kiran_urdu_typos_2-t1 tariq_elderly_urdu_1-t5 tariq_elderly_urdu_1-t6
tariq_elderly_urdu_1-t9 tariq_elderly_urdu_1-t12 tariq_elderly_urdu_1-t13
""".split()

SKIP = {
    "ayesha_returning_2-t3": "Ambiguous: thank_you or goodbye.",
    "danish_precise_3-t2": "Ambiguous: no clear intent.",
    "imran_impatient_2-t3": "Ambiguous: no clear intent.",
    "imran_impatient_4-t4": "Ambiguous: no clear intent.",
    "zainab_changer_4-t7": "Ambiguous: confirm or thank_you.",
}

FIXES = {"mehwish_parent_2-t1": "symptom=red rash"}

# Label kept, but another label would also be defensible.
UNSURE = {
    "ayesha_elderly_4-t2": "thank_you or goodbye",
    "hira_rambler_2-t2": "goodbye, or a postponed booking",
    "maryam_caregiver_4-t2": "goodbye, or a postponed booking",
    "mehwish_parent_4-t2": "goodbye, or a postponed booking",
    "omar_terse_3-t2": "confirm or thank_you; the bot had asked nothing to confirm",
    "hamza_mix_1-t3": "select_doctor or ask_available_slots",
    "usman_confused_2-t1": "find_doctor or book_appointment",
    "maryam_caregiver_1-t1": "describe_symptoms or book_appointment (mehwish_parent_2-t1 is similar but book_appointment)",
    "zainab_changer_1-t1": "describe_symptoms or book_appointment (mehwish_parent_2-t1 is similar but book_appointment)",
    "ali_student_4-t2": "a bare appointment ID; cancel_appointment only from context",
    "bilal_urdu_4-t5": "a bare appointment ID; cancel_appointment only from context",
    "bilal_urdu_3-t2": "half garbled, only the specialty survives: ok or test_only",
    "zainab_changer_3-t1": "'need a doctor' was transcribed as a doctor's name",
}


def short(row):
    return row["id"][len("sim-"):]


def parse_pairs(text):
    return [tuple(p.split("=", 1)) for p in text.split("; ") if p]


SAME_WORD = {"dr": "doctor", **{w: str(n) for n, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}}


def tokens(text):
    out = []
    for m in re.finditer(r"[^\W_]+", text):
        word = m.group().lower()
        out.append((SAME_WORD.get(word, word), m.start(), m.end()))
    return out


def find_span(span, text):
    """The words of `text` that match `span`, ignoring case, punctuation,
    dr/doctor and eleven/11; None if they are not there. A spelled-out "doctor" stays
    outside the span, as in data/nlu.yml."""
    if span in text:
        return span
    want = [t[0] for t in tokens(span)]
    have = tokens(text)
    for i in range(len(have) - len(want) + 1):
        if [t[0] for t in have[i:i + len(want)]] == want:
            start = have[i][1]
            if len(want) > 1 and text[start:have[i][2]].lower() == "doctor":
                start = have[i + 1][1]
            return text[start:have[i + len(want) - 1][2]]
    return None


def align(row):
    """(entities as written in the text, dropped entity names, respelled?)"""
    kept, dropped, respelled = [], [], False
    for name, span in parse_pairs(row["ground_truth_spans"]):
        found = find_span(span, row["text"])
        if found is None:
            dropped.append(name)
        else:
            kept.append((name, found))
            respelled |= found != span
    return kept, dropped, respelled


def judge(row):
    """verdict, correct_entities, reason"""
    key = short(row)
    if row["turn_type"] == "form_answer":
        return "ok", "", "Form answer, not NLU data."
    kept, dropped, respelled = align(row)
    entities = ("; ".join(f"{n}={v}" for n, v in kept) or "none") if dropped or respelled else ""
    if key in TEST_ONLY or key in TEST_ONLY_OUTSIDE_CSV:
        return "test_only", entities, "Voice transcript is unrecognisable (asr_garbled)."
    if "doctor_name" in dropped:
        return "test_only", entities, "Doctor's name misheard as another name (asr_garbled)."
    if key in SKIP:
        return "skip", "", SKIP[key]
    if key in FIXES:
        return "fix", FIXES[key], "Entity span corrected."
    if dropped:
        return "fix", entities, f"Entity not in transcript: {', '.join(dropped)}."
    if respelled:
        return "fix", entities, "Entity written as in the transcript."
    return "ok", "", "Ground-truth label is correct."


def fill(rows):
    seen = {}
    for r in rows:
        r["verdict"], r["correct_entities"], r["verdict_reason"] = judge(r)
        r["filled_by"] = "rules"
        if r["turn_type"] == "form_answer":
            continue
        label = (r["text"], r["ground_truth_intent"], r["correct_entities"] or r["ground_truth_spans"])
        if label in seen and r["verdict"] == "ok":
            r["verdict_reason"] = f"duplicate of {seen[label]}"
        seen.setdefault(label, r["id"])
        if short(r) in UNSURE:
            r["verdict_reason"] += f" Unsure: {UNSURE[short(r)]}."


def count(rows):
    intents = [r for r in rows if r["turn_type"] == "intent"]
    c = Counter(r["verdict"] for r in intents)
    return [("ok", c["ok"]), ("fix", c["fix"]), ("skip", c["skip"]), ("test_only", c["test_only"]),
            ("form_answer (verdict ok)", len(rows) - len(intents)),
            ("total", len(rows)),
            ("duplicates (included in ok)", sum(r["verdict_reason"].startswith("duplicate") for r in rows))]


RULES = """\
1. `test_only`: voice turns whose transcript is unrecognisable, or where a
   doctor's name was misheard as another name. Never used for training; kept
   only in `eval/voice_test.yml`, flagged `asr_garbled`.
2. `skip`: the intent is ambiguous even for a human. Not used at all.
3. `fix`: an entity label was corrected. A ground-truth entity that is not in
   the text is dropped (the intent stays). A span written differently in the
   transcript uses the transcript's spelling.
4. `ok`: the ground-truth label is correct, even if the bot predicted wrongly.
5. Form answers are `ok`, but are never NLU training or test examples.
6. Exact duplicates of an earlier row are `ok` and removed at import.
"""


def write_docs(rows):
    table = "| Verdict | Rows |\n|---|---:|\n" + "".join(f"| {k} | {v} |\n" for k, v in count(rows))
    lists = ""
    for verdict in ("test_only", "skip", "fix"):
        ids = [f"`{short(r)}`" for r in rows if r["verdict"] == verdict]
        lists += f"- `{verdict}`: {', '.join(ids)}\n"
    status = ("The verdicts are rule-based, from the explicit written criteria above. "
              "There was no manual spot-check.\n")
    outside = ", ".join(f"`{k}`" for k in TEST_ONLY_OUTSIDE_CSV)
    lists += f"- `test_only`, turns outside the review file (not in the counts): {outside}\n"
    unsure = "".join(f"- `{k}`: {v}\n" for k, v in UNSURE.items())
    LOG.write_text(
        f"# Review log\n\n## Rules\n\n{RULES}\n## Counts\n\n{table}\n## Rows\n\n{lists}\n"
        f"## Unsure (label kept)\n\n{unsure}\n{status}", encoding="utf-8")
    SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY.write_text(
        "# Round 1: label review of the simulated turns\n\n"
        "Simulated users only. The rows come from `results/simulation/round_0_model/turns.jsonl`,\n"
        "selected by `scripts/export_for_review.py` and judged by `scripts/fill_review.py`.\n"
        "This summary has no message text.\n\n"
        f"## Rules\n\n{RULES}\n## Counts\n\n{table}\n## Rows (scenario and turn)\n\n{lists}\n{status}",
        encoding="utf-8")


def show(title, rows):
    print(f"\n### {title} ({len(rows)})")
    for r in rows:
        truth = r["ground_truth_intent"] or "-"
        if r["ground_truth_spans"]:
            truth += f" [{r['ground_truth_spans']}]"
        fixed = f" -> {r['correct_entities']}" if r["correct_entities"] else ""
        print(f"{short(r)} | {r['text']} | {truth}{fixed} | {r['verdict']} | {r['verdict_reason']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="overwrite the filled CSV (loses manual changes)")
    args = ap.parse_args()
    if OUT.exists() and not args.force:
        sys.exit(f"{OUT} already exists (it may hold manual changes). Use --force to overwrite.")

    with SRC.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames + ["verdict_reason", "filled_by"]
        rows = list(reader)
    known = {short(r) for r in rows}
    missing = [k for k in [*TEST_ONLY, *SKIP, *FIXES, *UNSURE] if k not in known]
    if missing:
        sys.exit(f"ids not in {SRC.name}: {missing}")

    fill(rows)
    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)
    write_docs(rows)

    for k, v in count(rows):
        print(f"{k}: {v}")
    show("Every fix row", [r for r in rows if r["verdict"] == "fix"])
    show("Unsure", [r for r in rows if short(r) in UNSURE])


if __name__ == "__main__":
    main()
