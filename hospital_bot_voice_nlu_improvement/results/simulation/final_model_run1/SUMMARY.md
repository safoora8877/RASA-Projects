# Simulated-user run: final_model_run1 (first final run)

> **Superseded.** This is the first run against the final bot. It found a bug in the KI-5 name read-back (yes-answers with extra words stored as the patient name; see `comparison.json`). After the fix, the simulation was run again: the final results are in [`../final_model/SUMMARY.md`](../final_model/SUMMARY.md). This run is kept as the record of the bug.

> **SIMULATED USERS.** Every conversation here was produced by `scripts/simulate_users.py` playing invented personas (`sim/personas.yml`) through written scenarios (`sim/scenarios/`). No real users took part. The numbers describe how the bot handles these test conversations, not how real patients would experience it.

- Model: `20261214-141727-sluggish-breakout`
- Run 2026-12-14T14:43:19 to 2026-12-14T15:27:56, seed 42; 81 scenarios from 20 personas, 28 of them spoken (voice share setting 0.35).
- Scenario set fingerprint (SHA-256 of `sim/`): `aadca4d563901aab…`; rerun the same set against a later model with `scripts/simulate_users.py --results-dir results/simulation/<model>`.
- Metric values are rounded to 3 decimals here; `stats.json` has the full values. Counts are exact.

## What the numbers mean

- **Intent accuracy**: of the user messages that have a correct intent written down, how many the bot classified as that intent. Answers typed into a form (a name, a date, a feedback comment) have no intent; they are scored separately as form answers.
- **Fallback rate**: how often the bot was too unsure and fell back to "I didn't understand" (`nlu_fallback`), out of the messages with a ground-truth intent.
- **Entity span precision / recall / F1**: an entity counts as right only if the bot marked exactly the same words as the ground truth (ignoring capital letters and outer punctuation), with the same entity type. Precision = how many of the bot's entities were right; recall = how many of the real entities it found; F1 combines both. The looser *overlap* score also accepts a span that only partly covers the right words (for example "knees" for "knees have been aching"). Canonical values ("bukhar" -> fever) are stored in `turns.jsonl` for a later synonym evaluation but not scored here.
- **Form answer accuracy**: when the bot asked for something in a form (name, date, time, feedback comment), did it fill that slot with the right value. A planned answer sent while the bot was not asking (because an earlier message was misunderstood) is counted separately and not scored.
- **Goal success**: whether the simulated user got what they came for (a booking with the right doctor and name, the right appointment shown or cancelled, the right specialty list, the slots of the right doctor, sensible small-talk replies).
- **Text vs voice**: voice turns were spoken with Piper and transcribed with faster-whisper through the speech service, so they include speech-recognition mistakes.

## Language understanding

| | All | Text | Voice |
|---|---:|---:|---:|
| User turns sent | 415 | 268 | 147 |
| Turns with a ground-truth intent | 306 | 178 | 128 |
| Intent accuracy | 0.892 | 0.955 | 0.805 |
| Fallback rate | 0.039 | 0.017 | 0.070 |
| Entity span precision | 0.657 | 0.760 | 0.507 |
| Entity span recall | 0.804 | 0.950 | 0.603 |
| Entity span F1 | 0.723 | 0.844 | 0.551 |
| Entity overlap F1 (looser) | 0.743 | 0.867 | 0.567 |
| Turns where all entity spans were exactly right | 66 / 117 | 45 / 65 | 21 / 52 |
| Small-talk turns answered sensibly | 81 / 101 | 64 / 68 | 17 / 33 |

### Per intent (correct / turns, accuracy)

| Intent | All | Text | Voice |
|---|---:|---:|---:|
| ask_available_slots | 8 / 8 (1.000) | 4 / 4 (1.000) | 4 / 4 (1.000) |
| ask_bot_capabilities | 8 / 8 (1.000) | 6 / 6 (1.000) | 2 / 2 (1.000) |
| book_appointment | 12 / 13 (0.923) | 9 / 9 (1.000) | 3 / 4 (0.750) |
| bot_challenge | 6 / 6 (1.000) | 5 / 5 (1.000) | 1 / 1 (1.000) |
| cancel_appointment | 18 / 21 (0.857) | 14 / 15 (0.933) | 4 / 6 (0.667) |
| check_appointment | 10 / 11 (0.909) | 8 / 9 (0.889) | 2 / 2 (1.000) |
| confirm | 37 / 42 (0.881) | 15 / 16 (0.938) | 22 / 26 (0.846) |
| deny | 1 / 1 (1.000) | - | 1 / 1 (1.000) |
| describe_symptoms | 24 / 26 (0.923) | 14 / 15 (0.933) | 10 / 11 (0.909) |
| find_doctor | 17 / 20 (0.850) | 11 / 11 (1.000) | 6 / 9 (0.667) |
| goodbye | 19 / 23 (0.826) | 12 / 14 (0.857) | 7 / 9 (0.778) |
| greet | 8 / 12 (0.667) | 7 / 8 (0.875) | 1 / 4 (0.250) |
| out_of_scope | 10 / 10 (1.000) | 9 / 9 (1.000) | 1 / 1 (1.000) |
| select_doctor | 27 / 28 (0.964) | 13 / 13 (1.000) | 14 / 15 (0.933) |
| select_option | 20 / 21 (0.952) | 10 / 10 (1.000) | 10 / 11 (0.909) |
| select_time | 13 / 14 (0.929) | 8 / 8 (1.000) | 5 / 6 (0.833) |
| thank_you | 35 / 42 (0.833) | 25 / 26 (0.962) | 10 / 16 (0.625) |

