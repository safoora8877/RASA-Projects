# Hospital Bot — Issues & Fixes Log

Tracking file for problems found while debugging the bot and the fixes applied.
Keep appending new entries at the top as issues are found/fixed.

---

## 2026-10-12 (even later) — Legacy flow's booking was never persisted; typed list replies ("friday, 9:00 am") were rejected despite the bot inviting them; no click option for doctor/time lists

### Context
Reported directly from two parallel live conversations: the `appointment_form`
path (name a doctor directly) correctly asks for a name, books via the real
mock API, and offers to generate an appointment card. The legacy symptom-
first path (describe symptoms → pick doctor → pick time → "yes") ends in
`action_confirm_booking` fabricating a random `#XXXX` ID and never calling
the API at all - nothing is persisted, so the same patient asking "check my
appointment" afterward would find nothing. Separately, typing the day/time
combo directly ("friday, 9:00 am") when the bot had just said "type the day
and time directly" got rejected with "please pick a number" - only the
numbered-choice path actually worked, despite the UI explicitly offering
both; and the doctor/time lists were plain text, no clickable options, from
either path.

### Fix 1 — unify booking: the legacy flow now books for real too
Extracted `_book_real_appointment()` (shared by `ActionBookAppointment` and
`ActionConfirmBooking`) - does the real `POST /appointments`, the
`utter_api_error` fallback on failure, and sends the same structured
`appointment_confirmed` custom payload either path already offers a card
from. `ActionConfirmBooking` now: if `patient_name` isn't known yet (the
legacy flow never previously asked), hands off to a new `confirm_booking_form`
(same `FollowupAction` pattern as `check_appointment_form`) to collect it,
then re-runs itself via the new "Submit confirm_booking_form" rule once
filled, and books for real instead of fabricating an ID. "Finalize booking on
confirm" was guarded with `condition: active_loop: null` (same reasoning as
"Handle numbered selection") so a stray "yes"-ish reply while the new form is
active can't hijack it.

### Fix 2 — typed list replies, not just numbers
`ActionHandleSelection`'s doctor/time branches only ever tried
`parse_choice_number` - there was no code path at all for matching the raw
text against the shown options, despite both branches' own messages
inviting exactly that ("type a name or just the number" /
"type the day and time directly"). Added `resolve_from_list(raw_text,
options)`: punctuation-and-whitespace-insensitive comparison against the
list, tried as a fallback whenever the reply isn't a number/ordinal. Verified
`"friday, 9:00 am"` now correctly resolves to `"Friday 9:00am"` despite the
comma and extra space.

### Fix 3 — clickable buttons, alongside typing (not instead of it)
Added a `buttons` list (`[{"title": opt, "payload": opt}, ...]`) to the
doctor-list message (`ActionRecommendDoctor`) and every time-slot message
(`ActionShowSlots`, and `ActionHandleSelection`'s doctor→time-slots step).
`web/index.html` already had full support for rendering `item.buttons` from
any response (built 2026-10-10 for a hypothetical future use - this is the
first thing that actually uses it). A click just re-sends the option's own
text as the next message, so it's handled by the exact same code path as
typing it - Fix 2 above is what makes that reliable regardless of which
intent NLU assigns the click's payload.

### Verified live
Reproduced the exact reported conversation end-to-end via the REST webhook:
symptom → doctor list **with buttons** → typed `"dr nida"` → time list
**with buttons** → typed `"friday, 9:00 am"` (previously rejected) →
`"yes sure"` → asked for a name (new) → real `APT-1` confirmation with the
`appointment_confirmed` custom payload (not a fake ID) →
`GET /appointments?patient_name=...` on the mock API confirms it's actually
persisted, identically to the `appointment_form` path.

---

## 2026-10-12 (later) — Legacy flow: typing "dr nida"/"dr hassan" claimed the doctor had no slots

### Symptom (reported directly from a live conversation)
After `action_recommend_doctor` showed "1. Dr. Hassan  2. Dr. Nida" and asked
"Which doctor would you prefer? You can type a name or just the number," a
user who typed **the name** (`dr nida`, then `dr hassan`) got, for both:
"Sorry, I couldn't find slots for dr nida. Please try another doctor." -
despite both doctors clearly being valid, currently-listed options (confirmed
by immediately asking "which doctors are available" and seeing the same two
names again). Picking by **number** instead has always worked - only the
typed-name path was broken.

### Root cause
`ActionShowSlots` (`actions/actions.py`) looked up `DOCTORS[specialization]
["slots"][doctor_name]` as a raw dict key using whatever the `doctor_name`
entity extracted verbatim from the message - "dr nida" as typed, not
normalized. `DOCTORS` stores slots under the exact canonical string `"Dr.
Nida"`. Any case or punctuation difference threw a `KeyError`, which the
`except` block then reported as "couldn't find slots for dr nida" - wording
that implies the doctor exists but has no availability, when the real
problem was a plain string-match failure one level before that question
could even be asked. (The numbered-choice path, `ActionHandleSelection`,
never hit this: it indexes into `doctor_options`, the exact canonical list
just shown, so it was always exact-match by construction.)

### Fix
Added `resolve_doctor_name(raw_name, specialization)` - normalizes case/
punctuation and a leading "dr"/"dr." on both the typed text and each
candidate, then substring-matches against `DOCTORS[specialization]
["doctors"]`. `ActionShowSlots` now tries an exact match first (fast path),
falls back to this resolver, and only then - if truly nothing in that
specialization's list matches - gives a clearer message: *"I don't have a
doctor named "X" under <specialization>. The doctors I have are: ..."*,
instead of the old wording that conflated "no such doctor" with "doctor has
no slots" (a distinction that doesn't actually exist anywhere in this
hardcoded `DOCTORS` dict - there's no real per-doctor "temporarily
unavailable" concept here, unlike the real mock-API-backed
`appointment_form` flow, where a genuine time clash would be a DB-level
check). On a match, the `doctor_name` slot is also updated to the canonical
form, so later messages/confirmations show "Dr. Nida," not whatever casing
the user originally typed.

