"""
Train the DEPLOYMENT model: the final config.yml on all NLU data that exists,
including the held-out evaluation sets.

    rasa_env\\Scripts\\python.exe scripts\\train_deployment_model.py

Training data:
- data/ (training data, rules, stories)
- eval/test_nlu.yml (held-out test set)
- eval/sim_test.yml (simulated users, typed)
- the readable part of eval/voice_test.yml: every example without
  `asr_garbled: true` (simulated users, spoken). The garbled transcripts are
  left out: their meaning is lost before the NLU sees them, so they would
  only teach noise.

Every score in results/ was measured BEFORE this, on models that never saw
the eval/ sets. The deployment model has seen them, so it has no held-out
score of its own.

Writes the model to models/deployment-<date>.tar.gz (models/ is gitignored)
and a record of what it was trained on to results/deployment/training_data.json.
"""
import datetime
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PYTHON = ROOT / "rasa_env" / "Scripts" / "python.exe"
EVAL_SETS = ["eval/test_nlu.yml", "eval/sim_test.yml"]
VOICE = "eval/voice_test.yml"


def example_lines(block):
    return [line[2:].strip() for line in (block.get("examples") or "").splitlines() if line.strip().startswith("- ")]


def count_examples(path):
    content = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    per_intent = Counter()
    for block in content.get("nlu") or []:
        if "intent" in block:
            per_intent[block["intent"]] += len(example_lines(block))
    return per_intent


def readable_voice(tmp):
    content = yaml.safe_load((ROOT / VOICE).read_text(encoding="utf-8"))
    kept = [b for b in content["nlu"] if not (b.get("metadata") or {}).get("asr_garbled")]
    left_out = [b for b in content["nlu"] if (b.get("metadata") or {}).get("asr_garbled")]
    content["nlu"] = kept
    path = Path(tmp) / "voice_test_readable.yml"
    path.write_text(yaml.safe_dump(content, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path, sum(len(example_lines(b)) for b in left_out)


def main():
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"deployment-{stamp}"
    with tempfile.TemporaryDirectory() as tmp:
        voice_path, garbled = readable_voice(tmp)
        nlu_files = sorted(str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "data").glob("nlu*.yml"))
        sources = {f: count_examples(ROOT / f) for f in nlu_files + EVAL_SETS}
        sources[VOICE + " (readable part)"] = count_examples(voice_path)
        cmd = [str(PYTHON), "-m", "rasa", "train", "--config", "config.yml", "--domain", "domain.yml",
               "--data", "data", *EVAL_SETS, str(voice_path),
               "--out", "models", "--fixed-model-name", name]
        print(" ".join(cmd))
        started = datetime.datetime.now()
        result = subprocess.run(cmd, cwd=ROOT)
        if result.returncode != 0:
            sys.exit(f"rasa train failed ({result.returncode})")
        finished = datetime.datetime.now()

    per_intent = Counter()
    for counts in sources.values():
        per_intent.update(counts)
    record = {
        "note": ("Deployment model. Trained AFTER all evaluation, on data/ plus the eval/ sets; "
                 "it has no held-out score of its own. All reported scores come from earlier "
                 "models that never saw eval/."),
        "model": f"models/{name}.tar.gz",
        "config": "config.yml",
        "started": started.isoformat(timespec="seconds"),
        "finished": finished.isoformat(timespec="seconds"),
        "examples_per_file": {f: sum(c.values()) for f, c in sources.items()},
        "voice_examples_left_out_asr_garbled": garbled,
        "examples_total": sum(per_intent.values()),
        "examples_per_intent": dict(sorted(per_intent.items())),
    }
    out = ROOT / "results" / "deployment"
    out.mkdir(parents=True, exist_ok=True)
    (out / "training_data.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in record.items() if k != "examples_per_intent"}, indent=2))


if __name__ == "__main__":
    main()
