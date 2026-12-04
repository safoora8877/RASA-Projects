r"""Compare the configs in results/experiments/ -> results/experiments/comparison.json

    rasa_env\Scripts\python.exe scripts\compare_experiments.py
    rasa_env\Scripts\python.exe scripts\compare_experiments.py --sweep A_control

Intent scores come from each metrics.json. Entity scores are computed from
predictions.json over ALL extractors together, because that is what the bot gets;
for configs with only DIET they equal Rasa's own report (checked).

--sweep also tries FallbackClassifier thresholds 0.3-0.7 on one config's saved
predictions, without retraining. -> results/experiments/threshold_sweep.json
"""

import argparse
import collections
import json
import sys

import yaml

from evaluate import ROOT

OUT = ROOT / "results" / "experiments"
SETS = ["cv", "test", "sim_test", "voice", "voice_clean"]
THRESHOLDS = [0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.65, 0.7]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def token_labels(p):
    """[(true label or None, {labels predicted by any extractor})] per token."""
    predicted = list(p.get("predicted_token_labels", {}).values())
    return [(None if true == "O" else true, {labels[i] for labels in predicted} - {"O"})
            for i, true in enumerate(p.get("token_labels", []))]


def entity_f1(predictions):
    tp, fp, fn = collections.Counter(), collections.Counter(), collections.Counter()
    for p in predictions:
        for true, predicted in token_labels(p):
            for label in predicted:
                (tp if label == true else fp)[label] += 1
            if true and true not in predicted:
                fn[true] += 1

    def f1(t, p, n):
        return 2 * t / (2 * t + p + n) if t + p + n else None
    labels = sorted(set(tp) | set(fp) | set(fn))
    return {"micro_f1": f1(sum(tp.values()), sum(fp.values()), sum(fn.values())),
            "per_entity_f1": {x: f1(tp[x], fp[x], fn[x]) for x in labels if tp[x] + fn[x]}}


def has_entity_error(p):
    """A token is wrong, for DIET alone or for all extractors together."""
    return (any(predicted != ({true} - {None}) for true, predicted in token_labels(p))
            or p["predicted_token_labels"].get("DIETClassifier", p["token_labels"]) != p["token_labels"])


def wrongly_added(predictions, entity):
    """Sentences with a wrongly added entity, counted as in compare_rounds.py: the
    sentence has an entity error and a predicted span that is not in the true spans."""
    def spans(entities):
        return {(e["start"], e["end"]) for e in entities if e["entity"] == entity}
    return sum(1 for p in predictions
               if has_entity_error(p)
               and spans(p["predicted_entities"]) - spans(p["entities"]))


def symptom_slot_right(predictions):
    """Sentences where the bot stores a true symptom (or none if there is none). Its
    symptom slot keeps the last predicted value."""
    right = 0
    for p in predictions:
        true, predicted = ([p["text"][e["start"]:e["end"]] for e in p[k] if e["entity"] == "symptom"]
                           for k in ("entities", "predicted_entities"))
        right += predicted[-1] in true if predicted else not true
    return right


def macro_f1(predictions):
    """Mean intent F1 over the intents that have examples."""
    true = collections.Counter(p["intent"] for p in predictions)
    pred = collections.Counter(p["ranking"][0]["name"] for p in predictions)
    right = collections.Counter(p["intent"] for p in predictions if p["ranking"][0]["name"] == p["intent"])
    return sum(2 * right[i] / (true[i] + pred[i]) for i in true) / len(true)


def sweep(name):
    config = yaml.safe_load((ROOT / "configs" / f"{name}.yml").read_text(encoding="utf-8"))
    fallback = next(c for c in config["pipeline"] if c["name"] == "FallbackClassifier")

    def falls_back(p, threshold):
        top, second = (p["ranking"] + [{"confidence": 0.0}])[:2]
        return (top["confidence"] < threshold
                or top["confidence"] - second["confidence"] < fallback["ambiguity_threshold"])
    result = {"config": name, "ambiguity_threshold": fallback["ambiguity_threshold"], "sets": {}}
    for s in SETS:
        if not (OUT / name / s / "predictions.json").exists():
            continue
        predictions = load(OUT / name / s / "predictions.json")
        if any(falls_back(p, fallback["threshold"]) != p["fallback"] for p in predictions):
            sys.exit(f"{name}/{s}: the sweep does not reproduce the recorded fallback decisions")
        rows = []
        for t in THRESHOLDS:
            c = collections.Counter()
            for p in predictions:
                right = p["ranking"][0]["name"] == p["intent"]
                c[("fallback" if falls_back(p, t) else "answered", right)] += 1
            n = len(predictions)
            sent = c[("fallback", True)] + c[("fallback", False)]
            rows.append({"threshold": t, "examples": n,
                         "fallback": sent, "fallback_share": sent / n,
                         "wrong_but_confident": c[("answered", False)],
                         "wrong_but_confident_share": c[("answered", False)] / n,
                         "right_but_fallback": c[("fallback", True)]})
        result["sets"][s] = rows
    (OUT / "threshold_sweep.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sweep", metavar="CONFIG")
    args = parser.parse_args()

    result = {}
    for path in sorted(OUT.glob("*/metrics.json")):
        metrics = load(path)
        sets = {}
        for s in SETS:
            if s not in metrics["sets"]:
                continue  # cross-validation only exists for the finalists
            predictions = load(path.parent / s / "predictions.json")
            entities = entity_f1(predictions)
            saved = metrics["sets"][s]["entities"] or {}
            if list(saved) == ["DIETClassifier"] and \
                    abs(entities["micro_f1"] - saved["DIETClassifier"]["micro_f1"]) > 1e-9:
                sys.exit(f"{path.parent.name}/{s}: entity F1 differs from Rasa's report")
            i = metrics["sets"][s]["intents"]
            sets[s] = {**{k: i[k] for k in ("examples", "errors", "accuracy", "macro_f1", "fallback_rate")},
                       "entity_micro_f1": entities["micro_f1"],
                       "entity_per_entity_f1": entities["per_entity_f1"],
                       "sentences_with_wrong_symptom": wrongly_added(predictions, "symptom"),
                       "symptom_slot_right": symptom_slot_right(predictions)}
        held_out = [p for s in ("test", "sim_test") for p in load(path.parent / s / "predictions.json")]
        result[path.parent.name] = {"train_seconds": metrics["train_seconds"],
                                    "test_and_sim_test_macro_f1": macro_f1(held_out), "sets": sets}
    (OUT / "comparison.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Wrote comparison.json for {', '.join(result)}")
    if args.sweep:
        sweep(args.sweep)
        print("Wrote threshold_sweep.json")


if __name__ == "__main__":
    main()
