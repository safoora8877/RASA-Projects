"""Evaluate the NLU model for one improvement round.

Usage (from the project folder, with this folder's rasa_env):

    rasa_env\\Scripts\\python.exe scripts\\evaluate.py round_0
    rasa_env\\Scripts\\python.exe scripts\\evaluate.py round_1 --config configs\\other.yml

Steps:
  1. Leakage check: stop if any sentence in eval/*.yml (lowercased, entity
     markup and punctuation removed) also appears in the NLU data in data/.
  2. Train an NLU model on data/ (into a temporary folder, deleted afterwards).
  3. Test it on eval/test_nlu.yml                  -> results/<round>/test/
  4. 5-fold cross-validation on data/              -> results/<round>/cv/
  5. If they exist, test on eval/voice_test.yml    -> results/<round>/voice/
     and eval/voice_test_synthetic.yml             -> results/<round>/voice_synthetic/
  6. Write results/<round>/metrics.json.

Rasa's reports, error lists, confusion matrices and histograms are kept.
Model archives (*.tar.gz) are never kept in results/.

All `rasa test nlu` runs go through scripts/rasa_eval_runner.py, which seeds
the cross-validation folds and records the FallbackClassifier's decisions
(Rasa's own reports undo fallback predictions). Those decisions are saved as
fallback_predictions.json in each output folder.
"""

import argparse
import collections
import datetime
import hashlib
import json
import os
import re
import shutil
import string
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
RUNNER = Path(__file__).resolve().parent / "rasa_eval_runner.py"
EVAL_DIR = ROOT / "eval"
DATA_DIR = ROOT / "data"
TEST_SET = EVAL_DIR / "test_nlu.yml"
VOICE_SETS = {
    "voice": EVAL_DIR / "voice_test.yml",
    "voice_synthetic": EVAL_DIR / "voice_test_synthetic.yml",
}
SEED = 42  # must match SEED in rasa_eval_runner.py
FALLBACK_FILE = "fallback_predictions.json"
REPORT_SUMMARY_KEYS = {"accuracy", "macro avg", "weighted avg", "micro avg"}


# ---------------------------------------------------------------- leakage check

ANNOTATION = re.compile(r"\[([^\]]*)\](\([^)]*\)|\{[^}]*\})")
PUNCTUATION = str.maketrans("", "", string.punctuation)


def normalise(text):
    """Plain sentence, lowercased, without entity markup or punctuation."""
    text = ANNOTATION.sub(r"\1", text)
    text = text.lower().translate(PUNCTUATION)
    return " ".join(text.split())


def nlu_examples(path):
    """Yield (intent, example text) for every intent example in an NLU yml file."""
    content = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    for item in content.get("nlu") or []:
        if "intent" not in item:
            continue
        for line in str(item.get("examples", "")).splitlines():
            line = line.strip()
            if line.startswith("- "):
                yield item["intent"], line[2:].strip()


def leakage_check():
    train = {}
    for path in sorted(DATA_DIR.rglob("*.yml")):
        for intent, text in nlu_examples(path):
            train.setdefault(normalise(text), []).append(
                f"{rel(path)} [{intent}] {text}"
            )
    leaks = []
    for path in sorted(EVAL_DIR.glob("*.yml")):
        for intent, text in nlu_examples(path):
            for match in train.get(normalise(text), []):
                leaks.append(f"{rel(path)} [{intent}] {text}  ==  {match}")
    return leaks


def intents_below(count):
    """Intents in data/ with fewer than `count` examples (Rasa's CV drops them)."""
    counts = collections.Counter()
    for path in DATA_DIR.rglob("*.yml"):
        for intent, _ in nlu_examples(path):
            counts[intent] += 1
    return {i: c for i, c in sorted(counts.items()) if c < count}


# ------------------------------------------------------------------ rasa calls

def rel(path):
    return Path(path).resolve().relative_to(ROOT).as_posix()


