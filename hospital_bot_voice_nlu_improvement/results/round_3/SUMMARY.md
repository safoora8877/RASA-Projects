# Round 3 – pipeline experiments

**What changed:** seven pipeline configs were compared on the same training data. The winner adds an
extractor that finds symptoms in the symptom lookup table. The fallback threshold went
from 0.4 to 0.6. Details: [`results/experiments/SUMMARY.md`](../experiments/SUMMARY.md).

**Result:** intent recognition did not improve. Cross-validation macro F1 is 0.770 (round 2:
0.783); the held-out sets moved by at most a few sentences. Symptom recognition is better.

- Made with `scripts/evaluate.py round_3` and
  `scripts/compare_rounds.py round_0 round_1 round_2 round_3`.
- Numbers come from [`comparison.json`](comparison.json), shown with 3 decimals. Counts are
  exact.
- **Rounds 0 and 1 were rescored with the round 2 labels** (two labels changed in round 2,
  see `eval/CHANGELOG.md`). Their numbers differ a little from their own summaries.

## Rounds 0 to 3

Each cell is round 0 → 1 → 2 → 3. **Macro F1 is the main number.**

| Set | Examples | Macro F1 | Intent accuracy | Entity F1 | Fallback rate |
|---|---:|---:|---:|---:|---:|
| CV (5-fold on `data/`) | 245 → 425 → 663 → 671 | **0.648 → 0.743 → 0.783 → 0.770** | 0.731 → 0.781 → 0.795 → 0.788 | 0.763 → 0.845 → 0.848 → 0.896 | 0.163 → 0.082 → 0.051 → 0.100 |
| Test set (`eval/test_nlu.yml`) | 63 | **0.640 → 0.727 → 0.768 → 0.800** | 0.762 → 0.794 → 0.825 → 0.857 | 0.806 → 0.806 → 0.870 → 0.959 | 0.079 → 0.048 → 0.016 → 0.095 |
| Simulated users, typed (`eval/sim_test.yml`) | 33 | **0.578 → 0.709 → 0.830 → 0.837** | 0.667 → 0.758 → 0.818 → 0.818 | 0.769 → 0.833 → 0.824 → 0.800 | 0.152 → 0.030 → 0.061 → 0.182 |
| Simulated users, voice (`eval/voice_test.yml`) | 54 | **0.527 → 0.569 → 0.632 → 0.720** | 0.593 → 0.630 → 0.685 → 0.722 | 0.377 → 0.667 → 0.696 → 0.754 | 0.148 → 0.093 → 0.056 → 0.185 |
| Voice, readable transcripts only | 25 | **0.731 → 0.828 → 0.956 → 0.956** | 0.800 → 0.880 → 0.960 → 0.960 | 0.588 → 0.766 → 0.792 → 0.857 | 0.040 → 0.000 → 0.000 → 0.000 |

Entity F1 of round 3 counts all extractors together, because that is what the bot gets. CV uses
different sentences in each round, because the training data grew. On the same
241 original sentences, CV accuracy went 0.726 → 0.817 → 0.855 → 0.859.
The test and simulated sets are small: differences of 1–3 sentences are not meaningful.

## Data and config are two different changes

After round 2, commit `17c5a2a` (the KI-2 fix) also added to the training data:
8 Roman Urdu chest-pain examples, 4 synonyms and 1 lookup table entry. Round 3 therefore
compares **round 2 data + these additions** with round 2. All configs used this same data.

The control config is the round 2 config on the round 3 data. It shows how much of the
difference came from the data. Each cell is round 2 → control (data only) → round 3
(data + config):

| Set | Macro F1 | Entity F1 | Fallback rate |
|---|---:|---:|---:|
| CV (5-fold on `data/`) | 0.783 → 0.770 → 0.770 | 0.848 → 0.870 → 0.896 | 0.051 → 0.040 → 0.100 |
| Test set (`eval/test_nlu.yml`) | 0.768 → 0.800 → 0.800 | 0.870 → 0.899 → 0.959 | 0.016 → 0.048 → 0.095 |
| Simulated users, typed (`eval/sim_test.yml`) | 0.830 → 0.837 → 0.837 | 0.824 → 0.800 → 0.800 | 0.061 → 0.061 → 0.182 |
| Simulated users, voice (`eval/voice_test.yml`) | 0.632 → 0.720 → 0.720 | 0.696 → 0.754 → 0.754 | 0.056 → 0.093 → 0.185 |
| Voice, readable transcripts only | 0.956 → 0.956 → 0.956 | 0.792 → 0.857 → 0.857 | 0.000 → 0.000 → 0.000 |

