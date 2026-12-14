# Hospital chatbot: continuous NLU evaluation and improvement

A Rasa Open Source hospital assistant (find a doctor, describe symptoms, book,
check and cancel appointments) that works with typed and spoken input through
Telegram, a web widget and Alexa. This folder holds the final internship task:

> Continuously evaluate and improve the NLU model. Collect user feedback and
> iterate on intent recognition and entity extraction. Utilize machine learning
> techniques for model enhancement.

**Full write-up: [`EVALUATION_REPORT.md`](EVALUATION_REPORT.md).**

Only free, open-source, offline tools are used (Rasa Open Source, faster-whisper,
Piper). No Rasa X / Rasa Pro, no paid or online APIs.

**No real users took part.** Usage and feedback data come from *simulated users*
(invented personas played by a script). Nothing here is a user study.

## What was done

1. **Measure:** a frozen held-out test set, 5-fold cross-validation (the main
   measurement) and macro F1 as the headline score, with a fixed seed.
2. **Collect feedback:** 20 simulated personas and 81 scripted conversations
   played against the running bot, typed and spoken (text-to-speech → speech
   recognition), with automatic 👍/👎.
3. **Review and retrain** in rounds: simulated-user data (round 1), training-data
   fixes (round 2), pipeline experiments (round 3).
4. **Fix the bot** where the problems were not NLU problems (known issues KI-1,
   KI-2, KI-5, KI-9, KI-10, KI-11), and re-run the whole simulation.

## Results at a glance

NLU, rounds 0 → 3 (source: [`results/round_3/comparison.json`](results/round_3/comparison.json),
summary in [`results/round_3/SUMMARY.md`](results/round_3/SUMMARY.md)):

| Set | Macro F1, round 0 → 3 | Intent accuracy, round 0 → 3 |
|---|---:|---:|
| Cross-validation on `data/` (main number) | 0.648 → 0.770 | 0.731 → 0.788 |
| Held-out test set (63 sentences) | 0.640 → 0.800 | 0.762 → 0.857 |
| Simulated users, typed (33) | 0.578 → 0.837 | 0.667 → 0.818 |
| Simulated users, spoken (54) | 0.527 → 0.720 | 0.593 → 0.722 |

Rounds 0 and 1 were rescored with the round 2 labels (two label changes, see
`eval/CHANGELOG.md`). The
key finding: with this amount of data, better training data helped far more than
pipeline tuning. Whole-bot results with simulated users:
[`results/simulation/final_model/SUMMARY.md`](results/simulation/final_model/SUMMARY.md).

| Whole bot, simulated users (round 0 → final) | Text | Voice |
|---|---:|---:|
| Goal reached, all 81 conversations | 20 / 53 → 46 / 53 | 2 / 28 → 14 / 28 |
| Goal reached, 24 held-out conversations only | 8 / 11 → 9 / 11 | 1 / 13 → 4 / 13 |
| Fallback rate | 0.152 → 0.017 | 0.170 → 0.076 |

