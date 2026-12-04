# baseline before NLU improvement

This folder tracks the final internship task for the hospital chatbot:

> Continuously evaluate and improve the NLU model. Collect user feedback and
> iterate on intent recognition and entity extraction. Utilize machine
> learning techniques for model enhancement.

This README records the **starting point** (baseline) of the bot before any
NLU changes are made, so every later improvement can be measured against it.
Only free and open-source tools are used for this task (Rasa Open Source,
scikit-learn, faster-whisper, etc.). No Rasa X / Rasa Pro and no paid APIs.

The baseline bot is the voice-phase project in [`../hospital_bot_voice`](../hospital_bot_voice)
(basic bot → Telegram → voice input with speech recognition and Alexa).
This folder starts as a copy of that project, and all NLU work happens here;
`../hospital_bot_voice` itself is left unchanged. The `config.yml` and `data/`
folder as first copied here are the baseline described below.

- The voice project's own README is kept in
  [`docs/VOICE_BOT_README.md`](docs/VOICE_BOT_README.md).
- The commands that work in this folder are in [`docs/RUNNING.md`](docs/RUNNING.md).

---

## 1. Versions

| Component | Version |
|---|---|
| Python | 3.10.1 (both `rasa_env` and `speech_env`) |
| Rasa Open Source | 3.6.21 |
| Rasa SDK (action server) | 3.6.2 |
| TensorFlow | 2.12.0 |
| scikit-learn | 1.1.3 |
| Training data format | `version: "3.1"` |
| Speech-to-text | faster-whisper 1.2.1 (model `base.en`, offline) |
| Text-to-speech | piper-tts 1.8.0 (offline), pyttsx3 2.99 fallback |
| Telegram client lib | aiogram 2.15 |

Rasa and the speech service run in two separate virtual environments because
Rasa pins numpy 1.23.5 / TensorFlow 2.12 while faster-whisper needs numpy 2.

## 2. Baseline `config.yml`

```yaml
recipe: default.v1
language: en

pipeline:
- name: WhitespaceTokenizer
- name: RegexFeaturizer
- name: LexicalSyntacticFeaturizer
- name: CountVectorsFeaturizer
- name: CountVectorsFeaturizer
  analyzer: char_wb
  min_ngram: 1
  max_ngram: 4
- name: DIETClassifier
  epochs: 100
- name: FallbackClassifier
  threshold: 0.4
  ambiguity_threshold: 0.1
- name: EntitySynonymMapper
- name: ResponseSelector
  epochs: 100

policies:
- name: MemoizationPolicy
- name: RulePolicy
- name: TEDPolicy
  max_history: 5
  epochs: 100
```

Notes on the pipeline:
- **DIETClassifier** does both intent classification and entity extraction
  (there is no separate entity extractor such as CRF or Duckling).
- **FallbackClassifier** sends low-confidence / ambiguous predictions to
  `nlu_fallback`, handled by the rule `Fallback on confusion` →
  `action_fallback_reply`.
- **RegexFeaturizer** is in the pipeline but the NLU data has no `regex:` or
  `lookup:` entries, so it currently adds nothing.
- **EntitySynonymMapper** is in the pipeline but no `synonym:` entries exist.
- **ResponseSelector** is in the pipeline but there are no retrieval intents
  (`faq/...`, `chitchat/...`), so it is unused.
- No pre-trained word embeddings are used (only sparse count features).

**Change for reproducibility (round_0):** `random_seed: 42` was added to
`DIETClassifier` and `ResponseSelector` in `config.yml`, so training the same
data with the same config gives the same model in every evaluation round.
Nothing else in the pipeline changed. `scripts/evaluate.py` also seeds the
cross-validation folds with 42, because Rasa 3.6 shuffles them without a seed.

## 3. Intents and entities (baseline)

### Intents — 19 declared, 18 with training data, 313 examples total

| Intent | Examples | Examples with entity annotations |
|---|---:|---:|
| describe_symptoms | 45 | 33 |
| select_option | 37 | 0 |
| confirm | 25 | 0 |
| select_time | 24 | 24 |
| book_appointment | 22 | 6 |
| greet | 18 | 0 |
| deny | 18 | 0 |
| find_doctor | 18 | 11 |
| select_doctor | 15 | 15 |
| cancel_appointment | 15 | 9 |
| goodbye | 14 | 0 |
| check_appointment | 14 | 6 |
| ask_available_doctors | 11 | 0 |
| thank_you | 8 | 0 |
| ask_bot_capabilities | 8 | 0 |
| out_of_scope | 8 | 0 |
| ask_available_slots | 7 | 5 |
| bot_challenge | 6 | 0 |
| start | 0 | – (sent as `/start` by Telegram / Alexa launch) |

