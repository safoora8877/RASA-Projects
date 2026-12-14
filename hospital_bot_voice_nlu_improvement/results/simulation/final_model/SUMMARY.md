# Simulated users: round 0 bot vs final bot

> **SIMULATED USERS.** Every conversation here was produced by `scripts/simulate_users.py` playing invented personas through written scenarios. No real users took part. The numbers describe how the bot handles these test conversations, not how real patients would experience it.

This run replays **exactly the same 81 scenarios** (same scenario fingerprint, same seed 42, 28 of them spoken) as [`round_0_model`](../round_0_model/SUMMARY.md), against the final bot:

- **round_0_model**: the bot before any change (model `20261203-164258-atomic-bandwidth`), run 2026-12-03.
- **final_model**: the round 3 NLU model plus the bot fixes of `docs/KNOWN_ISSUES.md` (model `20261214-141727-sluggish-breakout`), run 2026-12-14 15:33 to 16:19.

The simulator script was not changed for this run. Numbers come from [`comparison.json`](comparison.json) (made by `scripts/compare_simulation_runs.py`) and the two `stats.json` files. Rates are shown with 3 decimals; counts are exact. "Text" and "voice" mean typed and spoken scenarios (for goals and bookings) or typed and spoken messages (for intents and fallback).

## What changed between the two runs, and what caused it

Two kinds of change happened between round 0 and now:

1. **NLU rounds 1 to 3**: more and better training data, and the round 3 pipeline (symptom lookup extractor, fallback threshold 0.6). These change what the bot *understands*.
2. **Bot fixes** (code in `actions/`, `addons/`, `domain.yml`, `data/rules.yml`): KI-2 (urgent triage, done before this task), and KI-11, KI-1, KI-9, KI-5, KI-10. These change what the bot *does* with what it understood.

