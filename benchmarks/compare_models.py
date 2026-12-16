"""Compare Fast rules, generative models and decision models on the same mails.

Every model judges every mail that is not hard-protected (attachment, whitelist,
safety guard), so all models see identical input. Fast rules use their own
decision order. Decision models all get MailShift's question
(``decision.JUNK_QUESTION``).

Usage:  python benchmarks/compare_models.py NAME [NAME ...]

NAME is ``fast``, ``d1``, ``glide``, ``gs1`` or an Ollama model such as
``qwen3.5:4b``. The decision models need different package versions, so run each
in its own virtual environment with MailShift installed (``pip install -e .``):

* d1:    the ``decision`` extra
* glide: torch torchvision transformers==5.17.0 tokenizers==0.23.2
         safetensors==0.8.0 huggingface_hub jinja2 numpy pillow
* gs1:   torch==2.9.1 torchvision==0.24.1 transformers==5.3.0 accelerate
         safetensors typesafe-sdk==0.7.0 pillow

``glide`` and ``gs1`` download and execute third-party model code, pinned below to
the commits that were evaluated. Read that code before you run them.

For decision models two thresholds are printed: MailShift's default (0.95), and
the one with the highest recall that wrongly deletes at most one wanted mail in
the development set. The holdout is never used to choose a threshold.
"""

import json
import statistics
import sys
import time
from pathlib import Path

from mailshift.config.config import OllamaConfig
from mailshift.core.analyzers import decision
from mailshift.core.analyzers.fast import fast_analyze
from mailshift.core.analyzers.pro import pro_analyze
from mailshift.models.models import MailMeta

ROOT = Path(__file__).resolve().parent.parent
DEV = [ROOT / "tests" / "test_ai_dataset.json", ROOT / "benchmarks" / "data" / "turkish_mails.json"]
HOLDOUT = [ROOT / "benchmarks" / "data" / "holdout_mails.json"]

GLIDE = ("fastino/GLiDE-2B", "742ba093a930f229c0e01622aa1c421dc9e2b70b")
GS1 = ("bigai/GS1-2B", "75a6585c091abd1ebf7d6f7785f8721cb773e158")


def load(paths):
    return [item for path in paths for item in json.loads(path.read_text(encoding="utf-8"))]


def to_mail(item):
    return MailMeta(
        uid=str(item["id"]), subject=item["subject"], sender=item["sender"],
        date="", size_bytes=0, body_preview=item["body_preview"], has_attachment=False,
    )


def device():
    import torch

    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def decision_model(name):
    """Return ``state -> model output`` for one decision model."""
    import torch

    questions = {decision.JUNK_QUESTION_NAME: decision.JUNK_QUESTION}
    if name == "d1":
        model, _ = decision.LiquidD1Provider()._load()
        call = lambda state: model.system_one(state, questions)
    elif name == "glide":
        from huggingface_hub import snapshot_download

        path = snapshot_download(GLIDE[0], revision=GLIDE[1])
        sys.path.append(path)
        from glide import Glide

        model = Glide.from_pretrained(path, device=device(), vision=False)
        call = lambda state: model.decide(state=state, questions=questions)
    else:
        from transformers import AutoModel

        model = AutoModel.from_pretrained(
            GS1[0], revision=GS1[1], trust_remote_code=True, dtype=torch.bfloat16
        ).eval().to(device())
        call = lambda state: model.decide(state=state, questions=questions, precision="bf16")

    def ask(state):
        with torch.inference_mode():
            return call(state)

    return ask


def score_all(items, score):
    """Return one score per mail (0 for protected mails) and the median latency."""
    # One unmeasured call so model loading does not count towards latency.
    score(to_mail(items[0]))
    scores, seconds = [], []
    for item in items:
        mail = to_mail(item)
        if decision.protected_result(mail):
            scores.append(0.0)
            continue
        start = time.perf_counter()
        scores.append(score(mail))
        seconds.append(time.perf_counter() - start)
    return scores, statistics.median(seconds)


def report(label, items, flagged, latency):
    junk = [item["expected_decision"] == "SIL" for item in items]
    hits = sum(j and d for j, d in zip(junk, flagged))
    wrong = sum(d and not j for j, d in zip(junk, flagged))
    by_lang = []
    for lang in sorted({item["lang"] for item in items}):
        rows = [(j, d) for item, j, d in zip(items, junk, flagged) if item["lang"] == lang]
        by_lang.append(
            f"{lang} {sum(j and d for j, d in rows)}/{sum(j for j, _ in rows)}"
            f" (wrong {sum(d and not j for j, d in rows)})"
        )
    print(
        f"{label:24} wrong_deletes={wrong}/{len(items) - sum(junk)} "
        f"junk_caught={hits}/{sum(junk)} ({hits / sum(junk):.1%}) "
        f"median_sec={latency:.3f}\n{'':24} {'; '.join(by_lang)}",
        flush=True,
    )


def run(name):
    holdout = load(HOLDOUT)
    if name == "fast":
        report(name, holdout, [fast_analyze(to_mail(i)).decision == "SIL" for i in holdout], 0.0)
    elif name in ("d1", "glide", "gs1"):
        ask = decision_model(name)

        def score(mail):
            return decision.extract_junk_probability(ask(decision.build_mail_state(mail)))

        dev = load(DEV)
        dev_scores, _ = score_all(dev, score)
        wanted = sorted(
            (s for item, s in zip(dev, dev_scores) if item["expected_decision"] != "SIL"),
            reverse=True,
        )
        scores, latency = score_all(holdout, score)
        for threshold in (decision.DEFAULT_THRESHOLD, wanted[1]):
            flagged_dev = [s > threshold for s in dev_scores]
            dev_junk = [item["expected_decision"] == "SIL" for item in dev]
            report(f"{name} @{threshold:.4f}", holdout, [s > threshold for s in scores], latency)
            print(
                f"{'':24} dev: wrong_deletes={sum(d and not j for j, d in zip(dev_junk, flagged_dev))}"
                f"/{len(dev) - sum(dev_junk)} recall={sum(d and j for j, d in zip(dev_junk, flagged_dev)) / sum(dev_junk):.1%}",
                flush=True,
            )
    else:
        cfg = OllamaConfig(model=name)

        def score(mail):
            result = pro_analyze(mail, cfg, backend="ollama")
            if result.reason.startswith(("llm-error", "llm-timeout")):
                raise RuntimeError(f"{name}: {result.reason}")
            return float(result.decision == "SIL")

        scores, latency = score_all(holdout, score)
        report(name, holdout, [s > 0.5 for s in scores], latency)


if __name__ == "__main__":
    for model_name in sys.argv[1:] or ["fast"]:
        run(model_name)
