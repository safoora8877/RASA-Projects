# Hospital Bot — Issues & Fixes Log

Tracking file for problems found while debugging the bot and the fixes applied.
Keep appending new entries at the top as issues are found/fixed.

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
