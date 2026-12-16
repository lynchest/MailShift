"""Evaluation-only probability providers for MailShift's decision-model benchmark.

All providers expose a minimal ``score(meta) -> P(junk) in [0, 1]`` interface
and pin their upstream commit hash. Heavy imports are lazy so the script can
list metadata without loading a model.

These adapters are benchmark glue; the production-safe backend lives in
``mailshift.core.analyzers.decision``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mailshift.models.models import MailMeta

# Pinned revisions read from Hugging Face API on 2026-12-16.
REVISIONS = {
    "LiquidAI/d1-2B": "8d1a2371d74692795ed438fef5c425f2978c80f0",
    "LiquidAI/d1-omni-600M": "02b55d7076f15129e59ab3f94783f32c4b088674",
    "LiquidAI/d1-3B": "05b80faf55536582ad5ffb2da7456f6a653acf71",
    "Mapika/decider-2b": "7614a6c7ea5a047aa7d7bcfb1a0015469381c3e3",
    "Mapika/decider-4b": "585473dec4fa93f0325c2bf02dda7273b61f44c1",
    "knowledgator/gliclass-modern-base-v3.0": "ac369222ca4375ca66ebaf7fb5220f223514c035",
    "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli": "8adb042d524ecd5c26d3e3ba0e3fbcf7e2d0864c",
}

JUNK_LABEL = "junk email"
KEEP_LABEL = "important email"

DECIDER_QUESTION = (
    "Is this email junk or unwanted bulk mail (newsletter, marketing, promotion, "
    "or spam) that the user can safely delete? Answer yes for junk; answer no for "
    "personal, work, transactional, invoice, bank, OTP/security, shipping, or other "
    "important email."
)
DECIDER_QUESTIONS = [{"question": DECIDER_QUESTION, "options": ["no", "yes"]}]


def mail_text(meta: MailMeta, max_body_chars: int = 4000) -> str:
    body = (meta.body_preview or "")[:max_body_chars]
    return f"Subject: {meta.subject or ''}\nSender: {meta.sender or ''}\nBody: {body}"


@dataclass(frozen=True)
class ProviderMeta:
    name: str
    family: str
    model_id: str
    revision: str
    license: str
    params: str
    languages: str
    notes: str = ""


class EvalProvider:
    def load(self) -> None:
        raise NotImplementedError

    def score(self, meta: MailMeta) -> float:
        raise NotImplementedError


class D1EvalProvider(EvalProvider):
    """Adapter around the production LiquidD1Provider."""

    def __init__(self, model_id: str, local_files_only: bool = True):
        self.model_id = model_id
        self.revision = REVISIONS[model_id]
        self.local_files_only = local_files_only
        self._impl: Any = None

    def load(self) -> None:
        from mailshift.core.analyzers.decision import LiquidD1Provider

        self._impl = LiquidD1Provider(
            self.model_id,
            revision=self.revision,
            local_files_only=self.local_files_only,
        )
        self._impl._load()

    def score(self, meta: MailMeta) -> float:
        return float(self._impl.score(meta))


class DeciderEvalProvider(EvalProvider):
    """Mapika decider (decider-ai) adapter: P(yes) of a yes/no junk question."""

    def __init__(self, repo_id: str, local_files_only: bool = True):
        self.repo_id = repo_id
        self.revision = REVISIONS[repo_id]
        self.local_files_only = local_files_only
        self._path = None
        self._decider = None

    def load(self) -> None:
        from huggingface_hub import snapshot_download
        from decider.infer import Decider

        self._path = snapshot_download(
            self.repo_id,
            revision=self.revision,
            local_files_only=self.local_files_only,
        )
        self._decider = Decider(self._path, device="mps")

    def score(self, meta: MailMeta) -> float:
        out = self._decider.decide(mail_text(meta), DECIDER_QUESTIONS)
        probs = out[0]["probs"]
        return float(probs["yes"])


class GLiClassEvalProvider(EvalProvider):
    """knowledgator GLiClass single-label zero-shot adapter."""

    def __init__(self, repo_id: str, local_files_only: bool = True):
        self.repo_id = repo_id
        self.revision = REVISIONS[repo_id]
        self.local_files_only = local_files_only
        self._pipe = None

    def load(self) -> None:
        from huggingface_hub import snapshot_download
        from transformers import AutoTokenizer
        from gliclass import GLiClassModel, ZeroShotClassificationPipeline

        path = snapshot_download(
            self.repo_id,
            revision=self.revision,
            local_files_only=self.local_files_only,
        )
        model = GLiClassModel.from_pretrained(path)
        tokenizer = AutoTokenizer.from_pretrained(path, add_prefix_space=True)
        self._pipe = ZeroShotClassificationPipeline(
            model,
            tokenizer,
            classification_type="single-label",
            device="mps",
            progress_bar=False,
        )

    def score(self, meta: MailMeta) -> float:
        results = self._pipe(mail_text(meta), [JUNK_LABEL, KEEP_LABEL], threshold=0.0)
        top = results[0][0]
        if top["label"] == JUNK_LABEL:
            return float(top["score"])
        return float(1.0 - float(top["score"]))


class MDeBERTaNliEvalProvider(EvalProvider):
    """Multilingual mDeBERTa zero-shot NLI adapter (MIT, supports Turkish)."""

    def __init__(self, repo_id: str, local_files_only: bool = True):
        self.repo_id = repo_id
        self.revision = REVISIONS[repo_id]
        self.local_files_only = local_files_only
        self._clf = None

    def load(self) -> None:
        from huggingface_hub import snapshot_download
        from transformers import pipeline

        path = snapshot_download(
            self.repo_id,
            revision=self.revision,
            local_files_only=self.local_files_only,
        )
        self._clf = pipeline(
            "zero-shot-classification",
            model=path,
            tokenizer=path,
            device="mps",
        )

    def score(self, meta: MailMeta) -> float:
        out = self._clf(
            mail_text(meta),
            candidate_labels=["junk mail", "important message"],
            hypothesis_template="This email is {}.",
        )
        for label, score in zip(out["labels"], out["scores"]):
            if label == "junk mail":
                return float(score)
        raise ValueError("junk label missing from NLI output")


def make_provider(name: str) -> EvalProvider:
    if name in ("d1-2B", "d1-omni-600M", "d1-3B"):
        return D1EvalProvider(f"LiquidAI/{name}")
    if name in ("decider-2b", "decider-4b"):
        return DeciderEvalProvider(f"Mapika/{name}")
    if name in ("gliclass-modern-base-v3.0", "gliclass"):
        return GLiClassEvalProvider("knowledgator/gliclass-modern-base-v3.0")
    if name in ("mdeberta-xnli", "mdeberta"):
        return MDeBERTaNliEvalProvider("MoritzLaurer/mDeBERTa-v3-base-mnli-xnli")
    raise ValueError(f"Unknown probability provider: {name}")


PROVIDER_CATALOG: dict[str, ProviderMeta] = {
    "fast": ProviderMeta(
        "fast", "heuristics", "MailShift fast_analyze", "n/a", "MIT (MailShift)",
        "0", "en/tr regex list", "Existing two-phase fast heuristic baseline",
    ),
    "d1-2B": ProviderMeta(
        "d1-2B", "decision-model", "LiquidAI/d1-2B", REVISIONS["LiquidAI/d1-2B"],
        "LFM Open License v1.0 (non-OSI, $10M revenue commercial cap)", "1.92B",
        "en, ar, zh, fr, de, it, ja, ko, pt, es, vi, th, id, hi, ru, pl",
        "Zero-output calibrated noul decisions, remote code",
    ),
    "d1-omni-600M": ProviderMeta(
        "d1-omni-600M", "decision-model", "LiquidAI/d1-omni-600M",
        REVISIONS["LiquidAI/d1-omni-600M"],
        "LFM Open License v1.0 (non-OSI, $10M revenue commercial cap)", "587M",
        "en, de, es, fr, it, nl, pl, pt, ar, hi, ja, ru, tr, vi, zh",
        "Zero-output calibrated noul decisions, remote code; card lists tr",
    ),
    "d1-3B": ProviderMeta(
        "d1-3B", "decision-model", "LiquidAI/d1-3B", REVISIONS["LiquidAI/d1-3B"],
        "LFM Open License v1.0 (non-OSI, $10M revenue commercial cap)", "3.12B",
        "ar, zh, en, fr, de, hi, id, it, ja, ko, pl, pt, ru, es, th, vi",
        "Older larger d1, remote code",
    ),
    "decider-2b": ProviderMeta(
        "decider-2b", "decision-model", "Mapika/decider-2b (v12)",
        REVISIONS["Mapika/decider-2b"], "Apache-2.0", "2B dense (Qwen3.5-2B-Base)",
        "en", "decider-ai 1.10.0 one-pass probabilities",
    ),
    "decider-4b": ProviderMeta(
        "decider-4b", "decision-model", "Mapika/decider-4b (v3)",
        REVISIONS["Mapika/decider-4b"], "Apache-2.0", "4B dense (Qwen3.5-4B-Base)",
        "en", "decider-ai 1.10.0 one-pass probabilities",
    ),
    "gliclass-modern-base-v3.0": ProviderMeta(
        "gliclass-modern-base-v3.0", "zero-shot-classifier",
        "knowledgator/gliclass-modern-base-v3.0",
        REVISIONS["knowledgator/gliclass-modern-base-v3.0"], "Apache-2.0",
        "151.4M", "English (card does not list multilingual)", "gliclass 0.1.22",
    ),
    "mdeberta-xnli": ProviderMeta(
        "mdeberta-xnli", "zero-shot-NLI",
        "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli",
        REVISIONS["MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"], "MIT",
        "278.8M", "multilingual incl. tr", "transformers pipeline",
    ),
    "qwen3.5:0.8b": ProviderMeta(
        "qwen3.5:0.8b", "generative-pro", "qwen3.5:0.8b (Ollama library)",
        "Ollama manifest d9c89605f39a", "Apache-2.0", "0.8B", "multilingual",
        "Old Pro-mode baseline: real MailShift prompt + parser via Ollama",
    ),
    "qwen3.5:2b": ProviderMeta(
        "qwen3.5:2b", "generative-pro", "qwen3.5:2b (Ollama library)",
        "Ollama manifest dfaf2605162e", "Apache-2.0", "2B", "multilingual",
        "Old Pro-mode baseline: real MailShift prompt + parser via Ollama",
    ),
    "qwen3.5:4b": ProviderMeta(
        "qwen3.5:4b", "generative-pro", "qwen3.5:4b (Ollama library)",
        "Ollama manifest 7f3251fa6878", "Apache-2.0", "4B", "multilingual",
        "Old Pro-mode baseline: real MailShift prompt + parser via Ollama",
    ),
}
