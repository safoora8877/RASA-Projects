# Hospital Bot - Voice

A Rasa 3.6 assistant for **City Hospital** that you can talk to. Patients describe their symptoms, get a specialist recommendation, pick a doctor and a time, and book a real appointment. They can also check or cancel appointments and find doctors by specialty. Everything still works by text, and now also by voice: Telegram voice notes, a microphone in the web widget, and an Amazon Alexa skill. Speech recognition and the synthetic voice run locally and free (faster-whisper and Piper); no paid API is involved.

> This is the README of the voice-phase project (`hospital_bot_voice`), kept here as reference for the NLU-improvement task. After the move, its relative links were updated, and its references to the voice phase's working notes (state file, error log, summary of earlier phases), which are not part of this folder's repo, were replaced with short summaries of what they said. File paths below are relative to the project folder (`hospital_bot_voice_nlu_improvement/`), not to `docs/`. For the commands that work in this folder, see [`RUNNING.md`](RUNNING.md).

This folder is the voice phase of the project. It starts from the finished Telegram version in [`hospital_bot_telegram`](../../hospital_bot_telegram), which started from the web version in [`modified_hospital_bot`](../../modified_hospital_bot).

- **Web phase** (`modified_hospital_bot`): built the bot itself (symptom-first booking, triage, check/cancel by booking ID, find a doctor), the local mock hospital API (Flask + SQLite) that holds all appointment data, and the web chat widget with appointment cards.
- **Telegram phase** (`hospital_bot_telegram`): added a custom Telegram connector that replaces Rasa 3.6's stock one (which failed every message with `RuntimeError: Event loop is closed`), with retries on network errors and buttons for every choice. It also made weekday slots resolve to the next real future date, refused past slots, and listed only future appointments.

## What it does

- **Symptom-first booking:** "I have a fever and a sore throat" gets a General Physician recommendation and the two available doctors. Pick one by button, by name ("doctor nida") or by number ("the second one"), then a time slot the same way ("Thursday at ten", "the first one"), confirm, give your name, and get a real booking ID such as `APT-3`.
- **Direct booking:** "book me an appointment with Dr. Ahmed" starts a form that asks for your name, date and time and checks that they are valid and in the future.
- **Triage:** urgent symptoms such as chest pain get an emergency warning first; mild ones get home-care advice.
- **Check and cancel:** "check my appointments" lists what is ahead with the booking IDs. "Cancel appointment APT-3" cancels it, and cancelling twice says so.
- **Find a doctor:** "find me a doctor" offers the specialties; "find me a cardiologist" lists them.
- **Voice on three channels:**
  - **Telegram:** send a voice note instead of typing. The bot replies "I heard: ..." and then answers in text and with one voice note of its own.
  - **Web widget:** a mic button records your message; the transcript becomes your chat bubble. A speaker toggle reads the replies aloud.
  - **Alexa:** "Alexa, open city hospital helper" and talk through the whole booking by voice.

Appointments are stored in a local mock hospital API backed by SQLite, so every booking is real and can be checked or cancelled.

## What changed from the Telegram version

