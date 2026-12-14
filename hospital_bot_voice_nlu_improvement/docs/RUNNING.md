# Running commands in this folder

This folder was created by copying `hospital_bot_voice/` (with its two
virtual environments) and renaming the copy. On Windows, a venv records its
absolute path when it is created, so after the copy:

| Command form | Works? | What actually runs |
|---|---|---|
| `rasa_env\Scripts\python.exe -m rasa ...` | Yes | this folder's `rasa_env` |
| `speech_env\Scripts\python.exe ...` | Yes | this folder's `speech_env` |
| `rasa_env\Scripts\rasa.exe`, `pytest.exe`, `pip.exe`, any other `.exe` launcher | Runs, but wrong | the **original** `hospital_bot_voice\rasa_env` (the launcher has that path built in) |
| `speech_env\Scripts\*.exe` launchers | Runs, but wrong | the **original** `hospital_bot_voice\speech_env` |
| `rasa_env\Scripts\activate`, `speech_env\Scripts\activate` | Runs, but wrong | sets `VIRTUAL_ENV` and `PATH` to the original `hospital_bot_voice` venvs |

So: **do not activate the venvs and do not call the `.exe` launchers.**
Always call the venv's `python.exe` directly and use `-m` for tools.
All commands below are run from this folder (`hospital_bot_voice_nlu_improvement`)
in PowerShell.

## Full bot, step by step (Telegram, web widget, voice, Alexa)

Open one PowerShell window per step and `cd` into this folder in each:

```powershell
cd <path-to-the-repo>\hospital_bot_voice_nlu_improvement
```

**0. Check both venvs (once).** No `activate`; each command names its venv's python.

```powershell
rasa_env\Scripts\python.exe -m rasa --version
speech_env\Scripts\python.exe -c "import faster_whisper, piper; print('speech_env ok')"
```

If `models\` is empty or `data/` / `domain.yml` changed, train first:

```powershell
rasa_env\Scripts\python.exe -m rasa train
```

**1. Speech service** (port 5070; Telegram voice notes and the widget mic need it).

```powershell
speech_env\Scripts\python.exe speech_service/server.py
```

Optional, set in the same window before starting: `$env:STT_MODEL = "small"`
(multilingual, slower), `$env:TTS_ENGINE = "pyttsx3"` (Windows voice fallback).

**2. Mock hospital API** (port 8000, database `mock_api/hospital.db`).

```powershell
rasa_env\Scripts\python.exe mock_api/server.py
```

**3. Action server** (port 5055).

```powershell
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"
rasa_env\Scripts\python.exe -m rasa run actions
```

**4. ngrok** (public HTTPS for Telegram and Alexa). Use your own free static
domain, the same one as `webhook_url` in `credentials.yml`.

```powershell
ngrok http --url=<your-ngrok-domain> 5005
```

**5. Rasa server** (port 5005; Telegram, Alexa, web widget). Start it after
ngrok, so the Telegram webhook can be registered.

```powershell
rasa_env\Scripts\python.exe -m rasa run --enable-api --cors "*"
```

- Reads `credentials.yml` (channels) and `endpoints.yml` (action server and
  the SQLite tracker store) from this folder, and loads the newest model in
  `models\`. Start it from this folder: `rasa_tracker.db` is created in the
  folder Rasa is started from, and `addons.*` must be importable.
- Optional, set before starting: `$env:VOICE_REPLIES = "false"` (no Telegram
  voice replies; transcription still works),
  `$env:SPEECH_SERVICE_URL = "http://127.0.0.1:5070"` (the default).
- Web widget only, no Telegram token: add `--connector rest`.
- `--model models\<file>.tar.gz` runs a specific model instead of the newest.

**6. Telegram webhook.** Set automatically by step 5: at startup the Telegram
channel registers `webhook_url` from `credentials.yml` with Telegram. If the
Rasa window shows `Could not set the Telegram webhook ...` (network trouble),
set it again while Rasa is running:

```powershell
Invoke-RestMethod http://localhost:5005/webhooks/telegram/set_webhook
```

It answers `Webhook setup successful`. To see what Telegram has registered
(replace `<TOKEN>` with the bot token from `credentials.yml`; don't paste the
token anywhere else):

```powershell
Invoke-RestMethod "https://api.telegram.org/bot<TOKEN>/getWebhookInfo"
```

`url` must be `https://<your-ngrok-domain>/webhooks/telegram/webhook`. Only
one Rasa server can use the same bot token at a time.

