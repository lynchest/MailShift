import math
import re
import subprocess
import sys
import threading

import pytest

from mailshift.core.analyzers import fast as fast_mod
from mailshift.core.analyzers.decision import (
    DEFAULT_THRESHOLD,
    JUNK_QUESTION,
    PINNED_MODEL_REVISIONS,
    LiquidD1Provider,
    build_mail_state,
    decision_analyze,
    decision_from_probability,
    extract_junk_probability,
    hybrid_analyze,
    protected_result,
)
from mailshift.models.models import MailMeta


class FakeProvider:
    def __init__(self, value=0.0, exc=None):
        self.value = value
        self.exc = exc
        self.calls = 0
        self.metas = []

    def score(self, meta):
        self.calls += 1
        self.metas.append(meta)
        if self.exc is not None:
            raise self.exc
        return self.value


def _mail(**overrides):
    data = {
        "uid": "1",
        "subject": "Tomorrow's meeting notes",
        "sender": "colleague@example.com",
        "body_preview": "Let's meet at 10.",
    }
    data.update(overrides)
    return MailMeta(**data)


def test_default_threshold_is_safety_first():
    assert DEFAULT_THRESHOLD == 0.91
    assert JUNK_QUESTION["type"] == "choice"
    assert set(JUNK_QUESTION["criteria"]) == {"promotion", "newsletter", "spam", "keep"}


@pytest.mark.parametrize(
    "probability,expected",
    [(0.0, "TUT"), (0.5, "TUT"), (0.9099, "TUT"), (0.91, "TUT"), (0.9101, "SIL"), (1.0, "SIL")],
)
def test_threshold_only_deletes_above_threshold(probability, expected):
    result = decision_from_probability(_mail(), probability)
    assert result.decision == expected


def test_decision_analyze_uses_provider_probability():
    meta = _mail()
    high = FakeProvider(0.99)
    assert decision_analyze(meta, high).decision == "SIL"
    assert high.calls == 1

    low = FakeProvider(0.10)
    res = decision_analyze(meta, low)
    assert res.decision == "TUT"
    assert res.reason == "decision:keep:0.1000"


@pytest.mark.parametrize("value", [None, "abc", float("nan"), float("inf"), -0.01, 1.01, True])
def test_invalid_probabilities_fall_back_to_tut(value):
    res = decision_analyze(_mail(), FakeProvider(value))
    assert res.decision == "TUT"
    assert res.reason.startswith("decision:error:")


def test_provider_exception_falls_back_to_tut():
    res = decision_analyze(_mail(), FakeProvider(exc=RuntimeError("boom")))
    assert res.decision == "TUT"
    assert res.reason == "decision:error:RuntimeError"


def test_attachment_always_tut_and_provider_not_called():
    provider = FakeProvider(1.0)
    meta = _mail(has_attachment=True, subject="Big sale!", body_preview="Buy now")
    res = decision_analyze(meta, provider)
    assert res.decision == "TUT"
    assert res.reason == "decision:protected:has_attachment"
    assert provider.calls == 0


def test_whitelist_protection_preserved(monkeypatch):
    monkeypatch.setattr(fast_mod, "WHITELIST_PATTERN", re.compile("banka"))
    provider = FakeProvider(1.0)
    meta = _mail(subject="Banka bildirimi", sender="info@bank.com", body_preview="Kampanya")
    res = decision_analyze(meta, provider)
    assert res.decision == "TUT"
    assert res.reason.startswith("decision:protected:whitelist:")
    assert provider.calls == 0


def test_safety_guard_protection_preserved(monkeypatch):
    monkeypatch.setattr(fast_mod, "WHITELIST_PATTERN", re.compile(r"(?!x)x"))
    provider = FakeProvider(1.0)
    meta = _mail(subject="Your verification code is 123456", body_preview="Enter the code")
    res = decision_analyze(meta, provider)
    assert res.decision == "TUT"
    assert res.reason.startswith("decision:protected:safe-guard:")
    assert provider.calls == 0


