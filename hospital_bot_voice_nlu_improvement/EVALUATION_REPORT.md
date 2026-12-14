# Evaluation report: continuous NLU improvement of the hospital chatbot

Safoora Ishtiaq — RASA internship, final task — December 2026

This report describes how the language understanding (NLU) of the hospital
chatbot was measured and improved in repeated rounds, what helped, what did not,
and what is still open.

**How to read the numbers.** Every number comes from a file in `results/`; the
file is named next to each table. Scores are shown with 3 decimals (the files keep
the full values). Counts are exact. The test sets are small, so a difference of 1
to 3 sentences is not meaningful.

**No real users took part.** All usage and feedback data comes from *simulated
users*: invented personas played by a script. Nothing in this report is a user
study.

## Summary

- **NLU, cross-validation macro F1: 0.648 → 0.770** from round 0 to round 3 (0.783 at
  round 2; the round 3 intent scores are identical with the round 2 config, so the
  small drop comes from the data, see section 6).
- **Spoken input, readable transcripts: macro F1 0.731 → 0.956.**
- **Whole bot with simulated users, goal reached:** typed **0.377 → 0.868**
  (held-out conversations only: 0.727 → 0.818); spoken **0.071 → 0.500** (held-out
  only: 0.077 → 0.308). The held-out numbers are the fairer ones (section 8).
- **Key finding:** with this amount of data, better training data mattered far more
  than pipeline tuning. No pipeline change improved intent recognition (section 6).
- **Safety:** messages with a serious symptom from a fixed phrase list (chest pain,
  shortness of breath, fainting, severe bleeding, stroke signs; English and Roman
  Urdu) now always get the urgent reply, and it replaces the normal reply (KI-2,
  KI-11; section 10).
- **Main limitations:** all users are simulated, not real; and the speech model
  Whisper `base.en` cannot transcribe spoken Roman Urdu (section 11).

## Contents