**7. Web widget** (port 8080; the mic only works on http://localhost, not on a
`file://` page). Then open http://localhost:8080/.

```powershell
rasa_env\Scripts\python.exe -m http.server 8080 --directory web
```

**Alexa** needs no extra window: it uses ngrok (step 4) and Rasa (step 5) via
`https://<your-ngrok-domain>/webhooks/alexa/webhook`. Alexa gets no feedback
buttons (see the README, "Feedback collection in the bot").

## User simulation (SIMULATED users, separate ports)

`scripts/simulate_users.py` plays the invented personas in `sim/` against the
real bot (see `sim/README.md`). It runs on its own ports, with a fresh mock-API
database and its own tracker store (`rasa_tracker_sim.db`, gitignored), so it
never touches `mock_api/hospital.db`, `rasa_tracker.db` or the Telegram/Alexa
webhooks. Four windows, from this folder:

```powershell
# 1. Mock API on 8001 with a brand-new database file (the script refuses a database
#    that already has bookings for the personas)
$env:HOSPITAL_DB_PATH = "$env:TEMP\sim_hospital_$(Get-Date -Format yyyyMMddHHmmss).db"; $env:MOCK_API_PORT = "8001"
rasa_env\Scripts\python.exe mock_api/server.py

# 2. Action server on 5056 pointing at it
$env:HOSPITAL_API_BASE_URL = "http://localhost:8001"
rasa_env\Scripts\python.exe -m rasa run actions --port 5056

# 3. Speech service on 5070 (voice scenarios)
speech_env\Scripts\python.exe speech_service/server.py

# 4. Rasa on 5009: REST channel only, sim tracker store; --model picks the model to test
rasa_env\Scripts\python.exe -m rasa run --enable-api --port 5009 --credentials sim/credentials_sim.yml --endpoints sim/endpoints_sim.yml --model models\<model>.tar.gz
```

Then, in a fifth window:

```powershell
rasa_env\Scripts\python.exe scripts\simulate_users.py --check      # labels valid, 0 unlabelled turns, sends nothing
rasa_env\Scripts\python.exe scripts\simulate_users.py --show 10    # 10 sample scenarios
rasa_env\Scripts\python.exe scripts\simulate_users.py --results-dir results\simulation\round_0_model
```

Without `--results-dir` the output goes to `results\simulation\<model name>\`.
Rerunning against a later model uses exactly the same scenarios (fixed seed
42; `stats.json` records a fingerprint of `sim/`). An existing results folder
is not overwritten without `--force`. Each run writes `turns.jsonl` (every
turn), `stats.json`, `scenarios_run.json`, `known_issues.json` and
`SUMMARY.md`. Start and finish times of a run are in `stats.json` (`meta`);
voice turns are the slow part. To look at the simulated conversations:
`rasa_env\Scripts\python.exe scripts\peek_tracker.py --db rasa_tracker_sim.db`.

## Peeking into rasa_tracker.db

`rasa_tracker.db` (SQL tracker store, configured in `endpoints.yml`) stores
every conversation event: user messages with intent, confidence, entities and
`input_mode` metadata, bot replies, slots, and the 👍 / 👎 feedback. It holds
**real user messages**: it is gitignored (`*.db`); never commit it or copy
rows into the repo. The helper opens it read-only, so it is safe while Rasa
is running:

```powershell
rasa_env\Scripts\python.exe scripts\peek_tracker.py                    # last 20 user messages
rasa_env\Scripts\python.exe scripts\peek_tracker.py --limit 50
rasa_env\Scripts\python.exe scripts\peek_tracker.py --sender <chat id>  # one conversation (Telegram chat id or REST sender)
rasa_env\Scripts\python.exe scripts\peek_tracker.py --feedback         # 👍 / 👎 taps and "what went wrong" comments
rasa_env\Scripts\python.exe scripts\peek_tracker.py --low 0.6          # intent confidence below 0.6
```

Table `events`: one row per event, columns `id`, `sender_id`, `type_name`
(`user`, `bot`, `action`, `slot`, ...), `timestamp`, `intent_name`,
`action_name`, `data` (the full event as JSON). Your own SQL, for example in
DB Browser for SQLite (free; open the file read-only) or with Python's
`sqlite3` module:

```sql
SELECT sender_id,
       json_extract(data, '$.input_channel')                 AS channel,
       json_extract(data, '$.metadata.input_mode')           AS input_mode,
       json_extract(data, '$.text')                          AS text,
       intent_name,
       json_extract(data, '$.parse_data.intent.confidence')  AS confidence,
       json_extract(data, '$.parse_data.entities')           AS entities
