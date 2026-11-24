# Previous Project Summary (web phase, then Telegram phase)

The full history of both earlier phases (every error, fix and decision) is in the `hospital_bot_telegram` folder (its `ERRORS.md`, `STATE.md`, `README.md` and `archive/`). This file is the short version the voice phase starts from (state as of 2026-11-14).

## What the bot does
Rasa 3.6 assistant for City Hospital. From symptoms it recommends a specialist and triages severity (urgent / schedule / home care). It books real appointments (symptom-first flow with doctor and slot choices, or a direct "book with Dr. X" form), checks and cancels them by booking ID (`APT-N`), and finds doctors by specialty. All appointment data lives in a local mock hospital API (Flask + SQLite); nothing is fabricated.

Channels: **Telegram** (custom connector, buttons for every choice, `/start` menu), **web widget** (`web/index.html`, REST channel, appointment cards) and **rasa shell**. Phase 1 (web, `modified_hospital_bot`) built the bot and widget; phase 2 (`hospital_bot_telegram`) added Telegram and fixed the bugs found in live testing.

## Structure
- **Intents (19):** start, greet, goodbye, book_appointment, describe_symptoms, select_doctor, select_time, select_option, confirm, deny, ask_available_doctors, ask_available_slots, thank_you, ask_bot_capabilities, bot_challenge, out_of_scope, cancel_appointment, check_appointment, find_doctor.
- **Entities (8):** symptom, doctor_name, specialization, appointment_date, appointment_time, patient_id, appointment_id, specialty.
- **Slots (15):** symptom, symptoms, doctor_name, appointment_date, appointment_time, recommended_specialization, doctor_options, time_options, awaiting_selection, patient_name, patient_id, appointment_id, specialty, symptom_severity, returning_patient.
- **Forms (3):** `appointment_form` (name, doctor, date, time), `check_appointment_form` and `confirm_booking_form` (patient_name only, started with `FollowupAction`).
- **`actions/actions.py` (10 actions):** action_recommend_doctor, action_show_slots, action_handle_selection, action_confirm_booking, action_check_appointment, action_book_appointment, action_cancel_appointment, action_find_doctor, action_check_symptoms, validate_appointment_form. Helpers: `DOCTORS` directory (doctors + weekday slots), `SYMPTOM_MAP`, `resolve_appointment_date` / `appointment_datetime` / `describe_date`, `resolve_doctor_name`, `resolve_from_list`, `parse_choice_number`, `is_telegram`, `option_buttons`, `api_get` / `api_post`.
- **`addons/telegram_fixed.py`:** `TelegramInputFixed` (channel name still `telegram`, route `/webhooks/telegram/webhook`) and `TelegramOutputRetry`. Replaces Rasa 3.6's stock connector.
- **`mock_api/server.py`:** Flask + SQLite (`mock_api/hospital.db`, auto-created). `GET /health`, `GET /doctors?specialty=`, `POST /triage`, `GET /patients/<id>/appointments`, `GET /appointments?patient_name=`, `POST /appointments`, `POST /appointments/<id>/cancel`. Seeds `SEED_DOCTORS` / `SEED_PATIENTS` (P1001, P1002) when tables are empty. Env: `HOSPITAL_DB_PATH`, `MOCK_API_PORT`.
- **`credentials.yml` keys (gitignored, template `credentials.example.yml`):** `rest:` (web widget, must stay) and `addons.telegram_fixed.TelegramInputFixed:` with `access_token`, `verify` (bot username without @), `webhook_url` (`https://<ngrok-domain>/webhooks/telegram/webhook`).
- **Env for actions:** `HOSPITAL_API_BASE_URL=http://localhost:8000` (required), `HOSPITAL_API_KEY` (optional).

## Ports
| Process | Port |
|---|---|
| Rasa server (`rasa run --enable-api --cors "*"`) | 5005 |
| Action server (`rasa run actions`) | 5055 |
| Mock API (`python mock_api/server.py`) | 8000 |
| Isolated test mock API (`MOCK_API_PORT=8001`, `HOSPITAL_DB_PATH=<scratch>`) | 8001 |
| Isolated test action server (`rasa run actions -p 5056`) | 5056 |
| ngrok local inspector (shows every webhook request) | 4040 |

## Key fixes already made (do not undo)
**Telegram connector (`addons/telegram_fixed.py`)**
- Event-loop fix: the stock connector failed every message with `RuntimeError: Event loop is closed`; the custom one creates a new aiogram Bot per request and closes its session in `finally` (startup webhook uses a throwaway bot, closed in the same loop plus a 0.25 s wait).
- Webhook registration retried 1+3 times at startup, then a WARNING and the server starts anyway; every `send*` retried 1+2 times on `NetworkError` / timeout (`TelegramOutputRetry.request`). Invalid token still stops startup.
- `drop_pending_updates=True` on startup `set_webhook`: messages sent while Rasa was down are discarded, not replayed.
- Button taps are answered (`answerCallbackQuery`, one attempt, 3 s cap, never fatal) so Telegram's spinner stops.
- The connector splits text on blank lines into separate messages: Telegram texts use single newlines only.

