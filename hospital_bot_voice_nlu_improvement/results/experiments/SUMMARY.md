# Round 3 – pipeline experiments

**Result:** the winner is `F_symptom_lookup_extractor`: the current pipeline plus an extractor
that also finds symptoms in the symptom lookup table. No config improved intent recognition
over the control. The gain is in the symptom entity.

All configs use the same training data and differ from the control in one change.
Numbers come from [`comparison.json`](comparison.json) and
[`threshold_sweep.json`](threshold_sweep.json), shown with 3 decimals; counts are exact.

## Protocol

The original plan (cross-validation for every config, plus Rasa's comparison mode) would
have taken far too long on the project's laptop (2 CPU cores, no graphics card). So:

1. **Screening.** Each config is trained once (seed 42) and tested on the held-out sets:
   the test set (63 sentences), simulated users typed (33) and voice (54). 25 of the voice
   sentences are readable; the others are unreadable or have a misheard doctor's name. No
   cross-validation.
2. **Top 2 get 5-fold cross-validation.** They are picked by macro F1 on the test and typed
   sets together, with voice macro F1 as tie-break. The two held-out sets are then no
   longer independent of the choice.
3. **Threshold sweep** from the winner's saved predictions, without retraining.

**Read the small sets carefully:** a difference of 1–3 sentences is not meaningful.
Cross-validation macro F1 is the main criterion, but it exists only for the top 2.

**Not run (future work):** Rasa's comparison mode (`--runs 3 --percentages 0 25 50 75`) and
the LaBSE language model featurizer (`G_labse`). Both were skipped because the hardware is
CPU-only with 2 cores. Before that decision, a dry run showed that Rasa 3.6.21 accepts
`transformers` 4.36.2.

## Comparison

Test + typed macro F1 covers both held-out text sets. The other columns show
test / typed simulated / voice.

| Config | Test + typed macro F1 | Voice macro F1 | Entity F1 | Sentences with a wrong symptom | Training time |
|---|---:|---:|---|---|---:|
| A_control | 0.787 | 0.720 | 0.899 / 0.800 / 0.754 | 1 / 2 / 3 | 368 s |
| A0_round1_config | 0.759 | 0.690 | 0.870 / 0.824 / 0.725 | 2 / 2 / 3 | 351 s |
| B_no_char_ngrams | 0.754 | 0.498 | 0.944 / 0.809 / 0.475 | 1 / 1 / 0 | 346 s |
| C_epochs200 | 0.751 | 0.656 | 0.870 / 0.808 / 0.703 | 2 / 2 / 3 | 647 s |
| D_constrain | 0.755 | 0.737 | 0.899 / 0.800 / 0.776 | 1 / 2 / 2 | 349 s |
| E_regex_extractor | 0.787 | 0.720 | 0.899 / 0.800 / 0.754 | 1 / 2 / 3 | 719 s |
| F_symptom_lookup_extractor **(chosen)** | 0.787 | 0.720 | 0.959 / 0.800 / 0.754 | 1 / 2 / 3 | 521 s |

A, E and F tie on intents because they use the same intent model. Entity F1 puts F first.
E scores the same as A everywhere, so A, the simpler config, took the second place.

Training times were measured on a laptop in use. E and F train the same model as A plus a
small extractor, so their longer times are noise.

## What each change did

- **A_control:** the round 2 config.
- **A0_round1_config** (config before round 2's two changes) shows how much of round 2 came
  from data. On the test set, macro F1 was 0.727 in round 1, 0.791 with the new data and
  the old config, and 0.800 with both. So nearly all of that gain came from the data. On the
  typed set the config seems to matter more (0.709 → 0.732 → 0.837), but that is a
  difference of 3 sentences.
- **B_no_char_ngrams: worse.** Without character n-grams, voice macro F1 fell from 0.720 to
  0.498 (15 → 24 errors of 54). They help with misheard and misspelt words. Keep them.
- **C_epochs200: no gain.** More errors on all three sets (9 → 11, 6 → 8, 15 → 18) and a longer
  training.
- **D_constrain: no clear change.** Slightly worse on text, slightly better on voice, all
  within a few sentences. Rasa 3.6.21 no longer accepts `model_confidence: linear_norm`,
  so only `constrain_similarities: true` was changed.
- **E_regex_extractor: no change.** Every score is the same as the control's, so the ID
  patterns add nothing on these sentences.
- **F_symptom_lookup_extractor: better symptoms.** It cannot remove a wrong symptom, only
  add a missing or complete one (for example "high blood pressure" instead of "pressure").
  Rasa's own extractor cannot use a single lookup table, so this one is a small subclass
  (`addons/symptom_lookup_extractor.py`). It helps on the test set and in cross-validation,
  but not on the simulated sentences.

## Symptom over-tagging

The number of sentences with a word wrongly marked as a symptom did **not** go down: 34 in
cross-validation for both A and F. In B, voice has 0 instead of 3, but
B is much worse overall. Counted as in round 2: sentences with an entity error that
contain a predicted symptom span which is not a true one.

## Cross-validation of the top 2

Intent results are the same for A and F by construction. The gain is the symptom entity.

| Config | Intent errors | Accuracy | Macro F1 | Entity F1 | symptom F1 | Sentences with a wrong symptom | Correct symptom stored | Fallback |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A_control | 142 | 0.788 | 0.770 | 0.870 | 0.753 | 34 | 631 | 0.040 |
| F_symptom_lookup_extractor | 142 | 0.788 | 0.770 | 0.896 | 0.849 | 34 | 648 | 0.040 |

"Correct symptom stored" counts sentences where the bot's symptom slot (it keeps the last
value) holds a true symptom, or stays empty when there is none, out of 671.

The gain is **likely too optimistic**: the lookup table contains symptoms that also occur in
the test sentences and in the cross-validation sentences. On the simulated sets F changed
nothing.

## Fallback threshold (F, saved predictions)

The bot asks the user to rephrase when its confidence is below the threshold.
"Wrong but confident" means it acts on a wrong intent. "Right but asked again" is a correct
answer that is lost.

| Set (sentences) | Threshold | Sent to fallback | Wrong but confident | Right but asked again |
|---|---:|---:|---:|---:|
| CV (671) | 0.3 | 21 (0.031) | 123 (0.183) | 2 |
| CV (671) | 0.4 | 27 (0.040) | 119 (0.177) | 4 |
| CV (671) | 0.5 | 40 (0.060) | 109 (0.162) | 7 |
| CV (671) | 0.6 | 67 (0.100) | 88 (0.131) | 13 |
| CV (671) | 0.7 | 87 (0.130) | 75 (0.112) | 20 |
| Test (63) | 0.3 | 2 (0.032) | 9 (0.143) | 2 |
| Test (63) | 0.4 | 3 (0.048) | 8 (0.127) | 2 |
| Test (63) | 0.5 | 3 (0.048) | 8 (0.127) | 2 |
| Test (63) | 0.6 | 6 (0.095) | 6 (0.095) | 3 |
| Test (63) | 0.7 | 7 (0.111) | 6 (0.095) | 4 |
| Simulated, typed (33) | 0.3 | 2 (0.061) | 5 (0.152) | 1 |
| Simulated, typed (33) | 0.4 | 2 (0.061) | 5 (0.152) | 1 |
| Simulated, typed (33) | 0.5 | 4 (0.121) | 3 (0.091) | 1 |
| Simulated, typed (33) | 0.6 | 6 (0.182) | 2 (0.061) | 2 |
| Simulated, typed (33) | 0.7 | 6 (0.182) | 2 (0.061) | 2 |
| Simulated, voice (54) | 0.3 | 4 (0.074) | 11 (0.204) | 0 |
| Simulated, voice (54) | 0.4 | 5 (0.093) | 10 (0.185) | 0 |
| Simulated, voice (54) | 0.5 | 7 (0.130) | 10 (0.185) | 2 |
| Simulated, voice (54) | 0.6 | 10 (0.185) | 8 (0.148) | 3 |
| Simulated, voice (54) | 0.7 | 11 (0.204) | 7 (0.130) | 3 |
| Voice, readable only (25) | 0.3 | 0 (0.000) | 1 (0.040) | 0 |
| Voice, readable only (25) | 0.4 | 0 (0.000) | 1 (0.040) | 0 |
| Voice, readable only (25) | 0.5 | 0 (0.000) | 1 (0.040) | 0 |
| Voice, readable only (25) | 0.6 | 0 (0.000) | 1 (0.040) | 0 |
| Voice, readable only (25) | 0.7 | 0 (0.000) | 1 (0.040) | 0 |

**Chosen: 0.6** (was 0.4). A wrong action is worse than one more question, and in
cross-validation wrong-but-confident sentences fall from 119 to 88 for 13 correct answers
sent to fallback (at 0.4: 4). On voice it costs 3 correct answers, none of them in readable
transcripts. The price is more fallback, which shows in the round 3 fallback rates. The
threshold was chosen from the same sentences that are reported, so expect a little less in
real use.

## Scores per held-out set

### Test set

| Config | Intent errors | Accuracy | Macro F1 | Entity F1 | symptom | specialty | doctor_name | Fallback |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A_control | 9 | 0.857 | 0.800 | 0.899 | 0.833 | 0.800 | 1.000 | 0.048 |
| A0_round1_config | 9 | 0.857 | 0.791 | 0.870 | 0.783 | 0.667 | 1.000 | 0.032 |
| B_no_char_ngrams | 9 | 0.857 | 0.813 | 0.944 | 0.923 | 0.800 | 1.000 | 0.000 |
| C_epochs200 | 11 | 0.825 | 0.760 | 0.870 | 0.783 | 0.667 | 1.000 | 0.000 |
| D_constrain | 10 | 0.841 | 0.779 | 0.899 | 0.833 | 0.800 | 1.000 | 0.032 |
| E_regex_extractor | 9 | 0.857 | 0.800 | 0.899 | 0.833 | 0.800 | 1.000 | 0.048 |
| F_symptom_lookup_extractor | 9 | 0.857 | 0.800 | 0.959 | 1.000 | 0.800 | 1.000 | 0.048 |

### Simulated users, typed

| Config | Intent errors | Accuracy | Macro F1 | Entity F1 | symptom | specialty | doctor_name | Fallback |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A_control | 6 | 0.818 | 0.837 | 0.800 | 0.200 | 1.000 | 1.000 | 0.061 |
| A0_round1_config | 9 | 0.727 | 0.732 | 0.824 | 0.364 | 1.000 | 1.000 | 0.030 |
| B_no_char_ngrams | 10 | 0.697 | 0.731 | 0.809 | 0.222 | 0.800 | 1.000 | 0.121 |
| C_epochs200 | 8 | 0.758 | 0.766 | 0.808 | 0.333 | 1.000 | 1.000 | 0.121 |
| D_constrain | 8 | 0.758 | 0.749 | 0.800 | 0.200 | 1.000 | 1.000 | 0.061 |
| E_regex_extractor | 6 | 0.818 | 0.837 | 0.800 | 0.200 | 1.000 | 1.000 | 0.061 |
| F_symptom_lookup_extractor | 6 | 0.818 | 0.837 | 0.800 | 0.200 | 1.000 | 1.000 | 0.061 |

### Simulated users, voice

| Config | Intent errors | Accuracy | Macro F1 | Entity F1 | symptom | specialty | doctor_name | Fallback |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A_control | 15 | 0.722 | 0.720 | 0.754 | 0.444 | 1.000 | 0.690 | 0.093 |
| A0_round1_config | 17 | 0.685 | 0.690 | 0.725 | 0.444 | 1.000 | 0.690 | 0.111 |
| B_no_char_ngrams | 24 | 0.556 | 0.498 | 0.475 | 0.333 | 1.000 | 0.323 | 0.037 |
| C_epochs200 | 18 | 0.667 | 0.656 | 0.703 | 0.364 | 1.000 | 0.690 | 0.074 |
| D_constrain | 15 | 0.722 | 0.737 | 0.776 | 0.667 | 1.000 | 0.690 | 0.093 |
| E_regex_extractor | 15 | 0.722 | 0.720 | 0.754 | 0.444 | 1.000 | 0.690 | 0.093 |
| F_symptom_lookup_extractor | 15 | 0.722 | 0.720 | 0.754 | 0.444 | 1.000 | 0.690 | 0.093 |

### Voice, readable transcripts only

| Config | Intent errors | Accuracy | Macro F1 | Entity F1 | symptom | specialty | doctor_name | Fallback |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A_control | 1 | 0.960 | 0.956 | 0.857 | 0.500 | 1.000 | 1.000 | 0.000 |
| A0_round1_config | 1 | 0.960 | 0.956 | 0.833 | 0.500 | 1.000 | 1.000 | 0.000 |
| B_no_char_ngrams | 6 | 0.760 | 0.694 | 0.760 | 0.333 | 1.000 | 0.769 | 0.040 |
| C_epochs200 | 1 | 0.960 | 0.956 | 0.857 | 0.571 | 1.000 | 1.000 | 0.000 |
| D_constrain | 1 | 0.960 | 0.956 | 0.894 | 0.750 | 1.000 | 1.000 | 0.000 |
| E_regex_extractor | 1 | 0.960 | 0.956 | 0.857 | 0.500 | 1.000 | 1.000 | 0.000 |
| F_symptom_lookup_extractor | 1 | 0.960 | 0.956 | 0.857 | 0.500 | 1.000 | 1.000 | 0.000 |

## Files

- `configs/*.yml`: the configs, `<config>/`: the results of each one.
- `scripts/run_experiments.py`: runs the stages, `scripts/compare_experiments.py`: makes
  `comparison.json` and `threshold_sweep.json`.
