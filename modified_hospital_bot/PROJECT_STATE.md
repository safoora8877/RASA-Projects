# Hospital Bot — Project State

A snapshot of what's actually implemented right now, as a system, independent
of how it got that way. `ISSUES_AND_FIXES.md` is the chronological log of bugs
found and fixed; this file is the current picture — read it instead of
reconstructing the system from that log or from individual source files.
Current as of **2026-10-12**, model `models/20261012-133114-large-duplex.tar.gz`.

---

## 1. Architecture — four pieces, three of them processes you run

```
web/index.html  --(REST, fetch)-->  rasa run --enable-api --cors "*"   (port 5005)
  (thin client,                          |  Core + NLU: decides what to say,
   no local logic)                       |  which action to run
                                          v
                                  rasa run actions                      (port 5055)
                                  (actions/actions.py — the only place
                                   that calls the hospital API)
                                          |
                                          v  HTTP (HOSPITAL_API_BASE_URL)
                                  python mock_api/server.py             (port 8000)
                                  (Flask + SQLite — mock_api/hospital.db)
```

- **Rasa Core/NLU** (`domain.yml`, `data/`, `config.yml`) owns the conversation:
  intent classification, slot/form state, and deciding which action or
  response to run next.
- **Action server** (`actions/actions.py`) is the only thing that talks to the
  hospital API. It never calls the mock server directly by name — it reads
  `HOSPITAL_API_BASE_URL`/`HOSPITAL_API_KEY` from the environment, so pointing
  it at a real hospital system later is a URL change, nothing else.
- **Mock API** (`mock_api/server.py`) is a real Flask app over a real SQLite
  database — not a stub that returns canned JSON. It's the only thing with
  actual booking data; the bot and the web widget both have none.
- **Web widget** (`web/index.html`) has no conversation logic of its own
  anymore (see §5) — it's a REST client for the Core server above.

All three servers must be running for every action-backed flow (booking,
cancelling, checking, finding a doctor, triage) to do more than hit
`utter_api_error` — **including the symptom-first legacy flow now** (as of
2026-10-12 it books for real too, see 2a). Only the doctor-recommendation/
triage steps and small talk still work with no servers running beyond Core
itself — pure rules/stories, no API calls, right up until the final booking
step.

---

## 2. Conversation flows that exist today

### 2a. Legacy symptom-first flow (recommends/triages locally, books for real)
`greet` → `book_appointment` (bare, no `doctor_name` entity) → `utter_ask_symptoms`
→ `describe_symptoms` → `action_recommend_doctor` (suggests a specialist from
`SYMPTOM_MAP`, lists doctors **with clickable buttons**, see below) **and**,
same rule, `action_check_symptoms` (severity triage — see 2c) → `select_doctor`
→ `action_show_slots` (slots list, also with buttons) → `select_time` →
`utter_confirm_booking` → `confirm` → `action_confirm_booking` or
`deny` → `utter_booking_cancelled`.

As of 2026-10-12, `action_confirm_booking` books for real: if `patient_name`
isn't known yet (this flow never collects one otherwise), it hands off to a
new `confirm_booking_form` (same `FollowupAction` pattern as
`check_appointment_form` in 2d) to ask for it, then re-runs itself once
filled. Either way it calls the same shared `_book_real_appointment()` helper
`action_book_appointment` (2b) uses — real `POST /appointments`, a real
persisted `APT-N` id, and the same `appointment_confirmed` custom payload
that triggers the web widget's "generate an appointment card?" offer. Before
this fix, this path fabricated a random `#XXXX` ID that was never sent to the
API at all — see `ISSUES_AND_FIXES.md`.

A numbered/ordinal reply ("2", "the first one") **or the option's own typed
text** ("dr nida", "friday, 9:00 am") to a doctor/time list is resolved by
`action_handle_selection` against the `doctor_options`/`time_options` slots
`action_recommend_doctor`/`action_show_slots` just set — **only when no form
is active** (`Handle numbered selection` rule has `condition: active_loop:
null`, fixed 2026-10-10). The text-matching fallback (`resolve_from_list()`)
was added 2026-10-12 — previously only a number/ordinal worked, despite the
bot's own prompts inviting free text too.

