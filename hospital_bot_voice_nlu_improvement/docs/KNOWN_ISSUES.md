# Known bot issues

Found while building and running the **simulated-user** test
(`scripts/simulate_users.py`, `sim/`). Round 0 recorded the bot unfixed on
purpose, so later rounds could show the effect of each fix. The **Status**
column says which issues are fixed now and by what. KI-1 to KI-7 have a detector in `scripts/simulate_users.py`
(`detect_issues`), so each simulation run counts them again; the counts are in
that run's `stats.json` (`known_issues`) and `SUMMARY.md`, the individual
cases in `known_issues.json`. KI-8 to KI-10 were found while reviewing the
round 0 turns and have no detector; they were counted by hand in `turns.jsonl`.
KI-11 was found after the KI-2 fix, so it has no round 0 count.

Counts below: `results/simulation/round_0_model/` (model
`20261203-164258-atomic-bandwidth`, 81 simulated scenarios, 28 of them
spoken). Simulated users only; no real users took part.

| ID | Issue | Category | Severity | Times seen in round_0_model (text / voice) | Scenarios | Status |
|---|---|---|---|---:|---:|---|
| KI-1 | Booking confirmed with a doctor who does not exist | action logic (triggered by speech recognition) | **high** | 0 (0 / 0) | 0 | **fixed** (bot fix) |
| KI-2 | Urgent symptom answered with "Your symptoms sound mild" | NLU (symptom entity) + action logic (triage) | **high** | 2 (2 / 0) | 1 | **fixed** (bot fix) |
| KI-3 | Yes-answer to "Shall I confirm?" not understood as confirm | NLU | medium | 2 (2 / 0) | 1 | **no longer happens** (NLU rounds; no bot change) |
| KI-4 | Symptom sent to the wrong specialty | NLU (symptom entity) + action logic (symptom map) | medium | 9 (8 / 1) | 7 | open |
| KI-5 | Spoken name transcribed wrongly | speech recognition | medium | 10 (0 / 10) | 10 | **mitigated** (bot fix: name read back; the transcription itself is unchanged) |
| KI-6 | Whole sentence stored as the patient name | action logic (form slot filling) | medium | 1 (1 / 0) | 1 | open |
| KI-7 | Choice by position ("the frist one", "the earliest one") not understood | action logic (option parsing) | low | 2 (1 / 1) | 2 | open |
| KI-8 | Spoken Roman Urdu is not transcribed | speech recognition | medium | at least 24 (0 / 24) | 8 | open, future work |
| KI-9 | Misheard name matches a different real doctor (Zara -> Sara) | speech recognition + action logic | **high** | 6 (0 / 6) | 2 | **fixed** (bot fix) |
| KI-10 | Spoken dates and times not normalised in forms | action logic (form validation) | medium | 6 (0 / 6) | 2 | **fixed** (bot fix) |
| KI-11 | Urgent reply appears next to the normal reply instead of replacing it | action logic (triage) | **high** | not counted | – | **fixed** (bot fix) |
| KI-12 | Booking request with a doctor and a time ignores the doctor | action logic (rules) | medium | not counted (found in the final run) | – | open |

Spoken results vary between runs (speech synthesis and recognition differ
slightly each time), so the voice counts can change on a rerun of the same
model.

---

## KI-1 Booking confirmed with a doctor who does not exist (high, fixed)

**Fixed** in the commit "Fix KI-1: never book a doctor who does not exist".
Only a doctor in `DOCTORS` (`actions/actions.py`) can be booked now:

- `find_doctor` turns a typed or spoken name ("dr nida", "Nida", "doctor NIDA.")
  into the directory name ("Dr. Nida"), or returns nothing for an unknown name.
- An unknown name ("Dr. Karen") gets "I don't have a doctor named "Karen"."
  with the real doctors as buttons (the doctors of the recommended specialty,
  or all of them), and `doctor_name` is cleared. This happens in
  `action_show_slots`, in `appointment_form` (`validate_doctor_name`), and in
  both booking actions; `action_confirm_booking` also clears the date and time
  chosen for that name. `_book_real_appointment` refuses an unknown name as a
  last guard before the booking API is called.
