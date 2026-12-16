# Decision-model backend evaluation

> **Snapshot, superseded in part.** These numbers were measured with the earlier
> yes/no question and the earlier keyword rules. Current d1-2B numbers are in
> [TUNING.md](TUNING.md). With the current rules, Fast mode alone flags 3 of 200 wanted
> messages and 50 of 120 junk messages on the holdout. This set also supplied four
> Fast-mode regression tests. `qwen3.5:4b` judging every mail (not only
> Fast candidates) had 6 false deletes and 0.842 recall; 2b: 27 / 0.783;
> 0.8b: 38 / 0.867.

All numbers below are from real local runs on the machine described in
[Hardware, software and exact commands](#hardware-software-and-exact-commands).
No numbers are estimated. The evaluation used only synthetic repository test
fixtures; no real mailbox contents were sent anywhere (all model inference was
local: Hugging Face snapshots, local `transformers`/`decider-ai`/`gliclass`
processes, or Ollama at `localhost:11434`).

## Model comparison with the current question and rules (2026-12-16)

Output of `python benchmarks/compare_models.py` on an Apple M5 (MPS; qwen through
Ollama). Every model judged every mail that was not hard-protected. Revisions of
GLiDE-2B (Fastino Community License) and GS1-2B (Apache-2.0) are pinned in the
script. The sections after this one are the earlier snapshot.

```text
fast                     wrong_deletes=3/200 junk_caught=49/120 (40.8%) median_sec=0.000
                         de 2/4 (wrong 0); en 26/72 (wrong 2); es 1/4 (wrong 0); fr 0/4 (wrong 0); tr 20/36 (wrong 1)

d1 @0.9100               wrong_deletes=0/200 junk_caught=76/120 (63.3%) median_sec=0.105
                         de 2/4 (wrong 0); en 51/72 (wrong 0); es 2/4 (wrong 0); fr 3/4 (wrong 0); tr 18/36 (wrong 0)
                         dev: wrong_deletes=1/335 recall=73.8%
d1 @0.8924               wrong_deletes=0/200 junk_caught=80/120 (66.7%) median_sec=0.105
                         de 2/4 (wrong 0); en 54/72 (wrong 0); es 2/4 (wrong 0); fr 3/4 (wrong 0); tr 19/36 (wrong 0)
                         dev: wrong_deletes=1/335 recall=75.9%

glide @0.9100            wrong_deletes=1/200 junk_caught=89/120 (74.2%) median_sec=0.184
                         de 2/4 (wrong 0); en 58/72 (wrong 1); es 2/4 (wrong 0); fr 3/4 (wrong 0); tr 24/36 (wrong 0)
                         dev: wrong_deletes=1/335 recall=81.0%
glide @0.9046            wrong_deletes=1/200 junk_caught=89/120 (74.2%) median_sec=0.184
                         de 2/4 (wrong 0); en 58/72 (wrong 1); es 2/4 (wrong 0); fr 3/4 (wrong 0); tr 24/36 (wrong 0)
                         dev: wrong_deletes=1/335 recall=81.9%

gs1 @0.9100              wrong_deletes=6/200 junk_caught=95/120 (79.2%) median_sec=0.505
                         de 4/4 (wrong 0); en 58/72 (wrong 3); es 2/4 (wrong 0); fr 3/4 (wrong 1); tr 28/36 (wrong 2)
                         dev: wrong_deletes=39/335 recall=92.4%
gs1 @0.9935              wrong_deletes=0/200 junk_caught=77/120 (64.2%) median_sec=0.505
                         de 2/4 (wrong 0); en 49/72 (wrong 0); es 2/4 (wrong 0); fr 3/4 (wrong 0); tr 21/36 (wrong 0)
                         dev: wrong_deletes=1/335 recall=64.6%

qwen3.5:0.8b             wrong_deletes=34/200 junk_caught=103/120 (85.8%) median_sec=0.169
                         de 4/4 (wrong 2); en 63/72 (wrong 22); es 3/4 (wrong 0); fr 3/4 (wrong 2); tr 30/36 (wrong 8)

qwen3.5:2b               wrong_deletes=24/200 junk_caught=94/120 (78.3%) median_sec=0.490
                         de 4/4 (wrong 2); en 58/72 (wrong 14); es 3/4 (wrong 0); fr 3/4 (wrong 2); tr 26/36 (wrong 6)

qwen3.5:4b               wrong_deletes=5/200 junk_caught=100/120 (83.3%) median_sec=0.632
                         de 4/4 (wrong 0); en 62/72 (wrong 3); es 3/4 (wrong 0); fr 3/4 (wrong 1); tr 28/36 (wrong 1)
```

## Summary and default recommendation

We evaluated 11 systems: the existing fast heuristics, seven zero-output
decision/zero-shot classifiers (each as model-only and as fast+model hybrid),
and the old generative Pro-mode pipeline with `qwen3.5:0.8b`, `2b`, and `4b`
using the project's real prompt and parser. The **existing 500-mail English
fixture is misleading**: fast heuristics score 0 false deletes, recall 1.000,
F1 1.000 on it, and `d1-2B` model-only at its dev-selected threshold (0.71)
scores 2 false deletes / recall 0.584 / F1 0.728 on the held-out 250 while
`decider-4b` scores 3 / 0.752 / 0.844 and Pro `qwen3.5:4b` scores 0 / 0.990 /
0.995. On the **independent multilingual holdout set (320 mails)**, the fast
baseline drops to **12 false deletes**, recall 0.408, F1 0.541 (9 en, 3 tr,
0 de/es/fr; 11 of the 12 are `hard: true`), and the old Pro baselines remain
unsafe: `qwen3.5:0.8b` 12 FD / recall 0.408 / F1 0.541; `qwen3.5:2b` 10 FD /
0.375 / 0.514; `qwen3.5:4b` 10 FD / 0.408 / 0.547.

**Default recommendation by the requested order (false deletes first, then
recall, latency, license, Turkish), resting mainly on the independent
holdout:** `LiquidAI/d1-2B` in **model-only** mode with protections preserved
(attachment/whitelist/safety-guard -> TUT, errors -> TUT). At the threshold
chosen only on the English dev split (`0.71`), it has **0 false deletes across
all 320 holdout mails — 0 in every language and 0 in both hard groups** — and
among all candidates with 0 holdout false deletes it has the highest recall:
precision 1.000, recall 0.333, F1 0.500 (en recall 0.333, tr 0.250, de 0.500,
es 0.500, fr 0.750; hard recall 0.217). It also leads the 0-false-delete group
on the synthetic Turkish set (model-only recall 0.583 / F1 0.737) and is faster
than `decider-4b` (70 ms mean / 90 ms median per English mail vs 229/285 ms;
probe peak 5.5 GB MPS). Its drawbacks are low recall and the non-OSI LFM Open
License v1.0; the library default threshold stays 0.95 safety-first.

`Mapika/decider-4b` is the strongest standalone classifier by quality
(holdout 4 false deletes: 3 en, 1 de, all 4 `hard: true`; precision 0.944,
recall 0.567, F1 0.708; synthetic Turkish recall 0.806 / F1 0.892) and has
Apache-2.0 weights, but its 4 false deletes lose to `d1-2B` under
false-deletes-first. Fast+model hybrids are **not** recommended as the default
because they accept fast `SIL` immediately and therefore inherit fast's 12
holdout false deletes (`d1-2B` hybrid 12 FD, `decider-4b` hybrid 15 FD at its
dev threshold). `gliclass-modern-base-v3.0` and `mdeberta-xnli` selected
threshold 1.0 on the dev split and produced all-TUT outputs (0 FD, 0 recall).
More real, non-public mail data is needed before loosening these thresholds.

## Hardware, software and exact commands

- **Machine:** MacBook Air (Mac17,3), Apple M5, 32 GB unified memory, macOS
  27.0.1 (arm64), no NVIDIA GPU, no pre-existing Ollama.
- **Python:** 3.13.18 in `.venv` created with `uv venv --python 3.13 .venv`.
- **Key packages (measured):** `torch==2.15.0`, `transformers==5.19.0`,
  `torchvision==0.29.2`, `pillow==13.0.0`, `decider-ai==1.10.0`,
  `flash-linear-attention==0.6.1`, `fla-core==0.6.1`, `gliclass==0.1.22`,
  `psutil==7.2.2`, `pytest==9.2.0`.
- **Ollama:** installed with Homebrew 7.0.21 (`brew install ollama`), version
  0.40.22, serving locally on `127.0.0.1:11434`.
- **Setup used:**
  ```bash
  uv venv --python 3.13 .venv
  uv pip install --python .venv/bin/python -e ".[dev]"
  # optional decision extra + benchmark-only adapters used for this report:
  uv pip install --python .venv/bin/python "transformers==5.19.0" \
    torch torchvision pillow "decider-ai==1.10.0" gliclass
  brew install ollama
  ```
  The repository itself only requires `.[decision]` for
  `LiquidD1Provider`; `decider-ai` and `gliclass` are benchmark-only
  alternatives imported lazily by `benchmarks/eval_providers.py`.
- **Model revisions (commit hashes read from the Hugging Face API on
  2026-12-16 and pinned by `snapshot_download` / `LiquidD1Provider`):**
  - `LiquidAI/d1-2B` — `8d1a2371d74692795ed438fef5c425f2978c80f0`
  - `LiquidAI/d1-omni-600M` — `02b55d7076f15129e59ab3f94783f32c4b088674`
  - `LiquidAI/d1-3B` — `05b80faf55536582ad5ffb2da7456f6a653acf71`
  - `Mapika/decider-2b` (v12) — `7614a6c7ea5a047aa7d7bcfb1a0015469381c3e3`
  - `Mapika/decider-4b` (v3) — `585473dec4fa93f0325c2bf02dda7273b61f44c1`
  - `knowledgator/gliclass-modern-base-v3.0` —
    `ac369222ca4375ca66ebaf7fb5220f223514c035`
  - `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` —
    `8adb042d524ecd5c26d3e3ba0e3fbcf7e2d0864c`
  - Ollama `qwen3.5:0.8b` manifest `d9c89605f39a`; `qwen3.5:2b` manifest
    `dfaf2605162e`; `qwen3.5:4b` manifest `7f3251fa6878` (quantization levels
    reported by `ollama show`: `mxfp8`, `mxfp8`, `nvfp4` respectively).
- **Evaluation commands (one provider per fresh process; sequential; run
  models one at a time):**
  ```bash
  # Main English fixture + synthetic Turkish dataset
  .venv/bin/python benchmarks/eval_decision.py --provider d1-2B \
    --out /tmp/eval_results/d1-2B.json
  .venv/bin/python benchmarks/eval_decision.py --provider qwen3.5:4b \
    --out /tmp/eval_results/qwen3.5_4b.json

  # Independent holdout set; threshold copied from the English fixture's dev
  # split and NEVER tuned on holdout (--turkish none skips Turkish report)
  .venv/bin/python benchmarks/eval_decision.py --provider d1-2B \
    --data benchmarks/data/holdout_mails.json --turkish none \
    --threshold 0.71 --out /tmp/eval_holdout_results/d1-2B.json
  .venv/bin/python benchmarks/eval_decision.py --provider qwen3.5:4b \
    --data benchmarks/data/holdout_mails.json --turkish none \
    --out /tmp/eval_holdout_results/qwen3.5_4b.json
  ```
  `--data` (alias `--dataset`) accepts any labelled JSON list with the
  `test_ai_dataset.json` schema (`id`, `subject`, `sender`, `body_preview`,
  `expected_decision`, optional `category`, `lang`, `hard`), so the harness can
  run other holdout files directly. Full test suite validation:
  `.venv/bin/python -m pytest tests/ -q`.
- **Discovery about `transformers`:** the model card says
  `transformers>=5.19` for d1-2B. Installing the latest `transformers==5.27.1`
  failed at remote-code import with
  `Function apply_rotary_pos_emb is not decorated with @use_kernel_forward_from_hub and cannot be used with @use_kernelized_func`
  because its `kernels` integration rejected the model's decorator. Pinning
  `transformers==5.19.0` loaded d1-2B successfully; `pyproject.toml` therefore
  pins the optional `decision` extra to `transformers>=5.19,<5.20`.

## Models and licenses

| Candidate | Family / params | License (from card) | Revision / source | Notes |
| --- | --- | --- | --- | --- |
| Fast heuristics | MailShift regex rules, 0 params | MIT (MailShift) | repo `blacklist.json` / `whitelist.json` | Existing baseline; no model download |
| `LiquidAI/d1-2B` | d1 decision model, 1.92B, zero output tokens | **LFM Open License v1.0** (non-OSI) | `8d1a2371…` | Remote code (`trust_remote_code=True`); card languages do not list Turkish |
| `LiquidAI/d1-omni-600M` | d1 omni decision model, 587M | **LFM Open License v1.0** (non-OSI) | `02b55d70…` | Remote code; card lists `tr` among languages |
| `LiquidAI/d1-3B` | d1 decision model, 3.12B | **LFM Open License v1.0** (non-OSI) | `05b80faf…` | Remote code; older/larger d1 |
| `Mapika/decider-2b` | decider v12, 2B dense on Qwen3.5-2B-Base, one-pass typed decisions | Apache-2.0 | `7614a6c7…` | `decider-ai==1.10.0`; card language `en`; card lists non-commercial subsets in its training-source notes |
| `Mapika/decider-4b` | decider v3, 4B dense on Qwen3.5-4B-Base, one-pass typed decisions | Apache-2.0 | `585473de…` | `decider-ai==1.10.0`; card language `en`; same training-source caveat |
| `knowledgator/gliclass-modern-base-v3.0` | GLiClass sequence classifier, 151.4M | Apache-2.0 | `ac369222…` | `gliclass==0.1.22`; English-oriented card (no multilingual/Turkish claim) |
| `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` | multilingual NLI zero-shot, 278.8M | MIT | `8adb042d…` | `transformers` pipeline; card lists Turkish among languages |
| `qwen3.5:0.8b` (Pro) | Qwen3.5 generative, 852.88M in Ollama | Apache-2.0 (Qwen card) | Ollama manifest `d9c89605f39a` | Old Pro path: project prompt + parser; `mxfp8` quantization reported by Ollama |
| `qwen3.5:2b` (Pro) | Qwen3.5 generative, 2.2B in Ollama | Apache-2.0 (Qwen card) | Ollama manifest `dfaf2605162e` | Old Pro path; `mxfp8` |
| `qwen3.5:4b` (Pro) | Qwen3.5 generative, 4.5B in Ollama | Apache-2.0 (Qwen card) | Ollama manifest `7f3251fa6878` | Old Pro path; `nvfp4` reported by Ollama |

### LFM Open License v1.0 terms (d1 models)

The d1 cards declare `license: other`, `license_name: lfm1.0`; this is **not an
OSI-approved open-source license**. Terms read from the `LICENSE` file in
`LiquidAI/d1-2B` at the pinned revision:

- Copyright and patent grants permit reproduction, derivative works, public
  display/performance, sublicensing and source/object distribution.
- **Commercial use limitation:** commercial-use rights apply only while the
  licensee and its legal entity stay below **USD 10,000,000 annual revenue**
  (`Threshold`). Commercial use by a legal entity at or above that threshold is
  not licensed under this agreement.
- Qualified non-profit organizations (tax-exempt charitable, scientific,
  testing, literary or educational entities or equivalents) are exempt from the
  threshold for non-commercial/research purposes.
- Redistribution requires including the license, marking modified files with
  prominent notices, retaining copyright/patent/attribution notices, and
  retaining NOTICE contents.
- No trademark license beyond customary attribution; warranty disclaimer,
  liability limitation and automatic termination on breach (stop use and delete
  copies).
- Summary is informational, not legal advice; see `docs/decision_backend.md`.

## Datasets and methodology

- **Existing English fixture** `tests/test_ai_dataset.json`: 500 labelled
  mails (201 SIL, 299 TUT, 16 categories). Deterministic stratified split
  (`seed=42`, sorted IDs, shuffled per class) gives **dev = 250** (100 SIL, 150
  TUT) and **held-out English = 250** (101 SIL, 149 TUT). Threshold decisions
  are made only from dev: minimise false deletes (`expected TUT`, predicted
  `SIL`), then maximise SIL recall, then F1, then prefer higher threshold.
  `SIL` only when `P(junk) > threshold` (equality is `TUT`).
- **Synthetic Turkish set** `benchmarks/data/turkish_mails.json`: 72
  hand-written synthetic Turkish mails (36 SIL, 36 TUT; IDs `tr-001`–`tr-072`,
  every item `"synthetic": true`, `benchmarks/data/README.md`), including
  bank, OTP, invoice, shipping, health, work and official keep-traps. It is
  **not used for tuning**; the threshold selected on the English dev split is
  applied unchanged.
- **Independent holdout set** `benchmarks/data/holdout_mails.json` (from the
  merged `polish/codex-oss` branch; see `benchmarks/data/HOLDOUT.md`): 320
  synthetic mails in 5 languages — English 192 (72 SIL/120 TUT), Turkish 96
  (36/60), German 11 (4/7), Spanish 11 (4/7), French 10 (4/6); 120 SIL / 200 TUT
  total; 73 `hard: true` mails (23 hard SIL / 50 hard TUT). Thresholds are the
  values chosen on the **English dev split of the 500-mail fixture** copied
  verbatim into `--threshold`; nothing is tuned on holdout.
- **Methods:**
  - `fast`: existing `fast_analyze` unchanged (attachment/whitelist/safety
    guard/blacklist/no-match).
  - `model-only`: protections from `protected_result` (attachment, whitelist,
    safety-guard → `TUT`), then provider `P(junk)`; invalid/error → `TUT`.
  - `hybrid`: fast `SIL` accepted immediately; protective `TUT`; otherwise
    decision provider with the same threshold; errors → `TUT`.
  - `Pro` (generative old approach): real project two-phase path — `fast_analyze`
    for every mail, then `pro_analyze` with the project's
    `DEFAULT_SYSTEM_PROMPT` / user prompt and parser only for fast `SIL`
    candidates (with fast reason/category hint) through Ollama. Errors/invalid
    JSON → `TUT` via the existing parser.
- **Metrics:** false deletes = FP (expected TUT, predicted SIL); TP/FN/TN;
  SIL precision/recall/F1; latency per mail measured sequentially with a single
  call after warmup (mean/median/p95 ms; wall clock); memory as peak process
  RSS and/or MPS driver-allocated memory (`torch.mps`), or for Ollama the
  loaded model size reported by `/api/ps` (GB) at warmup. All model scoring
  used a small local JSON description (subject/sender/body preview), no
  attachments; every benchmark mail has `has_attachment=False`.

## Results on the existing 500-mail English fixture

SIL metrics are shown as **false deletes / precision / recall / F1** (false deletes first).
Threshold is the dev-selected value. `model-only` applies protections; `hybrid`
is fast SIL plus model for the remaining unprotected mails. Latency is for the
main 500-mail English run; memory is peak measured for the loaded model.

### Probability decision / zero-shot models

| Provider | Thr(dev) | EN dev model FD/P/R/F1 | EN held-out model FD/P/R/F1 | EN held-out hybrid FD/P/R/F1 | TR synthetic model FD/P/R/F1 | TR synthetic hybrid FD/P/R/F1 | Latency EN model mean/med ms | Latency EN hybrid mean/med ms | Memory (probe peak) |
|---|---:|---|---|---|---|---|---|---|---|
| d1-2B | 0.71 | 0 / 1.000 / 0.640 / 0.780 | 2 / 0.967 / 0.584 / 0.728 | 2 / 0.981 / 1.000 / 0.990 | 0 / 1.000 / 0.583 / 0.737 | 0 / 1.000 / 0.750 / 0.857 | 69.9 / 90.5 | 31.8 / 0.2 | 5522 MB MPS / 797 MB RSS |
| d1-omni-600M | 0.99 | 0 / 1.000 / 0.060 / 0.113 | 0 / 1.000 / 0.059 / 0.112 | 0 / 1.000 / 1.000 / 1.000 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 0.639 / 0.780 | 20.3 / 23.9 | 9.3 / 0.2 | 1153 MB MPS / 3783 MB RSS |
| d1-3B | 0.98 | 0 / 1.000 / 0.040 / 0.077 | 0 / 1.000 / 0.010 / 0.020 | 0 / 1.000 / 1.000 / 1.000 | 0 / 1.000 / 0.083 / 0.154 | 0 / 1.000 / 0.667 / 0.800 | 96.0 / 128.1 | 43.4 / 0.2 | 6961 MB MPS / 518 MB RSS |
| decider-2b | 0.85 | 0 / 1.000 / 0.170 / 0.291 | 0 / 1.000 / 0.158 / 0.274 | 0 / 1.000 / 1.000 / 1.000 | 0 / 1.000 / 0.111 / 0.200 | 0 / 1.000 / 0.667 / 0.800 | 101.6 / 130.0 | 47.0 / 0.2 | 4170 MB MPS / 7811 MB RSS |
| decider-4b | 0.68 | 0 / 1.000 / 0.730 / 0.844 | 3 / 0.962 / 0.752 / 0.844 | 3 / 0.971 / 1.000 / 0.985 | 0 / 1.000 / 0.806 / 0.892 | 0 / 1.000 / 0.806 / 0.892 | 229.5 / 285.3 | 104.3 / 0.2 | 8426 MB MPS / 16686 MB RSS |
| gliclass-modern-base-v3.0 | 1.00 | 0 / 0.000 / 0.000 / 0.000 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 1.000 / 1.000 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 0.639 / 0.780 | 20.1 / 24.9 | 9.6 / 0.2 | 900 MB RSS (MPS 0.4 MB unused) |
| mdeberta-xnli | 1.00 | 0 / 0.000 / 0.000 / 0.000 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 1.000 / 1.000 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 0.639 / 0.780 | 35.3 / 34.6 | 17.2 / 0.2 | 1041 MB MPS / 921 MB RSS |

### Fast heuristic and old generative Pro baselines

| Method | EN dev FD/P/R/F1 | EN held-out FD/P/R/F1 | EN full FD/P/R/F1 | TR synthetic FD/P/R/F1 | Latency EN end-to-end mean/med/p95 ms | Memory | Notes |
|---|---|---|---|---|---|---|---|
| Fast heuristics | 0 / 1.000 / 1.000 / 1.000 | 0 / 1.000 / 1.000 / 1.000 | 0 / 1.000 / 1.000 / 1.000 | 0 / 1.000 / 0.639 / 0.780 | 0.232 / 0.201 / 0.520 | ~0 MB (regex lists) | baseline; TR latency mean/med 0.250/0.262 ms |
| Pro qwen3.5:0.8b | 0 / 1.000 / 1.000 / 1.000 | 0 / 1.000 / 1.000 / 1.000 | 0 / 1.000 / 1.000 / 1.000 | 0 / 1.000 / 0.639 / 0.780 | 77.9 / 0.6 / 233.5 | 1.27 GB model (Ollama) | LLM calls EN=201, TR=23; call mean/med=192.9/166.0 ms; errors en/tr=0/0; warmup=0.517 s |
| Pro qwen3.5:2b | 0 / 1.000 / 0.950 / 0.974 | 0 / 1.000 / 0.901 / 0.948 | 0 / 1.000 / 0.925 / 0.961 | 0 / 1.000 / 0.611 / 0.759 | 313.4 / 0.8 / 970.8 | 3.14 GB model (Ollama) | LLM calls EN=201, TR=23; call mean/med=778.6/737.5 ms; errors en/tr=0/0; warmup=5.558 s |
| Pro qwen3.5:4b | 0 / 1.000 / 0.990 / 0.995 | 0 / 1.000 / 0.990 / 0.995 | 0 / 1.000 / 0.990 / 0.995 | 0 / 1.000 / 0.611 / 0.759 | 339.8 / 1.0 / 950.8 | 4.07 GB model (Ollama) | LLM calls EN=201, TR=23; call mean/med=844.0/829.3 ms; errors en/tr=0/0; warmup=7.081 s |

### Threshold sweep on the 500-mail English fixture

Sweep for the main target `d1-2B`, strongest standalone `decider-4b`, and
`decider-2b`. Each cell is **FD / recall / F1**. All thresholds are evaluated
offline from the same raw probabilities; the dev row used to pick the reported
threshold is included. `eval_decision.py` writes full per-threshold sweeps for
every provider to its JSON output; the table below condenses the key candidates.

| Provider | Thr | EN dev model FD/R/F1 | EN held-out model FD/R/F1 | EN held-out hybrid FD/R/F1 | TR synthetic model FD/R/F1 | TR synthetic hybrid FD/R/F1 |
|---|---:|---|---|---|---|---|
| d1-2B | 0.50 | 7 / 0.740 / 0.818 | 8 / 0.802 / 0.853 | 8 / 1.000 / 0.962 | 0 / 0.778 / 0.875 | 0 / 0.833 / 0.909 |
| d1-2B | 0.70 | 2 / 0.640 / 0.771 | 3 / 0.584 / 0.724 | 3 / 1.000 / 0.985 | 0 / 0.611 / 0.759 | 0 / 0.750 / 0.857 |
| d1-2B | 0.80 | 0 / 0.530 / 0.693 | 1 / 0.505 / 0.667 | 1 / 1.000 / 0.995 | 0 / 0.472 / 0.641 | 0 / 0.722 / 0.839 |
| d1-2B | 0.85 | 0 / 0.380 / 0.551 | 1 / 0.426 / 0.593 | 1 / 1.000 / 0.995 | 0 / 0.389 / 0.560 | 0 / 0.667 / 0.800 |
| d1-2B | 0.90 | 0 / 0.270 / 0.425 | 0 / 0.317 / 0.481 | 0 / 1.000 / 1.000 | 0 / 0.278 / 0.435 | 0 / 0.639 / 0.780 |
| d1-2B | 0.95 | 0 / 0.120 / 0.214 | 0 / 0.099 / 0.180 | 0 / 1.000 / 1.000 | 0 / 0.167 / 0.286 | 0 / 0.639 / 0.780 |
| d1-2B | 0.99 | 0 / 0.000 / 0.000 | 0 / 0.000 / 0.000 | 0 / 1.000 / 1.000 | 0 / 0.000 / 0.000 | 0 / 0.639 / 0.780 |
| decider-4b | 0.50 | 2 / 0.810 / 0.885 | 5 / 0.802 / 0.866 | 5 / 1.000 / 0.976 | 1 / 0.806 / 0.879 | 1 / 0.806 / 0.879 |
| decider-4b | 0.70 | 0 / 0.710 / 0.830 | 3 / 0.733 / 0.832 | 3 / 1.000 / 0.985 | 0 / 0.806 / 0.892 | 0 / 0.806 / 0.892 |
| decider-4b | 0.80 | 0 / 0.670 / 0.802 | 1 / 0.673 / 0.800 | 1 / 1.000 / 0.995 | 0 / 0.694 / 0.820 | 0 / 0.750 / 0.857 |
| decider-4b | 0.85 | 0 / 0.600 / 0.750 | 0 / 0.653 / 0.790 | 0 / 1.000 / 1.000 | 0 / 0.639 / 0.780 | 0 / 0.750 / 0.857 |
| decider-4b | 0.90 | 0 / 0.480 / 0.649 | 0 / 0.554 / 0.713 | 0 / 1.000 / 1.000 | 0 / 0.583 / 0.737 | 0 / 0.722 / 0.839 |
| decider-4b | 0.95 | 0 / 0.320 / 0.485 | 0 / 0.346 / 0.515 | 0 / 1.000 / 1.000 | 0 / 0.472 / 0.641 | 0 / 0.694 / 0.820 |
| decider-4b | 0.99 | 0 / 0.000 / 0.000 | 0 / 0.000 / 0.000 | 0 / 1.000 / 1.000 | 0 / 0.000 / 0.000 | 0 / 0.639 / 0.780 |
| decider-2b | 0.50 | 17 / 0.620 / 0.693 | 13 / 0.683 / 0.754 | 13 / 1.000 / 0.940 | 1 / 0.611 / 0.746 | 1 / 0.750 / 0.844 |
| decider-2b | 0.70 | 6 / 0.490 / 0.632 | 5 / 0.465 / 0.614 | 5 / 1.000 / 0.976 | 1 / 0.333 / 0.490 | 1 / 0.694 / 0.806 |
| decider-2b | 0.80 | 3 / 0.320 / 0.474 | 2 / 0.277 / 0.427 | 2 / 1.000 / 0.990 | 0 / 0.222 / 0.364 | 0 / 0.694 / 0.820 |
| decider-2b | 0.85 | 0 / 0.170 / 0.291 | 0 / 0.158 / 0.274 | 0 / 1.000 / 1.000 | 0 / 0.111 / 0.200 | 0 / 0.667 / 0.800 |
| decider-2b | 0.90 | 0 / 0.010 / 0.020 | 0 / 0.040 / 0.076 | 0 / 1.000 / 1.000 | 0 / 0.028 / 0.054 | 0 / 0.639 / 0.780 |
| decider-2b | 0.95 | 0 / 0.000 / 0.000 | 0 / 0.000 / 0.000 | 0 / 1.000 / 1.000 | 0 / 0.000 / 0.000 | 0 / 0.639 / 0.780 |
| decider-2b | 0.99 | 0 / 0.000 / 0.000 | 0 / 0.000 / 0.000 | 0 / 1.000 / 1.000 | 0 / 0.000 / 0.000 | 0 / 0.639 / 0.780 |

## Synthetic Turkish dataset (reported separately)

All rows use the threshold selected on the English dev split, no Turkish
tuning. Metrics are **FD / precision / recall / F1** on all 72 synthetic Turkish mails.

### Probability models

| Provider | Threshold (from EN dev) | Model-only FD / P / R / F1 | Hybrid FD / P / R / F1 | Model latency mean/median ms (TR) |
| --- | ---: | --- | --- | --- |
| d1-2B | 0.71 | 0 / 1.000 / 0.583 / 0.737 | 0 / 1.000 / 0.750 / 0.857 | 50.0 / 92.6 |
| d1-omni-600M | 0.99 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 0.639 / 0.780 | 13.6 / 24.4 |
| d1-3B | 0.98 | 0 / 1.000 / 0.083 / 0.154 | 0 / 1.000 / 0.667 / 0.800 | 73.6 / 134.8 |
| decider-2b | 0.85 | 0 / 1.000 / 0.111 / 0.200 | 0 / 1.000 / 0.667 / 0.800 | 96.6 / 155.5 |
| decider-4b | 0.68 | 0 / 1.000 / 0.806 / 0.892 | 0 / 1.000 / 0.806 / 0.892 | 214.3 / 321.5 |
| gliclass-modern-base-v3.0 | 1.00 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 0.639 / 0.780 | 20.4 / 32.9 |
| mdeberta-xnli | 1.00 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 0.639 / 0.780 | 21.0 / 29.7 |

### Fast and generative baselines

| Method | FD / P / R / F1 | Latency mean/median/p95 ms (TR) | Notes |
| --- | --- | --- | --- |
| Fast heuristics | 0 / 1.000 / 0.639 / 0.780 | 0.250 / 0.262 / 0.569 | baseline |
| Pro qwen3.5:0.8b | 0 / 1.000 / 0.639 / 0.780 | 61.3 / 0.6 / 182.9 | LLM calls TR=23; call mean/med=190.9/173.6 ms; errors=0 |
| Pro qwen3.5:2b | 0 / 1.000 / 0.611 / 0.759 | 245.7 / 1.1 / 852.7 | LLM calls TR=23; call mean/med=767.2/718.0 ms; errors=0 |
| Pro qwen3.5:4b | 0 / 1.000 / 0.611 / 0.759 | 283.0 / 1.2 / 949.5 | LLM calls TR=23; call mean/med=883.7/872.3 ms; errors=0 |

## Independent multilingual holdout set (320 mails)

Thresholds are those selected only on the English dev split of the 500-mail
fixture (never on this holdout): `d1-2B=0.71`, `d1-omni-600M=0.99`,
`d1-3B=0.98`, `decider-2b=0.85`, `decider-4b=0.68`,
`gliclass-modern-base-v3.0=1.00`, `mdeberta-xnli=1.00`. All metrics are
**false deletes / SIL precision / SIL recall / SIL F1**; language columns are **FD / recall**
within that language (`en` 192, `tr` 96, `de` 11, `es` 11, `fr` 10), and hard
columns are FD / recall / F1 on `hard: true` (73) and `hard: false` (247).

| Candidate | Method | Thr(dev) | All 320 FD/P/R/F1 | en 192 FD/Rec | tr 96 FD/Rec | de 11 FD/Rec | es 11 FD/Rec | fr 10 FD/Rec | hard T 73 FD/P/R/F1 | hard F 247 FD/P/R/F1 |
|---|---|---:|---|---|---|---|---|---|---|---|
| Fast heuristics | baseline | n/a | 12 / 0.803 / 0.408 / 0.541 | 9/0.403 | 3/0.472 | 0/0.250 | 0/0.000 | 0/0.500 | 11 / 0.542 / 0.565 / 0.553 | 1 / 0.973 / 0.371 / 0.537 |
| d1-2B | model-only | 0.71 | 0 / 1.000 / 0.333 / 0.500 | 0/0.333 | 0/0.250 | 0/0.500 | 0/0.500 | 0/0.750 | 0 / 1.000 / 0.217 / 0.357 | 0 / 1.000 / 0.361 / 0.530 |
| d1-2B | fast+model hybrid | 0.71 | 12 / 0.844 / 0.542 / 0.660 | 9/0.514 | 3/0.556 | 0/0.750 | 0/0.500 | 0/0.750 | 11 / 0.560 / 0.609 / 0.583 | 1 / 0.981 / 0.526 / 0.685 |
| d1-omni-600M | model-only | 0.99 | 0 / 1.000 / 0.108 / 0.196 | 0/0.181 | 0/0.000 | 0/0.000 | 0/0.000 | 0/0.000 | 0 / 1.000 / 0.043 / 0.083 | 0 / 1.000 / 0.124 / 0.220 |
| d1-omni-600M | fast+model hybrid | 0.99 | 12 / 0.809 / 0.425 / 0.557 | 9/0.431 | 3/0.472 | 0/0.250 | 0/0.000 | 0/0.500 | 11 / 0.542 / 0.565 / 0.553 | 1 / 0.974 / 0.392 / 0.559 |
| d1-3B | model-only | 0.98 | 0 / 1.000 / 0.042 / 0.080 | 0/0.069 | 0/0.000 | 0/0.000 | 0/0.000 | 0/0.000 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 0.051 / 0.098 |
| d1-3B | fast+model hybrid | 0.98 | 12 / 0.806 / 0.417 / 0.549 | 9/0.417 | 3/0.472 | 0/0.250 | 0/0.000 | 0/0.500 | 11 / 0.542 / 0.565 / 0.553 | 1 / 0.974 / 0.381 / 0.548 |
| decider-2b | model-only | 0.85 | 0 / 1.000 / 0.058 / 0.110 | 0/0.069 | 0/0.028 | 0/0.000 | 0/0.000 | 0/0.250 | 0 / 0.000 / 0.000 / 0.000 | 0 / 1.000 / 0.072 / 0.135 |
| decider-2b | fast+model hybrid | 0.85 | 12 / 0.812 / 0.433 / 0.565 | 9/0.417 | 3/0.500 | 0/0.250 | 0/0.000 | 0/0.750 | 11 / 0.542 / 0.565 / 0.553 | 1 / 0.975 / 0.402 / 0.569 |
| decider-4b | model-only | 0.68 | 4 / 0.944 / 0.567 / 0.708 | 3/0.569 | 0/0.500 | 1/0.750 | 0/0.750 | 0/0.750 | 4 / 0.714 / 0.435 / 0.540 | 0 / 1.000 / 0.598 / 0.748 |
| decider-4b | fast+model hybrid | 0.68 | 15 / 0.837 / 0.642 / 0.726 | 11/0.625 | 3/0.639 | 1/0.750 | 0/0.750 | 0/0.750 | 14 / 0.517 / 0.652 / 0.577 | 1 / 0.984 / 0.639 / 0.775 |
| gliclass-modern-base-v3.0 | model-only | 1.00 | 0 / 0.000 / 0.000 / 0.000 | 0/0.000 | 0/0.000 | 0/0.000 | 0/0.000 | 0/0.000 | 0 / 0.000 / 0.000 / 0.000 | 0 / 0.000 / 0.000 / 0.000 |
| gliclass-modern-base-v3.0 | fast+model hybrid | 1.00 | 12 / 0.803 / 0.408 / 0.541 | 9/0.403 | 3/0.472 | 0/0.250 | 0/0.000 | 0/0.500 | 11 / 0.542 / 0.565 / 0.553 | 1 / 0.973 / 0.371 / 0.537 |
| mdeberta-xnli | model-only | 1.00 | 0 / 0.000 / 0.000 / 0.000 | 0/0.000 | 0/0.000 | 0/0.000 | 0/0.000 | 0/0.000 | 0 / 0.000 / 0.000 / 0.000 | 0 / 0.000 / 0.000 / 0.000 |
| mdeberta-xnli | fast+model hybrid | 1.00 | 12 / 0.803 / 0.408 / 0.541 | 9/0.403 | 3/0.472 | 0/0.250 | 0/0.000 | 0/0.500 | 11 / 0.542 / 0.565 / 0.553 | 1 / 0.973 / 0.371 / 0.537 |
| qwen3.5:0.8b | Pro pipeline | n/a | 12 / 0.803 / 0.408 / 0.541 | 9/0.403 | 3/0.472 | 0/0.250 | 0/0.000 | 0/0.500 | 11 / 0.542 / 0.565 / 0.553 | 1 / 0.973 / 0.371 / 0.537 |
| qwen3.5:2b | Pro pipeline | n/a | 10 / 0.818 / 0.375 / 0.514 | 7/0.347 | 3/0.472 | 0/0.250 | 0/0.000 | 0/0.500 | 9 / 0.591 / 0.565 / 0.578 | 1 / 0.970 / 0.330 / 0.492 |
| qwen3.5:4b | Pro pipeline | n/a | 10 / 0.831 / 0.408 / 0.547 | 7/0.403 | 3/0.472 | 0/0.250 | 0/0.000 | 0/0.500 | 9 / 0.591 / 0.565 / 0.578 | 1 / 0.973 / 0.371 / 0.537 |

### Holdout fast heuristic baseline

Fast heuristic baseline on the 320-mail independent holdout: all **12 / 0.803 / 0.408 / 0.541** (FD/P/R/F1); false deletes by language: en 9, tr 3, de 0, es 0, fr 0; hard true: **11 / 0.542 / 0.565 / 0.553**, hard false: **1 / 0.973 / 0.371 / 0.537**. 11 of the 12 false deletes are `hard: true` mails (receipts/shipping/invoices/school/government/personal containing sale/discount/new-arrivals wording).

## Candidates considered but not run

| Candidate | License / size | Why not run |
| --- | --- | --- |
| `perplexity-ai/pplx-decider-flash-v1.3` | Apache-2.0, 4B (Qwen3.5-4B) | Card states requirements: Python 3.12+ and a CUDA GPU with room for about 8.5 GiB BF16 plus working memory, and says the repo is private/token-gated. Not run on Apple M5 MPS (no CUDA); verified card 2026-12-16. |
| `perplexity-ai/pplx-decider-v1.3` | Apache-2.0, 27B | Exceeds the 8B parameter limit (base Qwen3.8-27B). |
| `Mapika/decider-12b`, `decider-31b`, `decider-35b-a3b` | Apache-2.0, 12B–35B | Exceed the 8B parameter limit. |
| `knowlet/Gemma-4-12B-Unified-System-One` / System-One Gemma 12B | Gemma license, 12B | Exceeds the 8B parameter limit. |
| `Hanno-Labs/bosun-v3.1-0.6b` / `bosun-v3.1-1.7b` | Apache-2.0, 0.6B/1.7B (Qwen3 base) | Card is `text-generation` / prompt-based decision model, not zero-output probability classifier; would need its generation/prompt protocol. Listed on the Decision Index leaderboard as Bosun v3.1. Not run to keep the comparison to one-pass probability models plus the required generative Pro baseline. |
| `Contrastive-LM/CLM-v0.1-8B` | Apache-2.0, 8B | Text-ranking/embedding model (`contrastive-lm`), not a one-pass yes/no probability decision model; at the 8B ceiling and not practical to add within time. |
| `LiquidAI/d1-Omni-2B` | LFM Open License v1.0, 2B | Newer omni (audio/vision) sibling; audio/vision unused for email text and d1-2B + d1-omni-600M already cover the d1 family. `LiquidAI/d1-2B-GGUF` / `-MLX-4bit/8bit` variants are the same weights quantized and were not separately benchmarked (BF16 via transformers was used for d1-2B; Ollama qwen baseline is quantized). |
| `knowledgator/gliclass-v4.1-edge` (and `gliclass-v4-edge`) | License missing from repo metadata/card (no LICENSE/README at checked revision) | Unclear license and incomplete model card; not run. Ran Apache-2.0 `gliclass-modern-base-v3.0` instead. |
| `knowledgator/gliclass-multilang-mini` | Apache-2.0, ~150M class | Card language list (20 languages) does not include Turkish; ran mDeBERTa-xnli for multilingual/Turkish coverage and GLiClass modern-base for the GLiClass family. |
| `facebook/bart-large-mnli`, `MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli` | MIT, ~407M / ~279M | Older English-only NLI zero-shot models; skipped in favour of one multilingual NLI representative (`mDeBERTa-v3-base-mnli-xnli`, card includes tr). |
| Community/unknown-publisher decision finetunes (e.g. `t-tech/T-Decision-1-*`, `startlux-models/*`, `MachinePulseAI/*`, `autotrust/*`) | Varies / often unstated | Lower provenance/unverified publishers; per instruction to download only from reputable publishers, not downloaded or run. Similarly only official Ollama tags for qwen3.5 were used. |
| Qwen3.5 / Qwen family >8B and non-qwen generative models | Apache-2.0 etc., >8B or not specified baseline | Exceed the 8B limit, or were not the required project baseline. Generative baseline is limited to the project's qwen3.5:0.8B/2B/4B via Ollama. |

## Limitations and open problems

- **Synthetic data, not real inboxes.** Both the 500-mail fixture and the
  Turkish/holdout sets are synthetic. The 500-mail fixture is heavily
  templated (median body preview 54 chars; 16 categories; repeated generator
  patterns), and the existing fast heuristics achieve **0 false deletes,
  recall 1.0, F1 1.0** on it — strong evidence the keyword lists were tuned to
  or overlap with this fixture. Its English held-out split therefore mainly
  measures agreement with the fixture's generator/keywords, not production
  behavior. The new independent holdout already exposes this: fast heuristics
  drop to 12 false deletes / recall 0.408 / F1 0.541 there.
- **Turkish set is small and author-written.** 72 synthetic Turkish mails (36/36)
  were hand-written for this task with explicit traps; wording and label
  boundary choices can favor lexical cues. Results are useful as a sanity check,
  not a production estimate. The independent holdout has 96 Turkish mails but
  also only 5 languages and fixed proportions (60% en / 30% tr / 10% others).
- **Holdout limits.** `benchmarks/data/holdout_mails.json` is LLM-written, small
  (320 mails), and deliberately adversarial; hard-case labels are opinionated.
  Fixed language mix is not representative of any real inbox. It is committed,
  so repeated tuning on it would erode its value; we did not tune thresholds on
  it.
- **Threshold selection noise / leakage risk.** Dev split is only 250 mails.
  On the 500-mail fixture, `d1-2B` had 0 dev false deletes at its selected
  threshold but 2 on the 250 held-out English mails and 0 on the independent
  holdout; `decider-4b` had 0 dev false deletes and 3 held-out English false
  deletes and 4 holdout false deletes. Thresholds chosen on a tiny synthetic dev
  split do not transport reliably. The library default remains the a-priori
  conservative `DEFAULT_THRESHOLD = 0.95`; evaluate bumping/changing it on real
  user data before any CLI wiring.
- **Old Pro baseline behavior.** The existing Pro pipeline only sends fast
  `SIL` candidates to the LLM; fast `TUT` results never reach the model. It
  therefore cannot recover fast false negatives, and on the multilingual
  holdout it inherits fast false deletes unless the LLM happens to reject them;
  also `qwen3.5:2b/4b` rejected some true fast SIL candidates on the English
  fixture, lowering recall. Results use the project's exact prompt/parser and
  Ollama quantization (`mxfp8`/`nvfp4`), while d1/decider/NLI run BF16/FP16 via
  transformers/decider-ai; quantization differences are a confound.
- **Model limitations.** d1-2B card does not list Turkish; d1-omni-600M card
  lists Turkish; d1-3B does not. `Mapika/decider-2b/4b` cards declare English
  only and note non-commercial subsets in training-source notes (legal review
  advised despite Apache-2.0 weights). `GLiClass modern-base-v3.0` card has no
  multilingual/Turkish claim and produced no useful safe operating point on
  dev; `mDeBERTa-xnli` is multilingual incl. Turkish but was near-constant on
  this domain with our prompt. Zero-shot prompt/label wording materially affects
  probabilities; a single prompt template was used for all candidates. Remote
  code for d1 is pinned by commit hash but still executes upstream code, and
  the LFM license is non-OSI with a USD 10M commercial revenue cap.
- **Measurement caveats.** Latency is single-mail sequential warm latency on
  Apple M5 via MPS/Ollama, not batched/production latency; Ollama end-to-end
  means include fast-only mails with no LLM call (median is therefore near
  fast-only). Memory for transformers models is process RSS + MPS driver
  allocated memory; MPS/ROCm/CPU allocator accounting differs, and GLiClass's
  pipeline allocated almost no MPS memory in our run (likely executed on CPU
  path), so its RSS is reported. Ollama memory is the model size reported by
  `/api/ps`, not a full server peak RSS. `stress`/OOM, concurrent requests,
  batching, and long/attachment/MIME mails were not tested.
- **No CLI wiring yet.** `decision.py` is intentionally not connected to the
  CLI; attachment/whitelist/safety-guard protections and error→`TUT` are unit
  tested, but end-to-end IMAP/CLI behavior is unchanged. Also note `hybrid` in
  this benchmark is "fast SIL accepted + model for remaining unprotected mails"
  (a more aggressive hybrid than old Pro's verify-only-SIL-candidates shape);
  both are reported separately.
