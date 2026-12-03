# Known bot issues (not fixed yet)

Found while building and running the **simulated-user** test
(`scripts/simulate_users.py`, `sim/`). These are **not fixed on purpose**:
round 0 records the bot as it is, so later rounds can show the effect of each
fix. Every issue has a detector in `scripts/simulate_users.py`
(`detect_issues`), so each simulation run counts it again; the counts are in
that run's `stats.json` (`known_issues`) and `SUMMARY.md`, the individual
cases in `known_issues.json`.

Counts below: `results/simulation/round_0_model/` (model
`20261203-164258-atomic-bandwidth`, 81 simulated scenarios, 28 of them
spoken). Simulated users only; no real users took part.

| ID | Issue | Category | Severity | Times seen in round_0_model (text / voice) | Scenarios |
|---|---|---|---|---:|---:|
| KI-1 | Booking confirmed with a doctor who does not exist | action logic (triggered by speech recognition) | **high** | 0 (0 / 0) | 0 |
| KI-2 | Urgent symptom answered with "Your symptoms sound mild" | NLU (symptom entity) + action logic (triage) | **high** | 2 (2 / 0) | 1 |
| KI-3 | Yes-answer to "Shall I confirm?" not understood as confirm | NLU | medium | 2 (2 / 0) | 1 |
| KI-4 | Symptom sent to the wrong specialty | NLU (symptom entity) + action logic (symptom map) | medium | 9 (8 / 1) | 7 |
| KI-5 | Spoken name transcribed wrongly | speech recognition | medium | 10 (0 / 10) | 10 |
| KI-6 | Whole sentence stored as the patient name | action logic (form slot filling) | medium | 1 (1 / 0) | 1 |
| KI-7 | Choice by position ("the frist one", "the earliest one") not understood | action logic (option parsing) | low | 2 (1 / 1) | 2 |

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

## KI-2 Urgent symptom answered with "Your symptoms sound mild" (high)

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