The NLU part of the final model is the round 3 NLU model: the bot fixes did not change the NLU training data or `config.yml`. So **intent accuracy and the fallback rate come from the NLU rounds only**. For goals and bookings, both causes play a part; for each changed conversation, `comparison.json` lists which bot-fix behaviours actually happened in it (the `fix_markers`, see the script's docstring). A change with no marker comes from the NLU rounds.

## Results

| Measure | Text: round 0 → final | Voice: round 0 → final | Main cause |
|---|---:|---:|---|
| Goal reached (scenarios) | 20 / 53 (0.377) → 46 / 53 (0.868) | 2 / 28 (0.071) → 14 / 28 (0.500) | mostly NLU rounds (below) |
| Intent accuracy (messages) | 135 / 198 (0.682) → 170 / 178 (0.955) | 65 / 112 (0.580) → 105 / 131 (0.802) | NLU rounds (but see "held out") |
| Fallback rate (messages) | 30 / 198 (0.152) → 3 / 178 (0.017) | 19 / 112 (0.170) → 10 / 131 (0.076) | NLU rounds |
| Conversations with a fallback loop | 5 → 1 | 5 → 1 | NLU rounds |
| … of them not reaching the goal | 5 → 1 | 5 → 1 | NLU rounds |
| Bookings made | 10 → 15 | 4 → 7 | both |
| … with a doctor who does not exist | 0 → 0 | 0 → 0 | – |
| … with the wrong doctor | 7 → 2 | 2 → 2 | both (below) |
| … under the wrong name | 2 → 2 | 4 → 7 | speech recognition (below) |
| Serious-symptom messages | 2 → 1 | 1 → 1 | – |
| … answered with the urgent reply only | 0 → 1 | 0 → 0 | bot fixes KI-2 + KI-11 |

A **fallback loop** is two or more user messages in a row answered with "I didn't quite catch that". The number of messages differs between the runs because the conversations went differently (a misunderstood message makes the bot ask again, which adds turns).

### Held out: the 24 scenarios that were never trained on

In round 1, the messages of 57 of these 81 scenarios became training data. The final NLU model has seen those sentences, so its intent scores on all 81 are **too optimistic**. The other 24 scenarios (listed in `eval/CHANGELOG.md`) were never trained on:

| Held-out scenarios only | Text: round 0 → final | Voice: round 0 → final |
|---|---:|---:|
| Goal reached | 8 / 11 (0.727) → 9 / 11 (0.818) | 1 / 13 (0.077) → 4 / 13 (0.308) |
| Intent accuracy | 27 / 39 (0.692) → 32 / 39 (0.821) | 32 / 58 (0.552) → 52 / 74 (0.703) |
| Fallback rate | 5 / 39 (0.128) → 2 / 39 (0.051) | 10 / 58 (0.172) → 9 / 74 (0.122) |

These smaller gains are the fairer picture of what the NLU rounds achieved on unseen conversations.

## In plain words

- **Goals.** 38 scenarios reach their goal now that did not before (26 text, 12 voice), and none got worse. In **33** of them no bot fix acted at all (22 text, 11 voice): the NLU rounds made the difference. In 5, a bot fix acted as well: KI-1 in `imran_impatient_1`, `kashif_offtopic_4` and `sana_typos_1` (the user named a doctor outside the recommended specialty; the old bot refused, the new one shows that doctor's slots), KI-2/KI-11 in `hamza_mix_1` (Roman Urdu chest pain now gets the urgent reply, then the user books a cardiologist), and KI-9 in `bilal_urdu_4`.
- **Fewer fallback loops** (10 → 2 conversations): the NLU now understands thanks, goodbyes and off-topic messages that it used to reject. The two left are `ali_student_2` (typed) and `tariq_elderly_urdu_1` (spoken Roman Urdu, see KI-8).
- **Wrong doctor, text (7 → 2).** In round 0 the bot booked Dr. Hassan for most of these, after a symptom was sent to the wrong specialty (NLU) or a named doctor was refused because he or she was not in the recommended specialty (bot logic). Of the 6 scenarios behind the 7 round 0 cases, 3 now book the right doctor with the KI-1 fix acting (above), 1 with the KI-2 fix acting (`hamza_mix_1`), and 1 through the NLU alone (`tariq_elderly_urdu_2`: "zara dekh ke batao", Urdu for "just check", was booked as Dr. Zara in round 0 and is now understood as a check). `mehwish_parent_2` is still wrong. The two final cases (`mehwish_parent_2`, and `hira_rambler_3`, which booked nothing in round 0) are KI-4: an itchy rash and palpitations were sent to a General Physician, and the simulated user picked from that list.
- **Wrong doctor, voice (2 → 2).** Both final cases (`hamza_mix_3`, `nadia_formal_3`) wanted Dr. Zara and ended with Dr. Hassan, whom the simulated user picked from a General Physician list itself. In `hamza_mix_3` the KI-9 fix worked ("Did you mean Dr. Sara (Dermatologist) or Dr. Zara (Psychiatrist)?"), but the user's next, garbled answer was read as a new booking request. In `nadia_formal_3` ("Good afternoon, kindly book me in with Dr. Sara", Zara misheard) the bot ignored the named doctor and asked for symptoms: "afternoon" was also tagged as a time, and a booking request with a doctor and a time does not start the booking-with-doctor path. This is a new open issue, KI-12 in `docs/KNOWN_ISSUES.md`.
- **Wrong name, voice (4 → 7).** Speech recognition still mishears names ("Razia Begum" → "Rezia Begum", "Imran Qureshi" → "Iran Kaurashi"). The KI-5 fix reads the name back, but **the simulated user always answers "yes"**, so the simulation cannot show the read-back catching a wrong name. There are more of them because more voice bookings now reach the name question (4 → 7 bookings). Wrong name, text (2 → 2): both are `fatima_chatty_4`, "Fatima Noor, thank you!" stored as the name (KI-6, still open).
- **Non-existent doctor: 0 → 0.** No booking with an unknown doctor happened in either run, so this run cannot show the KI-1 guard. It acted where it could: in `ayesha_elderly_1` "Dr. Kamran" was heard as "Dr. Kiran", and the bot now answers 'I don't have a doctor named "Kiran". The General Physician doctors are: Dr. Hassan, Dr. Nida. Did you mean Dr. Kamran (Orthopedic)?'; the booking is with Dr. Kamran.
- **Urgent triage.** Typed Roman Urdu chest pain (`hamza_mix_1`) was called "mild" in round 0 and now gets the urgent reply and nothing else (bot fixes KI-2 and KI-11). The spoken case (`tariq_elderly_urdu_1`, high blood pressure in Roman Urdu) is still not recognised: the transcript is garbled (KI-8), and "high blood pressure" is not in the bot's urgent phrase list. No urgent reply was sent to a message without a serious symptom.
- **Spoken dates and times (KI-10)** were not tested by this run: in the final run no spoken conversation reached the date or time question of the booking form. The fix is covered by unit tests only.

## A bug found by the first final run

The first final run ([`../final_model_run1/`](../final_model_run1/SUMMARY.md), 14:43 to 15:28) found a bug in the KI-5 name read-back: in 4 voice bookings a yes-answer with extra words was stored as the patient name ("Why, yes, obviously", "Confirmed, please proceed", "Yes please, that would be very kind of you", "Yes, please book it for her"; `final_model_run1/comparison.json`). It was fixed in the commit "Fix KI-5 read-back: a yes with extra words is a yes", and the whole simulation was run again; this folder is that second run. In this run no yes-answer or thank-you was stored as a name.

## Other measures

| Measure | Round 0 | Final | Source |
|---|---:|---:|---|
| 👍 / 👎 pressed (pressed automatically by the simulator) | 18 / 20 | 44 / 17 | `stats.json` `feedback` |
| Spoken messages | 139 | 155 | `stats.json` `speech` |
| Mean word error rate of speech recognition | 0.644 | 0.422 | `stats.json` `speech` |

The speech recognition model is the same in both runs (Whisper `base.en`). The word error rate differs because different messages were spoken: the conversations took other paths.

Known-issue detector counts (KI-1 to KI-7) for this run are in the simulator's report below; their status is in [`docs/KNOWN_ISSUES.md`](../../../docs/KNOWN_ISSUES.md). The KI-3 detector still fires 4 times, but on other messages than the original "yes I think so, okay" (which is now understood): a typed "ya do it" and three garbled Roman Urdu transcripts.

## Limits

- Simulated users, not real ones. They always answer a read-back with "yes", pick the first option when the doctor they want is not offered, and their phrasing was written by the project.
- 57 of the 81 scenarios were used for training (see "held out").
- The scenario sets are small: 53 typed and 28 spoken conversations.

---

The rest of this file is the simulator's own report of this run.

## Simulator report: final_model

> **SIMULATED USERS.** Every conversation here was produced by `scripts/simulate_users.py` playing invented personas (`sim/personas.yml`) through written scenarios (`sim/scenarios/`). No real users took part. The numbers describe how the bot handles these test conversations, not how real patients would experience it.

- Model: `20261214-141727-sluggish-breakout`
- Run 2026-12-14T15:33:15 to 2026-12-14T16:19:19, seed 42; 81 scenarios from 20 personas, 28 of them spoken (voice share setting 0.35).
- Scenario set fingerprint (SHA-256 of `sim/`): `aadca4d563901aab…`; rerun the same set against a later model with `scripts/simulate_users.py --results-dir results/simulation/<model>`.
- Metric values are rounded to 3 decimals here; `stats.json` has the full values. Counts are exact.

### What the numbers mean

- **Intent accuracy**: of the user messages that have a correct intent written down, how many the bot classified as that intent. Answers typed into a form (a name, a date, a feedback comment) have no intent; they are scored separately as form answers.
- **Fallback rate**: how often the bot was too unsure and fell back to "I didn't understand" (`nlu_fallback`), out of the messages with a ground-truth intent.
- **Entity span precision / recall / F1**: an entity counts as right only if the bot marked exactly the same words as the ground truth (ignoring capital letters and outer punctuation), with the same entity type. Precision = how many of the bot's entities were right; recall = how many of the real entities it found; F1 combines both. The looser *overlap* score also accepts a span that only partly covers the right words (for example "knees" for "knees have been aching"). Canonical values ("bukhar" -> fever) are stored in `turns.jsonl` for a later synonym evaluation but not scored here.
- **Form answer accuracy**: when the bot asked for something in a form (name, date, time, feedback comment), did it fill that slot with the right value. A planned answer sent while the bot was not asking (because an earlier message was misunderstood) is counted separately and not scored.
- **Goal success**: whether the simulated user got what they came for (a booking with the right doctor and name, the right appointment shown or cancelled, the right specialty list, the slots of the right doctor, sensible small-talk replies).
- **Text vs voice**: voice turns were spoken with Piper and transcribed with faster-whisper through the speech service, so they include speech-recognition mistakes.

### Language understanding

| | All | Text | Voice |
|---|---:|---:|---:|
| User turns sent | 428 | 273 | 155 |
| Turns with a ground-truth intent | 309 | 178 | 131 |
| Intent accuracy | 0.890 | 0.955 | 0.802 |
| Fallback rate | 0.042 | 0.017 | 0.076 |
| Entity span precision | 0.650 | 0.760 | 0.512 |
| Entity span recall | 0.807 | 0.950 | 0.631 |
| Entity span F1 | 0.720 | 0.844 | 0.566 |
| Entity overlap F1 (looser) | 0.738 | 0.867 | 0.579 |
| Turns where all entity spans were exactly right | 67 / 125 | 45 / 65 | 22 / 60 |
| Small-talk turns answered sensibly | 80 / 101 | 64 / 68 | 16 / 33 |

#### Per intent (correct / turns, accuracy)

| Intent | All | Text | Voice |
|---|---:|---:|---:|
| ask_available_slots | 8 / 8 (1.000) | 4 / 4 (1.000) | 4 / 4 (1.000) |
| ask_bot_capabilities | 8 / 8 (1.000) | 6 / 6 (1.000) | 2 / 2 (1.000) |
| book_appointment | 13 / 13 (1.000) | 9 / 9 (1.000) | 4 / 4 (1.000) |
| bot_challenge | 6 / 6 (1.000) | 5 / 5 (1.000) | 1 / 1 (1.000) |
| cancel_appointment | 19 / 21 (0.905) | 14 / 15 (0.933) | 5 / 6 (0.833) |
| check_appointment | 10 / 11 (0.909) | 8 / 9 (0.889) | 2 / 2 (1.000) |
| confirm | 32 / 38 (0.842) | 15 / 16 (0.938) | 17 / 22 (0.773) |
| deny | 1 / 1 (1.000) | - | 1 / 1 (1.000) |
| describe_symptoms | 26 / 28 (0.929) | 14 / 15 (0.933) | 12 / 13 (0.923) |
| find_doctor | 17 / 20 (0.850) | 11 / 11 (1.000) | 6 / 9 (0.667) |
| goodbye | 18 / 23 (0.783) | 12 / 14 (0.857) | 6 / 9 (0.667) |
| greet | 8 / 12 (0.667) | 7 / 8 (0.875) | 1 / 4 (0.250) |
| out_of_scope | 10 / 10 (1.000) | 9 / 9 (1.000) | 1 / 1 (1.000) |
| select_doctor | 29 / 31 (0.935) | 13 / 13 (1.000) | 16 / 18 (0.889) |
| select_option | 21 / 22 (0.955) | 10 / 10 (1.000) | 11 / 12 (0.917) |
| select_time | 14 / 15 (0.933) | 8 / 8 (1.000) | 6 / 7 (0.857) |
| thank_you | 35 / 42 (0.833) | 25 / 26 (0.962) | 10 / 16 (0.625) |

#### Most common mix-ups (ground truth -> bot's guess, count)

- `goodbye -> nlu_fallback`: 3
- `thank_you -> nlu_fallback`: 2
- `find_doctor -> select_doctor`: 2
- `confirm -> nlu_fallback`: 2
- `thank_you -> confirm`: 2
- `select_doctor -> nlu_fallback`: 2
- `describe_symptoms -> check_appointment`: 1
- `confirm -> ask_bot_capabilities`: 1
- `greet -> confirm`: 1
- `cancel_appointment -> nlu_fallback`: 1
- `greet -> select_option`: 1
- `find_doctor -> nlu_fallback`: 1
- `thank_you -> goodbye`: 1
- `confirm -> find_doctor`: 1
- `goodbye -> deny`: 1

### Form answers

| | All | Text | Voice |
|---|---:|---:|---:|
| Form answers given when the bot asked | 50 | 31 | 19 |
| Planned form answers sent although the bot was not asking (not scored) | 8 | 3 | 5 |
| Slot filled at all | 41 / 50 | 31 / 31 | 10 / 19 |
| Slot filled with the right value | 38 / 50 | 28 / 31 | 10 / 19 |
| Form answer accuracy | 0.760 | 0.903 | 0.526 |
| `appointment_date` right value | 1 / 1 | 1 / 1 | 0 / 0 |
| `appointment_time` right value | 1 / 1 | 1 / 1 | 0 / 0 |
| `feedback_comment` right value | 17 / 17 | 7 / 7 | 10 / 10 |
| `patient_name` right value | 19 / 31 | 19 / 22 | 0 / 9 |

### Goals

| | All scenarios | Text scenarios | Voice scenarios |
|---|---:|---:|---:|
| Goal reached | 60 / 81 (0.741) | 46 / 53 (0.868) | 14 / 28 (0.500) |
| ask_slots | 7 / 8 | 4 / 4 | 3 / 4 |
| book | 11 / 23 | 11 / 14 | 0 / 9 |
| cancel | 13 / 13 | 9 / 9 | 4 / 4 |
| check | 6 / 11 | 6 / 9 | 0 / 2 |
| find_doctor | 13 / 16 | 8 / 9 | 5 / 7 |
| small_talk | 10 / 10 | 8 / 8 | 2 / 2 |

### Feedback buttons (pressed automatically)

The simulator pressed 👍 when the answer under the buttons was what the user wanted (checked against the scenario's goal and ground truth) and 👎 otherwise, then typed a short comment.

| | All | Text scenarios | Voice scenarios |
|---|---:|---:|---:|
| 👍 Helpful | 44 | 35 | 9 |
| 👎 Not helpful | 17 | 7 | 10 |
| Comments after 👎 | 17 | 7 | 10 |

### Known bot issues seen in this run

Details, examples and categories: [`docs/KNOWN_ISSUES.md`](../../../docs/KNOWN_ISSUES.md). Counted automatically by the simulator's detectors; not fixed yet on purpose.

| ID | Issue | Category | Severity | Times seen (text / voice) | Scenarios |
|---|---|---|---|---:|---:|
| KI-1 | Booking confirmed with a doctor who does not exist | action logic (triggered by speech recognition) | high | 0 (0 / 0) | 0 |
| KI-2 | Urgent symptom answered with 'Your symptoms sound mild' | NLU (symptom entity) + action logic (triage) | high | 1 (0 / 1) | 1 |
| KI-3 | Yes-answer to 'Shall I confirm?' not understood as confirm | NLU | medium | 4 (1 / 3) | 4 |
| KI-4 | Symptom sent to the wrong specialty | NLU (symptom entity) + action logic (symptom map) | medium | 9 (6 / 3) | 9 |
| KI-5 | Spoken name transcribed wrongly | speech recognition | medium | 12 (0 / 12) | 12 |
| KI-6 | Whole sentence stored as the patient name | action logic (form slot filling) | medium | 3 (3 / 0) | 3 |
| KI-7 | Choice by position ('the frist one', 'the earliest one') not understood | action logic (option parsing) | low | 5 (2 / 3) | 5 |

### Speech

- Spoken turns: 155; average word error rate of the transcripts (0 = perfect): 0.422.
- Spoken turns where the speech service returned nothing (sent as typed text instead): 0.

### Limits of this run

- The users are simulated: their messages were written by the developer (personas and scenarios) and chosen by a seeded random generator. They do not show how often real patients use each phrasing, language or channel.
- Spoken turns use one synthetic English voice (Piper) and the English speech model; Roman Urdu spoken this way is far harder to transcribe than it would be from a native speaker.
- Ground truth was written by one person; some labels (for example whether "skin" is a specialty) are judgement calls, agreed with the project owner.
- Weekday slots ("Thursday 10:00am") resolve to dates relative to the day of the run, so bot replies differ in their dates between runs.
- Typed turns give the same results on every run with the same model. Spoken turns do not: speech synthesis and recognition produce slightly different transcripts each run, so voice numbers vary between runs of the same model; compare voice results across models with that in mind.