- **A local speech service** (`speech_service/`, its own venv `speech_env`, port 5070): speech-to-text with faster-whisper on the CPU, text-to-speech with Piper (Windows SAPI voices as fallback), OGG/Opus, MP3 and WAV output, plus the spoken wording of a bot turn (`/speech_text`). Doctor names and specialties are passed to Whisper as vocabulary hints, so "Doctor Nida" is recognised.
- **Telegram voice notes** in and out (`addons/telegram_fixed.py`): download, transcribe, echo "I heard: ...", handle like text; after a voice note the replies are also sent as one voice note. Updates are deduplicated by id. Old inline keyboards are removed after a tap.
- **Voice-friendly understanding** (`actions/actions.py`): "the second one", "number two", "option 3", "the last one", "doctor nida", "Thursday at ten", "ten a m", "thursday 10 o'clock" all work on every channel; ambiguous answers get "Did you mean X or Y?". A spoken "Yes." or "doctor nida" is cleaned before it reaches Rasa (`addons/speech_text.py`). Low-confidence voice input gets a voice-specific hint instead of the text fallback. A spoken patient name adds a line explaining how to fix a misspelt name.
- **Shared spoken wording** (`addons/speech_text.py`, `to_speech_text`): buttons become "You can say: Doctor Hassan, or Doctor Nida." or "Say one for Thursday 10 a.m., two for ...", "Dr." becomes "Doctor", "10:00am" becomes "10 a.m.", "05/11/2026" becomes "Thursday the 5th of November", and "APT-3" is spelled "A P T 3". Telegram, the widget and Alexa all use it.
- **Web widget voice** (`web/index.html`): mic button (click to start, click to stop, 60 s limit), speaker toggle, plain-word errors. Served over http://localhost:8080 because browsers refuse the microphone on `file://` pages.
- **Alexa custom skill connector** (`addons/alexa_connector.py`, `alexa/interaction_model.json`): HTTPS endpoint on the same ngrok domain, full Amazon request verification, every step doable by voice.
- **Carried-over bugs fixed:** typing a full slot ("Thursday 10:00am") now sets the date and time; a patient name containing a doctor's name (for example a patient whose first name is also a doctor's name) no longer replaces the chosen doctor; cancelling an already-cancelled booking says "was already cancelled"; old Telegram buttons disappear after a tap; "find me a doctor" without a specialty shows the specialty buttons. How they were fixed: a global slot validation action (`action_validate_slot_mappings`) keeps the chosen doctor unless the user is really choosing a doctor; the mock API answers `409 already_cancelled` for a cancelled booking; the Telegram connector removes the keyboard right after a tap; and `find_doctor` got examples without a specialty.
- **Fixes from live Telegram voice testing:** a spoken confirmation meant for the previous question was once stored as the patient name, so name answers that sound like yes/no are now rejected and asked again (`looks_like_yes_no`, `validate_name_answer`, `validate_confirm_booking_form`). Voice replies used to arrive after the user had already answered; text-to-speech now starts while the texts are being sent, and a voice reply that is still being prepared is dropped when the user sends something new.
- **Tests:** unit tests in `rasa_env`, speech-service tests in `speech_env`, and end-to-end test stories for `rasa test` (see [`tests/README.md`](../tests/README.md) for how to run them).

## Architecture

```
 Telegram app ──voice note / text──> api.telegram.org ──┐
 Alexa device or simulator ─────────> Alexa service ────┤  POST https://<ngrok-domain>/webhooks/...
                                                        v
                                               ngrok tunnel  ->  http://localhost:5005
                                                        v
 Browser (http://localhost:8080/web) ──REST──>   Rasa server :5005
                                                   addons/telegram_fixed.py   (telegram, voice notes in + out)
                                                   addons/alexa_connector.py  (alexa)
                                                   rest channel               (web widget)
                                                        │  custom actions
                                                        v
                                                 Action server :5055  (actions/actions.py)
                                                        │  HTTP
                                                        v
                                                 Mock hospital API :8000  (Flask + SQLite)

 Speech service :5070  (speech_service/server.py, speech_env)
   /stt  <- Telegram connector (voice notes), web widget (microphone)
   /tts  <- Telegram connector (voice replies), web widget (speaker)
   /speech_text <- web widget (spoken wording; Telegram and Alexa call the same Python directly)
   Alexa needs no speech service: Alexa does the listening and speaking itself.
```

