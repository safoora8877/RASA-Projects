"""Run the Rasa CLI for evaluation with two additions (used by evaluate.py).

1. Seeds Python's and numpy's global random generators. Rasa 3.6 builds the
   cross-validation folds with StratifiedKFold(shuffle=True) and no
   random_state, so without this the folds change on every run.

2. Records the FallbackClassifier's decision for every evaluated test
   message. `rasa test nlu` undoes fallback predictions before scoring
   (rasa/nlu/test.py, get_eval_data), so its reports never show how often the
   live bot would answer with nlu_fallback. The decisions are written as JSON
   to the path in the environment variable FALLBACK_LOG.
   In cross-validation Rasa also parses each fold's training data; those
   parses are skipped, only the held-out fold messages are recorded.

Usage: python scripts/rasa_eval_runner.py <rasa arguments...>
"""

import atexit
import json
import os
import random
import sys

import numpy

SEED = 42
random.seed(SEED)
numpy.random.seed(SEED)

import rasa.nlu.test as nlu_test  # noqa: E402
from rasa.nlu.classifiers import fallback_classifier  # noqa: E402

records = []
state = {"collect": True}

_is_fallback = fallback_classifier.is_fallback_classifier_prediction
_combine_result = nlu_test.combine_result


def is_fallback_recorded(prediction):
    decision = _is_fallback(prediction)
    if state["collect"]:
        records.append({"text": prediction.get("text"), "fallback": bool(decision)})
    return decision


async def combine_result_marked(*args, **kwargs):
    # 6th positional argument / intent_results is only passed for the test fold.
    test_fold = (len(args) > 5 and args[5] is not None) or (
        kwargs.get("intent_results") is not None
    )
    state["collect"] = test_fold
    try:
        return await _combine_result(*args, **kwargs)
    finally:
        state["collect"] = True


fallback_classifier.is_fallback_classifier_prediction = is_fallback_recorded
nlu_test.combine_result = combine_result_marked


def write_records():
    path = os.environ.get("FALLBACK_LOG")
    if path:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=1, ensure_ascii=False)


atexit.register(write_records)

from rasa.__main__ import main  # noqa: E402

sys.argv = ["rasa"] + sys.argv[1:]
main()