FROM events
WHERE type_name = 'user'
ORDER BY id DESC
LIMIT 20;
```

`input_mode` is `text` (typed; also web widget button clicks), `voice`
(Telegram voice note, widget mic, Alexa) or `button` (Telegram button tap). Feedback comments are `slot` rows
with `json_extract(data, '$.name') = 'feedback_comment'`.

## Rasa (rasa_env)

```powershell
rasa_env\Scripts\python.exe -m rasa --version
rasa_env\Scripts\python.exe -m rasa data validate
rasa_env\Scripts\python.exe -m rasa train
rasa_env\Scripts\python.exe -m rasa test nlu --nlu data/nlu.yml
rasa_env\Scripts\python.exe -m rasa shell
rasa_env\Scripts\python.exe -m rasa run --enable-api --cors "*"
rasa_env\Scripts\python.exe -m rasa run actions
```

## NLU evaluation rounds

```powershell
# leakage check, train, test on eval/test_nlu.yml, 5-fold CV -> results\round_0\
rasa_env\Scripts\python.exe scripts\evaluate.py round_0
# same with another pipeline config
rasa_env\Scripts\python.exe scripts\evaluate.py round_1 --config path\to\config.yml
```

The script refuses to overwrite existing results in `results\<round>\` unless
`--force` is given. It also tests on `eval/sim_test.yml` and
`eval/voice_test.yml`.

```powershell
# score an old round on test sets that were added later
rasa_env\Scripts\python.exe scripts\evaluate.py round_0 --add-sets-from 1649dde

# simulated turns -> review CSV -> rule-based verdicts -> training and test data
rasa_env\Scripts\python.exe scripts\export_for_review.py
rasa_env\Scripts\python.exe scripts\fill_review.py
rasa_env\Scripts\python.exe scripts\import_reviewed.py --dry-run
rasa_env\Scripts\python.exe scripts\import_reviewed.py
```

## Unit tests

```powershell
# Rasa-side tests (actions, addons)
rasa_env\Scripts\python.exe -m pytest tests -q

# Speech service tests
speech_env\Scripts\python.exe -m pytest speech_service/tests -q
```

## Other services

```powershell
# Mock hospital API
rasa_env\Scripts\python.exe mock_api/server.py

# Action server pointing at the mock API
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"; rasa_env\Scripts\python.exe -m rasa run actions

# Speech service
speech_env\Scripts\python.exe speech_service/server.py

# Web widget
rasa_env\Scripts\python.exe -m http.server 8080 --directory web
```

The full setup and run instructions of the voice project are in
[`VOICE_BOT_README.md`](VOICE_BOT_README.md); wherever it says
`activate` + `rasa ...` / `python ...`, use the forms above instead.

Never install packages into either venv without asking first. Do not install
speech packages into `rasa_env` (version conflicts with Rasa's pinned numpy /
TensorFlow).

### Comparing rounds and doctor names

```powershell
# all rounds with the current intent labels -> results\round_3\comparison.json
rasa_env\Scripts\python.exe scripts\compare_rounds.py round_0 round_1 round_2 round_3
# after changing DOCTORS in actions/actions.py: lookup table and synonyms
rasa_env\Scripts\python.exe scripts\make_doctor_data.py
```

### Pipeline experiments

```powershell
# train every config in configs\ once and test it on the held-out sets
rasa_env\Scripts\python.exe scripts\run_experiments.py screen
# 5-fold cross-validation for the named configs only
rasa_env\Scripts\python.exe scripts\run_experiments.py cv A_control F_symptom_lookup_extractor
# comparison.json and the fallback threshold sweep of one config
rasa_env\Scripts\python.exe scripts\compare_experiments.py --sweep F_symptom_lookup_extractor
```

Finished configs are skipped, so a stopped run can be started again.
