# Tests

Two kinds: fast unit tests (pytest, no servers) and end-to-end Rasa test stories (`rasa test`, needs the isolated action server and mock API). Nothing here touches `mock_api/hospital.db` or the real ports (5005, 5055, 8000).

## Unit tests (rasa_env)

From the project folder, PowerShell:

```powershell
rasa_env\Scripts\python.exe -m pytest tests -q
```

| File | What it covers |
|---|---|
| `tests/test_dates.py` | `resolve_appointment_date` (weekday to next future date, today/tomorrow, explicit dates), `appointment_datetime`, `describe_date`, `_same_slot`, `format_date`, `_parse_time`, `normalize_appointment_id` |
| `tests/test_selection.py` | spoken choices: `parse_choice_number` ("the second one", "number two", "the last one"), `match_options` / `choose_option` (doctor names with or without "Dr.", "Thursday at ten", "ten a m", ambiguity), `clean_transcript` |
| `tests/test_speech_text.py` | `to_speech_text`: buttons to spoken lists, Dr. to Doctor, 10:00am to 10 a.m., dates, "A P T 3", echo and emoji removal |
| `tests/test_telegram_voice.py` | Telegram voice notes in (mocked download + a stub speech service: success, no speech, service down, too long, duplicate update ids), voice replies out (text first, then one voice note; TTS failure/timeout skipped), old buttons removed after a tap |
| `tests/test_triage.py` | serious symptoms (chest pain, breathing, fainting, severe bleeding, stroke signs), English and Roman Urdu: always `utter_triage_urgent`, whatever the /triage API says; other symptoms are not urgent. KI-11: the urgent reply is the only reply (the `urgent_symptom` slot, no doctor list when triage says high, forms reject the turn and keep their slots, the "Urgent symptom" rules cover every intent and form) |
| `tests/test_doctors.py` | KI-1: only doctors in `DOCTORS` are booked (`find_doctor`, unknown names cleared and the real doctors shown, both booking actions and the last guard before the API refuse an unknown name, "Dr"-only entities, a real doctor of another specialty) |
| `tests/test_voice_doctors.py` | KI-9: in voice conversations a doctor name that sounds like two of ours (Sara/Zara) is asked about with buttons and numbers, "Karen" suggests Dr. Kamran, and the doctor is read back before any booking (symptom flow, `action_confirm_booking`, `appointment_form`); typed conversations unchanged |
| `tests/test_name_readback.py` | KI-5: a spoken patient name is read back before use in all three name forms (yes keeps it, a typed name replaces it, no asks again), every name question has the read-back variant, a stale read-back is cleared, the spelling hint follows how the name arrived |
| `tests/test_spoken_date_time.py` | KI-10: a spoken date ("14 slash 0 1 slash 2027") or time ("1030", "15 0 0") given as a voice answer to `appointment_form` fills the slot like the typed answer; typed answers and other questions are not rewritten; a spoken past date is still refused |
| `tests/test_feedback.py` | 👍 / 👎 buttons: shown under the four final answers (booking confirmed, check, cancel, find-doctor), never during a form, while waiting for a selection or on Alexa; `action_feedback_negative` (starts `feedback_form`, or only apologises during another form); button titles never spoken |
| `tests/test_alexa_connector.py` | Alexa request mapping, certificate-URL rules, timestamp window, request signature verification with a self-made certificate chain, full fake turns (launch, catch-all, stop, session end, errors, slow Rasa) |

`tests/conftest.py` puts the project root on `sys.path`, so `addons` and `actions` import without `PYTHONPATH`.

## Speech service tests (speech_env)

```powershell
speech_env\Scripts\python.exe -m pytest speech_service/tests -q
```

`speech_service/tests/test_server.py` imports the Flask app directly (the Whisper model loads once, a few seconds): `/health`, 413 for a 70 s clip and an 11 MB body, 422 for silence, 400 for bad input, `/tts` formats, a TTS to STT round trip, `/speech_text`, CORS headers.

## End-to-end test stories (rasa test)

`tests/test_stories.yml` runs the trained model with the real custom actions. Start the isolated servers first (three PowerShell windows, rasa_env active, from the project folder), then run `rasa test`:

```powershell
# 1. scratch mock API on 8001 (any writable path for the database)
$env:HOSPITAL_DB_PATH = "$env:TEMP\test_hospital.db"; $env:MOCK_API_PORT = "8001"; python mock_api/server.py

# 2. action server on 5056 pointing at it
$env:HOSPITAL_API_BASE_URL = "http://127.0.0.1:8001"; rasa run actions -p 5056

# 3. endpoints file for the test, then the test itself
Set-Content -Encoding utf8 $env:TEMP\endpoints_test.yml "action_endpoint:`n  url: `"http://127.0.0.1:5056/webhook`""
rasa test --stories tests/test_stories.yml --endpoints $env:TEMP\endpoints_test.yml --out $env:TEMP\rasa_test_results
```

Results land in the `--out` folder (`failed_test_stories.yml` must stay empty; `story_report.json` and `intent_report.json` give the numbers). The free-text answers inside forms (names, dates) are deliberately not part of the stories: the story stops when the form activates, because a typed name is not an intent.

## Isolated flow scripts used during development

The step-by-step flow checks (REST, cmdline, fake Telegram updates, fake Alexa requests) were run from throwaway scripts outside the repo against the same isolated servers (ports 8001 / 5056 / 5007-5009). The scripts and their logs are not part of the repo. They covered:

- **REST and cmdline:** a full booking by symptoms and by "book with Dr. X", check, cancel, cancelling twice, unknown booking IDs, find a doctor with and without a specialty, spoken-style answers ("the second one", "Thursday at ten", "doctor nida"), and a patient name that contains a doctor's name.
- **Fake Telegram updates:** text, button taps and voice notes (failed download, too-long note, duplicate updates). Replies to the fake chat are rejected by Telegram, which is expected; what matters is that the bot handled each update.
- **Fake Alexa requests:** launch, a full booking by voice, check, cancel, help, fallback, stop and session end, plus rejection of a wrong skill id or an old timestamp.

Lessons from those runs: forms started by an action's `FollowupAction` are not policy predictions, so test stories end at the action that starts the form; and local clients should use `127.0.0.1` rather than `localhost` on this Windows machine.
