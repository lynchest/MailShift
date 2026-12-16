"""
decision.py | Zero-output-token decision-model backend for MailShift.

This backend wraps a probability provider (for example LiquidAI's d1 family
loaded through ``LiquidD1Provider``) behind a small interface:

    provider.score(meta) -> P(junk) in [0, 1]

Safety rules (kept identical to the fast analyzer where they apply):
  * Attachment, whitelist and safety-guard matches always return ``"TUT"``.
  * ``"SIL"`` is returned only when ``P(junk) > threshold``.
  * Any error, missing optional dependency, model failure, invalid probability,
    invalid threshold or cancellation returns ``"TUT"``.

The optional ``decision`` extra (``pip install -e ".[decision]"``) provides
torch/transformers. Importing this module and using a custom/fake provider does
not require torch or transformers.

Model loading security note:
  LiquidAI d1 models ship custom Python code and require
  ``trust_remote_code=True``. That executes code downloaded from Hugging Face,
  so this module always pins a commit-hash revision for known models. Loading a
  revision that is not a pinned commit hash is rejected unless an explicit
  commit-hash revision is supplied by the caller.

License note:
  The LiquidAI d1 models are distributed under the LFM Open License v1.0
  (not an OSI-approved license). It grants copyright/patent rights for
  reproduction, derivative works and distribution, but commercial use is only
  licensed for a legal entity with annual revenue below USD 10,000,000; above
  that threshold commercial use is not licensed. Qualified non-profits are
  exempt for non-commercial/research use. Redistribution must include the
  license, mark modified files, retain attribution/NOTICE notices and must not
  use Liquid AI trademarks beyond customary attribution. The license includes
  a warranty disclaimer, liability limitation and automatic termination on
  breach. See ``docs/decision_backend.md`` for details.
"""

from __future__ import annotations

import importlib.util
import gc
import math
import threading
from typing import Any, Iterable, Protocol, Sequence, runtime_checkable

from ...models.models import MailMeta, ScanResult
from .fast import fast_analyze

# Delete only when the summed probability of the bulk-mail types is above this
# value. Calibrated together with the question below on the synthetic dev split
# and on one real Turkish/English inbox (see benchmarks/TUNING.md); calibrate on
# your own mail before lowering it.
DEFAULT_THRESHOLD = 0.91

# Approximate download size for the default 2B model (bf16 weights + code).
DEFAULT_MODEL_SIZE_LABEL = "~3.6 GB"
DEFAULT_MODEL_LICENSE = "LFM Open License v1.0 (not OSI-approved)"

# Verified commit hashes from the Hugging Face API (model cards checked
# 2026-12-16). Pin revisions because trust_remote_code executes remote code.
PINNED_MODEL_REVISIONS: dict[str, str] = {
    "LiquidAI/d1-2B": "8d1a2371d74692795ed438fef5c425f2978c80f0",
    "LiquidAI/d1-omni-600M": "02b55d7076f15129e59ab3f94783f32c4b088674",
    "LiquidAI/d1-3B": "05b80faf55536582ad5ffb2da7456f6a653acf71",
}

DEFAULT_MODEL_ID = "LiquidAI/d1-2B"

JUNK_QUESTION_NAME = "junk"
# A named-type choice asks the model to separate bulk mail from transactional,
# security and personal messages explicitly.  Dev tuning found this raises
# recall at the same zero-false-delete operating point compared with the older
# yes/no wording (see benchmarks/TUNING.md).
JUNK_DELETE_TYPES = ("promotion", "newsletter", "spam")
JUNK_QUESTION: dict[str, Any] = {
    "type": "choice",
    "instructions": "Which type of email is this?",
    "criteria": {
        "promotion": (
            "Marketing, sales, discount, coupon, or advertising sent to many recipients. "
            "Includes surveys and contests."
        ),
        "newsletter": (
            "Recurring newsletter, digest, or content bulletin sent to many recipients. "
            "Includes product announcements, feature tips, service news and come-back "
            "reminders."
        ),
        "spam": "Scam, phishing, fraud, or unsolicited spam.",
        "keep": (
            "Personal or work conversation, receipt, invoice, order, shipping, bank or "
            "payment notice, security alert, verification or OTP code, appointment, "
            "school, government, or a single notification about this recipient's account. "
            "Includes messages from people, welcome mail, expiry and renewal notices, "
            "activity summaries, one-time login codes, and the status of your own "
            "listings or posts."
        ),
    },
}