- The entity extractor often tags only "Dr" of "Dr. Karen"; the name after
  "Dr"/"Doctor" is then taken from the message text.
- A real doctor named outside the recommended specialty (or before any
  specialty was chosen, "book with Dr. Ahmed") is now used as named, with that
  doctor's specialty and slots, instead of "I couldn't quite catch which doctor
  you meant".

Tests: `tests/test_doctors.py`.

The rest of this section describes the bot before the fix.

**What happens.** A misheard doctor name passes straight through to the
booking. The bot says it has no such doctor, but the name stays in the
`doctor_name` slot; after the user picks a time and says yes, the booking is
confirmed with the non-existent doctor and an unparsed time.

**Example** (seen in a development smoke run of the simulator, whose files
were not kept): the user said "Could I please see Dr. Kamran?", speech
recognition produced "Could I please see Dr. Karen?", the bot answered
`I don't have a doctor named "Karen" under General Physician`, and after
"Thursday at eleven in the morning" and "Yes, please do go ahead" it sent
`Appointment Confirmed! ... Doctor: Karen ... Date/Time: Thursday ... at morning`.

**Round 0 count.** Not triggered in `round_0_model`. It depends on the exact
transcript, which varies between runs (see above). The detector stays in, and
the severity stays high: a confirmed booking with a doctor who does not exist
is never acceptable.

**Where to fix (later).** `action_confirm_booking` / `action_show_slots`:
only book a doctor from the directory; clear `doctor_name` when it is
rejected.

## KI-2 Urgent symptom answered with "Your symptoms sound mild" (high, fixed)

**Fixed** in the commit "Fix KI-2: urgent triage for serious symptoms". Chest
pain, shortness of breath, fainting, severe bleeding and stroke signs, in
English or Roman Urdu, now always get the urgent reply (emergency room or
1122). `is_urgent_symptom` in `actions/actions.py` checks the whole message
before the `/triage` API is asked, so the API can no longer call them mild.
The same reply is sent when the model misreads the message as something else
(for example "falij ka attack" as `goodbye`) or a form is open; since the KI-11
fix it is the only reply in that turn. Tests: `tests/test_triage.py`.

Limits of the fix:

- **Phrase list.** Only wordings covered by the patterns are caught. A serious
  symptom described in other words, or misheard by speech recognition, does not
  get the urgent reply from this check.
- **Negation is ignored on purpose.** "I don't have chest pain" also gets the
  urgent reply. Safety comes first: an unneeded warning is better than a missed
  emergency.

The rest of this section describes the bot before the fix.

**What happens.** Chest pain described in Roman Urdu is not recognised as
"chest pain": the bot recommends a General Physician and the triage message
says the symptoms sound mild and the user should rest.

**Example.** `hamza_mix_1`: "chest mein pain hota hai jab main seedhiyan
chadta hoon" -> "I'd recommend seeing a General Physician ... Your symptoms
sound mild. Rest, stay hydrated, and monitor how you feel."

**Why high.** Medical safety: an urgent symptom is played down instead of
pointing the user to emergency care.

**Category.** NLU (the symptom entity comes out as "chest" + "pain" pieces, not
the phrase the triage list knows) and action logic (triage falls back to
"mild" when it does not recognise a symptom, instead of a neutral answer).

## KI-3 Yes-answer to "Shall I confirm?" not understood as confirm (medium, no longer happens)

**Checked again** with the model after the NLU rounds and the bot fixes: "yes
I think so, okay" after "Shall I go ahead and confirm this appointment?" is
classified as `confirm`, typed and spoken, and the booking goes on to the name
question. There is no loop any more, so no bot change was made. The change
came from the NLU training rounds, not from a bot fix.

The rest of this section describes the bot before the NLU rounds.

**What happens.** A hesitant yes is classified as `describe_symptoms`, so the
booking restarts from the doctor list instead of being confirmed.

**Example.** `usman_confused_2`: bot "Shall I go ahead and confirm this
appointment?" -> user "yes I think so, okay" -> predicted `describe_symptoms`
-> the bot recommends doctors again.

