# Previous Project Summary (web version of the hospital bot)

Condensed from `archive/PROJECT_STATE.md` and `archive/ISSUES_AND_FIXES.md` (state as of 2026-10-12).

## What the bot does
Hospital assistant built on Rasa 3.6. It recommends a specialist from symptoms, triages severity
(urgent / schedule / home care), books, checks and cancels appointments, and finds doctors by specialty.
All booking data is real (persisted in a mock API), never fabricated.

## Structure
- **Intents (18):** greet, goodbye, book_appointment, describe_symptoms, select_doctor, select_time,
  select_option, confirm, deny, ask_available_doctors, ask_available_slots, thank_you,
  ask_bot_capabilities, bot_challenge, out_of_scope, cancel_appointment, check_appointment, find_doctor.
- **Forms (3):** `appointment_form` (patient_name, doctor_name, appointment_date, appointment_time),
  `check_appointment_form` and `confirm_booking_form` (patient_name only, started via `FollowupAction`).
- **Custom actions (10, `actions/actions.py`):** action_recommend_doctor, action_show_slots,
  action_confirm_booking, action_handle_selection, action_check_appointment, action_book_appointment,
  action_cancel_appointment, action_find_doctor, action_check_symptoms, validate_appointment_form.
- **Flows:** bare "book appointment" -> symptom-first flow (recommend + triage -> pick doctor -> pick slot
  -> confirm). "Book with Dr. X" -> `appointment_form`. Doctor/slot lists send `buttons` and accept a
  number, ordinal or the option's text.
- **Custom payloads:** `action_book_appointment` sends `{"type": "appointment_confirmed", ...}` and
  `action_check_appointment` sends `{"type": "appointment_list", ...}` via `json_message`. The web widget
  used them to render appointment cards. A Telegram channel will need its own handling of these.
- **Mock API (`mock_api/server.py`):** Flask + SQLite (`mock_api/hospital.db`, auto-created, gitignored).
  Endpoints: `GET /health`, `GET /doctors?specialty=`, `POST /triage`, `GET /patients/<id>/appointments`,
  `GET /appointments?patient_name=`, `POST /appointments`, `POST /appointments/<id>/cancel`.
  Appointment IDs are `APT-N`. Sample patients P1001, P1002.
- **Config:** env vars `HOSPITAL_API_BASE_URL` (must be `http://localhost:8000`), `HOSPITAL_API_KEY`
  (optional), `MOCK_API_PORT` (default 8000).

## Ports
| Process | Port |
|---|---|
| Rasa server (`rasa run --enable-api --cors "*"`) | 5005 |
| Action server (`rasa run actions`) | 5055 |
| Mock API (`python mock_api/server.py`) | 8000 |

## How to run (PowerShell, from this folder)
```powershell
rasa_env\Scripts\activate
rasa train
# Terminal 1
python mock_api/server.py
# Terminal 2
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"; rasa run actions
# Terminal 3
rasa run --enable-api --cors "*"
```
Test with `rasa shell` (real PowerShell/cmd window only) or POST to
`http://localhost:5005/webhooks/rest/webhook`.

## Past errors whose fixes still matter
- **Stale behavior / empty `[]` replies after restarts.** On Windows a second server can bind an already-used
  port silently. Kill strays before restarting:
  `Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { $_.CommandLine -match 'mock_api|rasa' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }`
- **Two rules on the same bare intent = training failure.** New rules must be narrowed (entity or
  `condition`) or extend the existing rule instead of competing with it.
- **Form free-text slots.** Slots typed inside a form need `from_text` conditioned on `active_loop` and
  `requested_slot`. Never use an unconditional `from_text, intent: X` mapping: it captures the trigger
  sentence itself as the slot value.
- **`Handle numbered selection` rule** must keep `condition: active_loop: null`, or it hijacks form input.
- **`UnicodeEncodeError` on Windows cp1252 console.** Avoid emoji and em dashes in responses; `✅` and `•`
  are known safe.
- **`rasa shell` -> `NoConsoleScreenBufferError`** under Git Bash or other non-Windows ptys. Use a real
  PowerShell/cmd window or the REST webhook.
- **Rasa 3.6 needs Python 3.8 to 3.10.** The venv uses Python 3.10.

## Known open limitations
- "find me a doctor" with no specialty is misclassified as `book_appointment`.
- `doctor_name` from the trigger sentence can lose its "Dr." prefix (cosmetic).
- No automated tests exist.
