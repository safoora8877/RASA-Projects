# Round 2 – training data fixes

**What changed:** the training data was cleaned and extended. The full list is under
"What was done". Two settings in `config.yml` changed as well; the model itself is
the same as before.

**Result:** intent accuracy is better on every set. Entities improved less: words are
still wrongly marked as symptoms, and heart, skin and bone inside a symptom are
often taken for a specialty (see "What is still weak").

- Made with `scripts/evaluate.py round_2` and `scripts/compare_rounds.py round_0 round_1 round_2`.
- Numbers come from [`comparison.json`](comparison.json) and [`metrics.json`](metrics.json),
  shown with 3 decimals. Counts are exact.
- Two intent labels changed in this round, so rounds 0 and 1 were scored again
  with the new labels. Their numbers here differ a little from their own summaries.

## Rounds 0, 1 and 2

Each cell is round 0 → round 1 → round 2.

| Set | Examples | Intent accuracy | Macro F1 | Entity F1 | Fallback rate |
|---|---:|---:|---:|---:|---:|
| CV (5-fold on `data/`) | 245 → 425 → 663 | 0.731 → 0.781 → 0.795 | 0.648 → 0.743 → 0.783 | 0.763 → 0.845 → 0.848 | 0.163 → 0.082 → 0.051 |
| Test set (`eval/test_nlu.yml`) | 63 | 0.762 → 0.794 → 0.825 | 0.640 → 0.727 → 0.768 | 0.806 → 0.806 → 0.870 | 0.079 → 0.048 → 0.016 |
| Simulated users, typed (`eval/sim_test.yml`) | 33 | 0.667 → 0.758 → 0.818 | 0.578 → 0.709 → 0.830 | 0.769 → 0.833 → 0.824 | 0.152 → 0.030 → 0.061 |
| Simulated users, voice (`eval/voice_test.yml`) | 54 | 0.593 → 0.630 → 0.685 | 0.527 → 0.569 → 0.632 | 0.377 → 0.667 → 0.696 | 0.148 → 0.093 → 0.056 |
| Voice without unreadable transcripts (`asr_garbled`) | 25 | 0.800 → 0.880 → 0.960 | 0.731 → 0.828 → 0.956 | 0.588 → 0.766 → 0.792 | 0.040 → 0.000 → 0.000 |

CV uses different sentences in each round, because the training data grew. On the
**same 241 original sentences** accuracy went 0.726 → 0.817 → 0.855
(errors 66 → 44 → 35).
On the 421 sentences shared by rounds 1 and 2 it went 0.779 → 0.819.

## What was done

1. Removed 5 duplicate examples.
2. `specialty` is now used everywhere; the unused `specialization` was removed.
3. "Dr. Nida" is now one entity. The tokenizer drops the dot, and Rasa then split the
   name in two; one setting in `config.yml` stops that. Doctor names have a lookup
   table and synonyms, generated from `DOCTORS` (`data/nlu_doctors.yml`).
4. Specialty words ("heart doctor", "dil ka doctor") become the exact names in `DOCTORS`.
5. Parts of the day, numeric dates, short days ("sat") and Roman Urdu days and times
   are labelled.
