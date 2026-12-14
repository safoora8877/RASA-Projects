"""Run the Rasa CLI for evaluation with three additions (used by evaluate.py).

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

3. Writes predictions.json next to that file: for every evaluated message the
   true intent, the intent ranking before any fallback, and the entity label of
   every token (true and per extractor).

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
        ranking = [{"name": i["name"], "confidence": float(i["confidence"])}
                   for i in prediction.get("intent_ranking", []) if i["name"] != "nlu_fallback"]
        records.append({"text": prediction.get("text"), "fallback": bool(decision),
                        "ranking": ranking[:3]})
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


_get_eval_data = nlu_test.get_eval_data


def spans(entities):
    return [{k: e.get(k) for k in ("entity", "start", "end", "extractor") if k in e} for e in entities]


async def get_eval_data_recorded(processor, test_data):
    first = len(records)
    result = await _get_eval_data(processor, test_data)
    if state["collect"]:
        intents, _, entities = result
        for record, intent in zip(records[first:], intents):
            record["intent"] = intent.intent_target
        for record, entity in zip(records[first:], entities):
            extractors = {e["extractor"] for e in entity.entity_predictions}
            aligned = nlu_test.align_entity_predictions(entity, extractors)
            record.update(entities=spans(entity.entity_targets),
                          predicted_entities=spans(entity.entity_predictions),
                          token_labels=aligned["target_labels"],
                          predicted_token_labels=aligned["extractor_labels"])
    return result


nlu_test.get_eval_data = get_eval_data_recorded
fallback_classifier.is_fallback_classifier_prediction = is_fallback_recorded
nlu_test.combine_result = combine_result_marked


def write_records():
    path = os.environ.get("FALLBACK_LOG")
    if path:
        with open(path, "w", encoding="utf-8") as f:
            json.dump([{k: r[k] for k in ("text", "fallback")} for r in records],
                      f, indent=1, ensure_ascii=False)
        with open(os.path.join(os.path.dirname(path), "predictions.json"), "w", encoding="utf-8") as f:
            f.write("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n]\n")


atexit.register(write_records)

from rasa.__main__ import main  # noqa: E402

sys.argv = ["rasa"] + sys.argv[1:]
main()
