# Hospital Bot (modified)

A Rasa-based conversational assistant for **City Hospital** that helps patients book a doctor's appointment through chat. It recognizes symptoms, recommends a specialist, walks the user through picking a doctor and time slot, and confirms the booking — with small talk and graceful fallbacks along the way.

This is a modified copy of this repo's original `hospital_bot` — see
**"Modifications in this version"** directly below for what changed and why.

It has two parallel booking paths that share the same domain, and — as of
this version — both end in a real, persisted appointment:

1. **Symptom-first flow** — describe your symptoms, get a specialist recommendation, pick a doctor and time slot by name, number, or button click, confirm. Now asks for your name and books a real appointment via the hospital API (previously fabricated a booking ID that was never actually stored — see below).
2. **Structured `appointment_form` flow** — say "book me an appointment with Dr. Ahmed" (naming a doctor directly) and the bot collects your name, doctor, date, and time through a Rasa Form, validates the date/time, then books it through the hospital API layer.

There's also a **hospital API integration** (`actions/actions.py`) for checking/booking/cancelling appointments, finding doctors by specialty, and symptom triage, backed by a **local mock API + SQLite database** you can run out of the box — see "External API integration" below.

## Modifications in this version

Full technical detail (root causes, exact fixes, what was verified and how)
lives in `ISSUES_AND_FIXES.md` (chronological log) and `PROJECT_STATE.md`
(current-state snapshot of the whole system). This section is the readable
summary.

**Connected the web widget to the real bot.** `web/index.html` used to be a
fully self-contained demo with its own hardcoded JS conversation logic (fake
doctors/slots, a random booking reference) and no connection to Rasa at all.
It's now a thin REST client: every message is POSTed to Rasa's REST webhook,
and whatever the trained bot actually says back is what renders — including
real bookings against the mock database. See "Running the web chat widget"
below.

**Both booking paths now book for real.** The symptom-first flow used to end
by fabricating a random booking ID (`#8995`-style) that was never sent to
any API or stored anywhere. It now asks for your name if it doesn't already
have one, books through the same real `POST /appointments` call the
structured flow uses, and produces a real, checkable/cancellable `APT-N`
appointment — identical end result either way.

