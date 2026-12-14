# Round 1 – simulated-user data added

**What changed:** 176 training sentences from simulated users were added
(`data/nlu_simulated.yml`). The pipeline (`config.yml`) and the original
sentences (`data/nlu.yml`) are the same as in round 0.

**Result:** intent recognition is better on every set, and the bot falls back less often.
The gains on the test sets are small in number of sentences, and the symptom
and specialty entities still need work.

- Made with `rasa_env\Scripts\python.exe scripts\evaluate.py round_1`
- Numbers come from [`metrics.json`](metrics.json) and
  [`../round_0/metrics.json`](../round_0/metrics.json), shown with 3 decimals.
  Counts are exact.
- The labels were checked with written rules, without a manual spot-check:
  [`review_summary.md`](review_summary.md).

## Round 0 vs. round 1

Each cell is round 0 → round 1.

| Set | Examples | Intent accuracy | Macro F1 | Entity F1 | Fallback rate |
|---|---:|---:|---:|---:|---:|
| CV (5-fold on `data/`) | 245 → 425 | 0.710 → 0.772 | 0.630 → 0.733 | 0.763 → 0.845 | 0.163 → 0.082 |
| Test set (`eval/test_nlu.yml`) | 63 | 0.714 → 0.746 | 0.598 → 0.658 | 0.806 → 0.806 | 0.079 → 0.048 |
| Simulated users, typed (`eval/sim_test.yml`) | 33 | 0.667 → 0.758 | 0.597 → 0.721 | 0.769 → 0.833 | 0.152 → 0.030 |
| Simulated users, voice (`eval/voice_test.yml`) | 54 | 0.593 → 0.630 | 0.527 → 0.569 | 0.377 → 0.667 | 0.148 → 0.093 |
| Voice without the unreadable transcripts | 25 | 0.800 → 0.880 | 0.731 → 0.828 | 0.588 → 0.766 | 0.040 → 0.000 |

How the comparison was made fair:

- **CV:** the two CV numbers are measured on different sentences, because
  round 1 also tests the new ones. On the 245 original sentences that both
  rounds tested, errors fell from 71 to 48 (accuracy 0.710 → 0.804).
- **New test sets:** round 0 did not have them, so the round 0 model was
  trained again from commit `1649dde` and tested on them. It gave exactly its
  saved test-set result again.

## What improved

- **thank_you, goodbye, check_appointment, select_doctor** improved most in
  CV: 0.222 → 0.852, 0.333 → 0.739, 0.737 → 0.909 and 0.593 → 0.812 (F1). They
  had few examples in round 0 and got many new ones.
- **Less fallback:** the live bot would give up on fewer sentences, on every set.
- **Voice entities:** appointment IDs as speech recognition writes them
  ("APT 1") are now found; none were found in round 0 (F1 0.000 → 0.833).

## What got worse, and why

- **Specialty entity** (CV 0.900 → 0.808, test set 1.000 → 0.571). The new
  data has "heart doctor" and "bone doctor" as specialties. Now the model also marks
  *heart* in "heart palpitations" and *bone* in "broken bone" as a specialty,
  although they are part of a symptom.
- **ask_available_slots** (CV 0.769 → 0.500). It has few examples, and many new
  `select_doctor` sentences also contain a doctor's name, so "show me
  Dr. Hassan's availability" is now taken for choosing a doctor.
- **deny** (CV 0.720 → 0.593). It got only 1 new example while the other
  intents grew. "no cancel that" is now taken for `cancel_appointment`, and
  "hold on" for `ask_available_doctors`.
- **describe_symptoms** (CV 0.865 → 0.792). The original sentences did not get
  worse. The new ones are harder: long, with typos, or in Roman Urdu.
- **ask_available_doctors** (test set 0.500 → 0.000, only 2 sentences). It still
  overlaps with `find_doctor`.
- **Test set:** 5 sentences were fixed and 3 new ones went wrong. Two of the 3
  ("howdy", "I want to visit the hospital") are now taken for `out_of_scope`.

## What did not change

Unreadable voice transcripts: 17 of 29 are wrong in both rounds. More training
data cannot fix this, because the meaning is lost before the NLU model sees
the text (KI-8 and KI-9 in [`docs/KNOWN_ISSUES.md`](../../docs/KNOWN_ISSUES.md)).

## Intents still under 15 training examples

| Intent | Examples |
|---|---:|
| ask_available_doctors | 9 |
| bot_challenge | 9 |
| ask_available_slots | 13 |
| ask_bot_capabilities | 14 |
| out_of_scope | 14 |

## Limits of these numbers

- The test sets are small, so a few sentences move a score a lot. On the typed
  simulated set the gain is 3 sentences (11 → 8 errors), on voice 2 (22 → 20).
- The simulated test sentences come from other conversations than the training
  ones, but mostly from the same personas (13 of the 14 in the test set). Real
  users would probably score lower.
- All conversations with unreadable transcripts are on the test side, so the
  voice set is harder than an average simulated voice conversation.