@runtime_checkable
class JunkProbabilityProvider(Protocol):
    """Small provider interface: return P(junk) in [0, 1] for a mail.

    Implementations may raise on failure; the analyzer converts every failure
    into a safety-first ``"TUT"`` decision.
    """

    def score(self, meta: MailMeta) -> float:
        ...


def decision_dependencies_available() -> bool:
    """Return True when the optional decision-extra packages are importable.

    Checks every package declared by the ``decision`` extra (torch,
    transformers, torchvision, pillow) via ``find_spec`` so the check stays
    cheap and never imports torch.
    """
    return all(
        importlib.util.find_spec(name) is not None
        for name in ("torch", "transformers", "torchvision", "PIL")
    )


def is_model_cached(
    model_id: str = DEFAULT_MODEL_ID,
    revision: str | None = None,
) -> bool:
    """Return True when the model snapshot is already in the Hugging Face cache."""
    if revision is None:
        revision = PINNED_MODEL_REVISIONS.get(model_id)
    if not revision:
        return False
    try:
        from huggingface_hub import snapshot_download

        snapshot_download(
            model_id,
            revision=revision,
            local_files_only=True,
        )
        return True
    except Exception:
        return False


def is_valid_threshold(threshold: Any) -> bool:
    """Return True for a finite probability threshold in [0, 1]."""
    try:
        value = float(threshold)
    except (TypeError, ValueError):
        return False
    return math.isfinite(value) and 0.0 <= value <= 1.0


def coerce_probability(value: Any) -> float:
    """Validate and convert a provider answer to a probability in [0, 1]."""
    if isinstance(value, bool):
        raise ValueError("boolean is not a probability")
    probability = float(value)
    if not math.isfinite(probability) or probability < 0.0 or probability > 1.0:
        raise ValueError("probability must be finite and between 0 and 1")
    return probability


def protected_result(meta: MailMeta) -> ScanResult | None:
    """Return a protective TUT result if fast heuristics hard-block deletion.

    Attachment, whitelist and safety-guard matches are preservation rules, not
    deletion rules. A heuristic ``"SIL"`` result is NOT a protection and is left
    for the caller/model to decide.
    """
    fast_result = fast_analyze(meta)
    reason = fast_result.reason or ""
    if fast_result.decision == "TUT" and (
        reason == "has_attachment"
        or reason.startswith("whitelist:")
        or reason.startswith("safe-guard:")
    ):
        return ScanResult(
            mail=meta,
            decision="TUT",
            reason=f"decision:protected:{reason}",
        )
    return None


def decision_from_probability(
    meta: MailMeta,
    probability: Any,
    threshold: float = DEFAULT_THRESHOLD,
) -> ScanResult:
    """Apply the safety-first threshold to a validated probability.

    ``SIL`` only when ``probability > threshold`` (equality keeps the mail).
    Raises ``ValueError`` for invalid probabilities or thresholds; callers that
    need a fallback should use :func:`decision_analyze`.
    """
    if not is_valid_threshold(threshold):
        raise ValueError("threshold must be finite and between 0 and 1")
    p = coerce_probability(probability)
    if p > float(threshold):
        return ScanResult(mail=meta, decision="SIL", reason=f"decision:junk:{p:.4f}")
    return ScanResult(mail=meta, decision="TUT", reason=f"decision:keep:{p:.4f}")


