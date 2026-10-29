# STATE — Telegram phase

## Goal
Run the existing Rasa hospital bot (custom actions, forms, mock Flask/SQLite API) on Telegram,
keeping the same booking, triage, check, cancel and find-doctor behavior.

## Current Status
Telegram bot works end to end (live-tested 2026-10-29). Three bugs from that test fixed in `actions/actions.py` (+ button-tap acknowledgement in `addons/telegram_fixed.py`) and verified on telegram, rest and cmdline channels. No retrain needed (no domain/data changes); restart the action server and Rasa to pick them up.

## Done
- 2026-10-20: Archived old `PROJECT_STATE.md` and `ISSUES_AND_FIXES.md` into `archive/`.
- 2026-10-20: Wrote `PREVIOUS_PROJECT_SUMMARY.md`, `STATE.md`, `ERRORS.md`, `CLAUDE.md`.
- 2026-10-20: Created fresh venv `rasa_env/` (Python 3.10.1, Rasa 3.6.21, rasa-sdk 3.6.2). `pip check` clean, `rasa data validate` passes (only unused-utterance warnings).
- 2026-10-20: Deleted old venvs `RASA-Projects/hospital_bot/rasa_env` and `E:/RASA internship/hospital_bot/rasa_env`. Only `hospital_bot_telegram/rasa_env` remains.
- 2026-10-20: Telegram compatibility audit of `domain.yml`, `actions/actions.py` and Rasa 3.6's `rasa/core/channels/telegram.py`. Findings and plan under Next Steps.
- 2026-10-20: `credentials.yml` created with `rest:` (web widget) and `telegram:` placeholders; added to `.gitignore` (verified with `git check-ignore`).
- 2026-10-20: `start` intent + rule "Welcome on start" -> `utter_start` (welcome + 4 menu buttons using `/intent` payloads).
- 2026-10-20: Telegram response variants (`channel: telegram`) in `domain.yml`: `utter_start` (vertical buttons), `utter_confirm_booking` (Yes/No buttons), `utter_help` (one message), `utter_appointment_confirmed` (adds booking ID). Web variants unchanged.
- 2026-10-20: `actions/actions.py` made channel-aware (`is_telegram()`): no `json_message` cards on Telegram (booking ID shown in text instead), vertical buttons without duplicate numbered lists, Yes/No buttons after picking a slot, specialty buttons for find-doctor, single-message texts, `**` removed everywhere (web never rendered it either).
- 2026-10-20: Button payloads: none exceeded 64 bytes. `option_buttons()` guards the limit. Time-slot buttons now send their list number (fixes buttons never setting date/time, see ERRORS.md).
- 2026-10-20: `rasa data validate` clean (expected warning: `start` has no NLU examples). `rasa train` succeeded with no errors.
- 2026-10-20: Verified by driving the trained model with a fake `telegram` output channel + live action server + mock API: /start menu, symptom flow via buttons (booked APT-3), number-reply flow, check (shows IDs), cancel by ID, find doctor via buttons, form booking (ID in confirmation), help. Every Telegram reply was a single message.

- 2026-10-20: User filled `credentials.yml` (bot `safoora_hospital_bot`, static ngrok domain `<your-ngrok-domain>`); format checked. ngrok updated to 3.39.11, authtoken saved.

- 2026-10-29: Added `addons/telegram_fixed.py` (`TelegramInputFixed`): new Bot per request, aiohttp session closed after each request, webhook registered at startup with a throwaway bot. `credentials.yml` key is now `addons.telegram_fixed.TelegramInputFixed:`. Created `credentials.example.yml` (placeholders, new key).
- 2026-10-29: Network retries in `addons/telegram_fixed.py`: startup `set_webhook` 1+3 attempts (3 s apart), then a WARNING and the server starts anyway; Telegram `send*` calls 1+2 attempts (1 s apart) via `TelegramOutputRetry.request`, then ERROR and re-raise as before. Only `NetworkError`/`asyncio.TimeoutError` are retried; invalid token still stops startup. Verified with simulated failures (8/8 checks) and a real startup where attempt 1 timed out and attempt 2 succeeded.
- 2026-10-29: Startup `set_webhook` in `addons/telegram_fixed.py` now passes `drop_pending_updates=True`: messages sent while Rasa was down are discarded on every start (not replayed). The manual `/webhooks/telegram/set_webhook` route is unchanged. Verified the flag is sent in the request.
- 2026-10-29: Live Telegram test bugs fixed (details in ERRORS.md): (1) double tap on a time-slot button produced the "not sure what that number refers to" fallback; `action_handle_selection` now ignores a repeated tap and treats a tap on an older option as a change of mind, and the connector answers button taps so the spinner stops. (2) `action_check_symptoms` no longer asks "would you like me to help you book one?" right after doctor buttons. (3) Weekday slots resolve to the next future date (`resolve_appointment_date`), confirmation shows e.g. "Thursday 05/11/2026 at 10:00am", past slots are refused, appointment_form rejects a time already passed today, and "check appointments" lists only future ones in date order. `rasa data validate`: no conflicts.

