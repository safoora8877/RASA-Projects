r"""Round 3 experiments: every config in configs/, in two stages.

    rasa_env\Scripts\python.exe scripts\run_experiments.py screen
    rasa_env\Scripts\python.exe scripts\run_experiments.py cv A_control C_epochs200

screen: train each config once, test on the held-out sets (no cross-validation).
cv:     5-fold cross-validation for the named configs only.

Results are saved in results/experiments/<config>/ as soon as a config is finished.
Finished work is skipped, so a stopped stage can be started again. Each stage first
prints an estimate, based on the times measured for A_control.
The computer is kept awake while this runs.
"""

import ctypes
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results" / "experiments"
CONFIGS = ["A_control", "A0_round1_config", "B_no_char_ngrams", "C_epochs200", "D_constrain",
           "E_regex_extractor", "F_symptom_lookup_extractor"]
MINUTES = {"screen": 11, "cv": 30}  # A_control on the owner's laptop (2 cores, no GPU)
EXTRA_C = {"screen": 5, "cv": 25}   # C_epochs200 trains twice as long


def finished(name, stage):
    path = OUT / name / "metrics.json"
    if not path.exists():
        return False
    return stage == "screen" or "cv" in json.loads(path.read_text(encoding="utf-8"))["sets"]


def main():
    stage = sys.argv[1] if len(sys.argv) > 1 else ""
    names = sys.argv[2:] or (CONFIGS if stage == "screen" else [])
    if stage not in MINUTES or not names or set(names) - set(CONFIGS):
        sys.exit(__doc__)
    todo = [n for n in names if not finished(n, stage)]
    estimate = sum(MINUTES[stage] + (EXTRA_C[stage] if n == "C_epochs200" else 0) for n in todo)
    print(f"Stage '{stage}': {len(todo)} config(s) to run, about {estimate} minutes", flush=True)
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # no sleep while running
    option = ["--skip-cv", "--force"] if stage == "screen" else ["--cv-only"]
    for name in todo:
        print(f"=== {name}", flush=True)
        code = subprocess.run([sys.executable, "scripts/evaluate.py", f"experiments/{name}",
                               "--config", f"configs/{name}.yml", *option], cwd=ROOT).returncode
        if code:
            sys.exit(f"{name} failed")


if __name__ == "__main__":
    main()