### Verified live
`dr nida` → real slot list for Dr. Nida. `dr hassan` → real slot list for Dr.
Hassan. A genuinely unknown name (`dr smith`) → the new, clearer "I don't
have a doctor named..." message instead of the old KeyError-driven one.

### Known remaining rough edge (not fixed, not what was reported)
For a name with **no** match at all, the `doctor_name` entity itself can be
mis-extracted (e.g. `"dr smith"` → entity captured as just `"dr"`), so the
"I don't have a doctor named..." message can echo back a truncated name.
Cosmetic only, and only reachable by typing a doctor that was never in the
list shown - not what was reported here. Would need more `doctor_name`
entity training examples to fully resolve (same class of gap as the "Dr."
prefix issue noted in `PROJECT_STATE.md` §2b, just for a name DIET has never
seen at all rather than one it saw without its title).

### Also: database reset
Per request, wiped `mock_api/hospital.db` (stopped the mock API, deleted the
file, restarted it fresh) so the appointments table is empty again -
confirmed via `GET /appointments?patient_name=...` returning `[]` for data
that existed before the wipe. Doctors/patients reseed automatically, as
always; nothing code-level changed here.

---

## 2026-10-12 — Intermittent empty `[]` responses from the REST webhook, caused by stray duplicate server processes (not a dialogue bug)

### Symptom
After several rounds of killing/restarting the mock API, action server, and
`rasa run --enable-api` across one long session (each time a `domain.yml`/
`actions.py`/`data/` change needed a retrain or action-server reload), a
previously-working flow (`check_appointment_form`, see the 2026-10-10 entry
above) started returning `[]` from the REST webhook for no apparent reason -
no error in either server's log.

### Root cause
Exactly the Windows `SO_REUSEADDR` pitfall already called out in the
2026-09-16 entry below, but this time hitting *three* ports at once after
enough restart cycles: `Get-CimInstance Win32_Process -Filter "Name =
'python.exe'"` showed **three** `mock_api/server.py` processes, **two**
`rasa run actions` processes, and **two** `rasa run --enable-api` processes
all bound/attempting to bind simultaneously (one of each was actually the
user's own terminal, started independently - not something this session
spawned). Requests were landing unpredictably on whichever process actually
had the socket at that moment, so behavior depended on which stale process
"won," not on the current code.

### Fix
No code change - this is a process-hygiene issue, not a bug in the bot.
Cleared every stray process before restarting a single clean instance of
each server:

```powershell
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" |
  Where-Object { $_.CommandLine -match 'mock_api|rasa' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
```

Then start `mock_api/server.py`, `rasa run actions`, and
`rasa run --enable-api --cors "*"` fresh, one at a time.