6. Symptom lookup table (including the bot's own symptom list), Roman Urdu symptoms, and
   examples where over-tagged words such as "back" and "hain" are not symptoms.
7. Patterns for appointment and patient IDs.
8. More examples for weak intents. Every intent now has at least 20.
9. `ask_available_doctors` was merged into `find_doctor`. A bare "cancel" now means
   `cancel_appointment`. The other overlaps stay separate, with clearer examples.
   These are the owner's decisions; `eval/CHANGELOG.md` lists the label changes.
10. All tests pass. Booking, checking and cancelling were tried on the running bot.

All new hand-written examples are in `data/nlu_augmented.yml`
(242 sentences).

**Found while testing:** "hmm" and "mmm" were first taken for "yes", which could have
booked an appointment by accident. Filler sounds now count as `out_of_scope`.

## What is still weak

- **Specialty inside a symptom.** "My heart is pounding" is often still marked as the
  Cardiologist specialty when the model has not seen that sentence. On sentences both
  rounds tested, specialty did not get worse (table below). The lower CV score comes
  from the new, harder examples.
- **Over-tagged symptoms** did not improve. On the same sentences, fewer symptoms are
  missed (20 → 17), but more sentences have a word wrongly marked as a symptom (16 → 19).
- **goodbye, thank_you and greet** score lower in CV. For goodbye, 9 of the 17 mistakes
  are in the 13 new sentences ("gtg", "ttyl"), but its older sentences also got worse
  (5 → 8 mistakes). It is mostly mixed up with thank_you.
- **Typed simulated set:** intent accuracy rose, but entity F1 fell slightly
  (0.833 → 0.824) and the fallback rate went up (0.030 → 0.061).
- **book_appointment** is still mixed up with `select_doctor` and `select_time` when the
  sentence names a doctor, a day or a time.
- **Unreadable voice transcripts** are a speech-recognition problem
  ([`docs/KNOWN_ISSUES.md`](../../docs/KNOWN_ISSUES.md), KI-8 and KI-9) and were left alone.
- **Roman Urdu chest pain** was left out on purpose. The bot would answer that the symptoms
  "sound mild" (KI-2), so that is fixed first.
- The voice and typed test sets are small, so a few sentences move a score a lot.
- The symptom lookup table contains the bot's own symptom list, so it can include
  symptoms that also occur in the test sentences. That helps the symptom score a little.

## Entity mistakes on the same sentences (CV)

Number of sentences with a mistake, on the 421 sentences that rounds 1 and 2 share.

| Entity | Missed: round 1 → 2 | Wrongly added: round 1 → 2 |
|---|---:|---:|
| appointment_date | 2 → 0 | 1 → 1 |
| appointment_id | 3 → 2 | 0 → 1 |
| appointment_time | 5 → 2 | 10 → 0 |
| doctor_name | 2 → 1 | 5 → 2 |
| patient_id | 3 → 1 | 1 → 0 |
| specialty | 5 → 3 | 3 → 3 |
| symptom | 20 → 17 | 16 → 19 |

## Per intent (CV F1)

| Intent | Round 0 | Round 1 | Round 2 |
|---|---:|---:|---:|
| ask_available_slots | 0.769 | 0.500 | 0.646 |
| ask_bot_capabilities | 0.857 | 0.688 | 0.687 |
| book_appointment | 0.684 | 0.730 | 0.784 |
| bot_challenge | – | 0.667 | 0.844 |
| cancel_appointment | 0.632 | 0.864 | 0.915 |
| check_appointment | 0.737 | 0.909 | 0.862 |
| confirm | 0.650 | 0.719 | 0.831 |
| deny | 0.720 | 0.593 | 0.767 |
| describe_symptoms | 0.865 | 0.792 | 0.816 |
| find_doctor | 0.800 | 0.840 | 0.862 |
| goodbye | 0.333 | 0.739 | 0.600 |
| greet | 0.690 | 0.757 | 0.696 |
| out_of_scope | 0.000 | 0.400 | 0.620 |
| select_doctor | 0.593 | 0.812 | 0.895 |
| select_option | 0.900 | 0.886 | 0.864 |
| select_time | 0.923 | 0.893 | 0.902 |
| thank_you | 0.222 | 0.852 | 0.721 |

`bot_challenge` had too few examples for CV in round 0.

## Per entity (CV F1)

| Entity | Round 0 | Round 1 | Round 2 |
|---|---:|---:|---:|
| appointment_date | 0.914 | 0.962 | 0.882 |
| appointment_id | 0.600 | 0.846 | 0.844 |
| appointment_time | 0.773 | 0.817 | 0.883 |
| doctor_name | 0.987 | 0.984 | 0.981 |
| patient_id | 0.600 | 0.600 | 0.875 |
| specialty | 0.900 | 0.808 | 0.725 |
| symptom | 0.406 | 0.652 | 0.681 |

## Per intent on the test sets (F1, round 2)

Intents that are not in a set are shown as –. The sets have few sentences per intent.

| Intent | Test | Simulated, typed | Simulated, voice | Voice, readable only |
|---|---:|---:|---:|---:|
| ask_available_slots | 0.500 | – | 0.667 | 1.000 |
| ask_bot_capabilities | 0.000 | – | – | – |
| book_appointment | 0.444 | – | 0.000 | – |
| bot_challenge | 1.000 | 1.000 | – | – |
| cancel_appointment | 1.000 | 1.000 | 0.800 | 1.000 |
| check_appointment | 1.000 | 0.667 | 0.500 | 1.000 |
| confirm | 0.889 | 0.800 | 0.750 | 1.000 |
| deny | 1.000 | – | – | – |
| describe_symptoms | 1.000 | 0.500 | 0.727 | 0.800 |
| find_doctor | 0.889 | 0.800 | 0.667 | 1.000 |
| goodbye | 0.800 | 1.000 | 0.400 | 1.000 |
| greet | 0.667 | 0.667 | 0.500 | 0.667 |
| out_of_scope | 0.500 | 1.000 | – | – |
| select_doctor | 0.750 | 0.857 | 0.818 | 1.000 |
| select_option | 0.875 | – | 0.800 | 1.000 |
| select_time | 0.750 | 1.000 | 0.857 | 1.000 |
| thank_you | 1.000 | 0.667 | 0.727 | 1.000 |
