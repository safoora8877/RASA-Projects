# Simulated users

**Everything in this folder is simulated.** There was no study with real
users. The personas and scenarios are invented test users written by the
developer; `scripts/simulate_users.py` plays them against the real running bot
and records how well the bot understood them. Results go to
`results/simulation/<run>/` and are labelled as simulated there too. A small
developer-testing session by the owner is the only other source of
conversations, and it is reported separately.

The personas and scenarios were written **without opening `data/` or
`eval/`**, so their wording is independent of the bot's training data. Only
the intent and entity names were taken from `domain.yml`.

## Files

- `personas.yml`: 20 personas (English, Roman Urdu, code-switching, typos,
  very short messages, chatty, elderly/polite, confused, mind-changing,
  off-topic). Each has 1-3 goals, a name it gives when asked, how often it
  taps buttons instead of typing, in-character replies for questions the
  script did not plan, and comments it types after pressing "Not helpful".
- `scenarios/<persona>.yml`: the conversation scripts, one file per persona.

## Scenario format

```yaml
persona: hamza_mix
scenarios:
  - id: hamza_mix_2               # sender id becomes sim_hamza_mix_2
    goal: cancel                  # book | check | cancel | find_doctor | ask_slots | small_talk
    target: {doctor: Dr. Aisha}   # what counts as success (doctor, specialty, specialty_word, date, time)
    setup:                        # optional: bookings created in the mock API before the chat
      - {doctor: Dr. Bilal, date: "09/03/2027", time: "10:00am"}
    replies:                      # optional: scenario-specific answers to unplanned questions
      ask_symptoms: [{text: "...", intent: describe_symptoms, entities: [...]}]
    turns:
      - text: "mera appointment cancel karna hai, ID {appointment_id}"
        intent: cancel_appointment                     # ground truth, a domain.yml intent
        entities: [{entity: appointment_id, span: "{appointment_id}"}]
      - when: ask_name            # optional: this turn answers that bot question
        text: "it's under Mehwish Raza"
        type: form_answer         # an answer typed into a form: no intent
        slot: patient_name        # the slot the bot should fill...
        value: "{name}"           # ...and the right value ("Mehwish Raza")
```

- Every turn has either an `intent` or `type: form_answer` (+ `slot`,
  `value`). `--check` prints the number of turns with neither; it must be 0.
- Form answers are kept out of intent metrics. They are scored as **form
  answer accuracy**: did the bot set `slot` to `value` in reply (read from
  the tracker's slot events; dates and times compared as numbers). Feedback
  comments are form answers for `feedback_comment`.
- `entities[].span` is the exact text as written (it must appear in `text`);
  `canonical` (optional) is the standard value it stands for ("bukhar" ->
  fever, "skin" -> Dermatologist). Only spans are scored for now: a predicted
  entity is right if it has the same type and covers exactly the same words
  (case and outer punctuation ignored; neighbouring pieces such as "Dr" +
  "Nida" are joined first). A looser overlap score is reported too.
  Canonical values are kept for a later synonym evaluation.
- Use `specialty` for specialties, never `specialization` (`--check` rejects it).
- Placeholders: `{appointment_id}` (from `setup`), `{name}`, `{patient_id}`.
- `when:` values: `ask_symptoms`, `pick_doctor`, `pick_time`, `confirm`,
  `ask_name`, `ask_doctor`, `ask_date`, `ask_time`, `ask_appointment_id`,
  `ask_specialty`.

## How the simulator reacts

- Turns without `when` are always sent in order.
- A turn with `when: X` is sent when the bot is asking X, or when the bot is
  not asking anything. If the bot is asking a different question, the persona
  first answers that question in character (scenario `replies`, then the
  symptoms it already described, then the persona's `replies`, then the
  shared `defaults`). Those turns are recorded as `kind: unplanned` with their
  own ground truth. It answers the same question at most twice in a row.
- Doctor/time buttons: picks the goal's doctor (or the first one offered) and
  the goal's day (or a seeded random slot); a persona with `taps_buttons`
  sometimes taps instead of typing (never in voice scenarios).
- Feedback buttons: presses 👍 if the answer above them matches the goal
  (right doctor and name, right appointment, right specialty, ...) or what the
  user just asked for, otherwise 👎 and then types one of its comments.
- After the bot has given its final answer for the goal (right or wrong) the
  user makes no second attempt; remaining scripted turns are still sent.
- Voice (a share of the scenarios set by `--voice-share`, default 0.35, chosen with the fixed seed 42): each user
  turn is spoken with Piper (`/tts`) and transcribed with faster-whisper
  (`/stt`) by the speech service, and the raw transcript is sent with
  `input_mode: "voice"` (as the web widget does). Button taps stay taps.

- The same scenario set can be rerun against any later model:
  `--results-dir results/simulation/<model>`. `stats.json` records a SHA-256
  fingerprint of `sim/`, so two runs can be checked to use identical scenarios.
- Known bot issues (`docs/KNOWN_ISSUES.md`) have detectors in the simulator,
  so each run counts how often they happen.

Run instructions: `docs/RUNNING.md`, section "User simulation".