| Path | What it is |
|---|---|
| `domain.yml`, `config.yml`, `data/` | Rasa domain, pipeline and policies, NLU data, rules and stories |
| `actions/actions.py` | Custom actions, spoken-choice matching, date helpers, global slot validation, form validation |
| `addons/telegram_fixed.py` | Telegram connector: event-loop fix, retries, voice notes in and out, dedup, button cleanup |
| `addons/alexa_connector.py` | Alexa custom-skill connector with request verification |
| `addons/speech_text.py` | Transcript cleanup and the spoken wording of bot replies, shared by all voice channels |
| `alexa/interaction_model.json` | Interaction model to paste into the Alexa developer console |
| `speech_service/` | Local speech-to-text / text-to-speech service (own venv), vocabulary hints, voice download script, its tests |
| `mock_api/server.py` | Mock hospital API (Flask + SQLite); `mock_api/hospital.db` is created on first run |
| `web/index.html` | Web chat widget with mic and speaker, talking to Rasa's REST channel |
| `tests/` | Unit tests and `rasa test` stories, with their own README |
| `credentials.example.yml` | Template for `credentials.yml` (Telegram token, Alexa skill id), which is never committed |

Not in the repo: `credentials.yml`, both virtual environments, trained models, the Whisper model cache, the Piper voice files, the SQLite database and the local working notes (state file, error log, summary of earlier phases).

## Setup

Windows with PowerShell, Python 3.10, a Telegram account and (for Alexa) a free Amazon Developer account. Versions: Rasa 3.6.21, rasa-sdk 3.6.2, faster-whisper 1.2.1, piper-tts 1.8.0.

1. **Rasa environment** (from this folder):

   ```powershell
   python -m venv rasa_env
   rasa_env\Scripts\activate
   pip install -r requirements.txt
   rasa train
   ```

   Never install speech packages into `rasa_env`: Rasa pins numpy 1.23.5, tensorflow 2.12 and protobuf 4.23, and the speech stack needs newer versions.

2. **Speech environment** (second venv, same folder):

   ```powershell
   python -m venv speech_env
   speech_env\Scripts\activate
   pip install -r speech_service/requirements.txt
   python speech_service/download_voice.py
   ```

   Downloads: the Piper voice `en_US-lessac-medium` (63 MB, into `speech_service/voices/`) by the script above, and the Whisper model `base.en` (about 145 MB, into `%USERPROFILE%\.cache\huggingface`) automatically the first time the service starts. Both are free. For Urdu or for translating speech to English, start the service with `$env:STT_MODEL = "small"` (about 460 MB, 2 to 3 times slower). Details in [`speech_service/README.md`](../speech_service/README.md).

3. **Telegram bot and ngrok** (as in the Telegram version): create a bot with **@BotFather**, install ngrok, `ngrok config add-authtoken <your-ngrok-authtoken>`, and claim a free static domain in the ngrok dashboard so the webhook address never changes.

4. **`credentials.yml`:** copy `credentials.example.yml` to `credentials.yml` and fill in the Telegram `access_token`, `verify` (bot username without `@`) and `webhook_url` (`https://<your-ngrok-domain>/webhooks/telegram/webhook`). Keep the `rest:` entry (the web widget needs it). The Alexa `skill_id` comes later from the developer console.

5. **Alexa skill** (optional, free, no Echo device and no AWS Lambda needed):
   1. Sign in at https://developer.amazon.com/alexa/console/ask and click *Create Skill*: name `City Hospital Helper`, English (US), model **Custom**, hosting **Provision your own**, start from scratch.
   2. *Interaction Model > JSON Editor*: paste [`alexa/interaction_model.json`](../alexa/interaction_model.json), *Save Model*, *Build Model*. Invocation name: `city hospital helper`.
   3. *Endpoint*: HTTPS, Default Region `https://<your-ngrok-domain>/webhooks/alexa/webhook`, SSL certificate type **"My development endpoint is a sub-domain of a domain that has a wildcard certificate from a certificate authority"** (ngrok domains use wildcard certificates). *Save Endpoints*.
   4. Copy *Your Skill ID* (`amzn1.ask.skill....`) into `credentials.yml` under `addons.alexa_connector.AlexaInput`, keep `verify_signature: true`, and restart Rasa.
   5. *Test* tab: switch from *Off* to **Development**, then type or say "open city hospital helper".

   The connector checks the skill id, rejects requests older than 150 seconds and verifies Amazon's request signature (`Signature-256`, `SignatureCertChainUrl`) with the `cryptography` package already in `rasa_env`. Alexa waits at most 8 seconds for an answer, so the action server and mock API must be running.