**Category.** NLU (intent classification).

## KI-4 Symptom sent to the wrong specialty (medium)

**What happens.** Symptoms in Roman Urdu, with typos, or in longer sentences
are not matched to the symptom list, and the bot falls back to a General
Physician.

**Examples.** `imran_impatient_1` "BACK PAIN. NEED DOCTOR TODAY." -> General
Physician (expected Orthopedic). `hamza_mix_1` "chest mein pain ..." ->
General Physician (expected Cardiologist). `ayesha_elderly_1` (spoken) "My
knees have been aching terribly ..." -> General Physician (expected
Orthopedic).

**Category.** NLU (symptom entity spans) and action logic (`SYMPTOM_MAP`
needs exact keyword matches).

## KI-5 Spoken name transcribed wrongly (medium, mitigated)

**Mitigated** in the commit "Fix KI-5: read spoken patient names back". The
speech recognition still mishears names; the bot now reads a spoken name back
before using it, in all three forms that ask for a name (booking by symptoms,
booking with a named doctor, checking appointments):

- `validate_name_answer` keeps a spoken name in the new slot `heard_name`
  instead of `patient_name`, and the form's name question becomes the
  read-back (conditional response variant, slot `name_readback`): 'I heard
  your name as "Here are Shaw". Shall I go ahead and book it under that name?
  Say yes, or type your name if it is spelled wrong.' with a "Yes, that's
  right" button.
- "yes" (or the button) keeps the heard name; a typed name replaces it; "no"
  asks for the name again; a different spoken name is read back again; the
  same name spoken again is kept, because some voice channels (Alexa) cannot
  type.
- The spelling hint after a booking now follows how the name itself arrived,
  not the latest message.
