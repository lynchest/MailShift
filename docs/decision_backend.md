# Decision-model backend (LiquidAI d1)

`mailshift.core.analyzers.decision` adds a zero-output-token classifier backend
as an alternative to the generative Pro-mode LLM pass. It is wired into the CLI
as the optional `decision` Pro-mode backend (`--llm-backend decision`, or the
first interactive backend entry when the extra is importable).

## Product wiring

- `--mode pro --llm-backend decision` (non-interactive) or choosing the decision
  model in the Pro-menu selects `LiquidAI/d1-2B` with a safety-first threshold of
  `0.71` by default; `--decision-threshold` overrides it in `[0, 1]`.
- Unlike the Ollama/LM Studio Pro path (which only verifies fast `SIL`
  candidates), this backend runs `decision_analyze` for **every** mail that is
  not hard-protected (attachment, whitelist, safety guard). Body previews are
  fetched for every mail lacking one before scoring.
- One model instance is cached and shared by the worker pool; inference is
  serialised with a lock, so parallel workers cannot call the model
  concurrently. The cached model and its memory are released after the scan and
  in the CLI cleanup path.
- A first run announces the download size (`~3.6 GB`) and the non-OSI
  **LFM Open License v1.0**, and requires confirmation before loading. Missing
  dependencies print the install command (`pip install -e ".[decision]"` or
  `pip install "mailshift[decision]"`). If the extra is absent in the
  interactive menu, the decision entry is shown as not installed and Ollama
  remains the default.
- Every scoring failure returns `TUT` with a `decision:error:`/`llm-error:`
  reason; the CLI shows an error panel and count instead of silently reporting
  a clean inbox.

**Honest evaluation caveat:** all measurements are on synthetic repository
fixtures, not real mailboxes. On the independent 320-mail multilingual holdout,
`d1-2B` model-only at threshold `0.71` (chosen on the English dev split) gave
**0 false deletes and 0.333 recall**; the verify-only setup scored 0 false
deletes and 0.200 recall, while fast rules alone gave 12 false deletes. Recall is
low by design because the threshold is safety-first. Calibrate on your own mail
before lowering it.

## Library usage

Install the optional dependencies:

```bash
pip install -e ".[decision]"
```

Use a custom provider (no torch needed) or the LiquidAI d1 provider:

```python
from mailshift.models.models import MailMeta
from mailshift.core.analyzers.decision import (
    DEFAULT_THRESHOLD,
    LiquidD1Provider,
    decision_analyze,
)

provider = LiquidD1Provider()  # defaults to LiquidAI/d1-2B at its pinned commit
result = decision_analyze(meta, provider, threshold=DEFAULT_THRESHOLD)
# result.decision is "SIL" or "TUT"
```

Rules enforced by `decision_analyze`:

- Attachments, whitelist matches and safety-guard matches always return `"TUT"`.
- `"SIL"` only when `P(junk) > threshold`; equality keeps the mail.
- Every exception (missing dependencies, load/inference error, invalid
  probability, invalid threshold, cancellation) returns `"TUT"`.

`hybrid_analyze` preserves the Pro-mode shape: a fast-heuristic `"SIL"` is
accepted immediately, protective rules return `"TUT"`, and all remaining mails
are scored by the decision model.

## Models, revisions and remote code

The d1 models ship custom Python code. `LiquidD1Provider` loads them with
`AutoModel.from_pretrained(..., trust_remote_code=True)`, which **executes
Python code downloaded from Hugging Face**. To prevent silent upstream changes,
known model IDs default to pinned commit-hash revisions:

| Model | Pinned revision | Parameters |
| --- | --- | --- |
| `LiquidAI/d1-2B` (default) | `8d1a2371d74692795ed438fef5c425f2978c80f0` | 1.92B |
| `LiquidAI/d1-omni-600M` | `02b55d7076f15129e59ab3f94783f32c4b088674` | 587M |
| `LiquidAI/d1-3B` | `05b80faf55536582ad5ffb2da7456f6a653acf71` | — |