## Running the bot

Six PowerShell windows in this folder. Windows 1 to 4 need `rasa_env\Scripts\activate`, window 5 needs `speech_env\Scripts\activate`, window 6 needs any Python.

```powershell
# 1. Mock hospital API (port 8000)
python mock_api/server.py

# 2. Action server (port 5055)
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"; rasa run actions

# 3. Public HTTPS tunnel to Rasa (Telegram and Alexa webhooks)
ngrok http --url=<your-ngrok-domain> 5005

# 4. Rasa server (port 5005): Telegram, Alexa and the web widget. Start it after ngrok.
rasa run --enable-api --cors "*"

# 5. Speech service (port 5070): speech-to-text and text-to-speech
python speech_service/server.py

# 6. Web widget at http://localhost:8080/ (the mic needs http, not file://)
python -m http.server 8080 --directory web
```

Rasa must be started from this folder so it can import `addons.telegram_fixed` and `addons.alexa_connector`. Without a Telegram token, run `rasa run --enable-api --cors "*" --connector rest` for the widget only. `rasa shell` works too (text only). Only one Rasa server can use the same Telegram bot token at a time.

Options: `$env:VOICE_REPLIES = "false"` before `rasa run` turns off Telegram voice replies (transcription still works); `$env:SPEECH_SERVICE_URL` points the connector at a speech service elsewhere (default `http://127.0.0.1:5070`); `$env:STT_MODEL`, `$env:TTS_ENGINE`, `$env:PIPER_VOICE` configure the speech service.

After changing `domain.yml` or `data/`, run `rasa data validate` and `rasa train`. After changing `actions/actions.py`, restart window 2. After changing a connector or `credentials.yml`, restart window 4. After changing `speech_service/`, restart window 5.

## Example voice conversation (Telegram)

```
You:  (voice) "I have a fever and a sore throat"
Bot:  I heard: I have a fever and a sore throat
      I'm sorry to hear that. Based on your symptoms, I'd recommend seeing a General Physician.
      Which doctor would you prefer? Tap one below or type a name.   [Dr. Hassan] [Dr. Nida]
      (voice note) "... Which doctor would you prefer? You can say: Doctor Hassan, or Doctor Nida."
You:  (voice) "doctor nida"
Bot:  I heard: Dr. Nida
      Here are the available slots for Dr. Nida. ...   [Thursday 10:00am] [Friday 9:00am] [Saturday 2:00pm]
      (voice note) "... Say one for Thursday 10 a.m., two for Friday 9 a.m., or three for Saturday 2 p.m."
You:  (voice) "the first one"
Bot:  I heard: the first one
      Perfect - Thursday 19/11/2026 at 10:00am it is! Shall I go ahead and confirm this appointment?   [Yes, book it] [No]
      (voice note) "Perfect - Thursday the 19th of November at 10 a.m. it is! ... Say yes to book it, or no."
You:  (voice) "yes"
Bot:  I heard: yes
      Great! What name should I book this appointment under?
You:  (voice) "Ayesha Khan"
Bot:  I heard: Ayesha Khan
      ✅ Appointment Confirmed! Patient: Ayesha Khan / Doctor: Dr. Nida / Date/Time: Thursday 19/11/2026 at 10:00am / Booking ID: APT-3
      If your name is spelled wrong, type 'cancel appointment APT-3' and book again by typing your name.
      (voice note) "Appointment Confirmed! ... Booking ID: A P T 3. ..."
```

On Alexa the same conversation is spoken end to end: "Alexa, open city hospital helper" ... "I have a fever and a sore throat" ... "doctor nida" ... "the first one" ... "yes" ... "my name is Ayesha Khan". Cancel with "cancel appointment a p t three".

## Troubleshooting