def run(args, out_dir=None):
    """Run the Rasa CLI. With out_dir, run it through rasa_eval_runner.py and
    record the fallback decisions in out_dir/fallback_predictions.json."""
    env = dict(os.environ)
    if out_dir is None:
        cmd = [sys.executable, "-m", "rasa"] + args
    else:
        cmd = [sys.executable, str(RUNNER)] + args
        env["FALLBACK_LOG"] = str(out_dir / FALLBACK_FILE)
    print("\n>>> rasa " + " ".join(args), flush=True)
    result = subprocess.run(cmd, cwd=ROOT, env=env)
    if result.returncode != 0:
        sys.exit(f"Command failed (exit {result.returncode}): rasa {' '.join(args)}")


# --------------------------------------------------------------------- metrics

def load_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def intent_metrics(folder):
    report = load_json(folder / "intent_report.json")
    if report is None:
        return None
    errors = load_json(folder / "intent_errors.json") or []

    per_intent = {
        name: values["f1-score"]
        for name, values in report.items()
        if name not in REPORT_SUMMARY_KEYS and values.get("support", 0) > 0
    }
    n_examples = report["weighted avg"]["support"]

    pairs = collections.Counter()
    for error in errors:
        pairs[(error["intent"], error["intent_prediction"]["name"])] += 1

    decisions = load_json(folder / FALLBACK_FILE)
    if decisions is None or len(decisions) != n_examples:
        found = None if decisions is None else len(decisions)
        sys.exit(f"{rel(folder / FALLBACK_FILE)}: expected {n_examples} fallback "
                 f"decisions, found {found}")
    fallback = sum(1 for d in decisions if d["fallback"])

    return {
        "examples": n_examples,
        "accuracy": report["accuracy"],
        # Mean F1 over the intents that have examples in this set.
        "macro_f1": sum(per_intent.values()) / len(per_intent),
        "macro_f1_intents": len(per_intent),
        "rasa_report_macro_avg_f1": report["macro avg"]["f1-score"],
        "weighted_f1": report["weighted avg"]["f1-score"],
        "per_intent_f1": dict(sorted(per_intent.items(), key=lambda kv: kv[1])),
        "per_intent_support": {name: report[name]["support"] for name in per_intent},
        "errors": len(errors),
        "top_confused_pairs": [
            {"intent": t, "predicted": p, "count": c}
            for (t, p), c in sorted(pairs.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
        ],
        "fallback_count": fallback,
        "fallback_rate": fallback / n_examples,
    }


def entity_metrics(folder):
    reports = sorted(folder.glob("*Classifier_report.json")) + sorted(
        folder.glob("*Extractor_report.json")
    )
    if not reports:
        return None
    result = {}
    for path in reports:
        report = load_json(path)
        extractor = path.name[: -len("_report.json")]
        per_entity = {
            name: values["f1-score"]
            for name, values in report.items()
            if name not in REPORT_SUMMARY_KEYS and values.get("support", 0) > 0
        }
        result[extractor] = {
            "micro_f1": report["micro avg"]["f1-score"] if "micro avg" in report else None,
            "macro_f1": report["macro avg"]["f1-score"] if "macro avg" in report else None,
            "weighted_f1": report["weighted avg"]["f1-score"]
            if "weighted avg" in report
            else None,
            "per_entity_f1": dict(sorted(per_entity.items(), key=lambda kv: kv[1])),
            "per_entity_support": {name: report[name]["support"] for name in per_entity},
        }
    return result


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args):
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
        return out.stdout.strip()
    except OSError:
        return None


# ------------------------------------------------------------------------ main

