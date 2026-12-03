# Simulated-user run: round_0_model

> **SIMULATED USERS.** Every conversation here was produced by `scripts/simulate_users.py` playing invented personas (`sim/personas.yml`) through written scenarios (`sim/scenarios/`). No real users took part. The numbers describe how the bot handles these test conversations, not how real patients would experience it.

- Model: `20261203-164258-atomic-bandwidth`
- Run 2026-12-03T19:44:21 to 2026-12-03T20:30:00, seed 42; 81 scenarios from 20 personas, 28 of them spoken (voice share setting 0.35).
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
| User turns sent | 416 | 277 | 139 |
| Turns with a ground-truth intent | 310 | 198 | 112 |
| Intent accuracy | 0.645 | 0.682 | 0.580 |
| Fallback rate | 0.158 | 0.152 | 0.170 |
| Entity span precision | 0.495 | 0.655 | 0.305 |
| Entity span recall | 0.640 | 0.763 | 0.453 |
| Entity span F1 | 0.558 | 0.705 | 0.365 |
| Entity overlap F1 (looser) | 0.623 | 0.800 | 0.390 |
| Turns where all entity spans were exactly right | 75 / 157 | 56 / 90 | 19 / 67 |
| Small-talk turns answered sensibly | 38 / 101 | 30 / 68 | 8 / 33 |

### Per intent (correct / turns, accuracy)

| Intent | All | Text | Voice |
|---|---:|---:|---:|
| ask_available_doctors | 1 / 1 (1.000) | 1 / 1 (1.000) | - |
| ask_available_slots | 5 / 8 (0.625) | 2 / 4 (0.500) | 3 / 4 (0.750) |
| ask_bot_capabilities | 3 / 8 (0.375) | 2 / 6 (0.333) | 1 / 2 (0.500) |
| book_appointment | 8 / 13 (0.615) | 6 / 9 (0.667) | 2 / 4 (0.500) |
| bot_challenge | 0 / 6 (0.000) | 0 / 5 (0.000) | 0 / 1 (0.000) |
| cancel_appointment | 17 / 21 (0.810) | 14 / 15 (0.933) | 3 / 6 (0.500) |
| check_appointment | 5 / 11 (0.455) | 4 / 9 (0.444) | 1 / 2 (0.500) |
| confirm | 20 / 24 (0.833) | 15 / 17 (0.882) | 5 / 7 (0.714) |
| deny | 1 / 1 (1.000) | - | 1 / 1 (1.000) |
| describe_symptoms | 15 / 24 (0.625) | 10 / 15 (0.667) | 5 / 9 (0.556) |
| find_doctor | 14 / 20 (0.700) | 8 / 10 (0.800) | 6 / 10 (0.600) |
| goodbye | 13 / 23 (0.565) | 10 / 14 (0.714) | 3 / 9 (0.333) |
| greet | 10 / 12 (0.833) | 7 / 8 (0.875) | 3 / 4 (0.750) |
| out_of_scope | 2 / 10 (0.200) | 2 / 9 (0.222) | 0 / 1 (0.000) |
| select_doctor | 44 / 50 (0.880) | 25 / 28 (0.893) | 19 / 22 (0.864) |
| select_option | 18 / 21 (0.857) | 12 / 13 (0.923) | 6 / 8 (0.750) |
| select_time | 13 / 15 (0.867) | 8 / 9 (0.889) | 5 / 6 (0.833) |
| thank_you | 11 / 42 (0.262) | 9 / 26 (0.346) | 2 / 16 (0.125) |

### Most common mix-ups (ground truth -> bot's guess, count)

- `thank_you -> nlu_fallback`: 12
- `out_of_scope -> nlu_fallback`: 7
- `thank_you -> confirm`: 6
- `describe_symptoms -> nlu_fallback`: 6
- `bot_challenge -> nlu_fallback`: 5
- `ask_bot_capabilities -> nlu_fallback`: 5
- `check_appointment -> nlu_fallback`: 5
- `goodbye -> nlu_fallback`: 5
- `goodbye -> describe_symptoms`: 4
- `thank_you -> find_doctor`: 3
- `confirm -> describe_symptoms`: 3
- `cancel_appointment -> select_option`: 2
- `thank_you -> goodbye`: 2
- `find_doctor -> select_doctor`: 2
- `select_option -> greet`: 2

