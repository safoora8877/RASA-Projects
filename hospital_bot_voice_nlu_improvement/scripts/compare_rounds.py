r"""Compare evaluation rounds with one set of intent labels.

Rounds before round_2 were scored with the old labels. This script rebuilds
each round's intent confusion counts from results/<round>/<set>/ and applies
the changes logged in eval/CHANGELOG.md, then writes
results/<last round>/comparison.json. Entity scores are copied unchanged; from round_3 on
they are computed over all entity extractors together (predictions.json).

    rasa_env\Scripts\python.exe scripts\compare_rounds.py round_0 round_1 round_2
"""

import collections
import json
import subprocess
import sys

import yaml

from compare_experiments import entity_f1, has_entity_error
from evaluate import ROOT, normalise

SETS = ["cv", "test", "sim_test", "voice", "voice_clean"]
MERGED = {"ask_available_doctors": "find_doctor"}
RELABELLED_FROM = "round_2"  # first round scored with the new labels
# Commit whose data/ each round was trained on (for the same-sentence CV comparison).
DATA_COMMITS = {"round_0": "1649dde", "round_1": "6bbae25", "round_2": "e02860e"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def scores(pairs):
    """Accuracy, macro F1 (intents with examples) and per-intent F1."""
    true, pred = collections.Counter(), collections.Counter()
    for (t, p), n in pairs.items():
        true[t] += n
        pred[p] += n
    f1 = {i: 2 * pairs[(i, i)] / (true[i] + pred[i]) for i in true}
    total = sum(true.values())
    return {"examples": total, "errors": total - sum(pairs[(i, i)] for i in true),
            "accuracy": sum(pairs[(i, i)] for i in true) / total,
            "macro_f1": sum(f1.values()) / len(f1),
            "weighted_f1": sum(f1[i] * true[i] for i in true) / total,
            "per_intent_f1": dict(sorted(f1.items())), "per_intent_support": dict(sorted(true.items()))}


def confusion(saved, errors):
    pairs = collections.Counter()
    for intent, n in saved["per_intent_support"].items():
        pairs[(intent, intent)] = n
    for e in errors:
        pairs[(e["intent"], e["intent_prediction"]["name"])] += 1
        pairs[(e["intent"], e["intent"])] -= 1
    return pairs


def relabel(pairs, errors, set_name):
    new = collections.Counter()
    for (t, p), n in pairs.items():
        new[(MERGED.get(t, t), MERGED.get(p, p))] += n
    if set_name == "test":  # bare "cancel": deny -> cancel_appointment
        wrong = [e["intent_prediction"]["name"] for e in errors if normalise(e["text"]) == "cancel"]
        pred = wrong[0] if wrong else "deny"
        new[("deny", pred)] -= 1
        new[("cancel_appointment", pred)] += 1
    return +new


def train_sentences(round_name):
    """{normalised sentence: intent} of the round's training data."""
    out = {}
    if round_name in DATA_COMMITS:
        commit = DATA_COMMITS[round_name]
        names = subprocess.run(["git", "ls-tree", "--name-only", commit, "data/"], cwd=ROOT,
                               capture_output=True, text=True, check=True).stdout.split()
        texts = [subprocess.run(["git", "show", f"{commit}:./{n}"], cwd=ROOT, capture_output=True,
                                check=True).stdout.decode("utf-8") for n in names if "nlu" in n]
    else:
        texts = [p.read_text(encoding="utf-8") for p in (ROOT / "data").glob("nlu*.yml")]
    for text in texts:
        for item in yaml.safe_load(text)["nlu"]:
            if "intent" in item:
                for line in str(item["examples"]).splitlines():
                    if line.strip().startswith("- "):
                        out[normalise(line.strip()[2:])] = MERGED.get(item["intent"], item["intent"])
    return out


def main():
    rounds = sys.argv[1:]
    result = {"note": "Intent scores of all rounds with the labels of eval/CHANGELOG.md (round_2).",
              "rounds": {}}
    cv_errors = {}
    for name in rounds:
        folder = ROOT / "results" / name
        metrics = load(folder / "metrics.json")
        result["rounds"][name] = {}
        for s in SETS:
            saved = metrics["sets"][s]
            errors = load(folder / s / "intent_errors.json") if (folder / s / "intent_errors.json").exists() else []
            pairs = confusion(saved["intents"], errors)
            check = scores(pairs)
            if abs(check["accuracy"] - saved["intents"]["accuracy"]) > 1e-9 or \
                    abs(check["macro_f1"] - saved["intents"]["macro_f1"]) > 1e-9:
                sys.exit(f"{name}/{s}: rebuilt scores differ from metrics.json")
            if name < RELABELLED_FROM:
                pairs = relabel(pairs, errors, s)
            entities = (saved["entities"] or {}).get("DIETClassifier") or {}
            if (folder / s / "predictions.json").exists():
                entities = entity_f1(load(folder / s / "predictions.json"))
            result["rounds"][name][s] = {
                **scores(pairs), "fallback_rate": saved["intents"]["fallback_rate"],
                "entity_micro_f1": entities.get("micro_f1"),
                "entity_per_entity_f1": entities.get("per_entity_f1")}
            if s == "cv":
                cv_errors[name] = {normalise(e["text"]) for e in errors
                                   if MERGED.get(e["intent"], e["intent"])
                                   != MERGED.get(e["intent_prediction"]["name"], e["intent_prediction"]["name"])}

    # CV on the sentences every round tested (bot_challenge was not in round_0's CV).
    data = {name: train_sentences(name) for name in rounds}
    common = set.intersection(*[set(d) for d in data.values()])
    common = {t for t in common if data[rounds[0]][t] != "bot_challenge"}
    result["cv_same_sentences"] = {"sentences": len(common), "rounds": {
        name: {"errors": len(common & cv_errors[name]),
               "accuracy": 1 - len(common & cv_errors[name]) / len(common)} for name in rounds}}
    # Same for the sentences the last two rounds share (includes the simulated ones).
    if len(rounds) > 1:
        last = rounds[-2:]
        both = set(data[last[0]]) & set(data[last[1]])
        result["cv_same_sentences_last_two"] = {"sentences": len(both), "rounds": {
            name: {"errors": len(both & cv_errors[name]),
                   "accuracy": 1 - len(both & cv_errors[name]) / len(both)} for name in last}}

        # Entity mistakes on those shared sentences: how many sentences have a missed
        # ("missed") or wrongly added ("extra") entity of each type.
        counts = {}
        for name in last:
            cv = ROOT / "results" / name / "cv"
            if (cv / "predictions.json").exists():
                errors = [p for p in load(cv / "predictions.json") if has_entity_error(p)]
            else:
                errors = load(cv / "DIETClassifier_errors.json")
            c = collections.defaultdict(lambda: {"missed": 0, "extra": 0})
            for e in errors:
                if normalise(e["text"]) not in both:
                    continue
                spans = [{(x["entity"], x["start"], x["end"]) for x in e[k]}
                         for k in ("entities", "predicted_entities")]
                for key, wrong in (("missed", spans[0] - spans[1]), ("extra", spans[1] - spans[0])):
                    for entity in {x[0] for x in wrong}:
                        c[entity][key] += 1
            counts[name] = {k: dict(v) for k, v in sorted(c.items())}
        result["cv_same_sentences_last_two"]["entity_mistakes"] = counts

    out = ROOT / "results" / rounds[-1] / "comparison.json"
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
