# Decision question tuning (LiquidAI/d1-2B)

The first version asked a yes/no question ("is this junk?"). The current version
asks which type the mail is (`promotion`, `newsletter`, `spam`, `keep`) and sums
the three delete types. Both questions use the same model revision and the same protection rules.

The first two tables below describe the choice question shipped in 1.1.0. The
question used since 1.1.1 is described in [Retuning on a real inbox](#retuning-on-a-real-inbox).

Reproduce: `python benchmarks/tune_decision.py` (needs the `decision` extra).

Recall of junk / false deletes of wanted mail. Apple M5, MPS, 2026-12-16.
Dev = `tests/test_ai_dataset.json` + `benchmarks/data/turkish_mails.json`
(335 wanted mails); holdout = `benchmarks/data/holdout_mails.json` (200 wanted).

| Question | Threshold | Dev false deletes | Dev recall | Holdout false deletes | Holdout recall |
|---|---:|---:|---:|---:|---:|
| yes/no | 0.71 | 2 | 0.608 | 0 | 0.375 |
| yes/no | 0.80 | 1 | 0.511 | 0 | 0.242 |
| yes/no | 0.90 | 0 | 0.287 | 0 | 0.117 |
| choice | 0.71 | 23 | 0.890 | 8 | 0.858 |
| choice | 0.80 | 14 | 0.848 | 7 | 0.792 |
| choice | 0.90 | 5 | 0.776 | 2 | 0.767 |
| **choice** | **0.95** | **1** | **0.700** | **0** | **0.675** |
| choice | 0.98 | 1 | 0.506 | 0 | 0.467 |

The selection rule required fewer false deletes than the previous default
(yes/no, 0.71) at equal or higher dev recall. Of the settings the script tested,
only `choice` at 0.95 met both targets (1 vs 2 false deletes, 0.700 vs 0.608
recall). The holdout scores are reported separately from that comparison.

A second experiment required both `qwen3.5:4b` and d1 (yes/no) to say delete.
It never reached zero false deletes on dev (7-23 depending on threshold), so it
is not offered.

## Retuning on a real inbox

A dry run on one real Turkish/English inbox flagged wanted mail that the
synthetic sets had not surfaced. Version 1.1.1 extends each criterion with
general mail types (no sender names, subject lines or example mails) and lowers
the threshold to 0.91. About a dozen variants were compared on one half of the
hand-labelled inbox; the other half was scored once, with the chosen variant and
the 1.1.0 question. Labels were made by one person with help from an assistant
that had seen all subjects, so the second half is not fully blind.

| Set | 1.1.0 (0.95) false deletes / recall | 1.1.1 (0.91) false deletes / recall |
|---|---:|---:|
| Inbox, tuning half | 8 of 191 / 0.34 | 1 of 191 / 0.50 |
| Inbox, held-out half | 3 of 153 / 0.34 | 4 of 153 / 0.45 |
| Synthetic dev | 1 of 335 / 0.700 | 1 of 335 / 0.738 |
| Synthetic holdout | 0 of 200 / 0.675 | 0 of 200 / 0.633 |

Inbox rows count groups of similar mail (one sender and subject template), not
single messages. No mail or labels from that inbox are in this repository.

## Limits

- The public sets are synthetic and short; only one real inbox has been looked at.
- The holdout was used to report earlier variants and found four regressions in
  the Fast rules that now have dedicated tests. Use fresh data for further
  tuning and independent evaluation.