### Entities — 8 declared

| Entity | Annotated examples | Notes |
|---|---:|---|
| symptom | 33 | all in `describe_symptoms` |
| doctor_name | 27 | `book_appointment`, `select_doctor`, `ask_available_slots`, `cancel_appointment` |
| appointment_date | 20 | day names + "tomorrow" only |
| appointment_time | 20 | |
| specialty | 11 | all in `find_doctor` |
| appointment_id | 8 | |
| patient_id | 6 | |
| specialization | **0** | declared in `domain.yml`, never annotated |

## 4. How Telegram and voice are wired in

| Part | File(s) | What it does |
|---|---|---|
| Channel config | `credentials.yml` (gitignored), `credentials.example.yml` | Enables `rest`, the custom Telegram channel and the Alexa channel |
| Telegram | `addons/telegram_fixed.py` | Custom `TelegramInputFixed` channel (fixes "Event loop is closed" in Rasa 3.6). Downloads Telegram voice notes, sends them to the speech service `/stt`, replies "I heard: ...", then passes the text to Rasa with metadata `{"input_mode": "voice"}` (typed text gets `"text"`) |
| Speech service | `speech_service/server.py`, `speech_service/vocabulary.py`, `speech_service/download_voice.py` | Local Flask service on port 5070 (own venv `speech_env`): `/stt` with faster-whisper, `/tts` with Piper/pyttsx3. `vocabulary.py` gives Whisper hints with doctor names and specialties |
| Transcript cleanup | `addons/speech_text.py` | `clean_transcript()` fixes common speech errors before NLU (doctor names, "A P T 3" → appointment IDs); `to_speech_text()` turns bot replies into speakable text |
| Web widget | `web/index.html` | Talks to Rasa via `/webhooks/rest/webhook`; mic button records with `MediaRecorder`, sends audio to `http://localhost:5070/stt`, then sends the transcript with `input_mode: "voice"`; plays replies through `/tts` |
| Alexa | `addons/alexa_connector.py`, `alexa/interaction_model.json` | Custom `AlexaInput` channel at `/webhooks/alexa/webhook`; maps Alexa intents to Rasa intents (e.g. `BookAppointmentIntent` → `/book_appointment`) and free speech (`CatchAllIntent`) to normal NLU |
| Actions | `actions/actions.py` | Reads `input_mode` from message metadata to adapt replies for voice |

So voice input from every channel ends up as plain text going through the
**same NLU model** as typed text. That makes NLU quality important for voice:
Whisper output is lowercase-ish, has no or different punctuation and can
mishear names.

## 5. Problems found in the baseline NLU data

### 5.1 Too few examples
Rasa recommends at least 10–15 varied examples per intent. Below that:
- `bot_challenge` (6), `ask_available_slots` (7), `thank_you` (8),
  `ask_bot_capabilities` (8), `out_of_scope` (8).
- `out_of_scope` is especially thin for a voice bot, where random speech and
  background noise are common.
- `select_option` (37) and `confirm` (25) look large but contain duplicates
  after normalisation (`two` / `Two.`, `the second one` / `the second one.`,
  `number two` twice, `yes` / `Yes.`, `no` / `No.`), so the real variety is
  lower.

### 5.2 Overlapping / confusable intents
- **`ask_available_doctors` vs `find_doctor`** — almost the same meaning:
  "which doctors are available" / "which doctors do you have",
  "show me available doctors" / "show me your doctors",
  "show me the doctors list" / "who are your doctors".
- **`book_appointment` vs `select_doctor`** — "I'd like to see [Dr. Sara]" vs
  "can I see [Dr. Hassan]"; "I want an appointment with [Dr. Kamran]" vs
  "I want [Dr. Ahmed]".
- **`book_appointment` vs `find_doctor` vs `describe_symptoms`** —
  "I need a doctor" / "I'm looking for a doctor" / "find me a doctor" /
  "I need medical help" / "I'm sick".
- **`confirm` vs `book_appointment`** — "book it", "yes book it".
- **`deny` vs `cancel_appointment`** — "cancel", "no cancel that" vs
  "cancel my appointment".
- **`select_option` vs `select_time`** — "ten" is `select_option`, while
  "[Thursday] at [ten]" is `select_time`; "six", "seven", "ten" as options.
- **`select_option` vs bare IDs** — "1", "2" (`select_option`) vs bare
  "[APT-1]", "[A1234]" (`cancel_appointment`), "[P1001]" (`check_appointment`).