57 of the 81 conversations were used as training data in round 1, so the
held-out row is the fairer one. Most of the gain came from the NLU rounds; the bot
fixes (urgent triage, unknown and misheard doctor names, name read-back, spoken
dates) mainly make the bot safer. Details, and which change came from where:
[`EVALUATION_REPORT.md`, section 8](EVALUATION_REPORT.md#8-whole-bot-results-simulated-users).

## Deployment model

All scores above were measured **before** the deployment model was trained, on
models that never saw the evaluation sets. The deployment model is then trained
on everything: `data/` plus `eval/test_nlu.yml`, `eval/sim_test.yml` and the
readable (not `asr_garbled`) part of `eval/voice_test.yml`. Because it has seen
those sets, **it has no held-out score of its own.** It is saved to `models/`
(not committed); a record of its training data is in
[`results/deployment/training_data.json`](results/deployment/training_data.json).

```powershell
rasa_env\Scripts\python.exe scripts\train_deployment_model.py
```

## Folder structure

| Path | What it is |
|---|---|
| `EVALUATION_REPORT.md` | The full evaluation report |
| `config.yml`, `domain.yml`, `endpoints.yml` | Rasa pipeline (round 3), domain, endpoints (action server, SQLite tracker store) |
| `credentials.example.yml` | Channel template; the real `credentials.yml` (Telegram token) is gitignored |
| `data/` | Training data: `nlu.yml` (original), `nlu_simulated.yml` (simulated users, round 1), `nlu_augmented.yml` (hand-written, round 2), `nlu_doctors.yml` (generated doctor lookup and synonyms), `rules.yml`, `stories.yml` |
| `eval/` | Held-out sets, never trained on during evaluation: `test_nlu.yml`, `sim_test.yml`, `voice_test.yml`; label changes in `CHANGELOG.md` |
| `actions/` | Custom actions (booking, triage, read-backs, feedback buttons) |
| `addons/` | Telegram and Alexa channels, transcript cleanup (`speech_text.py`), symptom lookup extractor |
| `speech_service/` | Local speech service (faster-whisper speech-to-text, Piper text-to-speech), own venv |
| `mock_api/` | Local mock hospital API (doctors, slots, bookings) |
| `web/` | Web chat widget with microphone |
| `alexa/` | Alexa interaction model |
| `sim/` | Simulated users: personas, scenarios, simulation endpoints |
| `configs/` | The seven pipeline configs of round 3 |
| `scripts/` | Evaluation, review import, experiments, simulation, comparison and deployment scripts |
| `results/` | All measured numbers: `round_0` … `round_3`, `experiments/`, `simulation/`, `deployment/` |
| `tests/` | Unit tests and test stories |
| `docs/` | `RUNNING.md` (all commands), `BASELINE.md` (starting point), `KNOWN_ISSUES.md`, `REVIEW_GUIDE.md`, `VOICE_BOT_README.md` (setup of the voice bot this project started from) |

## Setup and versions

| Component | Version |
|---|---|
| Python | 3.10.1 (both venvs) |
| Rasa Open Source / Rasa SDK | 3.6.21 / 3.6.2 |
| TensorFlow | 2.12.0 |
| Speech-to-text | faster-whisper 1.2.1, model `base.en` (offline) |
| Text-to-speech | piper-tts 1.8.0 (offline), pyttsx3 fallback |

Rasa and the speech service need two virtual environments (`rasa_env`,
`speech_env`) because Rasa pins numpy 1.23.5 / TensorFlow 2.12 while
faster-whisper needs numpy 2. Setup of both: [`docs/VOICE_BOT_README.md`](docs/VOICE_BOT_README.md).

## How to run

All commands, for Windows PowerShell, are in [`docs/RUNNING.md`](docs/RUNNING.md):
the full bot (speech service, mock API, action server, Rasa, Telegram, web widget,
Alexa), the simulated users, the NLU evaluation rounds, the experiments and the
tests. Always call the venv's python directly, from this folder:

```powershell
rasa_env\Scripts\python.exe -m rasa train
rasa_env\Scripts\python.exe -m rasa data validate
rasa_env\Scripts\python.exe -m pytest tests -q
speech_env\Scripts\python.exe -m pytest speech_service/tests -q
```

Exact commands to reproduce every result: section 13 of the
[report](EVALUATION_REPORT.md#13-how-to-reproduce-everything-windows).

## Feedback collection in the bot

The bot is ready to collect real feedback, although none was collected in this
project:

- **Tracker store:** every conversation event (messages with intent, confidence,
  entities and `input_mode` text / voice / button, bot replies, slots, feedback)
  is stored in a local SQLite file, `rasa_tracker.db`. It would hold real user
  messages, so it is gitignored and never committed.
- **Feedback buttons:** "👍 Helpful" / "👎 Not helpful" under final answers
  (booking confirmed, appointment check, cancellation, find-doctor result) on the
  web widget and Telegram. 👎 asks "What went wrong?" and stores the answer. Alexa
  has no buttons, so it gets no feedback request.
- `scripts/peek_tracker.py` reads the tracker store read-only.

## Documents

| Document | Content |
|---|---|
| [`EVALUATION_REPORT.md`](EVALUATION_REPORT.md) | Full report: method, data, results, findings, limitations, reproduction |
| [`results/round_0/SUMMARY.md`](results/round_0/SUMMARY.md) … [`round_3`](results/round_3/SUMMARY.md) | Each NLU round |
| [`results/experiments/SUMMARY.md`](results/experiments/SUMMARY.md) | Round 3 pipeline experiments and fallback threshold |
| [`results/simulation/round_0_model/SUMMARY.md`](results/simulation/round_0_model/SUMMARY.md) | Simulated users against the round 0 bot |
| [`results/simulation/final_model/SUMMARY.md`](results/simulation/final_model/SUMMARY.md) | Simulated users against the final bot, compared with round 0 |
| [`docs/BASELINE.md`](docs/BASELINE.md) | The bot before the NLU work: pipeline, intents, entities, problems found in the data |
| [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md) | Bot problems found, with status |
| [`eval/CHANGELOG.md`](eval/CHANGELOG.md) | Every change to the held-out sets |
| [`sim/README.md`](sim/README.md) | How the simulated users work |
| [`tests/README.md`](tests/README.md) | What each test file covers |