### Most common mix-ups (ground truth -> bot's guess, count)

- `goodbye -> nlu_fallback`: 3
- `thank_you -> confirm`: 3
- `thank_you -> goodbye`: 2
- `greet -> nlu_fallback`: 2
- `describe_symptoms -> check_appointment`: 1
- `confirm -> ask_bot_capabilities`: 1
- `cancel_appointment -> select_option`: 1
- `cancel_appointment -> nlu_fallback`: 1
- `greet -> select_option`: 1
- `find_doctor -> ask_available_slots`: 1
- `find_doctor -> select_doctor`: 1
- `confirm -> find_doctor`: 1
- `cancel_appointment -> book_appointment`: 1
- `confirm -> nlu_fallback`: 1
- `thank_you -> deny`: 1

## Form answers

| | All | Text | Voice |
|---|---:|---:|---:|
| Form answers given when the bot asked | 45 | 31 | 14 |
| Planned form answers sent although the bot was not asking (not scored) | 8 | 3 | 5 |
| Slot filled at all | 37 / 45 | 31 / 31 | 6 / 14 |
| Slot filled with the right value | 34 / 45 | 28 / 31 | 6 / 14 |
| Form answer accuracy | 0.756 | 0.903 | 0.429 |
| `appointment_date` right value | 1 / 1 | 1 / 1 | 0 / 0 |
| `appointment_time` right value | 1 / 1 | 1 / 1 | 0 / 0 |
| `feedback_comment` right value | 13 / 13 | 7 / 7 | 6 / 6 |
| `patient_name` right value | 19 / 30 | 19 / 22 | 0 / 8 |

## Goals

| | All scenarios | Text scenarios | Voice scenarios |
|---|---:|---:|---:|
| Goal reached | 59 / 81 (0.728) | 46 / 53 (0.868) | 13 / 28 (0.464) |
| ask_slots | 7 / 8 | 4 / 4 | 3 / 4 |
| book | 11 / 23 | 11 / 14 | 0 / 9 |
| cancel | 12 / 13 | 9 / 9 | 3 / 4 |
| check | 6 / 11 | 6 / 9 | 0 / 2 |
| find_doctor | 13 / 16 | 8 / 9 | 5 / 7 |
| small_talk | 10 / 10 | 8 / 8 | 2 / 2 |

## Feedback buttons (pressed automatically)

The simulator pressed 👍 when the answer under the buttons was what the user wanted (checked against the scenario's goal and ground truth) and 👎 otherwise, then typed a short comment.

| | All | Text scenarios | Voice scenarios |
|---|---:|---:|---:|
| 👍 Helpful | 43 | 35 | 8 |
| 👎 Not helpful | 13 | 7 | 6 |
| Comments after 👎 | 13 | 7 | 6 |

## Known bot issues seen in this run

Details, examples and categories: [`docs/KNOWN_ISSUES.md`](../../../docs/KNOWN_ISSUES.md). Counted automatically by the simulator's detectors; not fixed yet on purpose.

| ID | Issue | Category | Severity | Times seen (text / voice) | Scenarios |
|---|---|---|---|---:|---:|
| KI-1 | Booking confirmed with a doctor who does not exist | action logic (triggered by speech recognition) | high | 0 (0 / 0) | 0 |
| KI-2 | Urgent symptom answered with 'Your symptoms sound mild' | NLU (symptom entity) + action logic (triage) | high | 1 (0 / 1) | 1 |
| KI-3 | Yes-answer to 'Shall I confirm?' not understood as confirm | NLU | medium | 3 (1 / 2) | 3 |
| KI-4 | Symptom sent to the wrong specialty | NLU (symptom entity) + action logic (symptom map) | medium | 8 (6 / 2) | 8 |
| KI-5 | Spoken name transcribed wrongly | speech recognition | medium | 11 (0 / 11) | 11 |
| KI-6 | Whole sentence stored as the patient name | action logic (form slot filling) | medium | 3 (3 / 0) | 3 |
| KI-7 | Choice by position ('the frist one', 'the earliest one') not understood | action logic (option parsing) | low | 5 (2 / 3) | 5 |

## Speech

- Spoken turns: 147; average word error rate of the transcripts (0 = perfect): 0.436.
- Spoken turns where the speech service returned nothing (sent as typed text instead): 0.

## Limits of this run

- The users are simulated: their messages were written by the developer (personas and scenarios) and chosen by a seeded random generator. They do not show how often real patients use each phrasing, language or channel.
- Spoken turns use one synthetic English voice (Piper) and the English speech model; Roman Urdu spoken this way is far harder to transcribe than it would be from a native speaker.
- Ground truth was written by one person; some labels (for example whether "skin" is a specialty) are judgement calls, agreed with the project owner.
- Weekday slots ("Thursday 10:00am") resolve to dates relative to the day of the run, so bot replies differ in their dates between runs.
- Typed turns give the same results on every run with the same model. Spoken turns do not: speech synthesis and recognition produce slightly different transcripts each run, so voice numbers vary between runs of the same model; compare voice results across models with that in mind.