- **`ask_bot_capabilities` vs `book_appointment`** — "can you help me",
  "how do I book an appointment" vs "I need medical help".
- **`out_of_scope` vs slot questions** — "what time is it" vs
  "what times are free".

### 5.3 Entity annotation issues
- `specialization` entity is declared but has **zero** annotations, while the
  same concept is annotated as `specialty` — two names for one thing.
- No `synonym:` entries, so "orthopedics", "Orthopedic", "psychiatrists",
  "Psychiatrist", "cardiologist", "Cardiologist" are kept as different values
  (actions have to normalise them by hand).
- Inconsistent span boundaries:
  - `[Dr. Nida](doctor_name)` vs `doctor [Nida](doctor_name)`.
  - `my [back is hurting](symptom)` / `my [stomach hurts](symptom)` include
    the verb, while `I have [knee pain](symptom)` does not.
- Missing annotations:
  - `[Friday](appointment_date) morning` — "morning" not tagged, but
    `the [morning](appointment_time) slot` is.
  - `[tomorrow](appointment_date) afternoon` — "afternoon" not tagged.
  - `book_appointment` has no examples with symptoms, dates or times, so
    "book me with Dr. Ahmed on Monday" cannot extract the date.
- Wrong label: `[Monday 10am](appointment_date)` puts a time inside the date
  entity.
- `appointment_date` only covers day names and "tomorrow"; numeric dates
  ("25/12/2026", "December 5th") are never tagged (the domain works around
  this with `from_text` slot mappings inside the form).
- Doctor names are unevenly covered: "Dr. Bilal" and "Dr. Zara" appear in only
  one example each.
- ID formats are mixed (`A1234`, `B5567`, `12345`, `APT-1`, `P1002`) with no
  `regex:` patterns, even though IDs follow fixed patterns and
  `RegexFeaturizer` is already in the pipeline.
- Each `symptom` value appears about once; no `lookup:` table of symptoms.

### 5.4 Evaluation gaps
- No held-out NLU test set (`tests/test_stories.yml` contains end-to-end
  conversation stories, not NLU test data).
- No recorded baseline NLU scores (intent F1, entity F1, confusion matrix).
- No process for collecting real user messages / feedback and turning them
  into training data.
- Training data is written in typed style; there are few lowercase,
  unpunctuated or misheard-word examples that match what speech recognition
  actually produces.

## 6. Plan for this task (all free / open source)

1. **Measure the baseline** — `rasa data validate`, `rasa test nlu`
   (cross-validation) and save the intent / entity reports and confusion
   matrix here.
2. **Fix the data** — merge or separate overlapping intents, fix entity spans,
   add synonyms, regex patterns and lookup tables, add more varied examples
   (including voice-style transcripts).
3. **Collect user feedback** — log real messages from the Rasa tracker store
   (low-confidence and `nlu_fallback` messages, user corrections) and review
   them into new training examples.
4. **Model enhancement** — compare pipeline variants (e.g. DIET settings,
   pre-trained embeddings, separate entity extractors) using
   `rasa test nlu --config` comparisons and keep the best one.
5. **Repeat** — retrain, re-test, and record results after each iteration.

## 7. Results

Each round is run with `scripts/evaluate.py <round>` (see
[`docs/RUNNING.md`](docs/RUNNING.md)) and writes `results/<round>/`. The
numbers below come from [`results/round_3/comparison.json`](results/round_3/comparison.json)
(shown with 3 decimals). The explanation of each round
is in its `SUMMARY.md`.

**Setup (from round_0 on):**
- `eval/test_nlu.yml` is a frozen held-out test set, split off `data/nlu.yml`
  with `rasa data split nlu --training-fraction 0.8 --random-seed 42`. The
  test sentences were removed from `data/nlu.yml`, so section 3's counts
  describe the data *before* this split. Changes to the test set are only
  allowed for approved intent merges/renames and are logged in
  [`eval/CHANGELOG.md`](eval/CHANGELOG.md).
- **CV** (5-fold cross-validation on `data/`) is the main number: it tests
  every training sentence once. The test set is small (most intents have 1 to
  3 test sentences), so it is a second check.
- Rasa's cross-validation leaves out intents with fewer examples than folds
  (round_0: `bot_challenge`), so those are only measured on the test set.
- **Fallback rate** is the share of sentences the live bot would answer with
  its fallback message. Rasa's own reports do not show this; the evaluation
  script records it.

