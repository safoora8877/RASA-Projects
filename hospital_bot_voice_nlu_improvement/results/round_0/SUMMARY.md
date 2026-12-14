# Round 0 – baseline NLU evaluation

What was measured: the NLU model exactly as the voice bot shipped it (same
pipeline, same training sentences), before any improvement. The only change
is `random_seed: 42` in `config.yml`, so the numbers can be reproduced.

- Made with `rasa_env\Scripts\python.exe scripts\evaluate.py round_0`
- All numbers below come from [`metrics.json`](metrics.json) (full values) and
  from the Rasa reports, error lists and `fallback_predictions.json` in
  [`cv/`](cv/) and [`test/`](test/). Metric values are shown with 3 decimals;
  counts are exact.
- Charts: `intent_confusion_matrix.png`, `intent_histogram.png`,
  `DIETClassifier_confusion_matrix.png`, `DIETClassifier_histogram.png` in
  both folders.

**Added in round 1:** this model was also scored on the new simulated-user test
sets (`sim_test/`, `voice/`, `voice_clean/`). Those results are in the
[round 1 summary](../round_1/SUMMARY.md).

## How to read the two columns

- **CV (cross-validation)** – the training data in `data/` is cut into 5
  parts; the model is trained 5 times, each time on 4 parts, and tested on the
  part it did not see. Every training sentence is tested once, so this uses
  245 examples. **This is the main number.**
- **Test set** – `eval/test_nlu.yml`, sentences the model never trained on
  (frozen, the same in every round). It has only 63 examples, and most intents
  have between 1 and 3 of them, so one wrong answer can move an intent's F1 a
  lot (for example from 1.000 to 0.000). Use it as a second check, not as the
  headline.
- **CV gap:** Rasa's cross-validation silently leaves out intents that have
  fewer examples than folds. `bot_challenge` has 4 training examples, so it is
  not in the CV numbers at all; it is only measured on the test set.

## Overall results

| Metric | CV (5-fold on data/) | Test set (eval/test_nlu.yml) |
|---|---:|---:|
| Examples evaluated | 245 | 63 |
| Intents evaluated | 17 | 18 |
| Intent accuracy | 0.710 | 0.714 |
| Intent macro F1 | 0.630 | 0.598 |
| Intent weighted F1 | 0.705 | 0.683 |
| Intent errors | 71 | 18 |
| Fallback rate | 0.163 | 0.079 |
| Fallback count | 40 | 5 |
| Entity micro F1 | 0.763 | 0.806 |
| Entity macro F1 | 0.740 | 0.717 |

In simple words:

- **Accuracy** – share of sentences that got the right intent.
- **Macro F1** – the average score of all intents, each intent counting the
  same. It is lower than accuracy because a few small intents score very
  badly.
- **Weighted F1** – the same average, but big intents count more.
- **Fallback rate** – share of sentences where the live bot would not answer
  at all and would reply with its fallback message ("I didn't quite catch
  that ...") instead, because the
  FallbackClassifier found the model's best guess too unsure or too close to
  its second guess. Rasa's own reports hide this (they score the guess
  underneath the fallback), so it is recorded separately. In CV, 30 of the 40
  fallbacks were on sentences the model had wrong anyway (the fallback
  prevented a wrong answer), and 10 were on sentences it had right (a correct
  answer was thrown away).
- **Entity micro F1** – how well the words to pull out (symptom, doctor name,
  date, ...) are found, over all entity words together.

Overall: CV accuracy is 0.710 (174 of 245 sentences right; 71 errors). The
numbers on the two sets are close, so the test set confirms the CV picture.

## Per-intent F1

Sorted by CV F1, weakest first. *n* is the number of examples tested.

| Intent | CV F1 | CV n | Test F1 | Test n |
|---|---:|---:|---:|---:|
| out_of_scope | 0.000 | 6 | 0.000 | 2 |
| thank_you | 0.222 | 6 | 1.000 | 2 |
| goodbye | 0.333 | 11 | 0.500 | 3 |
| ask_available_doctors | 0.400 | 9 | 0.500 | 2 |
| select_doctor | 0.593 | 12 | 0.667 | 3 |
| cancel_appointment | 0.632 | 12 | 0.857 | 3 |
| confirm | 0.650 | 20 | 0.750 | 5 |
| book_appointment | 0.684 | 17 | 0.600 | 5 |
| greet | 0.690 | 15 | 0.750 | 3 |
| deny | 0.720 | 14 | 0.857 | 4 |
| find_doctor | 0.733 | 15 | 0.571 | 3 |
| check_appointment | 0.737 | 11 | 0.000 | 3 |
| ask_available_slots | 0.769 | 6 | 0.500 | 1 |
| ask_bot_capabilities | 0.857 | 7 | 0.000 | 1 |
| describe_symptoms | 0.865 | 36 | 0.857 | 9 |
| select_option | 0.900 | 29 | 0.933 | 7 |
| select_time | 0.923 | 19 | 0.750 | 5 |
| bot_challenge | – (not in CV) | – | 0.667 | 2 |