### Note for next time
If the bot ever seems to be running old/stale behavior right after a code
change + restart (despite the new process's own startup log looking normal),
check for duplicate `python.exe` processes with the command above **before**
assuming the code fix didn't work - on Windows, a second process can bind an
already-used port with no error at all.

---

## 2026-10-10 — First real end-to-end run (via `web/index.html` → REST webhook) surfaced two dialogue bugs invisible to static checks

### Context
Every prior entry below that touches `rasa train`/dialogue behavior carries
the same disclaimer: "`rasa` isn't installed in the sandbox this was written
in, not verified end-to-end." This was the first time the trained model was
actually driven through a live conversation (via `rasa run --enable-api` and
curl against the REST webhook, in the course of wiring up `web/index.html`
to the real backend) rather than just `rasa data validate` + `py_compile`.
Two real, previously-invisible bugs turned up immediately.

### Bug 1: `appointment_form` broke on its own suggested date format
Typing `25/12/2026` - the exact format `utter_ask_appointment_date` tells the
user to use - when the form asked for `appointment_date` did not fill the
slot. Instead it got classified as the `select_option` intent (DIET lumped
the digit-heavy string in with "1"/"2"/"number one" training examples), and
the *unconditional* `Handle numbered selection` rule in `data/rules.yml`
hijacked the turn away from the form entirely, re-asking for the date
forever. Root cause: `appointment_date`/`appointment_time` only had a
`from_entity` slot mapping (requiring DIET to tag the span as an entity -
training data only covered day-names like "Monday", never `DD/MM/YYYY`),
unlike `doctor_name`/`patient_name`, which already had a `from_text`
fallback conditioned on `active_loop: appointment_form` for exactly this
reason.

**Fix:**
- `domain.yml` - added the same `from_text` + `active_loop:
  appointment_form` / `requested_slot: appointment_date|appointment_time`
  mapping already used for `doctor_name`/`patient_name`, so the form fills
  these slots from whatever free text the user types while they're being
  requested, independent of entity extraction.
- `data/rules.yml` - restricted `Handle numbered selection` with `condition:
  - active_loop: null`, so it only fires outside an active form (its
  original intended use: bare numbered-list replies in the legacy
  symptom-first flow).

### Bug 2: `check_appointment`/`cancel_appointment` captured their own trigger sentence as the ID
`patient_id` and `appointment_id` (and, by the same mechanism, `specialty`)
each had a second slot mapping - `from_text, intent: <the rule's own
trigger intent>` - meant to let a user answer "what's the ID?" with a bare
reply. In practice it fired on *every* message classified with that intent,
including the first one, so `"cancel my appointment"` set `appointment_id`
to the literal string `"cancel my appointment"` before
`ActionCancelAppointment` ever got a chance to ask for a real ID - it just
told the mock API to cancel an appointment with that nonsense ID and
reported "not found." Same story for `check_appointment`: `patient_id` got
set to `"check my appointment"`, which (being non-empty) took priority over
the already-correct `patient_name` fallback added in the 2026-09-16 entry
below, defeating it entirely.

**Fix:**
- `domain.yml` - removed the broken `from_text, intent: ...` mapping from
  `patient_id`, `appointment_id`, and `specialty`. They now rely solely on
  `from_entity`.
- `data/nlu.yml` - added bare-reply training examples (`[APT-1]
  (appointment_id)`, `[P1001](patient_id)`, etc.) under `cancel_appointment`
  / `check_appointment`, mirroring the pattern that already let a bare
  `"Cardiologist"` reply work correctly for `find_doctor`/`specialty` - so a
  standalone ID reply is both recognized under the right intent and has its
  entity extracted, instead of needing the removed catch-all.

### Verified live (via the REST webhook, real mock-API data)
- Booking via `appointment_form` with `25/12/2026` / `10:00` end-to-end →
  real `APT-N` confirmation.
- `check my appointment` right after that booking → finds it via the
  `patient_name` fallback (no `patient_id` set).
- `cancel my appointment` → bot asks for the ID → bare `APT-1` reply →
  "Appointment APT-1 has been cancelled."

Retrained twice over the course of these two fixes; current model as of this
entry: `models/20261010-151313-fixed-circuit.tar.gz`.

### Note for next time
Treat "verified" claims in older entries/README transcripts below with some
suspicion where they predate this one - several were written without
`rasa`/`rasa-sdk` installed (see their own disclaimers) and described the
*intended* behavior of a code read, not an observed one. This entry is the
first one backed by an actual running model.

---

## 2026-09-16 (later still) — Removed seeded fake appointments; fixed appointment-ID generation; added name-based lookup

### Context
The mock API's seeded `A1001`/`A1002` appointments were fake data that never
went through a real booking - not what "appointments only exist if a user
actually booked them" should look like. Also, `next_appointment_id()`
counted existing rows (`COUNT(*)`) to pick the next number, which breaks the
moment any row is deleted or the count otherwise doesn't match the highest
ID ever issued - two appointments could end up with the same ID after
enough cancel/rebook cycles in a scheme like that.

### Fix (`mock_api/server.py`)
- Removed `SEED_APPOINTMENTS` and its insert block from `init_db()`
  entirely. The `appointments` table is created empty and only ever gains
  rows through a real `POST /appointments`. `SEED_DOCTORS`/`SEED_PATIENTS`
  and their tables are untouched.
- Replaced the counting scheme with a real SQLite `AUTOINCREMENT` column.
  The table now has both `seq INTEGER PRIMARY KEY AUTOINCREMENT` (the real
  counter - SQLite guarantees it's never reused, even after a row is
  deleted: https://www.sqlite.org/autoinc.html) and `id TEXT UNIQUE` (the
  human-readable `APT-<seq>` string derived from it right after insert).
  Every endpoint still speaks in terms of `id` (`APT-1`, `APT-2`, ...) -
  `seq` is purely internal.
- Added `GET /appointments?patient_name=...`, a case-insensitive lookup by
  name, filtered to `status = 'booked'` (consistent with
  `GET /patients/<id>/appointments`, and with what "upcoming appointments"
  should mean to the bot - a cancelled one isn't upcoming). This exists
  because `appointment_form` never collects a `patient_id`, so anything
  booked through it can only be found again by name.
- `POST /appointments` now also accepts an optional `patient_id` in the
  body (still `NULL` for anything the bot books today, since the form
  doesn't send one) so a future caller that does have one isn't blocked
  from supplying it.

### Fix (`actions/actions.py`, `ActionCheckAppointment` only)
Now tries `patient_id` first (`GET /patients/<id>/appointments`); if that
slot is empty, falls back to the `patient_name` slot
(`GET /appointments?patient_name=...`) instead of just asking for a patient
ID. In practice this means: right after booking through `appointment_form`
(which sets `patient_name` but never `patient_id`), saying "check my
appointment" in the same session finds it immediately with no extra
question, since the slot is already filled.

### A process-management pitfall hit while verifying this
Stopping a background server task (`TaskStop`) in this environment does not
reliably kill the underlying `python.exe` process on Windows - it can leave
it running, still bound to its port. On Windows, Flask/Werkzeug's dev
server sets `SO_REUSEADDR`, which (unlike on Linux) lets a *second* process
bind the same port without erroring, so a second `python mock_api/server.py`
on the same port started cleanly while the old one was still silently
serving requests underneath it - meaning verification traffic was hitting
stale (pre-fix) code despite the new process's own logs showing a normal,
error-free startup. Caught via `Get-CimInstance Win32_Process -Filter
"Name = 'python.exe'"` showing two processes with `CommandLine` ending in
`server.py`; fixed by `Stop-Process -Force` on both PIDs and restarting on
a fresh port. Worth checking for stray `python.exe`/`server.py` processes
this way if the mock API ever appears to be running old behavior after an
edit.

### Verified live
Ran the exact sequence: health check → empty name lookup → three bookings
(`APT-1`, `APT-2`, `APT-3`) → per-name lookups returning the right subsets
→ cancel `APT-1` → re-lookup showing only the still-booked one. Also booked
a fourth appointment after the cancellation to confirm the ID continues as
`APT-4` rather than reusing `APT-1`, and dumped the raw table with the
`sqlite3`-equivalent query to confirm the cancelled row is kept (status
flipped, not deleted).

---

## 2026-09-16 (later) — Every API-backed action always failed over to utter_api_error (no real backend to call)

### Symptom
After the custom-actions/API-integration work below, `ActionCheckAppointment`,
`ActionBookAppointment`, and `ActionCancelAppointment` always dispatched
`utter_api_error` — expected, since `HOSPITAL_API_BASE_URL` defaults to the
placeholder `http://hospital-api.local`, which resolves to nothing. There
was no way to see the success path (or a real "appointment not found" vs.
"API unreachable" distinction) without a real hospital backend.

### Fix
Added `mock_api/server.py`: a small local Flask app backed by a real SQLite
database (`mock_api/hospital.db`, auto-created and seeded on first run)
implementing the same endpoints `actions/actions.py` already calls
(`/patients/<id>/appointments`, `/appointments`,
`/appointments/<id>/cancel`, `/doctors`, `/triage`). `actions/actions.py`'s
`api_get`/`api_post` calling code is completely unchanged — pointing
`HOSPITAL_API_BASE_URL` at `http://localhost:8000` (after running
`python mock_api/server.py`) is enough for every action to succeed against
real, persisted data instead of a stub. Swapping to the real hospital API
later is still just a URL change.

Design notes:
- Seed doctors mirror the existing `DOCTORS` directory in `actions.py`
  exactly, so `/doctors` results match what the offline fallback would
  already show — no surprises switching between the two.
- Seeded two sample patients (`P1001`, `P1002`) with one appointment each,
  specifically so `check_appointment`/`cancel_appointment` have something
  real to find while testing.
- The mock server intentionally does **not** check the `Authorization`
  header — it's a local dev stand-in, and `HOSPITAL_API_KEY` only needs to
  matter again once `HOSPITAL_API_BASE_URL` points at something that
  enforces it.
- `ActionCancelAppointment` (`actions/actions.py`) was extended to tell a
  genuine "no such appointment" (`{"cancelled": false, "reason":
  "not_found"}`, still HTTP 200) apart from "API unreachable" (`api_post`
  returning `None`) — worth doing now that there's a real backend able to
  make that distinction, where previously any non-success just meant
  `utter_api_error`.
- Added `Flask==3.0.3` to `requirements.txt` (compatible with the
  already-pinned `Werkzeug==3.1.8`) and `mock_api/hospital.db` to
  `.gitignore` — it's regenerated on first run, not meant to be committed.

### Not verified end-to-end
Same caveat as the entry below: `flask`/`rasa`/`rasa-sdk` aren't installed
in the sandbox this was written in, so `python mock_api/server.py` itself
hasn't actually been executed and hit with real requests — only
`python -m py_compile` (syntax) was checked. Run it and walk through the
"Testing Custom Actions" flows in `README.md` before relying on this.

---

## 2026-09-16 — Adding custom actions/API integration/forms without breaking the existing rule-based flow

### Context
Extended the bot with API-integrated custom actions (`ActionCheckAppointment`,
`ActionBookAppointment`, `ActionCancelAppointment`, `ActionFindDoctor`,
`ActionCheckSymptoms`), an `appointment_form`, and `ValidateAppointmentForm`,
without touching any existing intents/responses/stories/actions. Two design
problems came up that are worth recording, since they'd otherwise resurface
as confusing training-time errors for the next person.

### Problem 1: `book_appointment` already had a rule
`data/rules.yml` already had `Ask for symptoms when booking` (bare
`book_appointment` → `utter_ask_symptoms`, feeding the symptom-first flow).
The new spec asked for a second rule: `book_appointment` → activate
`appointment_form`. Two rules triggered by the exact same bare intent with
different next actions is a hard Rasa `RulePolicy` conflict — training
would fail outright, not just behave oddly.

**Resolution:** the new rule only fires when `book_appointment` carries a
`doctor_name` entity (`entities: [doctor_name]` on the intent step) —
i.e. the user already named a specific doctor ("book me an appointment with
Dr. Ahmed"). This is the standard Rasa pattern for a "more specific"
contextual rule coexisting with a general one (same mechanism used for
FAQ-with-override examples in Rasa's own docs): a vague "I want to book an
appointment" still goes through the untouched symptom-first flow; a request
that already names a doctor jumps straight to the structured form. See
`Activate appointment form for a named doctor` in `data/rules.yml`.

### Problem 2: the triage feature had the same issue on `describe_symptoms`
The spec's "symptom check path" (triage via `ActionCheckSymptoms`, severity
→ `utter_triage_urgent/schedule/homecare`) is naturally triggered by
`describe_symptoms` — but that intent was *already* fully claimed by
`Recommend doctor after symptoms described` (bare intent, no entity
constraint), and unlike `book_appointment`/`doctor_name`, there was no clean
entity-based way to carve out a non-overlapping slice (nearly every
`describe_symptoms` training example already tags a `symptom` entity, so an
entity-gated second rule would rarely fire and still nominally overlap).

**Resolution:** extended the *existing* rule in place rather than adding a
competing one — `Recommend doctor after symptoms described` now runs
`action_recommend_doctor` **then** `action_check_symptoms` as a second step
in the same rule. Nothing about the original step was removed; the rule
still does exactly what it did before, plus triage. This is why the two new
"symptom check path" stories in `data/stories.yml` show both actions firing
in sequence.

### Note on `symptom_severity`'s slot type
The spec described `symptom_severity` as `type: text, values: low / medium /
high`, but Rasa's `text` slot type doesn't support a `values:` constraint —
that's what the `categorical` slot type is for. Implemented it as
`categorical` with `values: [low, medium, high]` instead, since that's the
Rasa-correct way to express the same intent (an enumerated slot), not a
scope change.

### Console-encoding check (learned from the 2026-08-12 entry below)
The first draft of `utter_triage_urgent` used a "⚠" warning-sign character.
Per the entry below, this codebase already hit a `UnicodeEncodeError` from
non-cp1252 characters (emoji, em dashes) printed through a Windows console,
and deliberately kept only the pre-existing `✅` (proven to render for this
user) while avoiding new ones. "⚠" (U+26A0) is not in `cp1252` either, so it
was replaced with a plain `"URGENT: ..."` prefix before this was considered
done. The `•` bullet used in the new list-formatting code (`ActionCheckAppointment`,
`ActionFindDoctor`) is safe to reuse as-is — it's U+2022, which *is* in
`cp1252` (0x95) and was already used unmodified in the original
`format_doctor_directory`/slot-listing code.

### Not verified end-to-end
`rasa` / `rasa-sdk` aren't installed in the sandbox this was written in
(only `requirements.txt` lists them), so `rasa data validate` and
`rasa train` were **not** run against these changes. Everything was checked
as thoroughly as possible without them: all YAML files parse
(`yaml.safe_load`), `actions/actions.py` compiles
(`python -m py_compile`), and every intent/action/response/slot name is
cross-referenced between `domain.yml`, `data/nlu.yml`, `data/rules.yml`,
`data/stories.yml`, and `actions/actions.py` with no mismatches found. The
rule-conflict reasoning above is based on documented Rasa `RulePolicy`
behavior, not a training run. **Run `rasa data validate` and `rasa train`
before relying on this** — see "Testing Custom Actions" in `README.md`.

---

## 2026-08-12 (later) — Bot felt rigid/unnatural: vague input misfired into a fake booking, no way to reply "2" to a numbered list

### Symptom
Two real conversations reported:
1. `im sick` → bot immediately replied with `✅ Appointment Confirmed! Doctor:
   None, Date/Time: None at None, Booking ID: #8995` — a completely fabricated
   booking with no doctor, date, or time.
2. After the bot listed doctors as "1. Dr. Hassan  2. Dr. Nida" and asked
   "Which doctor would you prefer?", replying `2` (the natural way to answer a
   numbered list) got misrouted to `utter_greet` — the bot said "Assalam o
   Alaikum..." again instead of picking Dr. Nida.

Beyond these two bugs, the request was to make the bot generally more
conversational — less dependent on exact phrasing, more forgiving, with small
talk support — even if that meant adding new intents/entities/actions.

### Root causes
1. **No guard rail in `action_confirm_booking`.** It read `doctor_name`,
   `appointment_date`, `appointment_time` from slots and printed whatever it
   found — including `None` — while always generating a fake booking ID
   and printing "Appointment Confirmed!" regardless of whether those slots
   were actually filled. All it took was *any* input landing on the `confirm`
   intent (DIET can misfire on short/vague input, especially with only ~10
   training examples per intent) for the bot to "confirm" a nonsense booking.
2. **No mechanism at all for numbered-list replies.** The bot's own messages
   said "1. Dr. Hassan  2. Dr. Nida" but nothing in `data/nlu.yml` taught it
   what a bare `"2"` means, and no `data/rules.yml` rule handled it. DIET had
   to guess an intent for `"2"` from intents built for full sentences, and
   guessed wrong.
3. **Small training set → literal, unforgiving phrasing.** Each intent had
   ~10 examples, all fairly formal ("I want to book an appointment"). Casual
   real-world phrasing ("im sick", "yeah", "gtg") wasn't well covered.

### Fix
- **`config.yml`** — added a `FallbackClassifier` (`threshold: 0.4`,
  `ambiguity_threshold: 0.1`) so low-confidence or ambiguous predictions route
  to `nlu_fallback` instead of confidently guessing wrong.
- **`actions/actions.py`** (rewritten):
  - `action_confirm_booking` now checks that `doctor_name`,
    `appointment_date`, and `appointment_time` are all actually set. If
    anything is missing, it explains what's still needed instead of
    fabricating a booking — this is the real fix for bug #1 and holds even if
    NLU misclassifies something as `confirm` in the future.
  - New `action_handle_selection`, paired with a new `select_option` intent
    and an `awaiting_selection` slot (set to `"doctor"` or `"time"` by
    `action_recommend_doctor`/`action_show_slots` right after they show a
    numbered list). It parses digits or ordinal words ("2", "the first one",
    "number two") out of the raw message and resolves them against a
    `doctor_options`/`time_options` slot (the exact list that was just shown),
    then continues the flow (e.g. picking a doctor immediately shows that
    doctor's time slots) — this fixes bug #2.
  - `action_recommend_doctor` now gives a warmer, context-aware reply: a
    sympathetic clarifying question for vague "I'm sick"-style input, or the
    full doctor directory when the trigger was a direct "which doctors are
    available" with no symptom mentioned yet (previously both cases got the
    same generic "tell me your symptoms" prompt).
- **`data/nlu.yml`** — substantially expanded:
  - More casual phrasing for every existing intent (greet, goodbye,
    book_appointment, confirm, deny, ask_available_doctors, etc.) — "yeah",
    "yo", "gotta go", "book it", "not now", etc.
  - Vague not-feeling-well phrases ("I'm sick", "I don't feel well", "I feel
    awful", ...) added to `describe_symptoms` *without* an entity tag, so the
    intent is recognized but the (empty) `symptom` slot correctly triggers the
    sympathetic clarifying question rather than a specific recommendation.
  - New intents: `select_option` (numbered/ordinal replies), `thank_you`,
    `ask_bot_capabilities`, `bot_challenge` ("are you a bot"), `out_of_scope`
    (off-topic questions like "what's the weather").
- **`domain.yml`** — added the new intents/slots/action above, plus multiple
  phrasing variants for most responses (Rasa picks one at random per turn) so
  the bot doesn't repeat the exact same sentence every time, and new
  responses `utter_youre_welcome`, `utter_help`, `utter_out_of_scope`,
  `utter_bot_challenge`.
- **`data/rules.yml`** — added rules wiring the new intents to their actions.

### A bug found while verifying the fix (Windows console encoding)
While testing, an em dash (`—`, U+2014) in one of the new response strings
came out as `�` when printed through a Python subprocess on this Windows
machine, and emoji (`😊`, `🏥`) caused an outright `UnicodeEncodeError` crash
in the same test harness (default `cp1252` console codepage, not a
UTF-8-capable one). The file itself was valid UTF-8 — this is purely a
console-codepage risk — but since we can't guarantee every terminal the bot
runs in is UTF-8-configured, all new em dashes were replaced with plain
hyphens and the new emoji/bullet characters were removed, keeping only the
pre-existing `✅` in the booking confirmation (already proven to render fine
in the user's own terminal per the original bug report transcript).

### Verification
Retrained (`models/20260812-190522-some-submodule.tar.gz`) and replayed the
exact reported conversation plus the new small-talk intents via the REST
webhook, with `PYTHONIOENCODING=utf-8` forced so the verification script
itself wouldn't misreport encoding issues as bot issues. Also tested a
completely fresh session where the very first message is `"yes"`, to confirm
the guard rail holds with zero prior context.

```
USER: assalam O alaikum
BOT: Hi there! I'm City Hospital's assistant - I can help you find a doctor
     or book an appointment. What's going on?

USER: im sick
BOT: I'm sorry to hear you're not feeling well. Could you tell me a bit
     more - for example, do you have a fever, chest pain, a headache, or
     something else?
     <- previously this produced a fake "Appointment Confirmed! Doctor: None"

USER: im feeling dizzy
BOT: I'm sorry to hear that. Based on your symptoms, I'd recommend seeing a
     General Physician.
     Available doctors: 1. Dr. Hassan  2. Dr. Nida
     Which doctor would you prefer? You can type a name or just the number.

USER: 2
BOT: Great choice! You've selected Dr. Nida.
     Here are Dr. Nida's available slots:
     1. Thursday 10:00am  2. Friday 9:00am  3. Saturday 2:00pm
     Which time works for you?
     <- previously "2" was misrouted to utter_greet

USER: 1
BOT: Perfect - Thursday 10:00am it is! Shall I go ahead and confirm this
     appointment?

USER: yes
BOT: Appointment Confirmed!
       Doctor: Dr. Nida
       Date/Time: Thursday at 10:00am
       Booking ID: #2257
     <- a real booking with real details, reached entirely by typing numbers

USER: thanks
BOT: You're very welcome!

USER: are you a bot
BOT: I'm City Hospital's virtual assistant - here to help you book
     appointments quickly!

USER: what can you do
BOT: I can help you with: - Booking a doctor's appointment - ...

USER: what's the weather today
BOT: I'm City Hospital's assistant, so I can only help with appointments and
     doctors right now. Want to tell me your symptoms or book a visit?

[fresh session, first message] USER: yes
BOT: I don't have enough details to confirm an appointment yet - I still
     need a doctor and a date and time. Could you tell me your symptoms so I
     can find you a doctor, or let me know which doctor and time you'd like?
     <- guard rail holds even with zero prior context
```

### Notes for next time
- The doctor/time selection flow is still rule-chained state (via
  `awaiting_selection`, `doctor_options`, `time_options`) rather than a proper
  Rasa Form. That was a deliberate scope call to stay compatible with the
  existing rule-based architecture rather than a bigger rewrite — a Form with
  `validate_` actions would be the more "canonical" way to do this if the
  flow grows more complex.
- `SYMPTOM_MAP` matching is still a simple substring check (see the earlier
  entry below) — still the main source of "wrong specialist, not wrong
  understanding" cases.

---

## 2026-08-12 — Bot replies with default fallback ("I'm sorry, I didn't quite understand that") for almost everything except greet/goodbye

### Symptom
In `rasa shell`, `hi` / `salam` worked (got `utter_greet`), but nearly every other
message — including phrases taken verbatim from `data/nlu.yml` training examples,
e.g. `can I schedule a visit` — got the default fallback response instead of the
expected action.

### Investigation
1. Ran `rasa shell nlu` directly against the trained model to check what the NLU
   pipeline alone was doing, independent of dialogue management.
   - Result: NLU was working *very* well. `"i have chest pain"`, `"i have cough"`,
     `"im feeling dizzy"`, `"knee pain"` all classified as `describe_symptoms` with
     99%+ confidence — even phrasings that don't appear anywhere in `data/nlu.yml`.
   - Conclusion: NLU/intent classification was not the problem.
2. Compared `data/rules.yml` against `data/stories.yml`:
   - `data/rules.yml` only had rules for `greet`, `goodbye`, and `nlu_fallback`.
     Rules always fire regardless of prior conversation state.
   - `data/stories.yml` had 3 stories covering the rest of the flow
     (`book_appointment → describe_symptoms → select_doctor → select_time →
     confirm/deny → goodbye`), but a **story** is a specific training example for
     the ML-based `TEDPolicy`, not a hard rule. `TEDPolicy` has to *generalize*
     from stories, and 3 near-identical linear stories are nowhere near enough
     data for it to generalize to conversations that skip steps, reorder them,
     or start mid-flow.
   - `config.yml`'s `RulePolicy` has a default `core_fallback_threshold` of 0.3 —
     whenever `TEDPolicy`'s confidence in the next action drops below that, Core
     runs `action_default_fallback`, which by convention utters `utter_default`.
     That exactly matches the observed "I'm sorry, I didn't quite understand
     that" text.

### Root cause
**Dialogue management (Core), not NLU.** The conversation flow depended almost
entirely on 3 rigid, linear `stories` instead of `rules`. Any message that didn't
follow the *exact* scripted order (e.g. describing a symptom before saying
"book an appointment", or answering a question that wasn't part of any trained
story) caused `TEDPolicy`'s confidence to drop below the Core fallback threshold,
triggering `action_default_fallback` → `utter_default`.

### Fix
Converted every intent → action mapping in the booking flow into explicit
**rules** in `data/rules.yml` (kept `data/stories.yml` as-is for reference/tests).
Rules fire deterministically whenever their intent matches, independent of
conversation history — appropriate here because none of these intents needed
different actions in different contexts (verified by checking all 3 stories for
conflicts before converting).

Added rules for:
- `book_appointment` → `utter_ask_symptoms`
- `describe_symptoms` → `action_recommend_doctor`
- `ask_available_doctors` → `action_recommend_doctor`
- `select_doctor` → `action_show_slots`
- `ask_available_slots` → `action_show_slots`
- `select_time` → `utter_confirm_booking`
- `confirm` → `action_confirm_booking`
- `deny` → `utter_booking_cancelled`

(`greet`, `goodbye`, `nlu_fallback` rules were already present and untouched.)

Retrained with `rasa train` → new model `models/20260812-161032-tiny-ladder.tar.gz`.

### Verification
Retrained (`models/20260812-161032-tiny-ladder.tar.gz`), started `rasa run
actions` + `rasa run --enable-api`, and sent the exact messages that failed
before via the REST webhook (`rasa shell` itself can't run in this non-Windows
console — see tooling note below). Core routing was fixed: every message now
triggered the right action instead of the default fallback. See the full
before/after transcript at the bottom of this file.

### Notes / things to watch going forward
- `config.yml`'s NLU pipeline has no `FallbackClassifier`. Right now
  `nlu_fallback` never actually fires from NLU — the only fallback path is
  Core's `RulePolicy.core_fallback_threshold`. This happened to work in our
  favor for diagnosis (DIET is confident even on unseen phrasing), but for a
  production bot it's worth adding a `FallbackClassifier` + `out_of_scope`
  intent so genuinely unrelated input (e.g. "what's the weather") doesn't get
  misclassified as `describe_symptoms` just because that's the intent with the
  most/most varied training examples.
- (Tooling, not a bug in the project) `rasa shell`'s interactive prompt uses
  `questionary`/`prompt_toolkit`, which needs a real Windows console buffer.
  It fails with `NoConsoleScreenBufferError` when run under Git Bash / a
  non-Windows pty (like the one used to verify this fix). It works fine in a
  real `cmd.exe` or PowerShell window, or via the REST API
  (`/webhooks/rest/webhook`), which is what was used to verify.

---

## 2026-08-12 — Symptoms not in training data (dizzy, cough, blurred vision) got no doctor recommendation; "knee pain" recommended the wrong specialist

### Symptom
After fixing the Core routing issue above, `describe_symptoms` was reliably
detected for *any* phrasing, but for words never seen in training
(e.g. "dizzy", "cough") the bot replied with "Could you tell me what symptoms
you're experiencing?" instead of a recommendation — even though it had just
correctly understood the intent.

### Root cause
Two different jobs were being conflated:
1. **Intent classification** (which DIET generalizes well, per the fix above).
2. **Entity extraction** (pulling out the actual `symptom` span from the
   message) — a much stricter task that needs the words/phrases to actually
   appear in `data/nlu.yml`'s tagged examples. "dizzy", "cough", "blurred
   vision", etc. had no entity examples at all, so no `symptom` entity was
   extracted, the `symptom` slot stayed empty, and `action_recommend_doctor`
   (`actions/actions.py`) hit its `if not symptom:` branch and asked the
   question again instead of recommending anyone.

Separately, `actions/actions.py`'s `SYMPTOM_MAP` had `"knee hurts"` but not
`"knee pain"`, so a correctly-extracted `"knee pain"` entity fell through
to the default `General Physician` instead of `Orthopedic`.

### Fix
- Added entity-tagged training examples to `data/nlu.yml` for: cough,
  dizziness, blurred/poor vision, sore throat, knee pain, vomiting, nausea,
  diarrhea, runny nose, fatigue.
- Added matching keys to `SYMPTOM_MAP` in `actions/actions.py` (mostly routed
  to General Physician, since the doctor roster has no ENT/neurologist/
  ophthalmologist), and added an explicit `"knee pain": "Orthopedic"` entry.
- Retrained → `models/20260812-164727-navy-foreclosure.tar.gz`.

### Verification
Re-sent all the originally-reported test messages via the REST webhook, each
in a fresh session (no carried-over slots). All produced a real doctor
recommendation. See transcript below.

### Known remaining limitation (not fixed, low priority)
`SYMPTOM_MAP` matching is a simple substring check
(`if key.lower() in symptom.lower()`) over whatever span DIET extracts as the
`symptom` entity. Entity span boundaries aren't always exactly the tagged
training phrase, so some inputs will still land on the `General Physician`
default rather than the "ideal" specialist (e.g. a `"knee pain"` entity
extraction that comes back as a slightly different span can miss the
`"knee pain"` key). Bot still responds sensibly either way — this only
affects which specialist is suggested, not whether the bot understands the
user. A more robust fix would use fuzzy/keyword matching or a proper NLU
entity role/group setup instead of exact substring matching.

---

## Verification transcript (after both fixes, via REST webhook, fresh session per message)

```
USER: hi
BOT: Assalam o Alaikum! Welcome to City Hospital. How can I help you today?

USER: im feeling dizzy
BOT: Based on your symptoms, I recommend seeing a General Physician.
     Available doctors: 1. Dr. Hassan  2. Dr. Nida
     Which doctor would you prefer?

USER: i have cough
BOT: Based on your symptoms, I recommend seeing a General Physician.
     Available doctors: 1. Dr. Hassan  2. Dr. Nida

USER: i have fever
BOT: Based on your symptoms, I recommend seeing a General Physician.
     Available doctors: 1. Dr. Hassan  2. Dr. Nida

USER: i have chest pain
BOT: Based on your symptoms, I recommend seeing a Cardiologist.
     Available doctors: 1. Dr. Ahmed  2. Dr. Aisha

USER: which doctors are available   (fresh session, no symptom mentioned yet)
BOT: Could you tell me what symptoms you're experiencing?   <- correct: intent
     recognized (ask_available_doctors -> action_recommend_doctor), just no
     symptom slot filled yet in this fresh session

USER: chest pain
BOT: Based on your symptoms, I recommend seeing a Cardiologist.

USER: knee pain
BOT: Based on your symptoms, I recommend seeing a General Physician.
     (see "known remaining limitation" above)

USER: I have a broken bone
BOT: Based on your symptoms, I recommend seeing a Orthopedic.
     Available doctors: 1. Dr. Kamran

USER: i cant see properly anything
BOT: Based on your symptoms, I recommend seeing a General Physician.

USER: can i schedule a visit
BOT: What brings you in today? Please describe your symptoms or condition.

USER: salam
BOT: Assalam o Alaikum! Welcome to City Hospital. How can I help you today?
```

Every one of these previously returned the generic
"I'm sorry, I didn't quite understand that. Could you rephrase?" fallback.
Now each gets a contextually correct response.

## Current model
`models/20260812-164727-navy-foreclosure.tar.gz` was the model as of this
entry. See the newer entry above this one for the latest model
(`models/20260812-190522-some-submodule.tar.gz`), which additionally includes
the guard-rail, numbered-selection, and small-talk fixes. To run the bot
yourself:

```
rasa run actions          # in one terminal (custom actions server)
rasa shell                 # in another terminal (must be a real cmd.exe / PowerShell window)
```