| Problem | What to do |
|---|---|
| The web widget's mic button says voice input needs http://localhost:8080 | You opened `web/index.html` as a file. Run window 6 and open http://localhost:8080/ instead. |
| "Microphone access was blocked" | Click the lock or camera icon in the address bar, allow the microphone for localhost, try again. |
| "The speech service isn't running" (widget) or "Sorry, I couldn't understand that voice message" for every voice note (Telegram) | Start window 5. Check http://127.0.0.1:5070/health in a browser. |
| Transcription is slow | Normal on a laptop CPU: about 2 s per short clip with `base.en`. The `small` model is 2 to 3 times slower. Close other heavy programs; keep voice notes short. |
| Telegram bot doesn't reply | ngrok (window 3) must show `POST /webhooks/telegram/webhook`. Check the Rasa terminal; a network timeout to api.telegram.org is retried and logged. |
| `Token is invalid!` when starting Rasa | The Telegram token in `credentials.yml` is wrong or still a placeholder. |
| Alexa: "There was a problem with the requested skill's response" | ngrok and Rasa must be running; the endpoint must end in `/webhooks/alexa/webhook`; the wildcard SSL option must be selected; `skill_id` must match. Look for `Alexa request rejected: ...` in the Rasa terminal. Replies must arrive within 8 seconds. |
| Alexa connector logs "skill_id is not set (placeholder)" | Fill the real skill id in `credentials.yml` and restart Rasa. |
| `No module named 'addons'` | Start Rasa from this folder. |
| `Address already in use` | An old server still holds the port. Close it first. |
| The bot says the hospital system isn't responding | Window 1 isn't running, or `HOSPITAL_API_BASE_URL` wasn't set before starting window 2. |
| ngrok: `Only paid plans may create endpoints with custom hostnames ... ERR_NGROK_314` | The placeholder `<your-ngrok-domain>` was typed literally. Use your account's free static `*.ngrok-free.dev` domain, the same one as in `credentials.yml` `webhook_url`; the Alexa endpoint must use it too. |
| `rasa --version` shows a `Python Path` in another project folder | The venv was copied from another folder: its `.exe` launchers and `activate` scripts keep the old absolute path. Call `rasa_env\Scripts\python.exe -m rasa ...` directly (see [`RUNNING.md`](RUNNING.md)) or recreate the venv. |
| `rasa test` or the action server fails with `Cannot connect to host localhost:... getaddrinfo failed` | Use `127.0.0.1` instead of `localhost` in `endpoints.yml` and `HOSPITAL_API_BASE_URL`; some Windows machines resolve `localhost` slowly or not at all. |

To reset all appointments, stop the mock API, delete `mock_api/hospital.db`, and start it again.

## Known limitations

- **Speech accuracy:** accents, background noise and short clips cause misrecognitions; names are the weakest point, which is why a spoken name gets the "if your name is spelled wrong" hint. Doctor names and specialties are passed to Whisper as hints, patient names are not.
- **CPU speed:** transcription takes about 2 seconds per short clip on this laptop, and voice replies take another 1 to 2 seconds; the voice note arrives after the text.
- **Urdu:** needs the `small` model (`$env:STT_MODEL = "small"`) and `task=translate` on `/stt` to turn Urdu speech into English text for the bot; the offline voices are English only (an online edge-tts option exists, off by default).
- **Alexa needs ngrok running** and your laptop online; the skill is in Development mode (your account only) and is not published.
- **Alexa sends lowercase text**, so spoken names are stored as spoken ("ayesha khan").
- **Nonsense input** is not always caught by the fallback: the intent classifier sometimes gives gibberish a confident wrong intent (for example "qwxz vbnm" as goodbye), and which one changes from training to training.
- **Doctors and slots live in two places** (`DOCTORS` in `actions/actions.py` and `SEED_DOCTORS` in `mock_api/server.py`) and must be kept in sync by hand, together with `speech_service/vocabulary.py` and `alexa/interaction_model.json`.
