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
  5. If they exist, test on eval/sim_test.yml      -> results/<round>/sim_test/
     eval/voice_test.yml                           -> results/<round>/voice/
     the same without its asr_garbled examples     -> results/<round>/voice_clean/
     and eval/voice_test_synthetic.yml             -> results/<round>/voice_synthetic/
  6. Write results/<round>/metrics.json.

Score an old round on eval sets that were added later (data/ and config.yml are
taken from that commit into a temporary folder; existing results are kept):

    rasa_env\\Scripts\\python.exe scripts\\evaluate.py round_0 --add-sets-from 1649dde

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
import tarfile
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
RUNNER = Path(__file__).resolve().parent / "rasa_eval_runner.py"
EVAL_DIR = ROOT / "eval"
DATA_DIR = ROOT / "data"
TEST_SET = EVAL_DIR / "test_nlu.yml"
EXTRA_SETS = {
    "sim_test": EVAL_DIR / "sim_test.yml",
    "voice": EVAL_DIR / "voice_test.yml",
    "voice_clean": EVAL_DIR / "voice_test.yml",  # without the asr_garbled examples
    "voice_synthetic": EVAL_DIR / "voice_test_synthetic.yml",
}
GENERATED = ["metrics.json", "cv", "test", *EXTRA_SETS]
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


def run(args, out_dir=None, cache=None):
    """Run the Rasa CLI. With out_dir, run it through rasa_eval_runner.py and
    record the fallback decisions in out_dir/fallback_predictions.json."""
    env = dict(os.environ)
    if cache:
        env["RASA_CACHE_DIRECTORY"] = str(cache)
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


def cv_accuracy_by_file(folder, excluded):
    """CV errors per data file and intent, so that rounds with different
    training data can be compared on the same sentences."""
    def plain(text):
        return ANNOTATION.sub(r"\1", text).strip('"')

    errors = load_json(folder / "intent_errors.json") or []
    wrong = {(e["intent"], plain(e["text"])) for e in errors}
    result = {}
    for path in sorted(DATA_DIR.rglob("*.yml")):
        # Rasa drops exact duplicates
        examples = {(i, plain(t)) for i, t in nlu_examples(path) if i not in excluded}
        if not examples:
            continue
        bad = collections.Counter(i for i, _ in examples & wrong)
        total = collections.Counter(i for i, _ in examples)
        result[rel(path)] = {
            "examples": len(examples), "errors": sum(bad.values()),
            "accuracy": 1 - sum(bad.values()) / len(examples),
            "per_intent": {i: {"examples": n, "errors": bad[i]} for i, n in sorted(total.items())},
        }
    if sum(r["errors"] for r in result.values()) != len(errors):
        sys.exit("cv_accuracy_by_file: errors per file do not add up to Rasa's error list")
    return result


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

def test_extra_sets(model, out, tmp):
    """Test the model on every set in EXTRA_SETS that exists."""
    tested = {}
    for name, path in EXTRA_SETS.items():
        if not path.exists():
            continue
        source, label = rel(path), rel(path)
        if name == "voice_clean":
            content = yaml.safe_load(path.read_text(encoding="utf-8"))
            content["nlu"] = [i for i in content["nlu"]
                              if not (i.get("metadata") or {}).get("asr_garbled")]
            clean = Path(tmp) / "voice_clean.yml"
            clean.write_text(yaml.safe_dump(content, allow_unicode=True),
                             encoding="utf-8")
            source, label = str(clean), label + " without asr_garbled examples"
        run(["test", "nlu", "--model", str(model), "--nlu", source,
             "--out", rel(out / name)], out_dir=out / name)
        tested[name] = label
    return tested


def set_metrics(out, sets_tested):
    return {
        name: {"source": sets_tested[name], "intents": intent_metrics(out / name),
               "entities": entity_metrics(out / name)}
        for name in ["cv", "test", *EXTRA_SETS]
        if name in sets_tested and (out / name).exists()
    }


def print_metrics(sets):
    for name, values in sets.items():
        i = values["intents"]
        print(f"  {name}: accuracy {i['accuracy']}, macro F1 {i['macro_f1']}, "
              f"weighted F1 {i['weighted_f1']}, fallback rate {i['fallback_rate']}")


def add_sets(out, commit):
    """Retrain an old round from its commit and test it on the extra eval sets."""
    metrics_file = out / "metrics.json"
    metrics = load_json(metrics_file)
    if metrics is None:
        sys.exit(f"{rel(out)} has no metrics.json")
    with tempfile.TemporaryDirectory(prefix="nlu_eval_") as tmp:
        tmp = Path(tmp)
        archive = tmp / "source.tar"
        subprocess.run(["git", "archive", "-o", str(archive), commit, "data", "config.yml"],
                       cwd=ROOT, check=True)
        with tarfile.open(archive) as tar:
            tar.extractall(tmp / "source")
        run(["train", "nlu", "--config", str(tmp / "source" / "config.yml"),
             "--nlu", str(tmp / "source" / "data"),
             "--out", str(tmp), "--fixed-model-name", "eval_model"])
        model = tmp / "eval_model.tar.gz"
        # The retrained model must give the saved test-set result again.
        run(["test", "nlu", "--model", str(model), "--nlu", rel(TEST_SET),
             "--out", str(tmp / "test")], out_dir=tmp / "test")
        saved = metrics["sets"]["test"]["intents"]
        again = intent_metrics(tmp / "test")
        same = all(saved[k] == again[k] for k in ("accuracy", "macro_f1", "fallback_count"))
        tested = test_extra_sets(model, out, tmp)
    added = set_metrics(out, tested)
    metrics["sets"].update(added)
    metrics["sets_added_later"] = {
        "created": datetime.datetime.now().isoformat(timespec="seconds"),
        "data_and_config_from_commit": commit,
        "sets": list(added),
        "retrained_model_reproduces_saved_test_result": same,
    }
    metrics_file.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"\nRetrained model reproduces the saved test-set result: {same}")
    print_metrics(added)