def decision_analyze(
    meta: MailMeta,
    provider: JunkProbabilityProvider,
    threshold: float = DEFAULT_THRESHOLD,
    cancel_event: threading.Event | None = None,
) -> ScanResult:
    """Analyze one mail with a decision-model provider.

    Decision order:
      cancel -> attachment/whitelist/safety-guard (TUT) -> model P(junk) ->
      SIL only above threshold; every exception falls back to TUT.
    """
    try:
        if cancel_event is not None and cancel_event.is_set():
            return ScanResult(mail=meta, decision="TUT", reason="decision:cancelled")
        if not is_valid_threshold(threshold):
            return ScanResult(mail=meta, decision="TUT", reason="decision:error:bad-threshold")

        protected = protected_result(meta)
        if protected is not None:
            return protected

        probability = provider.score(meta)
        return decision_from_probability(meta, probability, threshold)
    except Exception as exc:  # safety-first: never delete on any failure
        return ScanResult(mail=meta, decision="TUT", reason=f"decision:error:{type(exc).__name__}")


def hybrid_analyze(
    meta: MailMeta,
    provider: JunkProbabilityProvider,
    threshold: float = DEFAULT_THRESHOLD,
    cancel_event: threading.Event | None = None,
) -> ScanResult:
    """Pro-style hybrid: fast heuristics first, decision model for the rest.

    * A fast ``"SIL"`` result is accepted immediately.
    * Attachment/whitelist/safety-guard protections return ``"TUT"``.
    * Otherwise the decision model scores the mail with the same threshold.
    * Every exception falls back to ``"TUT"``.
    """
    try:
        if cancel_event is not None and cancel_event.is_set():
            return ScanResult(mail=meta, decision="TUT", reason="decision:cancelled")
        if not is_valid_threshold(threshold):
            return ScanResult(mail=meta, decision="TUT", reason="decision:error:bad-threshold")

        fast_result = fast_analyze(meta)
        reason = fast_result.reason or ""
        if fast_result.decision == "SIL":
            return ScanResult(mail=meta, decision="SIL", reason=f"decision:hybrid:{reason}")
        if reason == "has_attachment" or reason.startswith("whitelist:") or reason.startswith("safe-guard:"):
            return ScanResult(mail=meta, decision="TUT", reason=f"decision:protected:{reason}")

        probability = provider.score(meta)
        return decision_from_probability(meta, probability, threshold)
    except Exception as exc:  # safety-first: never delete on any failure
        return ScanResult(mail=meta, decision="TUT", reason=f"decision:error:{type(exc).__name__}")


def build_mail_state(meta: MailMeta, max_body_chars: int = 4000) -> dict[str, str]:
    """Build the JSON-serializable state sent to a decision model."""
    body = meta.body_preview or ""
    if max_body_chars >= 0:
        body = body[:max_body_chars]
    return {
        "subject": meta.subject or "",
        "sender": meta.sender or "",
        "body_preview": body,
    }


def extract_junk_probability(model_output: Any) -> float:
    """Read P(junk) from a d1 ``system_one`` output.

    The production question is a named-type choice, so P(junk) is the sum of the
    ``promotion``, ``newsletter`` and ``spam`` option probabilities.  A plain
    ``answers.junk.noul`` answer is still accepted for custom providers and
    older model outputs.
    """
    if not isinstance(model_output, dict):
        raise ValueError("model output is not a mapping")
    answers = model_output.get("answers")
    if not isinstance(answers, dict):
        raise ValueError("model output has no answers mapping")
    answer = answers.get(JUNK_QUESTION_NAME)
    if not isinstance(answer, dict):
        raise ValueError("model output has no junk answer")
    probabilities = answer.get("probabilities")
    if isinstance(probabilities, dict):
        total = 0.0
        for option in JUNK_DELETE_TYPES:
            if option not in probabilities:
                raise ValueError(f"model output has no {option} probability")
            total += coerce_probability(probabilities[option])
        return coerce_probability(total)
    if "noul" not in answer:
        raise ValueError("model output has no junk probability")
    return coerce_probability(answer["noul"])