def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("round_name", help="e.g. round_0")
    parser.add_argument("--config", default="config.yml", help="pipeline config (default config.yml)")
    parser.add_argument("--folds", type=int, default=5, help="cross-validation folds (default 5)")
    parser.add_argument("--force", action="store_true", help="overwrite results/<round_name>")
    args = parser.parse_args()

    if not re.fullmatch(r"[A-Za-z0-9_.-]+", args.round_name):
        sys.exit("round_name may only contain letters, digits, '_', '.', '-'")
    config = (ROOT / args.config).resolve()
    if not config.exists():
        sys.exit(f"Config not found: {config}")
    if not TEST_SET.exists():
        sys.exit(f"Test set not found: {TEST_SET}")

    out = ROOT / "results" / args.round_name
    if out.exists():
        if not args.force:
            sys.exit(f"{rel(out)} already exists. Use --force to overwrite it.")
        shutil.rmtree(out)

    print("Leakage check: eval/*.yml against data/ ...")
    leaks = leakage_check()
    if leaks:
        print(f"FAILED: {len(leaks)} eval sentence(s) also appear in data/:")
        for leak in leaks:
            print("  " + leak)
        sys.exit(1)
    print("Leakage check passed.")

    out.mkdir(parents=True)
    started = datetime.datetime.now()
    sets_tested = {}

    with tempfile.TemporaryDirectory(prefix="nlu_eval_") as tmp:
        run(["train", "nlu", "--config", str(config), "--nlu", "data",
             "--out", tmp, "--fixed-model-name", "eval_model"])
        model = Path(tmp) / "eval_model.tar.gz"
        if not model.exists():
            sys.exit(f"Trained model not found at {model}")

        run(["test", "nlu", "--model", str(model), "--nlu", rel(TEST_SET),
             "--out", rel(out / "test")], out_dir=out / "test")
        sets_tested["test"] = rel(TEST_SET)

        for name, path in VOICE_SETS.items():
            if path.exists():
                run(["test", "nlu", "--model", str(model), "--nlu", rel(path),
                     "--out", rel(out / name)], out_dir=out / name)
                sets_tested[name] = rel(path)

    run(["test", "nlu", "--nlu", "data", "--config", str(config),
         "--cross-validation", "--folds", str(args.folds), "--out", rel(out / "cv")],
        out_dir=out / "cv")
    sets_tested["cv"] = f"data/ ({args.folds}-fold cross-validation)"

    for archive in out.rglob("*.tar.gz"):
        archive.unlink()

    metrics = {
        "round": args.round_name,
        "created": started.isoformat(timespec="seconds"),
        "git_head_at_run": git("rev-parse", "--short", "HEAD") or None,
        "uncommitted_changes_at_run": bool(git("status", "--porcelain", "--", ".")),
        "config": rel(config),
        "config_sha256": sha256(config),
        "train_data_sha256": {rel(p): sha256(p) for p in sorted(DATA_DIR.rglob("*.yml"))},
        "test_set_sha256": sha256(TEST_SET),
        "cv_folds": args.folds,
        "cv_fold_seed": SEED,
        # Rasa's cross-validation drops intents with fewer examples than
        # folds: they are neither trained on nor tested in cv/.
        "cv_excluded_intents": intents_below(args.folds),
        "notes": {
            "macro_f1": "mean F1 over the intents that have examples in that set "
                        "(macro_f1_intents says how many)",
            "top_confused_pairs": "from intent_errors.json; Rasa scores the intent the "
                                  "classifier chose before any fallback",
            "fallback_rate": "share of examples for which the FallbackClassifier would "
                             "answer nlu_fallback (recorded by rasa_eval_runner.py, "
                             "listed in fallback_predictions.json)",
        },
        "sets": {},
    }
    for name in ["cv", "test", "voice", "voice_synthetic"]:
        folder = out / name
        if name in sets_tested and folder.exists():
            metrics["sets"][name] = {
                "source": sets_tested[name],
                "intents": intent_metrics(folder),
                "entities": entity_metrics(folder),
            }

    (out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"\nWrote {rel(out / 'metrics.json')}")
    for name, values in metrics["sets"].items():
        i = values["intents"]
        print(f"  {name}: accuracy {i['accuracy']}, macro F1 {i['macro_f1']}, "
              f"weighted F1 {i['weighted_f1']}, fallback rate {i['fallback_rate']}")


if __name__ == "__main__":
    main()
