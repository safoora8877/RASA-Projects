# How to review `review/to_review.csv`

The CSV holds turns from the **simulated users** (round 0 run,
`results/simulation/round_0_model/turns.jsonl`) that need a human look. The
simulator wrote a "ground truth" label for every turn from its script. Your job
is to check that those labels are right, because the good ones will become
training and test data for round 1.

Create the file with:

```powershell
rasa_env\Scripts\python.exe scripts\export_for_review.py
```

It will not overwrite an existing CSV unless you add `--force`, so your
review work is safe. `review/` is gitignored and is never committed.

## Which rows are in the file

- turns where the bot guessed a different intent than the ground truth
- turns where the bot fell back (`nlu_fallback`, it was not sure)
- turns the simulated user rated 👎
- form answers (name, date, time) where the slot got the wrong value or none
- a random 10% of turns the bot got right (fixed seed 42), to check the
  labels themselves

## Open it

Double-click the file, or in Excel: *Data → From Text/CSV*, UTF-8. Save it
again as **CSV UTF-8** with the same name. Don't change the `id` column
and don't delete rows: use `skip` instead.

## What the columns mean

| Column | Meaning |
|---|---|
| `id` | row id, do not change |
| `source` | always `simulated` |
| `scenario_id` | which simulated conversation the turn came from |
| `text` | what the bot received. For voice turns this is the Whisper transcript |
| `original_text` | voice turns only: what the simulated user meant to say before text-to-speech and speech-to-text |
| `input_mode` | `text` or `voice` |
| `turn_type` | `intent` (a normal message) or `form_answer` (an answer to "what is your name / date / time?") |
| `predicted_intent`, `confidence`, `predicted_entities` | what the round 0 bot understood |
| `ground_truth_intent` | the label from the simulator script |
| `ground_truth_spans` | the entities from the script, as the exact words in the message |
| `ground_truth_canonical` | the standard value behind a span, for example `twisted my ankle` means `joint pain` |
| `verdict`, `correct_intent`, `correct_entities` | **you fill these in** |

For `form_answer` rows, `predicted_entities` shows the value the bot put into
the slot (empty means nothing was filled) and `ground_truth_spans` shows the
value that was expected.

## What to write in `verdict`

Look at `text` and ask: *is `ground_truth_intent` (and `ground_truth_spans`)
the right label for this text?* Don't judge what the bot predicted, judge the
label.

| verdict | when | then |
|---|---|---|
| `ok` | the ground-truth intent and spans are right | leave `correct_intent` and `correct_entities` empty |
| `fix` | the label is wrong or incomplete | write the right intent in `correct_intent` and/or the right entities in `correct_entities` (see below). Leave a column empty if that part was already right |
| `skip` | the text is unusable: gibberish, a message that fits no intent, or one whose intent is ambiguous even for a human | nothing else. Skipped rows are not used for training or testing |
| `test_only` | voice rows only: the transcript is unrecognisable | nothing else. Never used for training, only kept in `eval/voice_test.yml`, flagged `asr_garbled` |

An empty verdict counts as `ok`.

`scripts/fill_review.py` fills the verdicts by rule and saves them as
`review/to_review_filled.csv`, with two more columns: `verdict_reason` and
`filled_by` (`rules`). **Check and change that file**, and write `me` in
`filled_by` for every row you change.

## How to write `correct_entities`

`entity=exact words; entity=exact words`, separated by `;`. For example:

```
doctor_name=Dr. Ahmed; appointment_date=Monday
```

- Use the **exact words as they appear in `text`**, same spelling, so they
  can be marked in the message. Capital letters don't matter.
- If you fill `correct_entities`, write the **full list** for the row. It
  replaces the ground-truth spans, it is not added to them.
- If a row should have **no** entities but the ground truth has some, write
  `none`.
- Entity names you can use: `symptom`, `doctor_name`, `specialty`,
  `appointment_date`, `appointment_time`, `patient_id`, `appointment_id`.
  Use `specialty`, never `specialization`.

Intent names you can use in `correct_intent`: `greet`, `goodbye`,
`book_appointment`, `describe_symptoms`, `select_doctor`, `select_time`,
`select_option`, `confirm`, `deny`, `ask_available_doctors`,
`ask_available_slots`, `thank_you`, `ask_bot_capabilities`,
`bot_challenge`, `out_of_scope`, `cancel_appointment`,
`check_appointment`, `find_doctor`.

## Voice rows

For voice rows the label belongs to `original_text`, but the bot only got
`text` (the transcript). Judge the label against **`text`**:

- If the transcript still means the same thing, the intent is `ok`.
- If a ground-truth span is in the transcript with different spelling or
  capitals (`APT 1` instead of `APT-1`), use `fix` and write it as in the
  transcript: `appointment_id=APT 1`.
- If a ground-truth span is not in the transcript (a misheard name, for
  example `Dr. Karen` instead of `Dr. Kamran`), never keep the misheard name.
  For a doctor's name use `test_only`; for anything else use `fix` and leave
  that entity out (`none` if no entity is left).
- If the transcript lost the meaning, use `test_only`.

## Form answers

Form answers are never used as NLU training or test examples. They are in the
file so you can see where filling name, date and time went wrong. Mark them `ok`
if the expected value is right, `fix` with the right value in
`correct_entities` (for example `patient_name=Ali Haider`) if it is wrong, or
`skip`.

## When you are done

Save the file as CSV UTF-8 and run the import, first as a dry run:

```powershell
rasa_env\Scripts\python.exe scripts\import_reviewed.py --dry-run
```
