# Decision question tuning (LiquidAI/d1-2B)

The first version asked a yes/no question ("is this junk?"). The current version
asks which type the mail is (`promotion`, `newsletter`, `spam`, `keep`) and sums
the three delete types. Same model, same revision, same protections.

Reproduce: `python benchmarks/tune_decision.py` (needs the `decision` extra).

Recall of junk / false deletes of wanted mail. Apple M5, MPS, 2026-12-16.
Dev = `tests/test_ai_dataset.json` + `benchmarks/data/turkish_mails.json`
(335 wanted mails); holdout = `benchmarks/data/holdout_mails.json` (200 wanted).

| Question | Threshold | Dev false deletes | Dev recall | Holdout false deletes | Holdout recall |
|---|---:|---:|---:|---:|---:|
| yes/no | 0.71 | 2 | 0.608 | 0 | 0.375 |
| yes/no | 0.90 | 0 | 0.287 | 0 | 0.117 |
| choice | 0.71 | 23 | 0.890 | 9 | 0.858 |
| choice | 0.90 | 5 | 0.776 | 2 | 0.767 |
| **choice** | **0.95** | **1** | **0.700** | **0** | **0.675** |
| choice | 0.98 | 1 | 0.506 | 0 | 0.467 |

Selection rule, applied on dev only: beat the previous default (yes/no, 0.71) on
false deletes without losing recall. `choice` at 0.95 does (1 vs 2, 0.700 vs
0.608). `yes/no` at 0.90 has no dev false delete but catches less than half as much.

A second experiment required both `qwen3.5:4b` and d1 (yes/no) to say delete.
It never reached zero false deletes on dev (7-23 depending on threshold), so it
is not offered.

## Limits

- All mail here is synthetic and short; no real inbox has been measured.
- The holdout was also used to report the earlier variants, so treat its numbers
  as optimistic for future tuning; a fresh set is needed before further changes.