### Weakest intents (CV)

1. **out_of_scope – 0.000.** None of the 6 off-topic sentences was
   recognised as off-topic. The model always picked a hospital intent
   instead: "tell me a joke" became `book_appointment`, "who is the
   president" and "who won the match" became `ask_available_doctors`. With so
   few examples, the model has no idea what "not about the hospital" looks
   like. 5 of the 40 CV fallbacks were out_of_scope sentences, so the
   fallback sometimes catches them, but not reliably.
2. **thank_you – 0.222.** Thanks are mixed up with `confirm` ("appreciate it",
   "shukriya") and `goodbye` ("thank you"). In the other direction, `greet`
   and `goodbye` sentences are often guessed as `thank_you`. (On the test set
   it scored 1.000, but that is only 2 sentences.)
3. **goodbye – 0.333.** The intent with the most errors (8 of 11). "have a
   good day" and "I'm done" became `describe_symptoms`, "that's all" became
   `confirm`, "see you" and "see you later" became `thank_you`.
4. **ask_available_doctors – 0.400.** Mostly mixed up with `find_doctor`
   ("which doctors are available", "what doctors do you have") – the two
   intents mean almost the same thing.
5. **select_doctor – 0.593.** Mixed up with `book_appointment` ("I prefer
   Dr. Aisha", "I want Dr. Ahmed", "book Dr. Hassan").

On the test set, `check_appointment` also scored 0.000 (all 3 test sentences
wrong: "when is my next appointment", "what's my next appointment", "do I
have anything booked"), although it scores 0.737 in CV. The training
sentences say "check my appointment", "show my appointments" or "upcoming
appointments"; none asks about the *next* appointment or whether anything is
booked.

## Most confused intent pairs

**CV** (from `cv/intent_errors.json`; *true intent → predicted intent*):

| True intent | Predicted as | Count |
|---|---|---:|
| greet | thank_you | 4 |
| book_appointment | select_doctor | 3 |
| confirm | select_option | 3 |
| find_doctor | ask_available_doctors | 3 |
| goodbye | thank_you | 3 |

`metrics.json` keeps the first 5. A sixth pair is tied at 3:
**select_doctor → book_appointment**. Counting both directions, the biggest
mix-ups are:

- **book_appointment ↔ select_doctor: 6.** "set me up with Dr. Nida",
  "schedule me with Dr. Hassan" (booking) look just like "I prefer Dr. Aisha"
  (choosing a doctor). Both are "a verb + a doctor name".
- **ask_available_doctors ↔ find_doctor: 5.** Two intents for the same
  question.
- **greet ↔ thank_you: 4**, **goodbye ↔ thank_you: 4**, **confirm ↔
  thank_you: 4.** Short polite words ("hi", "hello", "aoa", "see you",
  "that's right") all look alike to the model.
- **confirm → select_option: 3.** "confirm", "please proceed", "ok" were read
  as picking an option from a list.

**Test set:** each of the 18 errors is a different pair, each seen once, so
the "top 5" in `metrics.json` is only the first 5 in alphabetical order and
says nothing on its own. The individual errors are in `test/intent_errors.json`
and are used below.

## Entities

| Entity | CV F1 | CV n | Test F1 | Test n |
|---|---:|---:|---:|---:|
| symptom | 0.406 | 45 | 0.444 | 14 |
| patient_id | 0.600 | 6 | – | – |
| appointment_id | 0.600 | 7 | 0.000 | 1 |
| appointment_time | 0.773 | 24 | 1.000 | 6 |
| specialty | 0.900 | 11 | 1.000 | 2 |
| appointment_date | 0.914 | 17 | 0.857 | 4 |
| doctor_name | 0.987 | 40 | 1.000 | 10 |

(The test set has no `patient_id` annotations, so it cannot be scored there.)

### Weakest entities

1. **symptom – 0.406.** By far the weakest, and the most common entity. Two
   reasons:
   - Symptoms the model has not seen are simply not found: "headache",
     "nausea", "diarrhea", "sore throat", "fever", "migraines" were all
     missed in CV. Each symptom appears about once in the data, and there is
     no list of known symptoms.
   - The span is inconsistent in the data, so even a "found" symptom is often
     cut differently: "my knee hurts" → only "knee"; "I have chest pain" →
     only "pain"; "my vision is blurry" → "vision" and "blurry" as two
     symptoms.
   - The model also tags random words as symptoms: "pizza", "president",
     "proceed".
2. **appointment_id and patient_id – 0.600 each.** IDs are often missed
   ("please cancel appointment A1234", "cancel appointment 12345") or given
   the wrong type: "A9081" and "B5567" were tagged as `patient_id` instead of
   `appointment_id`. IDs follow fixed patterns, but nothing tells the model
   that.
3. **appointment_time – 0.773.** Times inside a longer phrase go wrong:
   "Thursday ten am" → only "am"; "Wednesday 2pm" was swallowed into the date.

`doctor_name` (0.987) is close to perfect.

## Predictions from README section 5 (now `docs/BASELINE.md`) vs. the numbers

| README 5 prediction | Shown in round 0? | Evidence |
|---|---|---|
| 5.1 Small intents are weak (`bot_challenge`, `ask_available_slots`, `thank_you`, `ask_bot_capabilities`, `out_of_scope`) | **Partly.** Yes for `out_of_scope` (0.000) and `thank_you` (0.222). **No** for `ask_bot_capabilities` (0.857) and only moderately for `ask_available_slots` (0.769) in CV. `bot_challenge` could not be measured in CV at all. | per-intent table |
| 5.1 `out_of_scope` especially thin | **Yes**, the weakest intent on both sets. | 0.000 / 0.000 |
| 5.1 Duplicates in `select_option` / `confirm` | `confirm` is weak (0.650) and is confused with `select_option`; `select_option` itself is fine (0.900). | confused pairs |
| 5.2 `ask_available_doctors` vs `find_doctor` | **Yes**, 5 confusions in CV, 1 in each direction on the test set. | confused pairs |
| 5.2 `book_appointment` vs `select_doctor` | **Yes**, the biggest confusion (6 in CV). | confused pairs |
| 5.2 `book_appointment` vs `find_doctor` vs `describe_symptoms` | **Partly**: "I'm looking for a doctor" → `describe_symptoms`, "something's wrong with me" → `book_appointment`, test "can you book me in" → `find_doctor`. Single cases, not a big pattern. | error lists |
| 5.2 `confirm` vs `book_appointment` ("book it") | **No.** No `confirm` ↔ `book_appointment` error in CV or on the test set. | error lists |
| 5.2 `deny` vs `cancel_appointment` | **Barely**: one test sentence ("cancel" → `cancel_appointment`), none in CV. | test errors |
| 5.2 `select_option` vs `select_time` | **No.** No error between these two. Number words failed differently ("seven" → `greet`, "six" → `thank_you`). | CV errors |
| 5.2 `select_option` vs bare IDs | **Partly**: bare IDs are misread, but mostly not as `select_option` ("A1234" → `greet`, "P4456" → `confirm`); one case "cancel appointment 12345" → `select_option`. | CV errors |
| 5.2 `ask_bot_capabilities` vs `book_appointment` | **Yes, once**: test "how do I book an appointment" → `book_appointment`. | test errors |
| 5.2 `out_of_scope` vs slot questions | **Yes, once**: test "what time is it" → `ask_available_slots`. | test errors |
| 5.3 `specialization` never annotated | Not measurable (an entity with no examples gets no score). | – |
| 5.3 No synonyms | Not measurable here: entity scores check which words are tagged, not the value they are mapped to. | – |
| 5.3 Inconsistent symptom spans | **Yes**, a main reason for symptom 0.406. | entity errors |
| 5.3 Missing annotations ("[Friday] morning") | **Yes**: the model tagged "morning" in "Friday morning" as a time and was counted wrong, because the data leaves it untagged. | CV entity errors |
| 5.3 Wrong label `[Monday 10am](appointment_date)` | **Yes**, both ways: "Monday 10am" split correctly into date + time was counted wrong, and "Wednesday 2pm" / "Thursday 3pm" were swallowed into one date. | CV entity errors |
| 5.3 Doctor names unevenly covered (Dr. Bilal, Dr. Zara) | **Mostly no**: `doctor_name` scores 0.987; one miss ("choose Dr. Bilal" → only "Dr"). | entity table |
| 5.3 Mixed ID formats, no regex | **Yes**: ID entities at 0.600, IDs tagged with the wrong type. | entity errors |
| 5.3 No symptom lookup table | **Yes**: unseen symptoms are not found at all. | entity errors |
| 5.4 Voice-style sentences missing | Not measured yet: there is no voice test set (`eval/voice_test.yml`) in round 0. | – |

**Not predicted in README 5, but found:** the short social intents (`greet`,
`goodbye`, `thank_you`, `confirm`) are confused with each other a lot, and
`goodbye` has the most errors of any intent. Questions about the *next*
appointment are not understood as `check_appointment`. The fallback would
reject 40 of 245 CV sentences, 10 of them correct ones.