class LiquidD1Provider:
    """LiquidAI d1 ``system_one`` provider (optional torch/transformers extra).

    ``AutoModel.from_pretrained(..., trust_remote_code=True)`` runs the model
    card's custom Python code. A full 40-character commit-hash revision is
    mandatory: known LiquidAI d1 models default to
    :data:`PINNED_MODEL_REVISIONS`; other model IDs must pass an explicit
    commit-hash revision string.
    """

    def __init__(
        self,
        model_id: str = DEFAULT_MODEL_ID,
        *,
        revision: str | None = None,
        device: str | None = None,
        torch_dtype: str | None = None,
        local_files_only: bool = False,
        max_body_chars: int = 4000,
    ) -> None:
        if revision is None:
            revision = PINNED_MODEL_REVISIONS.get(model_id)
        revision = (revision or "").strip()
        if not (
            len(revision) == 40
            and all(ch in "0123456789abcdefABCDEF" for ch in revision)
        ):
            raise ValueError(
                "A full 40-character commit-hash revision is required when "
                "loading a remote-code decision model with "
                "trust_remote_code=True."
            )
        self.model_id = model_id
        self.revision = revision.lower()
        self.device = device
        self.torch_dtype = torch_dtype
        self.local_files_only = local_files_only
        self.max_body_chars = max_body_chars
        self._model: Any = None
        self._torch: Any = None
        self._load_lock = threading.Lock()
        # A single model instance is shared by the worker pool; inference is
        # serialised because the model is not documented as thread-safe.
        self._inference_lock = threading.Lock()

    def _load(self) -> tuple[Any, Any]:
        if self._model is not None:
            return self._model, self._torch
        with self._load_lock:
            if self._model is not None:
                return self._model, self._torch
            try:
                import torch
                from transformers import AutoModel
            except Exception as exc:  # ImportError or broken optional install
                raise RuntimeError(
                    'Decision model dependencies are missing. Install with: '
                    'pip install -e ".[decision]"'
                ) from exc

            device = self.device
            if not device:
                if torch.backends.mps.is_available():
                    device = "mps"
                elif torch.cuda.is_available():
                    device = "cuda"
                else:
                    device = "cpu"

            if self.torch_dtype:
                dtype = getattr(torch, str(self.torch_dtype))
            elif device == "cpu":
                dtype = torch.float32
            elif "omni" in self.model_id.lower():
                dtype = torch.float16
            else:
                dtype = torch.bfloat16

            model = AutoModel.from_pretrained(
                self.model_id,
                revision=self.revision,
                trust_remote_code=True,
                dtype=dtype,
                local_files_only=self.local_files_only,
            )
            model = model.to(device)
            if hasattr(model, "eval"):
                model.eval()
            self._model = model
            self._torch = torch
            return self._model, self._torch

    def score(self, meta: MailMeta) -> float:
        with self._inference_lock:
            model, torch = self._load()
            state = build_mail_state(meta, self.max_body_chars)
            questions = {JUNK_QUESTION_NAME: JUNK_QUESTION}
            with torch.inference_mode():
                output = model.system_one(state, questions)
        return extract_junk_probability(output)

    def score_many(
        self,
        metas: Sequence[MailMeta],
        batch_size: int = 1,
    ) -> list[float]:
        """Score several mails, optionally via ``system_one_batch``.

        With ``batch_size=1`` this is a simple loop over ``score``. Larger
        batches call the model's batched API and preserve input order.
        """
        if batch_size <= 1:
            return [self.score(meta) for meta in metas]

        questions = {JUNK_QUESTION_NAME: JUNK_QUESTION}
        results: list[float] = []
        with self._inference_lock:
            model, torch = self._load()
            for start in range(0, len(metas), batch_size):
                chunk = metas[start : start + batch_size]
                requests = [
                    (build_mail_state(meta, self.max_body_chars), questions)
                    for meta in chunk
                ]
                with torch.inference_mode():
                    outputs = model.system_one_batch(requests)
                results.extend(extract_junk_probability(output) for output in outputs)
        return results

    def score_all(
        self,
        metas: Iterable[MailMeta],
        batch_size: int = 1,
    ) -> list[float]:
        return self.score_many(list(metas), batch_size=batch_size)

    def close(self) -> None:
        """Wait for any inference, then drop the loaded model and cache."""
        with self._inference_lock:
            with self._load_lock:
                torch = self._torch
                self._model = None
                self._torch = None
        if torch is not None:
            try:
                if hasattr(torch, "mps") and torch.backends.mps.is_available():
                    torch.mps.empty_cache()
                elif torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass
        gc.collect()
