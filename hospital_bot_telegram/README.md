# Hospital Bot - Telegram deployment

A Rasa 3.6 assistant for **City Hospital**, deployed as a Telegram bot. Patients can describe their symptoms, get a specialist recommendation and book a real appointment. They can also check or cancel appointments and find doctors by specialty, all with tap-to-choose buttons.

This folder is the Telegram phase of the project. It starts from the finished web version in [`modified_hospital_bot`](../modified_hospital_bot). The same bot still works in the web widget and in `rasa shell`.

## What the bot does

- **Symptom-first booking:** you describe your symptoms and the bot recommends a specialist. You then pick a doctor and a time slot with buttons, confirm, and give your name. You get a real booking ID, such as `APT-3`.
- **Direct booking:** a message like "book me an appointment with Dr. Ahmed" starts a form. The form asks for your name, date and time, and checks that both are valid and in the future.
- **Triage:** urgent symptoms such as chest pain get a "go to the emergency room" warning. Mild ones get home-care advice.
- **Check and cancel:** "check my appointments" lists your future appointments with their booking IDs. "Cancel an appointment" cancels one by ID.
- **Find a doctor:** this shows the available doctors for a specialty.

Appointments are stored in a local mock hospital API backed by SQLite, so every booking is real and can be checked or cancelled.

## What changed from the web version

**Telegram channel.** The bot runs through Rasa's Telegram connector, with Telegram-specific replies:
- `/start` shows a welcome message with a four-button main menu.
- Doctor, time-slot, specialty and Yes/No choices are buttons.
- Each reply is a single message, and Telegram shows formatting literally, so replies use none.
- The booking ID appears in the confirmation text, because Telegram can't render the web widget's appointment cards.

**A custom connector** in `addons/telegram_fixed.py` replaces Rasa 3.6's stock one:
- **Event loop fix:** the stock connector fails every message with `RuntimeError: Event loop is closed`. The custom one creates a fresh Telegram client for each request and closes it afterwards.
- **Network retries:** registering the webhook at startup is retried 3 times. If it still fails, the server starts anyway with a warning. Each reply is retried twice on a timeout or connection error.
- **Old messages discarded:** messages sent while the bot was offline are dropped at startup, so they aren't replayed.
- **Button taps acknowledged:** Telegram's loading spinner stops right away when a button is tapped.

**Bug fixes from live testing:**
- **Double taps:** tapping a slot button twice no longer produces a "not sure what that number refers to" reply. Tapping a different, older option counts as a change of mind.
- **No redundant question:** the bot no longer asks "would you like me to help you book one?" right after showing the doctor buttons.
- **Real dates:** a weekday slot such as "Thursday 10:00am" now becomes the next future Thursday. The confirmation shows the actual date, such as "Thursday 05/11/2026 at 10:00am". Slots in the past are refused.
- **Future appointments only:** "check my appointments" lists only appointments still ahead, in date order.

The full history of each problem and fix is in [`ERRORS.md`](ERRORS.md).

## Project structure

| Path | What it is |
|---|---|
| `domain.yml`, `config.yml`, `data/` | Rasa domain, pipeline and policies, NLU data, rules and stories |
| `actions/actions.py` | Custom actions: recommendation, slots, booking, triage, check, cancel, find doctor, form validation |
| `addons/telegram_fixed.py` | The custom Telegram connector described above |
| `mock_api/server.py` | Mock hospital API (Flask + SQLite). The database `mock_api/hospital.db` is created on first run. |
| `web/index.html` | Web chat widget that talks to the same bot over Rasa's REST channel |
| `credentials.example.yml` | Template for `credentials.yml`, which holds the bot token and is never committed |
| `endpoints.yml` | Points Rasa at the action server |
| `STATE.md`, `ERRORS.md` | Current project state and the error log |
| `PREVIOUS_PROJECT_SUMMARY.md` | Short summary of the web version this phase started from |

Trained models (`models/`), the virtual environment and `credentials.yml` are not in the repo.

## Setup

You need Windows with PowerShell, Python 3.10 and a Telegram account. The versions used are Rasa 3.6.21 and rasa-sdk 3.6.2.

1. **Create the environment and install dependencies,** from this folder:

   ```powershell
   python -m venv rasa_env
   rasa_env\Scripts\activate
   pip install -r requirements.txt
   ```

2. **Train the model:**

   ```powershell
   rasa train
   ```

3. **Create a Telegram bot.** In Telegram, message **@BotFather**, send `/newbot` and follow the steps. Keep the token it gives you secret.