**Buttons, alongside typing:** the doctor list (`action_recommend_doctor`)
and every time-slot list (`action_show_slots`, and
`action_handle_selection`'s doctor→time-slots step) now include a `buttons`
array (`[{"title": opt, "payload": opt}, ...]`). `web/index.html` renders
these as clickable options under the message; clicking one just re-sends its
own text as the next message, so it's handled by the exact same NLU/intent/
`resolve_from_list` path as typing it — added 2026-10-12.

### 2b. Structured, API-backed booking flow (`appointment_form`)
Triggered only when `book_appointment` carries a `doctor_name` entity (e.g.
"book me an appointment with **Dr. Ahmed**") — a vague "I want to book an
appointment" still goes through 2a untouched. Collects, in order:
`patient_name` → `doctor_name` (often already filled by the entity) →
`appointment_date` → `appointment_time`, each slot fillable either by NLU
entity extraction or by raw free text while that slot is being requested
(`from_text` + `active_loop: appointment_form` + `requested_slot: ...` — this
is what makes typing a plain `25/12/2026` actually work; see
`ISSUES_AND_FIXES.md` 2026-10-10 entry). On submit, `action_book_appointment`
calls `POST /appointments` on the real mock API and `utter_appointment_confirmed`
reports the real `APT-N` id.

Alongside that text, `action_book_appointment` also sends a structured
`custom` JSON payload (`{"type": "appointment_confirmed", "appointment_id",
"patient_name", "doctor_name", "appointment_date", "appointment_time"}`) over
the REST channel. `web/index.html` picks this up, waits for the whole turn to
render, then asks "Would you like me to generate your appointment card?" —
on "Yes," it builds a downloadable/printable HTML card from that real data
client-side (§6).

Known rough edge: when `doctor_name` comes from the triggering entity (not
typed inside the form), the extracted span sometimes drops the "Dr." prefix
("Ahmed" instead of "Dr. Ahmed"), so the confirmation message can read "your
appointment with **Ahmed**" rather than "**Dr. Ahmed**." Cosmetic only — the
booking itself is correct and the mock API doesn't care. Not fixed as of this
entry.

### 2c. Symptom triage (`action_check_symptoms`)
Runs automatically as the second step of the same rule as 2a's
`action_recommend_doctor` (can't be a separate rule on the same bare intent —
see `ISSUES_AND_FIXES.md` 2026-09-16). Posts the symptom text to
`POST /triage` (mock API's keyword heuristic, `URGENT_SYMPTOM_KEYWORDS` /
`SCHEDULE_SYMPTOM_KEYWORDS`), falls back to the same heuristic locally if the
API's unreachable, sets `symptom_severity`, and **dispatches
`utter_triage_urgent`/`_schedule`/`_homecare` itself** — that utterance is not
a second action the policy predicts; see the 2026-10-10 story-conflict fix in
`ISSUES_AND_FIXES.md` for why `data/stories.yml` must not list it as one.

### 2d. API-backed single-shot flows: check / cancel / find
- `check_appointment` → `action_check_appointment`: tries `patient_id` first
  (`GET /patients/<id>/appointments`), falls back to `patient_name`
  (`GET /appointments?patient_name=...`) if that slot's empty — this is what
  makes "check my appointment" immediately after a form booking (which never
  collects a `patient_id`) work with no extra question. If **neither** slot
  is known (e.g. "how many appointments are there under my name" as the
  first thing said in a session), the action returns `FollowupAction
  ("check_appointment_form")` — a small dedicated form (added 2026-10-12,
  `domain.yml`/`data/rules.yml`) that asks "what name did you book under?"
  and, once `patient_name` is filled, re-runs `action_check_appointment`
  itself to do the actual lookup. This exists because a plain text question
  outside a form can't actually capture the reply — `patient_name`'s only
  `from_text` mapping requires an active form/`requested_slot`, same as
  `appointment_date`/`appointment_time` in 2b. On success, sends a
  structured `custom` payload (`{"type": "appointment_list",
  "patient_label", "appointments": [...]}`) alongside the plain-text summary
  so `web/index.html` can render one card per appointment (§6).
- `cancel_appointment` → `action_cancel_appointment`: asks for the
  `appointment_id` if not already given/extracted, then
  `POST /appointments/<id>/cancel`; distinguishes a genuine "not found"
  (`{"cancelled": false}`, still HTTP 200) from "API unreachable" (`None`).
- `find_doctor` → `action_find_doctor`: asks for `specialty` if not given,
  `GET /doctors?specialty=...`; falls back to the bot's local `DOCTORS`
  directory if the API's unreachable, so this one flow still answers with no
  backend running at all.

  Known gap: a specialty named in the same sentence ("find me a
  **Cardiologist**") or typed bare as a follow-up ("Cardiologist") both work
  (entity extraction + dedicated training examples). A fully generic "find me
  a doctor" with no specialty at all currently gets misclassified as
  `book_appointment` rather than `find_doctor`, so it drops into the
  symptom-first flow instead of `action_find_doctor`'s own "what specialty are
  you looking for?" prompt. Not fixed as of this entry — training-data
  coverage gap, not a slot-mapping bug like the ones in `ISSUES_AND_FIXES.md`.

### 2e. Small talk / meta (no API, no slots)
`thank_you` → `utter_youre_welcome`; `ask_bot_capabilities` → `utter_help`;
`bot_challenge` → `utter_bot_challenge`; `out_of_scope` → `utter_out_of_scope`;
`nlu_fallback` (via `FallbackClassifier`, threshold 0.4) → `utter_default`.

---

## 3. Domain inventory (as of this entry — see `domain.yml` for the source of truth)

- **18 intents**, **8 entities** (`symptom`, `doctor_name`, `specialization`,
  `appointment_date`, `appointment_time`, `patient_id`, `appointment_id`,
  `specialty`).
- **15 slots.** Custom-filled (set by actions, not NLU): `recommended_specialization`,
  `doctor_options`, `time_options`, `awaiting_selection`, `symptom_severity`
  (categorical: low/medium/high), `returning_patient` (bool). Form-aware
  (`from_text` conditioned on `active_loop`/`requested_slot`, possibly for
  more than one form - see `patient_name`): `doctor_name`, `patient_name`
  (shared by `appointment_form`, `check_appointment_form` *and*
  `confirm_booking_form`), `appointment_date`, `appointment_time`.
  Entity-only (`from_entity`, no text fallback — see §2's "known gaps" for
  why that matters): `patient_id`, `appointment_id`, `specialty`, `symptom`.
- **10 custom actions** (`actions/actions.py` — each one's own docstring-style
  comment block at the top of that file lists exactly what it reads/sets;
  this is the index, not a duplicate):
  `action_recommend_doctor`, `action_show_slots`, `action_confirm_booking`,
  `action_handle_selection`, `action_check_appointment`,
  `action_book_appointment`, `action_cancel_appointment`,
  `action_find_doctor`, `action_check_symptoms`, `validate_appointment_form`.
  (Plus a shared, non-action helper, `_book_real_appointment()`, used by both
  `action_book_appointment` and `action_confirm_booking` — see 2a/2b.)
- **3 forms**, all single-slot except `appointment_form`:
  `appointment_form` (`patient_name`, `doctor_name`, `appointment_date`,
  `appointment_time`); `check_appointment_form` and `confirm_booking_form`
  (`patient_name` only — both added 2026-10-12, both activated from inside
  their respective custom action via `FollowupAction` rather than a
  rules.yml trigger-intent rule, since each should only fire when the slot
  it needs isn't already known).
- **~25 response templates**, most with 2-4 randomly-picked variants so the
  bot doesn't repeat itself; `utter_greet` additionally has a
  `returning_patient`-conditioned variant.
- **Session config**: 60-minute expiry, slots carry over into a new session.

## 4. NLU/Core pipeline (`config.yml`)
`WhitespaceTokenizer` → `RegexFeaturizer` + `LexicalSyntacticFeaturizer` +
2×`CountVectorsFeaturizer` (word + char n-gram 1-4) → `DIETClassifier` (100
epochs) → `FallbackClassifier` (threshold 0.4, ambiguity 0.1) →
`EntitySynonymMapper` → `ResponseSelector` (100 epochs). Policies:
`MemoizationPolicy` + `RulePolicy` + `TEDPolicy` (max_history 5, 100 epochs).
`assistant_id: 20260812-155004-creamy-wireless`.

## 5. Mock API (`mock_api/server.py`)
Flask app, SQLite at `mock_api/hospital.db` (gitignored, regenerated empty on
first run of `init_db()`). Three tables:
- `doctors` — seeded from `SEED_DOCTORS`, mirrors `actions.py`'s offline
  `DOCTORS` directory exactly.
- `patients` — seeded with two sample patients (`P1001` "Ayesha Khan", `P1002`
  "Bilal Ahmed") so `patient_id`-based lookups have someone real to find.
- `appointments` — **starts empty, stays empty** until a real
  `POST /appointments`. Primary key is a real SQLite `AUTOINCREMENT` `seq`;
  the human-readable `id` (`APT-1`, `APT-2`, ...) is derived from it right
  after insert and is what every endpoint actually speaks in. Never reused,
  even across cancellations (SQLite guarantee, not application logic).

Endpoints: `GET /health`, `GET /doctors?specialty=`, `POST /triage`,
`GET /patients/<id>/appointments`, `GET /appointments?patient_name=`,
`POST /appointments`, `POST /appointments/<id>/cancel`. No auth check (by
design — see the file's own header comment); `Authorization` only starts
mattering once `HOSPITAL_API_BASE_URL` points somewhere real.

## 6. Web widget (`web/index.html`) — what changed 2026-10-10, revised 2026-10-12
Previously a fully self-contained demo: its own hardcoded JS state machine
(`DOCTORS`, `SYMPTOM_KEYWORDS`, fake time slots, a `CHB-####` reference
generator, a downloadable HTML receipt) with no connection to Rasa or the
mock API at all.

Now a thin REST client:
- Every message (typed or a button click, if a response ever sends buttons)
  is POSTed to `RASA_WEBHOOK` (`http://localhost:5005/webhooks/rest/webhook`
  by default — see `RASA_SERVER_URL` at the top of the `<script>` block).
  Whatever comes back is rendered verbatim; there is no local fallback
  simulation (deliberate — this codebase already spent real effort
  eliminating fake appointment data server-side, and a client-side fake
  booking flow would reintroduce exactly that).
- A per-tab `sender` id is generated and kept in `sessionStorage`, so a page
  refresh continues the same Rasa tracker/conversation instead of starting a
  fresh one.
- Bot text is escaped (`escapeHtml`/`formatBotText`) before going into
  `innerHTML` — necessary now because replies can echo back user-supplied
  slot values (`patient_name` in `utter_appointment_confirmed`/`utter_greet`),
  which are untrusted input, unlike this file's own hardcoded strings.
- On any `fetch` failure (backend not running, CORS not enabled, network
  error), the widget shows an explicit "I couldn't reach the hospital
  system..." message instead of silently failing or reverting to fake data.
- **Appointment card/receipt, reintroduced 2026-10-12 with real data instead
  of the old local-JS guess**: `renderBotReply` reads each reply's `custom`
  field (sent by the two actions in §2b/§2d via
  `dispatcher.utter_message(json_message={...})`, which the REST channel
  passes through as `{"custom": {...}}`).
  - `type: "appointment_confirmed"` — after the whole turn finishes
    rendering (including the plain-text `utter_appointment_confirmed` that
    follows it in the same rule), the widget asks "Would you like me to
    generate your appointment card?" with Yes/No buttons. "Yes" renders a
    `.summary-card` with the real `appointment_id`/`patient_name`/
    `doctor_name`/`appointment_date`/`appointment_time` and a "⬇ Download
    Appointment Card" button that builds a standalone printable HTML file
    client-side (`buildAppointmentCardHTML`/`downloadAppointmentCard`) — no
    server round-trip for the download itself.
  - `type: "appointment_list"` — rendered immediately (no "ask" step) as one
    `.summary-card` per appointment, alongside the existing plain-text
    bullet-list summary.
  - Unlike the pre-2026-10-10 version, none of this is guessed/generated
    client-side — every field comes from the real mock-API booking, so the
    card can never show a doctor/date/time that doesn't match what's
    actually in `mock_api/hospital.db`.
- Requires `rasa run --enable-api --cors "*"` specifically — without `--cors`,
  the browser's preflight `OPTIONS` request gets no
  `Access-Control-Allow-Origin` header and every `fetch()` from the page fails
  (verified: `curl -i -X OPTIONS .../webhook` returns `200` with CORS headers
  only when `--cors` is passed).

## 7. How to run everything
See README.md's "Running the web chat widget" and "Testing Custom Actions"
sections — kept as the single source of truth for run commands so there's
only one place to update when they change. Short version: three servers
(`mock_api/server.py`, `rasa run actions`, `rasa run --enable-api --cors "*"`),
then open `web/index.html` in a browser, or use `rasa shell` instead of the
widget.

When restarting these across a long session (e.g. after a `domain.yml`/
`actions.py`/`data/` change), make sure no stray copy of any of the three is
still running before trusting a "fixed" behavior — see the 2026-10-12 entry
in `ISSUES_AND_FIXES.md`: on Windows a second process can silently bind an
already-used port, so requests land on whichever process still happens to
hold the socket, not necessarily the one you just started.

## 8. Known limitations (current, not historical — see `ISSUES_AND_FIXES.md` for what's already been fixed)
- `SYMPTOM_MAP` matching (legacy flow) is substring-based; some entity spans
  miss their "ideal" specialist and fall through to General Physician.
- `doctor_name` entity extraction sometimes drops the "Dr." prefix when it
  comes from the triggering `book_appointment` message rather than being
  typed fresh inside the form.
- "find me a doctor" with no specialty named misclassifies as
  `book_appointment` instead of reaching `action_find_doctor`'s own prompt.
- No automated tests (unit or conversation-level) exist anywhere in this
  project — every verification so far (this file's §2, `ISSUES_AND_FIXES.md`)
  has been manual, live, one-off REST calls.
- Mock API has no authentication and is not meant to be internet-facing.
- `resolve_from_list()` (§2a) can miss an abbreviated time format that
  doesn't share the exact same digit sequence as the stored slot string
  (e.g. typing `"saturday 2pm"` against a stored `"Saturday 2:00pm"` slot
  doesn't match - the `"00"` breaks the comparison). Minor; the number and
  button options are unaffected, and this wasn't the reported failure case
  (which worked).
