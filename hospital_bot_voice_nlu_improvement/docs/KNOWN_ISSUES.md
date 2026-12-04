# Known bot issues

Found while building and running the **simulated-user** test
(`scripts/simulate_users.py`, `sim/`). **KI-2 is fixed**; the others are **not
fixed on purpose**: round 0 records the bot as it is, so later rounds can show
the effect of each fix. KI-1 to KI-7 have a detector in `scripts/simulate_users.py`
(`detect_issues`), so each simulation run counts them again; the counts are in
that run's `stats.json` (`known_issues`) and `SUMMARY.md`, the individual
cases in `known_issues.json`. KI-8 to KI-10 were found while reviewing the
round 0 turns and have no detector; they were counted by hand in `turns.jsonl`.
KI-11 was found after the KI-2 fix, so it has no round 0 count.

Counts below: `results/simulation/round_0_model/` (model
`20261203-164258-atomic-bandwidth`, 81 simulated scenarios, 28 of them
spoken). Simulated users only; no real users took part.

| ID | Issue | Category | Severity | Times seen in round_0_model (text / voice) | Scenarios |
|---|---|---|---|---:|---:|
| KI-1 | Booking confirmed with a doctor who does not exist | action logic (triggered by speech recognition) | **high** | 0 (0 / 0) | 0 |
| KI-2 | **Fixed:** urgent symptom answered with "Your symptoms sound mild" | NLU (symptom entity) + action logic (triage) | **high** | 2 (2 / 0) | 1 |
| KI-3 | Yes-answer to "Shall I confirm?" not understood as confirm | NLU | medium | 2 (2 / 0) | 1 |
| KI-4 | Symptom sent to the wrong specialty | NLU (symptom entity) + action logic (symptom map) | medium | 9 (8 / 1) | 7 |
| KI-5 | Spoken name transcribed wrongly | speech recognition | medium | 10 (0 / 10) | 10 |
| KI-6 | Whole sentence stored as the patient name | action logic (form slot filling) | medium | 1 (1 / 0) | 1 |
| KI-7 | Choice by position ("the frist one", "the earliest one") not understood | action logic (option parsing) | low | 2 (1 / 1) | 2 |
| KI-8 | Spoken Roman Urdu is not transcribed | speech recognition | medium | at least 24 (0 / 24) | 8 |
| KI-9 | Misheard name matches a different real doctor (Zara -> Sara) | speech recognition + action logic | **high** | 6 (0 / 6) | 2 |
| KI-10 | Spoken dates and times not normalised in forms | action logic (form validation) | medium | 6 (0 / 6) | 2 |
| KI-11 | Urgent reply appears next to the normal reply instead of replacing it | action logic (triage) | **high** | not counted | – |

Spoken results vary between runs (speech synthesis and recognition differ
slightly each time), so the voice counts can change on a rerun of the same
model.

---

## KI-1 Booking confirmed with a doctor who does not exist (high)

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
`ValidateSlotMappings` sends the same reply when the model misreads the message
as something else (for example "falij ka attack" as `goodbye`) or a form is open.
Tests: `tests/test_triage.py`. Still open: KI-11.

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

## KI-3 Yes-answer to "Shall I confirm?" not understood as confirm (medium)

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

## KI-5 Spoken name transcribed wrongly (medium)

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

## KI-9 Misheard name matches a different real doctor (high)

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

## KI-10 Spoken dates and times not normalised in forms (medium)

**What happens.** Spoken dates and times reach the form in a shape it does
not accept, so the slot stays empty and the bot asks again.

**Examples.** `bilal_urdu_4`: "10:30" -> "1030" -> "I didn't recognize that
time."; "14/01/2027" -> "14 slash 0 1 slash 2027" -> "That date doesn't look
right".

**Category.** Action logic (form validation).

## KI-11 Urgent reply does not replace the normal reply (high)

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
