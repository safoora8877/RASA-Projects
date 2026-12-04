# eval/ changelog

`eval/test_nlu.yml` is the frozen held-out NLU test set. It may only change
when an intent merge or rename has been approved; the same mapping is then
applied to `data/` and to this test set, and logged here.

| Date | Round | Change | Mapping |
|---|---|---|---|
| 2026-12-02 | round_0 | Created with `rasa data split nlu -u data/nlu.yml --training-fraction 0.8 --random-seed 42`. The test part became `eval/test_nlu.yml`; the test examples were removed from `data/nlu.yml` (no other change to it). Rasa's split drops exact duplicate examples, so one of the two identical `number two` lines in `select_option` is not counted; both copies stay in `data/nlu.yml`. | none |

## round_1: simulated-user data

2026-12-04, `scripts/import_reviewed.py`. `eval/test_nlu.yml` was not changed.

- Scenarios: 57 train, 24 test (13 of them because they contain `test_only` turns), seed 42.
- `data/nlu_simulated.yml`: 176 examples (47 from voice).
- `eval/sim_test.yml`: 33 examples (0 from voice).
- `eval/voice_test.yml`: 54 examples (54 from voice), 29 flagged `asr_garbled`.
- not NLU data (button taps): 7
- not NLU data (form answers, feedback taps): 106
- sim_test: removed, already in data/: 4
- sim_test: removed, duplicate within the set: 1
- train: removed, already in data/: 15
- train: removed, already in the new test sets: 1
- train: removed, duplicate within the set: 10
- verdict fix: 17
- verdict ok: 248
- verdict skip: 5
- verdict test_only: 33
- voice_test: removed, duplicate within the set: 4

| Intent | data/nlu_simulated.yml | eval/sim_test.yml | eval/voice_test.yml |
|---|---:|---:|---:|
| ask_available_doctors | 0 | 1 | 0 |
| ask_available_slots | 7 | 0 | 1 |
| ask_bot_capabilities | 7 | 0 | 0 |
| book_appointment | 11 | 0 | 2 |
| bot_challenge | 5 | 1 | 0 |
| cancel_appointment | 10 | 6 | 5 |
| check_appointment | 7 | 3 | 1 |
| confirm | 12 | 2 | 4 |
| deny | 1 | 0 | 0 |
| describe_symptoms | 16 | 2 | 4 |
| find_doctor | 14 | 1 | 5 |
| goodbye | 11 | 3 | 6 |
| greet | 3 | 2 | 3 |
| out_of_scope | 8 | 1 | 0 |
| select_doctor | 20 | 4 | 11 |
| select_option | 11 | 0 | 2 |
| select_time | 8 | 3 | 4 |
| thank_you | 25 | 4 | 6 |

Test scenarios: `ali_student_2`, `ali_student_4`, `ayesha_elderly_1`, `ayesha_returning_1`, `ayesha_returning_2`, `ayesha_returning_3`, `bilal_urdu_1`, `bilal_urdu_3`, `bilal_urdu_4`, `fatima_chatty_1`, `fatima_chatty_2`, `fatima_chatty_4`, `hamza_mix_3`, `hira_rambler_1`, `kiran_urdu_typos_2`, `maryam_caregiver_2`, `nadia_formal_2`, `nadia_formal_3`, `omar_terse_5`, `raza_skeptic_3`, `raza_skeptic_4`, `sana_typos_4`, `tariq_elderly_urdu_1`, `tariq_elderly_urdu_4`

## round_2: intent changes approved by the owner

2026-12-04. Only labels changed, no sentence was added, removed or edited. In
`data/` the first change was made too; it had no bare `cancel`.

| Change | `test_nlu.yml` | `sim_test.yml` | `voice_test.yml` |
|---|---:|---:|---:|
| `ask_available_doctors` → `find_doctor` (merged) | 2 | 1 | 0 |
| bare `cancel`: `deny` → `cancel_appointment` | 1 | 0 | 0 |

Scores of earlier rounds are recomputed with the same mapping in
`results/round_2/comparison.json`, so the rounds can be compared.