4. **Get a public HTTPS address with ngrok.** Telegram must be able to reach your computer.
   - Install ngrok and sign up at ngrok.com.
   - Run `ngrok config add-authtoken <your-ngrok-authtoken>`.
   - In the ngrok dashboard, claim your free static domain. A static domain means the webhook address never changes between restarts.

5. **Create `credentials.yml`.** Copy `credentials.example.yml` to `credentials.yml`, then fill in three values:
   - `access_token`: the bot token from BotFather.
   - `verify`: the bot's username, without the `@`.
   - `webhook_url`: `https://<your-ngrok-domain>/webhooks/telegram/webhook`.

   `credentials.yml` is gitignored. Keep the `rest:` entry in it, or the web widget stops working.

## Running the bot

Open four PowerShell terminals in this folder. Run `rasa_env\Scripts\activate` in each, then:

```powershell
# 1. Mock hospital API (port 8000)
python mock_api/server.py

# 2. Action server (port 5055)
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"; rasa run actions

# 3. Public HTTPS tunnel to Rasa
ngrok http --url=<your-ngrok-domain> 5005

# 4. Rasa server (port 5005), serving Telegram and the web widget. Start it last.
rasa run --enable-api --cors "*"
```

Rasa must be started from this folder, so it can import `addons.telegram_fixed`. Start it after ngrok, because it registers the webhook with Telegram on startup.

Then open your bot in Telegram and send `/start`.

**Other ways to chat with the same bot:**
- **Web widget:** open `web/index.html` in a browser while terminals 1, 2 and 4 are running.
- **Command line:** run `rasa shell` instead of terminal 4.
- **Without Telegram:** to run without a bot token, start Rasa with `rasa run --enable-api --cors "*" --connector rest`.

After changing `domain.yml` or `data/`, run `rasa train` again. After changing only `actions/actions.py`, restart terminal 2.

## Example Telegram conversation

```
You:  /start
Bot:  Assalam o Alaikum! I'm City Hospital's virtual assistant. ...
      [Book an appointment] [Check my appointments] [Cancel an appointment] [Find a doctor]
You:  (tap) Book an appointment
Bot:  Sure, I can help with that. What symptoms are you experiencing?
You:  cough, fever, sore throat
Bot:  I'm sorry to hear that. Based on your symptoms, I'd recommend seeing a General Physician.
      Which doctor would you prefer? Tap one below or type a name.
      [Dr. Hassan] [Dr. Nida]
You:  (tap) Dr. Nida
Bot:  Here are the available slots for Dr. Nida.
      [Thursday 10:00am] [Friday 9:00am] [Saturday 2:00pm]
You:  (tap) Thursday 10:00am
Bot:  Perfect - Thursday 05/11/2026 at 10:00am it is!
      Shall I go ahead and confirm this appointment?  [Yes, book it] [No]
You:  (tap) Yes, book it
Bot:  Great! What name should I book this appointment under?
You:  Ayesha Khan
Bot:  ✅ Appointment Confirmed!
      Patient: Ayesha Khan / Doctor: Dr. Nida / Date/Time: Thursday 05/11/2026 at 10:00am
      Booking ID: APT-3
```

## Troubleshooting

| Problem | What to do |
|---|---|
| `Token is invalid!` when starting Rasa | The token in `credentials.yml` is wrong or still a placeholder. |
| A warning that the Telegram webhook could not be set | The connection to Telegram timed out. The server still starts, and a webhook registered earlier keeps working. Restart Rasa once the network is stable. |
| The bot doesn't reply | Check that ngrok is running and its window shows `POST /webhooks/telegram/webhook` requests. Then check the Rasa terminal for errors. |
| `No module named 'addons'` | Start Rasa from this folder. |
| `Address already in use` | An old server is still running on that port. Close it first. |
| The bot says the hospital system isn't responding | The mock API isn't running, or `HOSPITAL_API_BASE_URL` wasn't set before starting the action server. |

To reset all appointments, stop the mock API, delete `mock_api/hospital.db`, and start the mock API again.

## Known limitations

- **Typed slots:** typing a full slot such as "Monday 10:00am" instead of tapping it doesn't set the date and time. Buttons and list numbers work.
- **Doctor names in patient names:** a patient name that contains a doctor's name, such as "Sara", can replace the chosen doctor.
- **Re-cancelling:** the mock API lets you cancel an appointment that is already cancelled.
- **Old buttons:** buttons on earlier messages stay clickable. The bot handles repeated taps, but it doesn't remove old buttons.
