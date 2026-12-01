# eval/ changelog

`eval/test_nlu.yml` is the frozen held-out NLU test set. It may only change
when an intent merge or rename has been approved; the same mapping is then
applied to `data/` and to this test set, and logged here.

| Date | Round | Change | Mapping |
|---|---|---|---|
| 2026-12-02 | round_0 | Created with `rasa data split nlu -u data/nlu.yml --training-fraction 0.8 --random-seed 42`. The test part became `eval/test_nlu.yml`; the test examples were removed from `data/nlu.yml` (no other change to it). Rasa's split drops exact duplicate examples, so one of the two identical `number two` lines in `select_option` is not counted; both copies stay in `data/nlu.yml`. | none |