- [Summary](#summary)
1. [Objective](#1-objective)
2. [Method](#2-method)
3. [Data sources](#3-data-sources)
4. [Results, rounds 0 to 3](#4-results-rounds-0-to-3)
5. [Confusion matrices, before and after](#5-confusion-matrices-before-and-after)
6. [What each round did](#6-what-each-round-did)
7. [Round 3 protocol](#7-round-3-protocol)
8. [Whole-bot results (simulated users)](#8-whole-bot-results-simulated-users)
9. [Voice findings](#9-voice-findings)
10. [Safety](#10-safety)
11. [Open issues, limitations and next steps](#11-open-issues-limitations-and-next-steps)
12. [Deployment model](#12-deployment-model)
13. [How to reproduce everything (Windows)](#13-how-to-reproduce-everything-windows)

## 1. Objective

The task statement:

> Continuously evaluate and improve the NLU model. Collect user feedback and
> iterate on intent recognition and entity extraction. Utilize machine learning
> techniques for model enhancement.

The starting point is the voice version of the hospital bot (Rasa Open Source
3.6, typed and spoken input through Telegram, a web widget and Alexa). Only free,
open-source, offline tools were used.

## 2. Method

### The loop

Each round follows the same loop. The bot is measured, conversations and feedback
are collected, the messages are reviewed into labelled examples, the model is
retrained, and the same measurements are repeated.

```mermaid
flowchart LR
    A[Measure<br/>CV + held-out test sets] --> B[Collect feedback<br/>simulated users, thumbs up/down]
    B --> C[Review<br/>rule-based labels]
    C --> D[Retrain<br/>data fixes or pipeline change]
    D --> E[Re-measure<br/>same sets, same seed]
    E --> A
```

### Fixed rules for every round

- **Fixed held-out test set.** `eval/test_nlu.yml` (63 sentences) was split off the
  original data once, with a fixed seed, and removed from the training data. It is
  never trained on. It changes only for approved intent merges, which are logged in
  `eval/CHANGELOG.md`.
- **More held-out sets** from the simulated users (made in round 1): typed
  (`eval/sim_test.yml`, 33 sentences) and spoken (`eval/voice_test.yml`, 54
  sentences, of which 25 are readable transcripts).
- **Cross-validation (CV) is the main measurement.** The training data is cut into
  5 parts; the model is trained 5 times and each part is tested once by a model that
  did not see it. This tests every training sentence, so it uses far more sentences
  than the small test sets.
- **Macro F1 is the headline score.** It is the average F1 of all intents, each
  intent counting the same, so weak small intents are not hidden behind big ones.
  Accuracy, entity F1 and the fallback rate are reported next to it.
- **Same seed.** `random_seed: 42` in the pipeline and seeded CV folds, so a round
  can be reproduced exactly.
- **Fallback rate** is the share of sentences the live bot would answer with "I
  didn't quite catch that". Rasa's own reports hide this, so the evaluation script
  records it.

## 3. Data sources

| Source | What it is | Where |
|---|---|---|
| Original data | The hand-written training examples of the voice bot | `data/nlu.yml`, test part in `eval/test_nlu.yml` |
| Simulated users | 20 invented personas (English, Roman Urdu, code-switching, typos, elderly, impatient, confused, off-topic) and 81 scripted conversations. Every user turn has a written ground-truth intent and entities. A script plays them against the running bot, presses 👍/👎 automatically (👍 only when the answer matches the goal) and types a comment after 👎. 28 of the 81 conversations are spoken: text-to-speech (Piper) turns each message into audio, and speech recognition (faster-whisper `base.en`) turns it back into text. | `sim/`, `scripts/simulate_users.py`, `results/simulation/` |
| Label review | The simulated turns were reviewed with written, rule-based criteria. There was **no manual spot-check** of the verdicts. | `results/round_1/review_summary.md` |
| Simulated training data | Reviewed turns from 57 of the 81 conversations | `data/nlu_simulated.yml` |
| Simulated test data | Turns from the other 24 conversations, never trained on | `eval/sim_test.yml`, `eval/voice_test.yml` |
| Augmented examples | Examples written by hand in round 2, kept in their own file so their effect can be traced | `data/nlu_augmented.yml` |
| Doctor names | Lookup table and synonyms generated from the bot's doctor list | `data/nlu_doctors.yml`, `scripts/make_doctor_data.py` |

**No study with real users was run.** The bot can collect real feedback (a SQL
tracker store and 👍/👎 buttons, see the README), but no real-user data was
collected or used in this project.

## 4. Results, rounds 0 to 3

Source: `results/round_3/comparison.json` (summary: `results/round_3/SUMMARY.md`).
Each cell is round 0 → 1 → 2 → 3.

| Set | Sentences | Macro F1 | Intent accuracy | Entity F1 | Fallback rate |
|---|---:|---:|---:|---:|---:|
| CV (5-fold on `data/`) | 245 → 425 → 663 → 671 | **0.648 → 0.743 → 0.783 → 0.770** | 0.731 → 0.781 → 0.795 → 0.788 | 0.763 → 0.845 → 0.848 → 0.896 | 0.163 → 0.082 → 0.051 → 0.100 |
| Test set (`eval/test_nlu.yml`) | 63 | **0.640 → 0.727 → 0.768 → 0.800** | 0.762 → 0.794 → 0.825 → 0.857 | 0.806 → 0.806 → 0.870 → 0.959 | 0.079 → 0.048 → 0.016 → 0.095 |
| Simulated users, typed (`eval/sim_test.yml`) | 33 | **0.578 → 0.709 → 0.830 → 0.837** | 0.667 → 0.758 → 0.818 → 0.818 | 0.769 → 0.833 → 0.824 → 0.800 | 0.152 → 0.030 → 0.061 → 0.182 |
| Simulated users, voice (`eval/voice_test.yml`) | 54 | **0.527 → 0.569 → 0.632 → 0.720** | 0.593 → 0.630 → 0.685 → 0.722 | 0.377 → 0.667 → 0.696 → 0.754 | 0.148 → 0.093 → 0.056 → 0.185 |
| Voice, readable transcripts only | 25 | **0.731 → 0.828 → 0.956 → 0.956** | 0.800 → 0.880 → 0.960 → 0.960 | 0.588 → 0.766 → 0.792 → 0.857 | 0.040 → 0.000 → 0.000 → 0.000 |

How to read this table:

- **Rounds 0 and 1 were rescored with the round 2 labels.** In round 2 the owner
  approved two label changes (`ask_available_doctors` merged into `find_doctor`; a
  bare "cancel" means `cancel_appointment`), listed in `eval/CHANGELOG.md`. Scoring
  old rounds with old labels and new rounds with new labels would compare different
  questions, so the old predictions were mapped to the new labels. That is why
  round 0 and round 1 numbers here differ a little from their own summaries.
- **CV uses different sentences in each round**, because the training data grew.
  On the same 241 original sentences that every round tested, CV accuracy went
  0.726 → 0.817 → 0.855 → 0.859.
- **The simulated test sets did not exist in round 0.** The round 0 model was
  trained again from its commit and scored on them afterwards.
- **Entity F1 of round 3** counts all entity extractors together, because that is
  what the bot receives.
- **The higher fallback rate in round 3 is a choice**, not a regression: see the
  threshold trade-off in section 6.

## 5. Confusion matrices, before and after

Cross-validation, intent level. Each row is the true intent, each column the
predicted one; numbers off the diagonal are mistakes. Rasa scores the guess
underneath a fallback here.

**Round 0** (245 sentences; still has the old intent `ask_available_doctors`):

![Round 0 intent confusion matrix](results/round_0/cv/intent_confusion_matrix.png)

**Round 3** (671 sentences, merged labels):

![Round 3 intent confusion matrix](results/round_3/cv/intent_confusion_matrix.png)

In round 0 `out_of_scope` was never recognised (CV F1 0.000), and the short social
intents (`greet`, `goodbye`, `thank_you`, `confirm`) were mixed up with each other.
In round 3 `out_of_scope` reaches 0.500, `thank_you` 0.723 and `goodbye` 0.657
(source: `results/round_3/SUMMARY.md`). The remaining mix-ups are mostly
`out_of_scope` taken for `ask_bot_capabilities`, and `confirm` / `goodbye` taken for
`thank_you`.

## 6. What each round did

### Round 0: baseline

The voice bot as shipped, with only `random_seed: 42` added. CV macro F1 0.648.
Weakest: `out_of_scope` (0.000), `thank_you` (0.222), `goodbye` (0.333), the
`symptom` entity (0.406). Details: `results/round_0/SUMMARY.md`.

### Round 1: simulated-user data

176 reviewed sentences from simulated users were added (`data/nlu_simulated.yml`);
the pipeline did not change. CV macro F1 0.648 → 0.743, and the fallback rate
halved (0.163 → 0.082). `thank_you`, `goodbye`, `check_appointment` and
`select_doctor` gained most. Some things got worse: the specialty entity (the new
data has "heart doctor", so "heart palpitations" was now tagged as a specialty) and
`deny` (only 1 new example). Details: `results/round_1/SUMMARY.md`.

### Round 2: training-data fixes

Duplicates removed; `specialty` used everywhere; "Dr. Nida" kept as one entity;
doctor lookup table and synonyms; dates, times and Roman Urdu days labelled; a
symptom lookup table and examples where over-tagged words are not symptoms;
patterns for appointment and patient IDs; more examples for weak intents (every
intent has at least 20); the approved intent merge. All new hand-written examples
are in `data/nlu_augmented.yml` (242 sentences, from `results/round_2/SUMMARY.md`).
CV macro F1 0.743 → 0.783; readable voice 0.828 → 0.956. Testing found that "hmm"
was taken as "yes", which could book an appointment by accident; filler sounds are
now `out_of_scope`. Details: `results/round_2/SUMMARY.md`.

### Round 3: pipeline experiments

Seven pipeline configs were compared on the same training data
(`results/experiments/SUMMARY.md`):

| Config | One change from the control | Result |
|---|---|---|
| A_control | (round 2 config) | reference |
| A0_round1_config | the config before round 2 | shows that round 2's gain came from the data |
| B_no_char_ngrams | no character n-grams | **worse**: voice macro F1 0.720 → 0.498. Character n-grams help with misheard and misspelt words. |
| C_epochs200 | 200 instead of 100 training epochs | **no gain**: more errors on all three held-out sets, longer training |
| D_constrain | `constrain_similarities: true` | no clear change (a few sentences either way) |
| E_regex_extractor | regex entity extractor for IDs | no change at all |
| F_symptom_lookup_extractor | extra extractor that finds symptoms from the lookup table | **chosen**: same intents, better symptoms (CV symptom F1 0.753 → 0.849) |

Two settings changed in the end: the symptom lookup extractor and the fallback
threshold (0.4 → 0.6).

### Key finding: data mattered more than pipeline tuning

Round 3 separated the two effects. The control config is the round 2 config
trained on the round 3 data. Each cell is round 2 → control (data only) → round 3
(data + config); source `results/round_3/SUMMARY.md`:

| Set | Macro F1 | Entity F1 |
|---|---:|---:|
| CV | 0.783 → 0.770 → 0.770 | 0.848 → 0.870 → 0.896 |
| Test set | 0.768 → 0.800 → 0.800 | 0.870 → 0.899 → 0.959 |
| Simulated, voice | 0.632 → 0.720 → 0.720 | 0.696 → 0.754 → 0.754 |

Intent scores are identical for the control and round 3: no config change improved
intent recognition. The same holds one step back: on the test set, macro F1 was
0.727 in round 1, 0.791 with the round 2 data and the old config, and 0.800 with
both, so nearly all of round 2's gain came from the data. With 671 training
sentences, better data helped far more than pipeline tuning.

### Two cautions

- **The symptom gain is likely too optimistic.** The symptom lookup table contains
  the bot's own symptom list, and some of those symptoms also occur in the test and
  CV sentences. On the simulated sets the new extractor changed nothing. The number
  of sentences with a word wrongly marked as a symptom did not go down (34 in CV for
  both A and F).
- **The fallback threshold is a trade-off.** Raising it from 0.4 to 0.6 makes the
  bot ask again more often instead of acting on an unsure guess. In CV (671
  sentences), "wrong but confident" answers fall from 119 to 88, while correct
  answers sent to fallback rise from 4 to 13; on voice it costs 3 correct answers,
  none of them in readable transcripts (`results/experiments/threshold_sweep.json`).
  A wrong action (for example a wrong booking) was judged worse than one more
  question. The threshold was chosen on the same sentences that are reported, so
  expect a little less in real use.

## 7. Round 3 protocol

The planned protocol (CV for every config, plus Rasa's comparison mode) would have
taken far too long on the project laptop (2 CPU cores, no graphics card). So:

1. **Screening:** every config was trained once (seed 42) and tested on the held-out
   sets only (test, simulated typed, simulated voice). No CV.
2. **CV only for the top 2**, chosen by macro F1 on the test and typed sets together,
   with voice macro F1 as tie-break. Because the held-out sets were used for this
   choice, they are no longer fully independent of it.
3. **Threshold sweep** on the winner's saved predictions, without retraining.

**Skipped, future work:** the LaBSE language-model featurizer (multilingual
sentence embeddings, which could help Roman Urdu) and Rasa's comparison mode (`--runs
3 --percentages 0 25 50 75`, learning curves). Both are too slow on this 2-core CPU.

## 8. Whole-bot results (simulated users)

The same 81 simulated-user conversations (same seed, 28 spoken) were played
against the bot twice: before any change (`results/simulation/round_0_model/`) and
at the end (`results/simulation/final_model/`). Between the two runs, two kinds of
change happened:

- **NLU rounds 1 to 3:** what the bot *understands*.
- **Bot fixes** (`docs/KNOWN_ISSUES.md`): what the bot *does* with it. KI-2 (urgent
  triage), KI-11 (urgent reply replaces the normal reply), KI-1 (never book a doctor
  who does not exist; accept a named doctor from any specialty), KI-9 (read back and
  disambiguate misheard doctor names in voice), KI-5 (read back spoken patient
  names), KI-10 (spoken dates and times).

Source: `results/simulation/final_model/comparison.json` and `SUMMARY.md` there.
"Text" and "voice" are typed and spoken conversations (goals, bookings) or messages
(intents, fallback).

| Measure | Text: round 0 → final | Voice: round 0 → final | Main cause |
|---|---:|---:|---|
| Goal reached (conversations) | 20 / 53 (0.377) → 46 / 53 (0.868) | 2 / 28 (0.071) → 14 / 28 (0.500) | mostly NLU rounds |
| Intent accuracy | 0.682 → 0.955 | 0.580 → 0.802 | NLU rounds |
| Fallback rate | 0.152 → 0.017 | 0.170 → 0.076 | NLU rounds |
| Conversations with a fallback loop (2+ fallbacks in a row) | 5 → 1 | 5 → 1 | NLU rounds |
| … of them failed | 5 → 1 | 5 → 1 | NLU rounds |
| Bookings with a doctor who does not exist | 0 → 0 | 0 → 0 | – |
| Bookings with the wrong doctor | 7 → 2 | 2 → 2 | both |
| Bookings under the wrong name | 2 → 2 | 4 → 7 | speech recognition |
| Serious-symptom messages answered with the urgent reply only | 0 of 2 → 1 of 1 | 0 of 1 → 0 of 1 | bot fixes KI-2, KI-11 |

**Which change came from where.** The bot fixes did not touch the NLU training
data or `config.yml`, so intent accuracy, the fallback rate and the fallback loops
come from the NLU rounds. For every conversation that changed outcome, the
comparison script lists the bot-fix behaviours that actually happened in it. Of
the 38 conversations that now reach their goal (26 text, 12 voice; none got
worse), **33 had no bot fix acting: the NLU rounds made the difference.** In 5 a
fix acted as well: KI-1 in 3 (a named doctor outside the recommended specialty is
now accepted instead of refused), KI-2/KI-11 in 1, KI-9 in 1.

**Held out.** 57 of the 81 conversations became training data in round 1, so the
final NLU has seen their sentences and the numbers above are too optimistic. On
the 24 conversations that were never trained on, the gains are smaller:

| Held-out conversations only | Text: round 0 → final | Voice: round 0 → final |
|---|---:|---:|
| Goal reached | 8 / 11 (0.727) → 9 / 11 (0.818) | 1 / 13 (0.077) → 4 / 13 (0.308) |
| Intent accuracy | 0.692 → 0.821 | 0.552 → 0.703 |
| Fallback rate | 0.128 → 0.051 | 0.172 → 0.122 |

**Wrong bookings, in detail.**

- **Wrong doctor, text (7 → 2):** in round 0 most went to Dr. Hassan after a
  symptom was sent to the wrong specialty (NLU) or a named doctor was refused (bot
  logic). The two left are KI-4 (wrong specialty for a symptom, still open).
- **Wrong doctor, voice (2 → 2):** in both final cases the simulated user itself
  picked Dr. Hassan from a list. In one, the KI-9 question ("Did you mean Dr. Sara
  or Dr. Zara?") worked; in the other, the named doctor was ignored because the
  greeting "Good afternoon" was also tagged as a time (new open issue KI-12).
- **Wrong name, voice (4 → 7):** speech recognition still mishears names, and the
  simulated user always answers the KI-5 read-back with "yes", so the simulation
  cannot show the read-back catching a wrong name. More voice bookings now reach
  the name question (4 → 7 bookings).
- **Non-existent doctor (0 → 0):** this did not happen in either run, so the run
  cannot show the KI-1 guard. In one conversation "Dr. Kamran" was heard as
  "Dr. Kiran"; the bot now answers 'I don't have a doctor named "Kiran" ... Did you
  mean Dr. Kamran (Orthopedic)?' and books Dr. Kamran.

**A bug found by the simulation.** The first final run
(`results/simulation/final_model_run1/`) showed that the new KI-5 read-back stored
yes-answers with extra words as the patient name ("Why, yes, obviously") in 4 voice
bookings. It was fixed, and the whole simulation was run again; the table above is
the second run. This is the loop of section 2 working as intended: measure, find,
fix, re-measure.

**Urgent triage.** The typed Roman Urdu chest-pain message is now answered with the
urgent reply and nothing else. The one spoken serious-symptom message (high blood
pressure in Roman Urdu) is still not recognised: its transcript is garbled (KI-8)
and "high blood pressure" is not on the bot's urgent phrase list. No urgent reply
was sent to a message without a serious symptom.

## 9. Voice findings

- **Readable vs garbled transcripts.** Of the 54 spoken test sentences, 29 are
  flagged `asr_garbled`: the transcript is unreadable or has a misheard doctor's
  name. On the 25 readable ones, round 3 reaches macro F1 0.956; on all 54 it is
  0.720 (`results/round_3/SUMMARY.md`). In round 1, 17 of the 29 garbled sentences
  were wrong both before and after adding data (`results/round_1/SUMMARY.md`): when
  the meaning is lost in speech recognition, more NLU data cannot bring it back.
- **Roman Urdu is not transcribed.** The speech service uses Whisper `base.en`, an
  English-only model. Spoken Roman Urdu becomes English-looking nonsense ("meri
  appointment khatam kar dein" → "Mary appointment, Katam Kar-Dain"). At least 24
  spoken turns in the round 0 simulation were affected (KI-8 in
  `docs/KNOWN_ISSUES.md`). The multilingual Whisper models can transcribe it, but
  they are too heavy for this 2-core CPU. Not fixed; future work.
- **Misheard doctor names.** "Dr. Zara" was transcribed as "Dr. Sara" (also a real
  doctor, different specialty), and "Kamran" as "Karen" (KI-9, 6 times in round 0).
  Fix: in voice conversations the bot now reads the doctor and specialty back before
  booking ("Shall I go ahead and confirm this appointment with Dr. Zara?"), and when
  a heard name sounds like two of our doctors it asks which one, with buttons and
  numbers ("1 for Dr. Sara, 2 for Dr. Zara"), because saying the name again would
  likely be misheard again. An unknown name that sounds like one of ours gets "Did you
  mean Dr. Kamran (Orthopedic)?".
- **Misheard patient names** ("Hira Shah" → "Here are Shaw", KI-5): a spoken name is
  now read back ("I heard your name as ...") and the user can say yes or type the
  name. This mitigates the problem; speech recognition still mishears names.
- **Spoken dates and times** ("14 slash 0 1 slash 2027", "1030", "15 0 0") are now
  rewritten into the form the bot accepts (KI-10). The final simulation did not
  reach the date or time question in a spoken conversation, so this fix is checked
  by unit tests only. Speech recognition also writes some dates with dashes
  ("0-3-0-2-2-2027"), which the fix does not handle.

## 10. Safety

- **KI-2, urgent triage.** In round 0, chest pain described in Roman Urdu ("chest
  mein pain hota hai ...") was answered with "Your symptoms sound mild. Rest ...".
  Now a fixed list of serious-symptom phrases (chest pain, shortness of breath,
  fainting, severe bleeding, stroke signs; English and Roman Urdu) is checked on the
  whole message before anything else, and always gets the urgent reply (go to the
  emergency room or call 1122), even when the NLU misreads the message or a form is
  open. **Negation is ignored on purpose:** "I don't have chest pain" also gets the
  urgent reply. An unneeded warning is better than a missed emergency. Limit: a
  serious symptom in other words, or misheard by speech recognition, is not caught.
- **KI-11, the urgent reply replaces the normal reply.** After the KI-2 fix the
  urgent reply could appear next to a doctor list or "Take care". Now it is the only
  reply in that turn, and an open form is stopped.

## 11. Open issues, limitations and next steps

### Known issues still open (`docs/KNOWN_ISSUES.md`)

| ID | Issue | Severity | Status |
|---|---|---|---|
| KI-4 | Symptom sent to the wrong specialty (for example palpitations to a General Physician) | medium | open |
| KI-5 | Spoken name transcribed wrongly | medium | mitigated (read-back) |
| KI-6 | Whole sentence stored as the patient name ("put it under my name, Mehwish Raza") | medium | open |
| KI-7 | Choice by position ("the frist one") not understood | low | open |
| KI-8 | Spoken Roman Urdu is not transcribed | medium | open, future work |
| KI-12 | Booking request with a doctor and a time ("Good afternoon, book me in with Dr. Sara") ignores the doctor; found in the final simulation | medium | open |

Fixed: KI-1, KI-2, KI-9, KI-10, KI-11 (bot fixes). KI-3 no longer happens (NLU
rounds).

### Limitations

- **Small data.** 671 training sentences in round 3 (CV size in `results/round_3/comparison.json`).
- **Small test sets.** 63, 33 and 54 sentences; most intents have 1 to 3 test
  sentences, so 1 to 3 sentences can move a score a lot.
- **Simulated, not real users.** The personas and scenarios were written by the
  project, not by patients. Real users would probably score lower. Most simulated
  test sentences come from the same personas as the simulated training sentences.
- **Augmented data** was written by hand for the weak spots that were found, so it
  may fit the test sets' style better than real messages would.
- **Rule-based review** of the simulated turns, without a manual spot-check of the
  verdicts.
- **Choices made on reported sets.** The round 3 top 2 and the fallback threshold
  were picked using the held-out sets, so those sets are not fully independent of
  the final choice.

### Next steps

1. **Real-user pilot** with informed consent and anonymised logs: collect real
   messages and 👍/👎 through the existing tracker store and buttons, review them,
   and run the same loop.
2. **Multilingual speech recognition** (a multilingual Whisper model, or a model
   trained for Urdu speech) on hardware with more CPU cores or a GPU.
3. **LaBSE featurizer and Rasa's comparison mode** on better hardware.
4. Fix the open issues KI-4, KI-6, KI-7 and KI-12, and add high blood pressure to the urgent
   phrase list after a medical review.

## 12. Deployment model

After all evaluation, a **deployment model** was trained with the final
`config.yml` on all available NLU data: `data/` plus `eval/test_nlu.yml`,
`eval/sim_test.yml` and the readable part of `eval/voice_test.yml` (the
`asr_garbled` transcripts are left out: their meaning is lost, so they would only
teach noise). The exact counts are in `results/deployment/training_data.json`:

| File | Examples |
|---|---:|
| `data/nlu.yml` | 245 |
| `data/nlu_augmented.yml` | 250 |
| `data/nlu_simulated.yml` | 176 |
| `eval/test_nlu.yml` | 63 |
| `eval/sim_test.yml` | 33 |
| `eval/voice_test.yml`, readable part | 25 (29 `asr_garbled` left out) |
| **Total** | **792** |

`data/nlu_augmented.yml` has 250 examples, not the 242 of round 2: the KI-2 fix added
8 Roman Urdu chest-pain examples (see `results/round_3/SUMMARY.md`).

**All scores in this report come from evaluation done before this step**, on models
that never saw the `eval/` sets. The deployment model was retrained on more data
afterwards and **has no held-out score of its own**: every set that could have
measured it is now part of its training data. It is saved to `models/` (not
committed) and is made with `scripts/train_deployment_model.py`.

## 13. How to reproduce everything (Windows)

Run from the project folder `hospital_bot_voice_nlu_improvement` in PowerShell.
Always call the venv's `python.exe` directly (the copied venvs' `.exe` launchers and
`activate` scripts point to another folder; see `docs/RUNNING.md`).

```powershell
cd hospital_bot_voice_nlu_improvement

# Checks
rasa_env\Scripts\python.exe -m rasa data validate
rasa_env\Scripts\python.exe -m pytest tests -q
speech_env\Scripts\python.exe -m pytest speech_service/tests -q

# NLU rounds: train, test on the held-out sets, 5-fold CV -> results\<round>\
# (each round's data is in git history: check out the round's commit first;
#  existing results are only overwritten with --force)
rasa_env\Scripts\python.exe scripts\evaluate.py round_3
# score an old round on test sets that were added later
rasa_env\Scripts\python.exe scripts\evaluate.py round_0 --add-sets-from 1649dde
# all rounds with the current labels -> results\round_3\comparison.json
rasa_env\Scripts\python.exe scripts\compare_rounds.py round_0 round_1 round_2 round_3

# Simulated turns -> rule-based review -> training and test data (round 1)
rasa_env\Scripts\python.exe scripts\export_for_review.py
rasa_env\Scripts\python.exe scripts\fill_review.py
rasa_env\Scripts\python.exe scripts\import_reviewed.py

# Round 3 pipeline experiments
rasa_env\Scripts\python.exe scripts\run_experiments.py screen
rasa_env\Scripts\python.exe scripts\run_experiments.py cv A_control F_symptom_lookup_extractor
rasa_env\Scripts\python.exe scripts\compare_experiments.py --sweep F_symptom_lookup_extractor

# Train the bot model (NLU + dialogue) used for the simulation
rasa_env\Scripts\python.exe -m rasa train
```

Simulated users, four windows (separate ports, a fresh mock-API database, its own
tracker store `rasa_tracker_sim.db`):

```powershell
# 1. Mock API on 8001 with a brand-new database
$env:HOSPITAL_DB_PATH = "$env:TEMP\sim_hospital_$(Get-Date -Format yyyyMMddHHmmss).db"; $env:MOCK_API_PORT = "8001"
rasa_env\Scripts\python.exe mock_api/server.py
# 2. Action server on 5056
$env:HOSPITAL_API_BASE_URL = "http://localhost:8001"
rasa_env\Scripts\python.exe -m rasa run actions --port 5056
# 3. Speech service on 5070
speech_env\Scripts\python.exe speech_service/server.py
# 4. Rasa on 5009
rasa_env\Scripts\python.exe -m rasa run --enable-api --port 5009 --credentials sim/credentials_sim.yml --endpoints sim/endpoints_sim.yml --model models\<model>.tar.gz
```

Then:

```powershell
rasa_env\Scripts\python.exe scripts\simulate_users.py --check
rasa_env\Scripts\python.exe scripts\simulate_users.py --results-dir results\simulation\final_model
rasa_env\Scripts\python.exe scripts\compare_simulation_runs.py results\simulation\round_0_model results\simulation\final_model
```

Deployment model (section 12):

```powershell
rasa_env\Scripts\python.exe scripts\train_deployment_model.py
```