def test_fast_sil_is_not_a_protection_for_decision_model():
    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(fast_mod, "JUNK_PATTERN", re.compile("indirim"))
        meta = _mail(subject="Buyuk indirim", body_preview="Hemen al")
        res_low = decision_analyze(meta, FakeProvider(0.2))
        res_high = decision_analyze(meta, FakeProvider(0.99))
    finally:
        monkeypatch.undo()
    assert res_low.decision == "TUT"
    assert res_high.decision == "SIL"


def test_hybrid_accepts_fast_sil_without_model_call(monkeypatch):
    monkeypatch.setattr(fast_mod, "JUNK_PATTERN", re.compile("indirim"))
    provider = FakeProvider(exc=AssertionError("must not be called"))
    meta = _mail(subject="Buyuk indirim", body_preview="Hemen al")
    res = hybrid_analyze(meta, provider)
    assert res.decision == "SIL"
    assert res.reason.startswith("decision:hybrid:heuristic:")
    assert provider.calls == 0


def test_hybrid_uses_model_for_unmatched_and_protects_guard(monkeypatch):
    monkeypatch.setattr(fast_mod, "WHITELIST_PATTERN", re.compile(r"(?!x)x"))
    provider = FakeProvider(0.99)
    res = hybrid_analyze(_mail(), provider)
    assert res.decision == "SIL"
    assert provider.calls == 1

    guarded = FakeProvider(0.99)
    res2 = hybrid_analyze(_mail(subject="Your verification code is 123456"), guarded)
    assert res2.decision == "TUT"
    assert guarded.calls == 0


def test_hybrid_provider_error_falls_back_to_tut():
    res = hybrid_analyze(_mail(), FakeProvider(exc=ValueError("bad")))
    assert res.decision == "TUT"
    assert res.reason == "decision:error:ValueError"


def test_cancel_event_and_invalid_threshold():
    event = threading.Event()
    event.set()
    provider = FakeProvider(1.0)
    assert decision_analyze(_mail(), provider, cancel_event=event).reason == "decision:cancelled"
    assert provider.calls == 0

    for bad in (-0.1, 1.1, float("nan"), "x", None):
        res = decision_analyze(_mail(), provider, threshold=bad)
        assert res.decision == "TUT"
        assert res.reason == "decision:error:bad-threshold"
        assert provider.calls == 0


def test_threshold_boundaries_zero_and_one():
    assert decision_analyze(_mail(), FakeProvider(0.0), threshold=0.0).decision == "TUT"
    assert decision_analyze(_mail(), FakeProvider(0.0001), threshold=0.0).decision == "SIL"
    assert decision_analyze(_mail(), FakeProvider(1.0), threshold=1.0).decision == "TUT"


def test_protected_result_ignores_no_match():
    assert protected_result(_mail()) is None


def test_build_state_truncates_and_preserves_turkish():
    meta = _mail(subject="Doğrulama", body_preview="ğüşiöç" * 10)
    state = build_mail_state(meta, max_body_chars=5)
    assert state["subject"] == "Doğrulama"
    assert state["body_preview"] == "ğüşiöç"[:5]


def test_extract_junk_probability():
    out = {"answers": {"junk": {"noul": 0.75}}, "usage": {"output_tokens": 0}}
    assert extract_junk_probability(out) == 0.75
    choice = {
        "answers": {
            "junk": {
                "probabilities": {
                    "promotion": 0.30,
                    "newsletter": 0.20,
                    "spam": 0.10,
                    "keep": 0.40,
                }
            }
        }
    }
    assert extract_junk_probability(choice) == pytest.approx(0.60)
    for bad in [None, {}, {"answers": {}}, {"answers": {"junk": {}}}]:
        with pytest.raises(ValueError):
            extract_junk_probability(bad)
    with pytest.raises(ValueError):
        extract_junk_probability({"answers": {"junk": {"probabilities": {"promotion": 0.9}}}})