- 2026-10-29: Published this folder to https://github.com/safoora8877/RASA-Projects/tree/main/hospital_bot_telegram (commit "Add hospital bot - Telegram deployment", branch main; only this folder staged). README.md rewritten for the Telegram version. Not published: `credentials.yml`, `rasa_env/`, `models/`, `.rasa/`, `archive/`, `mock_api/hospital.db`, `.env`, logs. Secret scan of every committed file: clean. CLAUDE.md and a study guide are intentionally not in the repo.

## In Progress
- Nothing.

## Next Steps
1. Restart the action server (terminal 2) and Rasa (terminal 4), then re-test the booking flow in Telegram.
2. Optional: register `/start` and `/help` commands in @BotFather.
3. Test every flow in the Telegram app (see How to Run).
4. Optional polish: remove old inline keyboards after a click (button taps are now answered, and repeated taps are handled in the actions).
5. Open bugs from ERRORS.md: patient name containing a doctor's name overwrites `doctor_name`; typing a full slot ("Monday 10:00am") still doesn't set date/time (buttons and numbers work); mock API re-cancels cancelled IDs.

## How to Run
PowerShell, from this folder, each in its own terminal, after `rasa_env\Scripts\activate`:
```powershell
python mock_api/server.py                                                    # 1. mock API :8000
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"; rasa run actions       # 2. actions :5055
ngrok http --url=<your-ngrok-domain> 5005                    # 3. public HTTPS
rasa run --enable-api --cors "*"                                             # 4. Rasa :5005, web + Telegram
```
Rasa must be started from this folder (project root) so `addons.telegram_fixed` is importable.
Web widget only (no Telegram token needed): `rasa run --enable-api --cors "*" --connector rest`.
After code changes: retrain with `rasa train` (domain/data) or restart step 2 (actions only). Kill stray servers first (see PREVIOUS_PROJECT_SUMMARY.md).

## Config Notes
- Ports: Rasa 5005, actions 5055, mock API 8000.
- `HOSPITAL_API_BASE_URL=http://localhost:8000` must be set for the action server.
- `credentials.yml` is gitignored; it holds the Telegram token. Telegram key is `addons.telegram_fixed.TelegramInputFixed:` (not `telegram:`). Template: `credentials.example.yml`. It must keep `rest:` or the web widget stops working.
- `rasa run` with placeholder Telegram values fails with `Token is invalid!` (Rasa sets the webhook at startup). Use `--connector rest` until the token is filled in.
- Retry settings are constants at the top of `addons/telegram_fixed.py` (`WEBHOOK_RETRIES`, `SEND_RETRIES`, delays). A retried send after a timeout can, rarely, deliver the same message twice.
- ngrok uses a static domain (`<your-ngrok-domain>`), so `webhook_url` doesn't change between restarts.
- Channel-specific output: domain `channel: telegram` variants + `is_telegram(tracker)` in actions. The Telegram connector splits plain text on blank lines; keep Telegram texts to single newlines.
- Isolated testing: run the mock API with `HOSPITAL_DB_PATH=<scratch db>` and `MOCK_API_PORT=8001`, and `rasa run actions -p 5056`, so tests don't touch the real `mock_api/hospital.db`. In Git Bash set `MSYS_NO_PATHCONV=1` or `/start`-style messages get mangled.
- A SQLAlchemy `MovedIn20Warning` prints on every rasa command. It is harmless; Rasa 3.6 works with it.
- ngrok: `ngrok.exe` copied into `rasa_env\Scripts\` (works when the venv is active). Also installed via winget. Not part of requirements.txt; a rebuilt venv needs it copied again.