| Round | Change | CV accuracy | CV macro F1 | CV weighted F1 | CV fallback rate | CV entity micro F1 | Test accuracy | Test macro F1 | Test weighted F1 | Test fallback rate | Test entity micro F1 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| [round_0](results/round_0/SUMMARY.md) | Baseline (voice bot as shipped, `random_seed: 42` added) | 0.731 | 0.648 | 0.724 | 0.163 | 0.763 | 0.762 | 0.640 | 0.728 | 0.079 | 0.806 |
| [round_1](results/round_1/SUMMARY.md) | 176 training sentences from simulated users | 0.781 | 0.743 | 0.777 | 0.082 | 0.845 | 0.794 | 0.727 | 0.800 | 0.048 | 0.806 |
| [round_2](results/round_2/SUMMARY.md) | Training data fixes | 0.795 | 0.783 | 0.793 | 0.051 | 0.848 | 0.825 | 0.768 | 0.828 | 0.016 | 0.870 |
| [round_3](results/round_3/SUMMARY.md) | Pipeline experiments: symptom lookup extractor, fallback threshold 0.6 | 0.788 | 0.770 | 0.784 | 0.100 | 0.896 | 0.857 | 0.800 | 0.861 | 0.095 | 0.959 |

`ask_available_doctors` was merged into `find_doctor` in round_2, so rounds 0 and 1
were scored again with the new labels. Their numbers differ a little from their own
summaries.

The CV columns are measured on different sentences, because the training data grew.
On the 241 original sentences that every round tested, CV accuracy went
0.726 → 0.817 → 0.855 → 0.859.

**Round 3** compared seven pipeline configs on the same data
([`results/experiments/SUMMARY.md`](results/experiments/SUMMARY.md)). None recognised intents
better than the round 2 config. The chosen one recognises symptoms better. The higher
fallback rate is intended: the bot asks again instead of acting on an unsure guess. The
intent scores differ from round 2 only because of examples added to the training data in between.

**Simulated-user test sets** (never trained on; made in round 1, and round 0 was
scored on them afterwards. "Readable voice" leaves out the unreadable transcripts):

| Round | Typed: accuracy | Typed: macro F1 | Typed: entity F1 | Typed: fallback | Voice: accuracy | Voice: macro F1 | Voice: entity F1 | Voice: fallback | Readable voice: accuracy | Readable voice: macro F1 | Readable voice: entity F1 | Readable voice: fallback |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| round_0 | 0.667 | 0.578 | 0.769 | 0.152 | 0.593 | 0.527 | 0.377 | 0.148 | 0.800 | 0.731 | 0.588 | 0.040 |
| round_1 | 0.758 | 0.709 | 0.833 | 0.030 | 0.630 | 0.569 | 0.667 | 0.093 | 0.880 | 0.828 | 0.766 | 0.000 |
| round_2 | 0.818 | 0.830 | 0.824 | 0.061 | 0.685 | 0.632 | 0.696 | 0.056 | 0.960 | 0.956 | 0.792 | 0.000 |
| round_3 | 0.818 | 0.837 | 0.800 | 0.182 | 0.722 | 0.720 | 0.754 | 0.185 | 0.960 | 0.956 | 0.857 | 0.000 |

The typed set has 33 sentences and the voice set 54; 29 of the voice
transcripts are unreadable or have a misheard doctor's name.

## 8. User feedback collection

