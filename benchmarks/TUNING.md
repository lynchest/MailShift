# Decision question tuning (LiquidAI/d1-2B)

The first version asked a yes/no question ("is this junk?"). The current version
asks which type the mail is (`promotion`, `newsletter`, `spam`, `keep`) and sums
the three delete types. Both questions use the same model revision and the current protection rules.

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

## Limits

- All mail here is synthetic and short; no real inbox has been measured.
- The holdout was used to report earlier variants and found four regressions in
  the Fast rules that now have dedicated tests. Use fresh data for further
  tuning and independent evaluation.