- **Intents:** identical for the control and round 3, so every difference from round 2 comes from
  the data, including the changed cross-validation folds.
- **Entities:** the CV gain from the control to round 3 comes from the new extractor. It is
  likely too optimistic, because the lookup table contains symptoms that also occur in the
  tested sentences.
- **Fallback:** the increase comes mostly from the new threshold, on purpose: the bot asks
  again instead of acting on an unsure guess.

## What is still weak

- **Intent mix-ups** did not improve. On the 663 sentences that rounds 2 and 3 both
  tested in CV, there were 136 errors in round 2 and 142 in round 3.
- **Over-tagged symptoms** hardly changed: the new extractor can only add symptoms, not
  remove wrong ones (see below).
- **Unreadable voice transcripts** are a speech-recognition problem (KI-8 and KI-9 in
  [`docs/KNOWN_ISSUES.md`](../../docs/KNOWN_ISSUES.md)).
- **Future work:** the LaBSE language model and Rasa's comparison mode were skipped because
  the hardware is CPU-only (2 cores).

## Entity mistakes on the same sentences (CV)

Number of sentences with a mistake, on the 663 sentences that rounds 2 and 3 share.

| Entity | Missed: round 2 → 3 | Wrongly added: round 2 → 3 |
|---|---:|---:|
| appointment_date | 9 → 8 | 3 → 1 |
| appointment_id | 3 → 3 | 3 → 5 |
| appointment_time | 10 → 7 | 5 → 9 |
| doctor_name | 4 → 2 | 4 → 4 |
| patient_id | 2 → 2 | 0 → 1 |
| specialty | 9 → 7 | 10 → 8 |
| symptom | 30 → 11 | 31 → 29 |

## Per intent (CV F1)

| Intent | Round 0 | Round 1 | Round 2 | Round 3 |
|---|---:|---:|---:|---:|
| ask_available_slots | 0.769 | 0.500 | 0.646 | 0.623 |
| ask_bot_capabilities | 0.857 | 0.688 | 0.687 | 0.687 |
| book_appointment | 0.684 | 0.730 | 0.784 | 0.789 |
| bot_challenge | – | 0.667 | 0.844 | 0.816 |
| cancel_appointment | 0.632 | 0.864 | 0.915 | 0.900 |
| check_appointment | 0.737 | 0.909 | 0.862 | 0.814 |
| confirm | 0.650 | 0.719 | 0.831 | 0.727 |
| deny | 0.720 | 0.593 | 0.767 | 0.787 |
| describe_symptoms | 0.865 | 0.792 | 0.816 | 0.861 |
| find_doctor | 0.800 | 0.840 | 0.862 | 0.865 |
| goodbye | 0.333 | 0.739 | 0.600 | 0.657 |
| greet | 0.690 | 0.757 | 0.696 | 0.683 |
| out_of_scope | 0.000 | 0.400 | 0.620 | 0.500 |
| select_doctor | 0.593 | 0.812 | 0.895 | 0.874 |
| select_option | 0.900 | 0.886 | 0.864 | 0.886 |
| select_time | 0.923 | 0.893 | 0.902 | 0.907 |
| thank_you | 0.222 | 0.852 | 0.721 | 0.723 |

`bot_challenge` had too few examples for CV in round 0.

## Per entity (CV F1)

| Entity | Round 0 | Round 1 | Round 2 | Round 3 |
|---|---:|---:|---:|---:|
| appointment_date | 0.914 | 0.962 | 0.882 | 0.911 |
| appointment_id | 0.600 | 0.846 | 0.844 | 0.826 |
| appointment_time | 0.773 | 0.817 | 0.883 | 0.903 |
| doctor_name | 0.987 | 0.984 | 0.981 | 0.987 |
| patient_id | 0.600 | 0.600 | 0.875 | 0.824 |
| specialty | 0.900 | 0.808 | 0.725 | 0.777 |
| symptom | 0.406 | 0.652 | 0.681 | 0.849 |