**Tracker store.** `endpoints.yml` sets a SQL tracker store on a local SQLite
file, `rasa_tracker.db`, created in the folder Rasa is started from. Every
conversation event is kept: user messages with intent, confidence, entities
and the `input_mode` metadata (`text` / `voice` / `button`), bot replies,
slots and feedback. The file holds real user messages, so it is gitignored
(`*.db`) and never committed. How to look inside it:
[`docs/RUNNING.md`](docs/RUNNING.md#peeking-into-rasa_trackerdb).

**Feedback buttons.** "👍 Helpful" / "👎 Not helpful" are attached by the
action that sends a final answer:

| Final answer | Action |
|---|---|
| Booking confirmed (symptom-first flow and `appointment_form`) | `action_confirm_booking`, `action_book_appointment` |
| Appointment check result (list or "no upcoming appointments") | `action_check_appointment` |
| Cancellation result (cancelled or already cancelled) | `action_cancel_appointment` |
| Find-doctor result (doctor list or "none available") | `action_find_doctor` |

`feedback_buttons()` in `actions/actions.py` returns no buttons while a form is
active, while the bot waits for a doctor or time choice
(`awaiting_selection`), and on Alexa. Questions, error messages and the
specialty picker never get them.

**What a tap does.** The buttons send the payloads `/feedback_positive` and
`/feedback_negative`, which go straight to the intents `feedback_positive` /
`feedback_negative` (no NLU examples; typed text never triggers them).

- 👍 → "Thanks for the feedback!"
- 👎 → "Sorry about that. What went wrong?" (`feedback_form`). The next
  message is stored in the slot `feedback_comment` (it does not influence
  the dialogue), then the bot thanks the user. A second 👎 later asks again.
- An old button tapped while another form is waiting (e.g. for the patient
  name; the web widget keeps old button rows): 👍 gets the thanks, 👎 gets
  "Let's finish this first, then you can tell me what went wrong.", and the
  form asks its question again. A tap is never stored as a name or a comment
  (`not_intent` on the `from_text` mappings).

**Channels.**

| Channel | Feedback |
|---|---|
| Web widget | Buttons under the final answers |
| Telegram (typed and voice notes) | Inline buttons; the tap is answered and the buttons are removed |
| `rasa shell` | Buttons shown as a choice menu |
| Voice replies (Telegram voice note, widget speaker) | The button titles are left out of the spoken text (`spoken_buttons()` in `addons/speech_text.py`); the buttons still appear on screen |
| **Alexa** | **No feedback.** Alexa has no buttons, so none are added and the user is never asked for feedback. Alexa conversations are still stored in the tracker store like every other channel. |

## 9. Simulated users (instead of a user study)

There is **no study with real users** in this project. Usage and feedback data
come from **simulated users**, and every file says so.

- `sim/personas.yml`: 20 invented personas (English, Roman Urdu,
  code-switching, typos, very short messages, chatty, elderly/polite,
  confused, mind-changing, off-topic), each with 1-3 goals.
- `sim/scenarios/`: 81 scripted conversations, every user turn labelled with its ground-truth intent and entity spans (or marked as a
  form answer with the slot value it should fill). Written without looking at
  `data/` or `eval/`.
- `scripts/simulate_users.py` plays them against the real running bot (REST
  channel, its own ports, fresh mock-API database, separate tracker store
  `rasa_tracker_sim.db`). It answers unplanned bot questions in character,
  picks from buttons according to the goal, presses 👍/👎 automatically
  (👍 only if the answer matches the goal) and types a comment after 👎. A
  seeded share of the scenarios (voice share setting 0.35; 28 of 81 in round 0)
  is spoken: Piper speaks each turn and faster-whisper
  transcribes it through the speech service. Details: [`sim/README.md`](sim/README.md);
  commands: [`docs/RUNNING.md`](docs/RUNNING.md#user-simulation-simulated-users-separate-ports).

**Round 0 (current model, `20261203-164258-atomic-bandwidth`).** From
[`results/simulation/round_0_model/SUMMARY.md`](results/simulation/round_0_model/SUMMARY.md)
(3 decimals; full values in `stats.json`):

| Simulated users, round 0 | All | Text | Voice |
|---|---:|---:|---:|
| User turns sent | 416 | 277 | 139 |
| Intent accuracy | 0.645 | 0.682 | 0.580 |
| Fallback rate | 0.158 | 0.152 | 0.170 |
| Entity span F1 | 0.558 | 0.705 | 0.365 |
| Form answer accuracy | 0.729 | 0.964 | 0.400 |
| Goal reached (scenarios) | 22 / 81 (0.272) | 20 / 53 (0.377) | 2 / 28 (0.071) |
| 👍 / 👎 pressed | 18 / 20 | 17 / 12 | 1 / 8 |

(For goals and 👍/👎, "Text" and "Voice" mean typed and spoken scenarios.)

Bot problems found this way are listed, with how often each happened, in
[`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md). They are deliberately not
fixed yet, so later rounds can show what each fix changes. The same scenarios
can be rerun against any later model with
`scripts/simulate_users.py --results-dir results/simulation/<model>`.

## 10. Data sources

- **Original data** (cleaned in round 2): the hand-written examples in `data/nlu.yml` and
  `eval/test_nlu.yml`.
- **Simulated users:** invented personas with scripted ground-truth labels,
  automatic 👍/👎, and spoken turns made with text-to-speech and speech
  recognition (section 9). Training: `data/nlu_simulated.yml`; test:
  `eval/sim_test.yml` and `eval/voice_test.yml`.
- **Augmented data:** examples written by hand in round 2, in
  `data/nlu_augmented.yml`. Doctor names: `data/nlu_doctors.yml`, generated by
  `scripts/make_doctor_data.py`.
- **Label review of the simulated turns:** rule-based verdicts from explicit
  written criteria, without a manual spot-check. Criteria and counts:
  [`results/round_1/review_summary.md`](results/round_1/review_summary.md).
- **No external real-user study was run.**