**Actions (`actions/actions.py`)**
- Time-slot buttons send their list number ("1", "2"...) as payload (`option_buttons(..., numbered=True)`), routed through `action_handle_selection`, which sets `appointment_date` and `appointment_time`. Slot text payloads were classified `select_time` and set nothing.
- Double-tap handling: when nothing is awaited, a repeated tap on the same slot/doctor is ignored silently; a tap on an older option counts as a change of mind.
- No redundant "would you like me to help you book one?": `action_check_symptoms` skips `utter_triage_schedule` when doctor buttons were offered in the same turn. Urgent and home-care messages unchanged.
- Weekday slot -> next future date (`resolve_appointment_date`); confirmation shows the real date ("Thursday 05/11/2026 at 10:00am"); past slots refused; `appointment_form` rejects a time already passed today.
- "Check my appointments" lists future appointments only, sorted by real date/time (the API returns past ones too).
- No `json_message` cards on Telegram (`is_telegram(tracker)`); the booking ID goes into the confirmation text. Web still gets `appointment_confirmed` / `appointment_list` payloads.
- No `**` markdown anywhere; Telegram shows it literally and the web widget never rendered it.
- Button payloads are kept under Telegram's 64-byte limit by `option_buttons()`.

**Rasa data rules (`domain.yml`, `data/`)**
- One rule per bare intent: two rules on the same bare intent fail training. Narrow new rules with an entity or a `condition`, or extend the existing rule.
- Keep `condition: active_loop: null` on "Finalize booking on confirm", "Handle numbered selection" and "Check an existing appointment", or they hijack form input.
- Free-text form slots use `from_text` conditioned on `active_loop` and `requested_slot`. Never an unconditional `from_text, intent: X` mapping: it captures the trigger sentence as the value.
- Comment lines inside `examples: |` blocks in `data/nlu.yml` are not comments; Rasa skips them with a "doesn't start with a '-'" warning. Put comments above the block (still to do, see open issues).
- Channel-specific responses use `channel: telegram` variants (`utter_start`, `utter_confirm_booking`, `utter_help`, `utter_appointment_confirmed`); `start` has no NLU examples on purpose (`/start` is an intent payload).

**Windows tooling**
- Kill stray servers before restarting (a second server can bind a used port silently): `Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { $_.CommandLine -match 'mock_api|rasa' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }`
- Long inline heredocs break Git Bash quote parsing: write scripts to files and run them with the venv Python. Backslashes in scripted edits get halved or become control characters (`\a` -> BEL): use `chr(92)`.
- Git Bash: `MSYS_NO_PATHCONV=1` (or `/start` becomes `C:/Program Files/Git/start`), `PYTHONIOENCODING=utf-8` (cp1252 console cannot print ✅), `PYTHONPATH=.` when running test scripts from another folder.
- `rasa shell` needs a real PowerShell/cmd window (`NoConsoleScreenBufferError` under Git Bash); use the REST webhook otherwise.
- Emoji limits: bot replies use no emoji except ✅ and •; no em dashes.
- Rasa 3.6 needs Python 3.8 to 3.10; `rasa_env` is Python 3.10 with Rasa 3.6.21, rasa-sdk 3.6.2, aiogram 2.15. `ngrok.exe` is copied into `rasa_env\Scripts\` and is not in requirements.txt.

## Open issues carried into this phase
- A patient name containing a doctor's name ("Sara Khan", "Bilal Tg") overwrites `doctor_name`, because its `from_entity` mapping is active in every turn (seen in `appointment_form` and `confirm_booking_form`).
- Typing a full slot ("Monday 10:00am") instead of tapping does not set date/time: `select_time` only runs `utter_confirm_booking`. Buttons and numbers work.
- Mock API lets you cancel an already-cancelled appointment (`POST /appointments/<id>/cancel` only checks existence); the bot replies "has been cancelled" again.
- Old inline keyboards stay clickable after a tap (repeated taps are handled in the actions, but old buttons are not removed).
- "find me a doctor" with no specialty is misclassified as `book_appointment`.
- `doctor_name` from the trigger sentence can lose its "Dr." prefix (cosmetic).
- Two sources of truth: `DOCTORS` in `actions/actions.py` vs `SEED_DOCTORS` in `mock_api/server.py`, and triage keyword lists in both files.
- Comment lines inside `examples: |` blocks in `data/nlu.yml` still trigger the validate warning.
- No automated tests exist.
- Network to api.telegram.org is intermittently flaky (semaphore timeouts); mitigated by retries, a retried send can rarely deliver a message twice.
- Optional: register `/start` and `/help` commands in @BotFather.
- ERRORS.md in the Telegram folder still lists `Token is invalid!` as open; it only applies while `credentials.yml` has placeholder values.