- Follow-up fix (commit "Fix KI-5 read-back: a yes with extra words is a
  yes"): the first final simulation run showed yes-answers with extra words
  ("Why, yes, obviously", "Confirmed, please proceed") and a thank-you being
  stored as the name. During the read-back the NLU's `confirm` and `deny`
  now count as yes and no, and a `thank_you`, `goodbye` or `greet` message
  is never taken as a new name (the read-back question is asked again).
  Details: `results/simulation/final_model/SUMMARY.md`.

Limit: a user who only hears the bot (Alexa, Telegram voice reply) cannot
check the spelling from a spoken read-back ("Here are Shaw" sounds like "Hira
Shah"); the written read-back and the typing option help on Telegram and the
web widget. Simulated users always answer "yes", so the simulation cannot
show this fix catching a wrong name. Tests: `tests/test_name_readback.py`.

The rest of this section describes the bot before the fix.

**What happens.** Names spoken to the booking or lookup form are transcribed
with a different spelling, and the booking is made (or searched) under the
wrong name.

**Examples.** "Hamza Tariq" -> "Hemsatoric"; "Hira Shah" -> "Here are Shaw.";
"Bilal Hussain" -> "Bilal Hassan"; "Razia Begum" -> "Raisia Begum.".

**Category.** Speech recognition (English Whisper model, Pakistani names).
The bot already adds a spelling hint after a spoken name; it does not ask
the user to confirm the spelling.

## KI-6 Whole sentence stored as the patient name (medium)

**What happens.** The name form stores the entire answer, so the booking is
made for "put it under my name, Mehwish Raza".

**Example.** `mehwish_parent_2`: bot "What name should I book this
appointment under?" -> "put it under my name, Mehwish Raza" -> `Patient: put
it under my name, Mehwish Raza`.

**Category.** Action logic (form slot filling: `patient_name` is filled
`from_text` without extracting the name).

## KI-7 Choice by position not understood (low)

**What happens.** Choosing from the shown list by position works for
numbers but not for a misspelt ordinal or "the earliest one"; the bot asks
for a number again.

**Examples.** `sana_typos_1` "the frist one"; `usman_confused_3` (spoken)
"The earliest one, please." -> "Please pick a number between 1 and 3, or type
the day and time directly."

**Category.** Action logic (option parsing in `action_handle_selection`).
Low: the user can recover by typing the number.

## KI-8 Spoken Roman Urdu is not transcribed (medium)

**What happens.** The speech service uses Whisper `base.en`, an English-only
model. It turns spoken Roman Urdu into English-looking nonsense, so the bot
cannot recover the intent.

**Example.** `bilal_urdu_4`: "meri appointment khatam kar dein, nahi aa sakta"
-> "Mary appointment, Katam Kar-Dain, Naha Asakta."

**Count.** The 24 Roman Urdu turns listed as `test_only` in
[`results/round_1/review_summary.md`](../results/round_1/review_summary.md).
Partly readable transcripts are not counted.

**Category.** Speech recognition.

**Not fixed: future work.** Whisper `base.en` cannot transcribe Roman Urdu; no
bot change can recover meaning from the nonsense it writes. The multilingual
Whisper models can, but they are too heavy for this machine's 2-core CPU.
Options for later: a multilingual model on a machine with more CPU cores or a
GPU, or a small model trained for Urdu speech. Until then, Roman Urdu users
should type.

## KI-9 Misheard name matches a different real doctor (high, fixed)

**Fixed** in the commit "Fix KI-9: misheard doctor names in voice". In a
conversation with at least one spoken message:

- **Sound-alike names are asked about.** `sound_alike_doctors` finds our
  doctors whose name is spelt close to the heard name or sounds the same (z = s,
  c = k, y = i, double letters and a final "h" ignored): "Sara" and "Zara" ->
  Dr. Sara and Dr. Zara; "Karen" -> Dr. Kamran; "Nada" -> Dr. Nida. When a
  spoken name fits more than one doctor, the bot asks "Did you mean Dr. Sara
  (Dermatologist) or Dr. Zara (Psychiatrist)?" with one button per doctor and
  "say the number: 1 for Dr. Sara, 2 for Dr. Zara", because saying the name
  again is likely to be misheard again. This happens in `action_show_slots`,
  `action_handle_selection` and `appointment_form`. An unknown name that sounds
  like one of ours ("Karen") gets "Did you mean Dr. Kamran (Orthopedic)?" and
  that doctor first in the buttons.
- **The doctor is read back before every booking.** The question before the
  booking names the doctor and specialty: "Perfect - Wednesday ... with Dr. Zara
  (Psychiatrist) it is! Shall I go ahead and confirm this appointment with Dr.
  Zara?". `action_confirm_booking` books only after that question was answered
  with yes (`doctor_read_back_confirmed`); otherwise it asks it first, or asks
  which doctor when the name has a sound-alike. In `appointment_form`,
  `action_book_appointment` reads the doctor, date, time and patient name back
  instead of booking; the "yes" then books through `action_confirm_booking`.

Typed conversations are unchanged. Limit: a correctly heard "Zara" is also
asked about, because it sounds like "Sara".
Tests: `tests/test_voice_doctors.py`.

The rest of this section describes the bot before the fix.

**What happens.** "Dr. Zara" (Psychiatrist) is transcribed as "Dr. Sara", who
is also a real doctor (Dermatologist). Checking the name against the doctor
list, the fix suggested for KI-1, does not catch this.

**Example.** `hira_rambler_1`: the user asked for Dr. Zara and the bot
confirmed the booking with `Doctor: Sara`. In `nadia_formal_3` the name was
misheard five times, but nothing was booked.

**Why high.** The patient is booked with the wrong doctor, in the wrong
specialty, and the confirmation looks normal.

**Category.** Speech recognition and action logic (a spoken doctor name is not
confirmed with its specialty before booking).

## KI-10 Spoken dates and times not normalised in forms (medium, fixed)

**Fixed** in the commit "Fix KI-10: read spoken dates and times in forms".
`addons/speech_text.py` has `normalise_spoken_numbers`, which rewrites spoken
dates and times into the shape the form accepts: "14 slash 0 1 slash 2027" ->
"14/01/2027", "0 3 slash 0 2 slash 2027" -> "03/02/2027", "1030" -> "10:30",
"15 0 0" -> "15:00", "930 p.m." -> "9:30 pm". `clean_transcript` calls it
(Telegram voice notes and Alexa). The web widget and the REST channel do not
call `clean_transcript`, so `appointment_form` also applies it in
`validate_appointment_date` and `validate_appointment_time` (`spoken_form_answer`),
only for a voice answer to the question being asked. A message that is only
one or two digits ("2") is left alone, because it can be a choice from a list.
Typed answers are unchanged.
Tests: `tests/test_spoken_date_time.py` and `test_clean_transcript` in
`tests/test_selection.py`.

The rest of this section describes the bot before the fix.

**What happens.** Spoken dates and times reach the form in a shape it does
not accept, so the slot stays empty and the bot asks again.

**Examples.** `bilal_urdu_4`: "10:30" -> "1030" -> "I didn't recognize that
time."; "14/01/2027" -> "14 slash 0 1 slash 2027" -> "That date doesn't look
right".

**Category.** Action logic (form validation).

## KI-11 Urgent reply does not replace the normal reply (high, fixed)

**Fixed** in the commit "Fix KI-11: the urgent reply replaces the normal
reply". A message that names a serious symptom now gets the urgent reply and
nothing else, whatever intent the model predicts and whether or not a form is
open:

- `action_validate_slot_mappings` sets the new slot `urgent_symptom` for such a
  message (`is_urgent_symptom`) and clears it on the next message. It no longer
  sends the reply itself.
- New rules "Urgent symptom replaces the normal reply" (no form) and "Urgent
  symptom stops <form>" (one per form) run only `action_check_symptoms`, which
  sends `utter_triage_urgent`. They win over the one-intent rules because
  they are more specific.
- During a form, the form's validation action rejects the turn
  (`ActionExecutionRejected`), so the form neither stores the message as its
  answer nor asks its question again; the rule then stops the form
  (`action_deactivate_loop`) and puts back any slot the message filled.
- When the `/triage` API calls a symptom serious that the phrase list does
  not know, `action_recommend_doctor` now triages first and sends no doctor
  list, so the urgent reply is again the only reply.

Only the dialogue part of the model was retrained (domain + rules); the NLU
components were reused unchanged from round 3 (same training data and
`config.yml`; all 150 sentences of `eval/` get identical predictions).
Tests: `tests/test_triage.py`, two stories in `tests/test_stories.yml`.

Limit: the user can no longer book from the same message ("I have chest pain,
book me a cardiologist" gets only the urgent reply). They can still book in a
following message.

The rest of this section describes the bot before the fix.

**What happens.** When the urgent triage reply is sent, the normal reply for
that message still appears next to it. The urgent reply should be the only one.

**Examples.** "I have chest pain": the doctor list to book from, then "URGENT:
... go to the nearest emergency room or call 1122". A serious symptom misread as
`goodbye` ("falij ka attack"): the urgent reply, then "Take care".

**Why high.** Medical safety: the normal reply distracts from the emergency
advice or makes it look less serious.

**Category.** Action logic. `action_recommend_doctor` runs before
`action_check_symptoms` in the same rule, and `ValidateSlotMappings` can add a
message but does not stop the reply that the policies choose.

## KI-12 Booking request with a doctor and a time ignores the doctor (medium, open)

**What happens.** A booking request that names a doctor and also has a time
entity does not start the booking-with-doctor path: the bot asks for symptoms
instead and the named doctor is forgotten.

**Example.** `nadia_formal_3` in `results/simulation/final_model/`: "Good afternoon,
kindly book me in with Dr. Sara." -> `book_appointment` with `doctor_name` "Dr. Sara"
and `appointment_time` "afternoon" (from the greeting) -> "Sure, I can help with
that. What symptoms are you experiencing?". Because of this, the KI-9 question
(Sara or Zara?) never came.

**Category.** Action logic (the rule that starts `appointment_form` for a
`book_appointment` with a doctor does not match when another entity is present)
and NLU ("afternoon" in a greeting tagged as a time).

Found in the final simulation run; not fixed in this task.