**Appointment cards.** After a real booking, the bot sends a structured
payload (not just text) with the booking details. The web widget reads this
and asks "Would you like me to generate your appointment card?" — on "Yes,"
it builds a downloadable/printable HTML card from the real data, client-side.
Asking to check your appointments (e.g. "how many appointments are there
under my name") now properly asks for your name first if it doesn't already
know it, then shows each appointment as its own card.

**Click or type, your choice.** Doctor and time-slot lists now show
clickable buttons in the web widget, *in addition to* still accepting typed
input (a name, a number, or the option's own text like "friday, 9:00 am") —
previously, only a bare number actually worked despite the bot's own
messages inviting free text too.

**Bug fixes** (full writeups in `ISSUES_AND_FIXES.md`):
- Typing a doctor's name with different casing/punctuation ("dr nida")
  used to fail with a misleading "couldn't find slots" message.
- `check_appointment`/`cancel_appointment` could silently capture their own
  trigger sentence as the patient ID/appointment ID they were meant to ask
  for, defeating the question entirely.
- The structured booking form broke on dates typed in its own suggested
  format (`25/12/2026`) — a numbered-selection rule was unconditionally
  hijacking the turn.
- A rule/story conflict that blocked `rasa train` from completing at all.
- The mock API's appointments table no longer seeds fake data — appointments
  only exist once actually booked, with real SQLite-generated `APT-N` IDs.

## What's in here

- `data/`, `domain.yml`, `config.yml` — Rasa NLU training data, conversation rules/stories, and the dialogue domain (intents, slots, responses, the `appointment_form`, `check_appointment_form`, `confirm_booking_form`).
- `actions/` — custom Python actions (`rasa-sdk`):
  - Symptom-first flow: `ActionRecommendDoctor`, `ActionShowSlots`, `ActionHandleSelection`, `ActionConfirmBooking` (now books for real — see "Modifications" above).
  - API-integrated actions: `ActionCheckAppointment`, `ActionBookAppointment`, `ActionCancelAppointment`, `ActionFindDoctor`, `ActionCheckSymptoms`, and `ValidateAppointmentForm` (validates `appointment_form`'s date/time/name fields). See the comment blocks at the top of `actions/actions.py` for exactly which slots each action reads/sets.
- `mock_api/server.py` — a small local Flask server backed by SQLite (`mock_api/hospital.db`, created automatically) that implements the hospital API endpoints `actions/actions.py` calls. Point `HOSPITAL_API_BASE_URL` at it and every booking/cancel/lookup actually works against real data instead of always hitting the "API unreachable" fallback.
- `endpoints.yml` — points Rasa at the action server (`http://localhost:5055/webhook`).
- `models/` — **not included in this repo** (large trained-model binaries, regenerated by `rasa train` — see "Running the Rasa bot" below).
- `web/index.html` — a thin REST client chat widget for City Hospital, connected to the real trained bot (see "Modifications" above) — not a standalone demo.
- `ISSUES_AND_FIXES.md` — a running log of bugs found during development and how they were fixed.
- `PROJECT_STATE.md` — a current-state snapshot of the whole system (architecture, every conversation flow, full domain inventory, known limitations).

## External API integration

`actions/actions.py` calls a hospital API through two small helpers, using whatever base URL `HOSPITAL_API_BASE_URL` is set to (defaults to the placeholder `http://hospital-api.local`, which will always fail to connect):

- `api_get(endpoint, params)` / `api_post(endpoint, payload)` — attach an `Authorization: Bearer <token>` header read from the `HOSPITAL_API_KEY` environment variable (never hardcoded), enforce a 5-second timeout, and catch every `requests` exception. On any failure (timeout, connection error, non-200 status, bad JSON) they log the error and return `None` instead of raising — every action that calls them checks for `None` and dispatches a friendly `utter_api_error` message rather than crashing.
- `format_date(date_str)` — normalizes a date string to `DD/MM/YYYY`.

`ActionFindDoctor` and `ActionCheckSymptoms` additionally fall back to the bot's local doctor directory / a keyword-based triage heuristic if the live API is unreachable, so the bot still answers usefully even with no backend running at all.

### Local mock hospital API (recommended for development/testing)

Instead of always hitting the placeholder URL and falling back, run the bundled mock API — a real Flask server backed by a real SQLite database (`mock_api/hospital.db`, auto-created on first run). It seeds the same doctors as the bot's offline directory, plus two sample patients (`P1001` "Ayesha Khan", `P1002` "Bilal Ahmed") for testing patient-ID lookups — but **no appointments are seeded**. The appointments table starts empty; an appointment only exists once it's actually booked through the bot (or directly via `POST /appointments`), and its ID is a real SQLite `AUTOINCREMENT` value formatted as `APT-1`, `APT-2`, etc. — never reused, even after a cancellation. `actions/actions.py`'s HTTP-calling code doesn't change at all — it's just pointed somewhere that actually answers.

```bash
# Terminal — start the mock API (creates/seeds mock_api/hospital.db on first run)
python mock_api/server.py
# -> Mock hospital API running at http://localhost:8000

# Terminal — point the action server at it, then start it
# Windows (PowerShell)
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"
rasa run actions
```

Inspect the data directly with any SQLite browser, or the `sqlite3` CLI (`seq` is the raw autoincrement number, `id` is the `APT-<seq>` string the bot and every endpoint actually use):

```bash
sqlite3 mock_api/hospital.db "select seq, id, patient_name, doctor_name, appointment_date, appointment_time, status from appointments;"
```

Delete `mock_api/hospital.db` and restart `mock_api/server.py` to reset everything — doctors/patients back to the seed list, appointments back to empty.

### Pointing at the real hospital system later

```bash
# Windows (PowerShell)
$env:HOSPITAL_API_KEY = "your-real-token"
$env:HOSPITAL_API_BASE_URL = "https://real-hospital-api.example.com"

rasa run actions
```

The mock server does **not** check the `Authorization` header — auth only starts mattering once you point `HOSPITAL_API_BASE_URL` at something that enforces it.

## Running the Rasa bot

```bash
python -m venv rasa_env
rasa_env\Scripts\activate        # Windows
pip install -r requirements.txt

rasa train

# in one terminal:
rasa run actions

# in another terminal:
rasa shell
```

## Running the web chat widget

`web/index.html` is a thin client for the real trained bot — it no longer has
any hardcoded conversation logic of its own. Every message you type gets
POSTed to Rasa's REST webhook (`http://localhost:5005/webhooks/rest/webhook`
by default - see `RASA_SERVER_URL` near the top of the `<script>` block if
you need to point it elsewhere), and whatever the bot actually says back
(including real bookings/cancellations against the mock database) is what
gets rendered.

To use it, all three backend pieces need to be running:

```bash
# Terminal 1 — mock hospital API
python mock_api/server.py

# Terminal 2 — action server
# Windows (PowerShell)
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"
rasa run actions

# Terminal 3 — Rasa's REST API - the one the widget actually talks to.
# --cors is required: without it the browser's CORS preflight gets no
# Access-Control-Allow-Origin header and every fetch() from the page fails.
rasa run --enable-api --cors "*"
```

Then open `web/index.html` directly in a browser (double-click it, or
`file:///...` - no server or build step needed for the HTML itself). If any
of the three servers above aren't reachable, the widget shows a clear
connection-error message in the chat instead of silently failing or falling
back to fake data.

## Testing Custom Actions

By default `HOSPITAL_API_BASE_URL` points at the placeholder `http://hospital-api.local`, which will never connect — that's fine for exercising fallback behavior, but for the actual booking/cancel/lookup flows to succeed, start the bundled mock API first (see "Local mock hospital API" above).

### Commands

```bash
# Terminal 1 — mock hospital API (creates/seeds mock_api/hospital.db on first run)
python mock_api/server.py

# Terminal 2 — action server, pointed at the mock API
# Windows (PowerShell)
$env:HOSPITAL_API_BASE_URL = "http://localhost:8000"
rasa run actions

# Terminal 3 — retrain (picks up the new domain/rules/stories/nlu) and chat
rasa train
rasa shell

# Or test over the REST API instead of an interactive shell:
rasa run --enable-api
curl -X POST http://localhost:5005/webhooks/rest/webhook \
  -H "Content-Type: application/json" \
  -d "{\"sender\": \"tester\", \"message\": \"hi\"}"

# Validate the data/domain for conflicts (e.g. rule clashes) before training:
rasa data validate
```

### Example conversation flows

These assume the mock API (Terminal 1 above) is running and `HOSPITAL_API_BASE_URL` points to it. To see the offline/error fallback paths instead, just skip Terminal 1 — every example below then ends in `utter_api_error` (or, for `find_doctor`, the local-directory fallback) rather than a real result.

**1. Structured booking via `appointment_form` → `ActionBookAppointment`**
Naming a doctor directly activates the form instead of the symptom-first flow.
```
> book me an appointment with Dr. Ahmed
Can I get your full name for the booking?
> Ayesha Khan
What date works for you? (e.g. 25/12/2026)
> 25/12/2026
And what time would you like? (e.g. 10:00 or 2:30 PM)
> 10:00
You're all set, Ayesha Khan! Your appointment with Dr. Ahmed on 25/12/2026 at 10:00 is confirmed.
```
Check it landed in the database: `sqlite3 mock_api/hospital.db "select * from appointments where patient_name='Ayesha Khan';"`.

**2. Form validation — bad date and bad time get rejected and re-asked**
```
> book me an appointment with Dr. Sara
Can I get your full name for the booking?
> Bilal Ahmed
What date works for you? (e.g. 25/12/2026)
> 01/01/2020
That date doesn't look right, or it's already in the past. Please give me a valid future date, like 25/12/2026.
> 25/12/2026
And what time would you like? (e.g. 10:00 or 2:30 PM)
> not a time
I didn't recognize that time. Please use a format like 14:30 or 2:30 PM.
> 2:30 PM
```
Confirms `ValidateAppointmentForm.validate_appointment_date`/`validate_appointment_time` reject bad input, null out the slot, and re-prompt instead of silently accepting garbage — this happens before the form ever reaches the API, so it behaves the same whether or not the mock server is running.

**3. Symptom check path → `ActionCheckSymptoms` triage**
```
> I have chest pain
I'm sorry to hear that. Based on your symptoms, I'd recommend seeing a Cardiologist. ...
URGENT: Based on what you've described, this sounds serious. Please go to the nearest emergency room or call emergency services right away.
```
With the mock API running, this hits its real `/triage` endpoint (same keyword logic as the local fallback, so the result is the same either way — "chest pain" → `high` → `utter_triage_urgent`). Try `I have a mild rash` (→ `utter_triage_schedule`) and `I have a sore throat` (→ `utter_triage_homecare`) to see the other two branches.

**4. `ActionFindDoctor`, `ActionBookAppointment`, `ActionCheckAppointment`, `ActionCancelAppointment` — real data from the mock database**

The appointments table starts empty (nothing is seeded) — this flow books one first, then checks/cancels it.

```
> find me a Cardiologist
Available Cardiologist doctors:
  • Dr. Ahmed
  • Dr. Aisha

> book me an appointment with Dr. Ahmed
Can I get your full name for the booking?
> Ayesha
What date works for you? (e.g. 25/12/2026)
> 25/12/2026
And what time would you like? (e.g. 10:00 or 2:30 PM)
> 10:00
You're all set, Ayesha! Your appointment with Dr. Ahmed on 25/12/2026 at 10:00 is confirmed.

> check my appointment
Here are your upcoming appointments:

  • Dr. Ahmed on 25/12/2026 at 10:00
```
`appointment_form` never collects a patient_id, so the appointment above was stored with `patient_name` only. `ActionCheckAppointment` tries `patient_id` first, and since that's still empty it falls back to the `patient_name` slot — which is already `"Ayesha"` from the booking a moment earlier, so it finds the appointment immediately without asking anything.

```
> cancel my appointment
Sure - what's the appointment ID you'd like to cancel?
> APT-1
Appointment APT-1 has been cancelled. Let me know if you'd like to book a new one.

> check my appointment
I don't see any upcoming appointments for Ayesha.

> cancel my appointment
Sure - what's the appointment ID you'd like to cancel?
> APT-9999
I couldn't find an appointment with ID APT-9999. Could you double-check the ID?
```
The appointment ID is a real SQLite `AUTOINCREMENT` value formatted as `APT-1`, `APT-2`, etc. — the first booking in a fresh database is always `APT-1`. The last exchange (an unknown ID) confirms `ActionCancelAppointment` tells a genuine "not found" apart from an unreachable API. Stop the mock server and repeat any of these to see `utter_api_error` instead (except `find_doctor`, which falls back to the bot's local `DOCTORS` directory).

To test the `patient_id` path instead (a returning patient who already has one, rather than someone who just booked by name), use one of the seeded patients — `P1001` "Ayesha Khan" or `P1002` "Bilal Ahmed" — with `check my appointment`. Since no appointments are seeded, expect "I don't see any upcoming appointments for patient ID P1001" until you book one for them directly: `curl -X POST http://localhost:8000/appointments -H "Content-Type: application/json" -d "{\"patient_id\":\"P1001\",\"patient_name\":\"Ayesha Khan\",\"doctor_name\":\"Dr. Ahmed\",\"appointment_date\":\"25/12/2026\",\"appointment_time\":\"10:00\"}"`.

### Sanity-checking the data files without training

`rasa` isn't installed in every environment (e.g. this one) — you can still validate the YAML and cross-references quickly:

```bash
python -c "import yaml; yaml.safe_load(open('domain.yml'))"   # repeat per file
python -m py_compile actions/actions.py
```

For anything beyond syntax (real rule-conflict detection, entity extraction, form behavior), you do need `rasa data validate` / `rasa train` with the full `requirements.txt` installed.