def cross_validate(out, config, folds):
    run(["test", "nlu", "--nlu", "data", "--config", str(config),
         "--cross-validation", "--folds", str(folds), "--out", rel(out / "cv")],
        out_dir=out / "cv")
    for archive in out.rglob("*.tar.gz"):
        archive.unlink()


def data_hashes():
    return {rel(p): sha256(p) for p in sorted(DATA_DIR.rglob("*.yml"))}


def add_cv(out, config, folds):
    """Add cross-validation to results made with --skip-cv."""
    metrics = load_json(out / "metrics.json")
    if metrics is None:
        sys.exit(f"{rel(out)} has no metrics.json")
    if metrics["train_data_sha256"] != data_hashes() or metrics["config_sha256"] != sha256(config):
        sys.exit("The training data or the config changed since these results were made")
    cross_validate(out, config, folds)
    metrics["sets"] = {**set_metrics(out, {"cv": f"data/ ({folds}-fold cross-validation)"}),
                       **metrics["sets"]}
    metrics["cv_accuracy_by_file"] = cv_accuracy_by_file(out / "cv", intents_below(folds))
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print_metrics(metrics["sets"])


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("round_name", help="e.g. round_0")
    parser.add_argument("--config", default="config.yml", help="pipeline config (default config.yml)")
    parser.add_argument("--folds", type=int, default=5, help="cross-validation folds (default 5)")
    parser.add_argument("--force", action="store_true", help="overwrite the results of this round (hand-written .md files are kept)")
    parser.add_argument("--add-sets-from", metavar="COMMIT",
                        help="only test on the extra eval sets, with data and config from this commit")
    parser.add_argument("--skip-cv", action="store_true", help="no cross-validation")
    parser.add_argument("--cv-only", action="store_true",
                        help="add cross-validation to results made with --skip-cv")
    args = parser.parse_args()

    if not re.fullmatch(r"(experiments/)?[A-Za-z0-9_.-]+", args.round_name):
        sys.exit("round_name may only contain letters, digits, '_', '.', '-' (after an optional 'experiments/')")
    config = (ROOT / args.config).resolve()
    if not config.exists():
        sys.exit(f"Config not found: {config}")
    if not TEST_SET.exists():
        sys.exit(f"Test set not found: {TEST_SET}")

    out = ROOT / "results" / args.round_name
    if args.add_sets_from:
        add_sets(out, args.add_sets_from)
        return
    if args.cv_only:
        add_cv(out, config, args.folds)
        return
    old = [out / name for name in GENERATED if (out / name).exists()]
    if old:
        if not args.force:
            sys.exit(f"{rel(out)} already has results. Use --force to overwrite them.")
        for path in old:
            shutil.rmtree(path) if path.is_dir() else path.unlink()

    print("Leakage check: eval/*.yml against data/ ...")
    leaks = leakage_check()
    if leaks:
        print(f"FAILED: {len(leaks)} eval sentence(s) also appear in data/:")
        for leak in leaks:
            print("  " + leak)
        sys.exit(1)
    print("Leakage check passed.")

    out.mkdir(parents=True, exist_ok=True)
    started = datetime.datetime.now()
    sets_tested = {}

    with tempfile.TemporaryDirectory(prefix="nlu_eval_") as tmp:
        # An empty cache, so that the training time is a full training.
        train_started = time.perf_counter()
        run(["train", "nlu", "--config", str(config), "--nlu", "data",
             "--out", tmp, "--fixed-model-name", "eval_model"], cache=Path(tmp) / "cache")
        train_seconds = time.perf_counter() - train_started
        model = Path(tmp) / "eval_model.tar.gz"
        if not model.exists():
            sys.exit(f"Trained model not found at {model}")

        run(["test", "nlu", "--model", str(model), "--nlu", rel(TEST_SET),
             "--out", rel(out / "test")], out_dir=out / "test")
        sets_tested["test"] = rel(TEST_SET)

        sets_tested.update(test_extra_sets(model, out, tmp))

    if not args.skip_cv:
        cross_validate(out, config, args.folds)
        sets_tested["cv"] = f"data/ ({args.folds}-fold cross-validation)"

    metrics = {
        "round": args.round_name,
        "created": started.isoformat(timespec="seconds"),
        "git_head_at_run": git("rev-parse", "--short", "HEAD") or None,
        "uncommitted_changes_at_run": bool(git("status", "--porcelain", "--", ".")),
        "config": rel(config),
        "config_sha256": sha256(config),
        "train_data_sha256": data_hashes(),
        "test_set_sha256": sha256(TEST_SET),
        "train_seconds": train_seconds,  # one full training, including Rasa's start-up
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
        "cv_accuracy_by_file": None if args.skip_cv
        else cv_accuracy_by_file(out / "cv", intents_below(args.folds)),
        "sets": set_metrics(out, sets_tested),
    }

    (out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"\nWrote {rel(out / 'metrics.json')}")
    print_metrics(metrics["sets"])


if __name__ == "__main__":
    main()