Unlisted model IDs are rejected unless the caller passes an explicit commit
hash as `revision`. These hashes were read from the Hugging Face API on
2026-12-16.

Per the model cards (verified 2026-12-16), d1-2B and d1-omni-600M are
decision models returning calibrated probabilities from one forward pass with
zero output tokens (`system_one(state, {"junk": {"type": "noul", ...}})`;
`answers.junk.noul = P(yes)`). Both cards say to calibrate decision thresholds
on data from your own use. The listed model languages do **not** include
Turkish; Turkish behaviour is measured separately in
`benchmarks/RESULTS.md` on synthetic data.

The d1 model cards require `transformers>=5.19` (d1-2B) or `>=5.15`
(d1-omni-600M). The `decision` extra pins `transformers>=5.19,<5.20`: as of
2026-12-16, `transformers==5.19.0` loaded d1-2B successfully, while the newer
`transformers==5.27.1` failed at remote-code import because its `kernels`
integration rejected the model's `@use_kernelized_func` usage
(`apply_rotary_pos_emb` is not decorated with `@use_kernel_forward_from_hub`).
The card quick-start also installs `torch`, `torchvision` and `pillow`.

## License: LFM Open License v1.0 (not OSI-approved)

The LiquidAI d1 models are released under the **LFM Open License v1.0**
(`license: other`, `license_name: lfm1.0` on Hugging Face). This is **not an
OSI-approved open-source license**. Key terms as read from the license file
bundled in `LiquidAI/d1-2B` at the pinned revision:

- Copyright and patent grants allow reproduction, derivative works, public
  display/performance, sublicensing and distribution in source or object form.
- **Commercial use is limited:** rights for commercial use are conditioned on
  the licensee (and its legal entity) staying below the **Threshold of
  USD 10,000,000 annual revenue**. Commercial use by a legal entity at or above
  that threshold is not licensed under this agreement.
- **Qualified Non-Profit Organizations** (tax-exempt charitable, scientific,
  testing, literary or educational entities, or equivalent) are exempt from the
  threshold for non-commercial or research purposes.
- Redistribution requires including the license, marking modified files with
  prominent change notices, retaining copyright/patent/attribution notices, and
  including any NOTICE file contents.
- No trademark license is granted beyond customary attribution.
- The license disclaims warranties, limits liability, and terminates
  automatically on breach (requiring cessation and deletion of copies if
  terminated).

This summary is informational, not legal advice. Review the upstream `LICENSE`
before distributing or using the models commercially.

## Evaluation

See `benchmarks/eval_decision.py` and `benchmarks/RESULTS.md` for the
methodology, real measurements, hardware/software versions and limitations.

`benchmarks/eval_decision.py` keeps the provider interface generic and can
evaluate any labelled JSON dataset with the `tests/test_ai_dataset.json` schema
via `--data <path>` (for example `benchmarks/data/holdout_mails.json`), with
optional `--threshold` when applying a threshold already chosen on a dev split.
Alternative benchmark-only adapters live in `benchmarks/eval_providers.py`
(Liquid d1 variants, Mapika decider, GLiClass, mDeBERTa-xnli; the Ollama Pro
baseline runs in `eval_decision.py` itself using the project's real prompt and
parser).

**Default recommendation from the real evaluation (resting mainly on the
independent 320-mail multilingual holdout):** `LiquidAI/d1-2B` in model-only
mode with the safety protections preserved and a safety-first threshold. On the
independent holdout at its dev-selected threshold it had 0 false deletes across
all languages and both hard groups, with higher recall than every other
0-false-delete candidate. The strongest standalone quality model was
`Mapika/decider-4b` (Apache-2.0), but it produced 4 holdout false deletes.
Fast+model hybrids inherited the fast heuristic's 12 holdout false deletes and
the old qwen3.5 Pro baselines produced 10–12 false deletes, so neither is
recommended as the default. Details, tables and limitations are in
`benchmarks/RESULTS.md`.
