# Round 1: label review of the simulated turns

Simulated users only. The rows come from `results/simulation/round_0_model/turns.jsonl`,
selected by `scripts/export_for_review.py` and judged by `scripts/fill_review.py`.
This summary has no message text.

## Rules

1. `test_only`: voice turns whose transcript is unrecognisable, or where a
   doctor's name was misheard as another name. Never used for training; kept
   only in `eval/voice_test.yml`, flagged `asr_garbled`.
2. `skip`: the intent is ambiguous even for a human. Not used at all.
3. `fix`: an entity label was corrected. A ground-truth entity that is not in
   the text is dropped (the intent stays). A span written differently in the
   transcript uses the transcript's spelling.
4. `ok`: the ground-truth label is correct, even if the bot predicted wrongly.
5. Form answers are `ok`, but are never NLU training or test examples.
6. Exact duplicates of an earlier row are `ok` and removed at import.

## Counts

| Verdict | Rows |
|---|---:|
| ok | 100 |
| fix | 9 |
| skip | 5 |
| test_only | 22 |
| form_answer (verdict ok) | 42 |
| total | 178 |
| duplicates (included in ok) | 2 |

## Rows (scenario and turn)

- `test_only`: `ali_student_4-t3`, `ayesha_elderly_1-t3`, `bilal_urdu_1-t2`, `bilal_urdu_1-t3`, `bilal_urdu_3-t1`, `bilal_urdu_3-t4`, `bilal_urdu_4-t1`, `hamza_mix_3-t2`, `hira_rambler_1-t4`, `kiran_urdu_typos_2-t2`, `kiran_urdu_typos_2-t3`, `kiran_urdu_typos_2-t5`, `maryam_caregiver_2-t3`, `nadia_formal_3-t1`, `raza_skeptic_4-t2`, `tariq_elderly_urdu_1-t2`, `tariq_elderly_urdu_1-t3`, `tariq_elderly_urdu_1-t4`, `tariq_elderly_urdu_1-t7`, `tariq_elderly_urdu_1-t8`, `tariq_elderly_urdu_1-t11`, `tariq_elderly_urdu_4-t1`
- `skip`: `ayesha_returning_2-t3`, `danish_precise_3-t2`, `imran_impatient_2-t3`, `imran_impatient_4-t4`, `zainab_changer_4-t7`
- `fix`: `ali_student_4-t2`, `bilal_urdu_3-t2`, `bilal_urdu_4-t5`, `hira_rambler_1-t2`, `hira_rambler_2-t1`, `imran_impatient_4-t1`, `mehwish_parent_2-t1`, `zainab_changer_3-t1`, `zainab_changer_3-t7`
- `test_only`, turns outside the review file (not in the counts): `bilal_urdu_1-t1`, `kiran_urdu_typos_2-t1`, `tariq_elderly_urdu_1-t5`, `tariq_elderly_urdu_1-t6`, `tariq_elderly_urdu_1-t9`, `tariq_elderly_urdu_1-t12`, `tariq_elderly_urdu_1-t13`

The verdicts are rule-based, from the explicit written criteria above. There was no manual spot-check.