## Form answers

| | All | Text | Voice |
|---|---:|---:|---:|
| Form answers given when the bot asked | 48 | 28 | 20 |
| Planned form answers sent although the bot was not asking (not scored) | 20 | 13 | 7 |
| Slot filled at all | 42 / 48 | 28 / 28 | 14 / 20 |
| Slot filled with the right value | 35 / 48 | 27 / 28 | 8 / 20 |
| Form answer accuracy | 0.729 | 0.964 | 0.400 |
| `appointment_date` right value | 2 / 6 | 2 / 2 | 0 / 4 |
| `appointment_time` right value | 2 / 4 | 2 / 2 | 0 / 2 |
| `feedback_comment` right value | 20 / 20 | 12 / 12 | 8 / 8 |
| `patient_name` right value | 11 / 18 | 11 / 12 | 0 / 6 |

## Goals

| | All scenarios | Text scenarios | Voice scenarios |
|---|---:|---:|---:|
| Goal reached | 22 / 81 (0.272) | 20 / 53 (0.377) | 2 / 28 (0.071) |
| ask_slots | 2 / 8 | 1 / 4 | 1 / 4 |
| book | 3 / 23 | 3 / 14 | 0 / 9 |
| cancel | 9 / 13 | 9 / 9 | 0 / 4 |
| check | 4 / 11 | 4 / 9 | 0 / 2 |
| find_doctor | 3 / 16 | 2 / 9 | 1 / 7 |
| small_talk | 1 / 10 | 1 / 8 | 0 / 2 |

## Feedback buttons (pressed automatically)

The simulator pressed 👍 when the answer under the buttons was what the user wanted (checked against the scenario's goal and ground truth) and 👎 otherwise, then typed a short comment.

| | All | Text scenarios | Voice scenarios |
|---|---:|---:|---:|
| 👍 Helpful | 18 | 17 | 1 |
| 👎 Not helpful | 20 | 12 | 8 |
| Comments after 👎 | 20 | 12 | 8 |

## Known bot issues seen in this run

Details, examples and categories: [`docs/KNOWN_ISSUES.md`](../../../docs/KNOWN_ISSUES.md). Counted automatically by the simulator's detectors; not fixed yet on purpose.

| ID | Issue | Category | Severity | Times seen (text / voice) | Scenarios |
|---|---|---|---|---:|---:|
| KI-1 | Booking confirmed with a doctor who does not exist | action logic (triggered by speech recognition) | high | 0 (0 / 0) | 0 |
| KI-2 | Urgent symptom answered with 'Your symptoms sound mild' | NLU (symptom entity) + action logic (triage) | high | 2 (2 / 0) | 1 |
| KI-3 | Yes-answer to 'Shall I confirm?' not understood as confirm | NLU | medium | 2 (2 / 0) | 1 |
| KI-4 | Symptom sent to the wrong specialty | NLU (symptom entity) + action logic (symptom map) | medium | 9 (8 / 1) | 7 |
| KI-5 | Spoken name transcribed wrongly | speech recognition | medium | 10 (0 / 10) | 10 |
| KI-6 | Whole sentence stored as the patient name | action logic (form slot filling) | medium | 1 (1 / 0) | 1 |
| KI-7 | Choice by position ('the frist one', 'the earliest one') not understood | action logic (option parsing) | low | 2 (1 / 1) | 2 |

## Speech

- Spoken turns: 139; average word error rate of the transcripts (0 = perfect): 0.644.
- Spoken turns where the speech service returned nothing (sent as typed text instead): 0.

## Limits of this run

- The users are simulated: their messages were written by the developer (personas and scenarios) and chosen by a seeded random generator. They do not show how often real patients use each phrasing, language or channel.
- Spoken turns use one synthetic English voice (Piper) and the English speech model; Roman Urdu spoken this way is far harder to transcribe than it would be from a native speaker.
- Ground truth was written by one person; some labels (for example whether "skin" is a specialty) are judgement calls, agreed with the project owner.
- Weekday slots ("Thursday 10:00am") resolve to dates relative to the day of the run, so bot replies differ in their dates between runs.
- Typed turns give the same results on every run with the same model. Spoken turns do not: speech synthesis and recognition produce slightly different transcripts each run, so voice numbers vary between runs of the same model; compare voice results across models with that in mind.