def test_pinned_revisions_are_full_commit_hashes():
    for model_id, revision in PINNED_MODEL_REVISIONS.items():
        assert len(revision) == 40
        assert all(ch in "0123456789abcdef" for ch in revision)
    with pytest.raises(ValueError):
        LiquidD1Provider("someone/unknown-model")


def test_provider_loads_pinned_revision_with_trust_remote_code(monkeypatch):
    transformers = pytest.importorskip("transformers")

    captured = {}

    class FakeModel:
        def to(self, device):
            return self

        def eval(self):
            return self

        def system_one(self, state, questions):
            captured["state"] = state
            captured["questions"] = questions
            return {
                "answers": {
                    "junk": {
                        "probabilities": {
                            "promotion": 0.50,
                            "newsletter": 0.30,
                            "spam": 0.18,
                            "keep": 0.02,
                        }
                    }
                }
            }

    def fake_from_pretrained(model_id, **kwargs):
        captured["model_id"] = model_id
        captured["kwargs"] = kwargs
        return FakeModel()

    monkeypatch.setattr(transformers.AutoModel, "from_pretrained", fake_from_pretrained)
    provider = LiquidD1Provider(local_files_only=True)
    res = decision_analyze(_mail(), provider)
    assert res.decision == "SIL"
    assert captured["model_id"] == "LiquidAI/d1-2B"
    assert captured["kwargs"]["revision"] == PINNED_MODEL_REVISIONS["LiquidAI/d1-2B"]
    assert captured["kwargs"]["trust_remote_code"] is True
    assert captured["kwargs"]["local_files_only"] is True
    assert captured["questions"]["junk"]["type"] == "choice"


def test_score_many_batch_preserves_order_with_injected_model():
    class FakeModel:
        def __init__(self):
            self.calls = 0

        def system_one_batch(self, requests):
            self.calls += 1
            return [{"answers": {"junk": {"noul": i / 10}}} for i in range(len(requests))]

    class FakeInferenceMode:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class FakeTorch:
        @staticmethod
        def inference_mode():
            return FakeInferenceMode()

    provider = LiquidD1Provider()
    provider._model = FakeModel()
    provider._torch = FakeTorch()
    metas = [_mail(uid=str(i)) for i in range(5)]
    scores = provider.score_many(metas, batch_size=2)
    assert scores == [0.0, 0.1, 0.0, 0.1, 0.0]
    assert provider._model.calls == 3


def test_module_imports_and_runs_without_torch_or_transformers():
    code = r"""
import builtins, sys
real_import = builtins.__import__
def blocked(name, *args, **kwargs):
    if name.split(".")[0] in {"torch", "transformers"}:
        raise ImportError("blocked: " + name)
    return real_import(name, *args, **kwargs)
builtins.__import__ = blocked
sys.path.insert(0, "src")
from mailshift.models.models import MailMeta
from mailshift.core.analyzers.decision import decision_analyze, LiquidD1Provider
class Fake:
    def score(self, meta):
        return 0.99
meta = MailMeta(uid="1", subject="Weekly newsletter", sender="a@b.com", body_preview="Deals")
assert decision_analyze(meta, Fake()).decision == "SIL"
provider = LiquidD1Provider()
assert provider.revision == "8d1a2371d74692795ed438fef5c425f2978c80f0"
res = decision_analyze(meta, provider)
assert res.decision == "TUT"
assert res.reason.startswith("decision:error:")
print("OK")
"""
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=str(__import__("pathlib").Path(__file__).resolve().parents[1]),
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "OK"


def test_decision_from_probability_rejects_invalid_inputs():
    with pytest.raises(ValueError):
        decision_from_probability(_mail(), float("nan"))
    with pytest.raises(ValueError):
        decision_from_probability(_mail(), 0.5, threshold=1.5)
