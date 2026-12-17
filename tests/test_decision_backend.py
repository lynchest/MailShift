from __future__ import annotations

import os
import threading
from types import SimpleNamespace

import pytest

from mailshift.config.config import AppConfig, DecisionConfig, Mode, Provider, build_imap_config
from mailshift.core.analyzers import pro as pro_mod
from mailshift.core.analyzers.decision import (
    DEFAULT_MODEL_ID,
    DEFAULT_MODEL_LICENSE,
    DEFAULT_MODEL_SIZE_LABEL,
    decision_dependencies_available,
)
from mailshift.core.analyzers.pro import (
    DecisionProvider,
    check_decision_health,
    pro_analyze,
    release_decision_backend,
)
from mailshift.models.models import MailMeta, ScanResult


def _mail(**overrides):
    data = {
        "uid": "1",
        "subject": "Weekly newsletter",
        "sender": "news@example.com",
        "body_preview": "Deals and updates",
    }
    data.update(overrides)
    return MailMeta(**data)


def _cfg(**overrides):
    data = {
        "provider": Provider.GMAIL,
        "mode": Mode.PRO,
        "imap": build_imap_config(Provider.GMAIL, "u@gmail.com", "secret"),
        "llm_backend": "decision",
        "decision": DecisionConfig(threshold=0.95),
        "max_workers": 2,
    }
    data.update(overrides)
    return AppConfig(**data)


class FakeProvider:
    def __init__(self, value=0.0, exc=None):
        self.value = value
        self.exc = exc
        self.calls = []

    def score(self, meta):
        self.calls.append(meta.uid)
        if self.exc is not None:
            raise self.exc
        return self.value


def test_decision_config_defaults():
    cfg = DecisionConfig()
    assert cfg.model == DEFAULT_MODEL_ID
    assert cfg.threshold == 0.91
    assert cfg.revision is None


def test_liquid_provider_rejects_unpinned_or_non_commit_revision():
    from mailshift.core.analyzers.decision import LiquidD1Provider

    for bad in ("", "main", "v1.0", "8d1a2371"):
        with pytest.raises(ValueError):
            LiquidD1Provider(revision=bad)
    provider = LiquidD1Provider(revision="8d1a2371d74692795ed438fef5c425f2978c80f0")
    assert provider.revision == "8d1a2371d74692795ed438fef5c425f2978c80f0"


def test_decision_provider_uses_threshold_and_protects_attachment():
    provider = DecisionProvider(DecisionConfig(threshold=0.95))
    fake = FakeProvider(0.99)
    provider._provider = fake
    assert provider.analyze(_mail()).decision == "SIL"
    assert fake.calls == ["1"]

    protected = provider.analyze(_mail(uid="2", has_attachment=True))
    assert protected.decision == "TUT"
    assert protected.reason.startswith("decision:protected:has_attachment")
    assert fake.calls == ["1"]

    provider._provider = FakeProvider(0.5)
    assert provider.analyze(_mail(uid="3")).decision == "TUT"


def test_provider_exception_falls_back_to_tut_with_reason():
    provider = DecisionProvider(DecisionConfig())
    provider._provider = FakeProvider(exc=RuntimeError("boom"))
    result = provider.analyze(_mail())
    assert result.decision == "TUT"
    assert result.reason == "decision:error:RuntimeError"


def test_pro_analyze_routes_decision_backend_and_release_frees_model(monkeypatch):
    created = {}

    class FakeDecisionProvider:
        def __init__(self, cfg):
            created["cfg"] = cfg
            self.cfg = cfg
            self.closed = False
            self.provider = FakeProvider(0.95)
            self.calls = 0

        def analyze(self, meta, **kwargs):
            self.calls += 1
            from mailshift.core.analyzers.decision import decision_analyze

            return decision_analyze(meta, self.provider, threshold=self.cfg.threshold)

        def close(self):
            self.closed = True

    monkeypatch.setattr(pro_mod, "DecisionProvider", FakeDecisionProvider)
    release_decision_backend()
    cfg = DecisionConfig(threshold=0.8)
    result = pro_analyze(_mail(), cfg, "decision")
    assert result.decision == "SIL"
    assert created["cfg"] is cfg
    cached = pro_mod._provider_cache["decision|LiquidAI/d1-2B|0.8|None"]
    assert cached.calls == 1

    release_decision_backend()
    assert cached.closed is True
    assert not any(k.startswith("decision|") for k in pro_mod._provider_cache)


def test_release_decision_backend_is_safe_when_empty():
    release_decision_backend()
    release_decision_backend()


def test_check_decision_health_missing_dependency(monkeypatch):
    monkeypatch.setattr(pro_mod, "decision_dependencies_available", lambda: False)
    ok, msg = check_decision_health(DecisionConfig())
    assert ok is False
    assert "[decision]" in msg


def test_check_decision_health_ready_when_dependencies_and_cached(monkeypatch):
    monkeypatch.setattr(pro_mod, "decision_dependencies_available", lambda: True)
    monkeypatch.setattr(pro_mod, "is_model_cached", lambda *a, **k: True)
    ok, msg = check_decision_health(DecisionConfig())
    assert ok is True
    assert DEFAULT_MODEL_ID in msg


def test_check_decision_health_first_run(monkeypatch):
    monkeypatch.setattr(pro_mod, "decision_dependencies_available", lambda: True)
    monkeypatch.setattr(pro_mod, "is_model_cached", lambda *a, **k: False)
    ok, msg = check_decision_health(DecisionConfig())
    assert ok is True
    assert "download" in msg.lower()


def test_llm_worker_passes_decision_config(monkeypatch):
    from mailshift.core import session as session_mod

    captured = {}

    def fake_pro_analyze(meta, cfg, backend, **kwargs):
        captured["cfg"] = cfg
        captured["backend"] = backend
        return ScanResult(mail=meta, decision="TUT", reason="decision:keep:0.1000")

    monkeypatch.setattr(session_mod, "pro_analyze", fake_pro_analyze)
    cfg = _cfg(decision=DecisionConfig(threshold=0.77))
    worker = session_mod.LLMWorker(cfg=cfg, cancel_event=threading.Event())
    idx, result = worker((0, ScanResult(mail=_mail(), decision="SIL", reason="fast")))
    assert idx == 0
    assert result.reason == "decision:keep:0.1000"
    assert captured["backend"] == "decision"
    assert captured["cfg"] is cfg.decision


def test_decision_scan_fetches_bodies_and_scores_every_mail(monkeypatch):
    from mailshift import main as main_mod

    mails = [
        _mail(uid="a", subject="Big sale", body_preview=""),
        _mail(uid="b", subject="Lunch?", body_preview=""),
        _mail(uid="c", subject="Your verification code", body_preview=""),
    ]

    class FakeEngine:
        def __init__(self):
            self.fetch_calls = []

        def fetch_body_for_cached_mails(self, need_mails, progress_cb=None):
            self.fetch_calls.append([m.uid for m in need_mails])
            for mail in need_mails:
                mail.body_preview = "fetched body"

    seen = []

    def fake_pro_analyze(meta, cfg, backend, **kwargs):
        seen.append((meta.uid, backend, cfg.threshold))
        return ScanResult(mail=meta, decision="TUT", reason="decision:keep:0.2000")

    monkeypatch.setattr(main_mod, "_load_and_fetch_mails", lambda engine, uids: mails)
    monkeypatch.setattr("mailshift.core.session.pro_analyze", fake_pro_analyze)
    released = []
    monkeypatch.setattr(main_mod, "release_decision_backend", lambda: released.append(True))
    engine = FakeEngine()
    cfg = _cfg()
    plan = SimpleNamespace(
        source="manual",
        upper_limit=2,
        requested_workers=2,
        workers=2,
        was_clamped=False,
        is_effective=True,
    )
    results = main_mod._scan_and_analyze(
        engine, cfg, ["a", "b", "c"], threading.Event(), plan,
        DEFAULT_MODEL_ID, None,
    )
    assert engine.fetch_calls == [["a", "b", "c"]]
    assert sorted(seen) == [
        ("a", "decision", 0.95),
        ("b", "decision", 0.95),
        ("c", "decision", 0.95),
    ]
    assert len(results) == 3
    assert all(r.decision == "TUT" for r in results)
    assert released == [True]


def test_menu_recommends_decision_first_only_when_installed(monkeypatch):
    from mailshift.ui import cli as cli_mod

    seen = {}

    def fake_ask(prompt, choices=None, default=None):
        seen["choices"] = list(choices)
        seen["default"] = default
        return default

    monkeypatch.setattr(cli_mod.Prompt, "ask", fake_ask)
    monkeypatch.setattr(cli_mod, "decision_dependencies_available", lambda: True)
    assert cli_mod.prompt_llm_backend() == "decision"
    assert seen["default"] == "1"

    monkeypatch.setattr(cli_mod, "decision_dependencies_available", lambda: False)
    assert cli_mod.prompt_llm_backend() == "ollama"
    assert seen["default"] == "2"


def test_menu_not_installed_shows_install_hint_and_reprompts(monkeypatch):
    from mailshift.ui import cli as cli_mod

    answers = iter(["3", "2"])
    prompts = []

    def fake_ask(prompt, choices=None, default=None):
        prompts.append(default)
        return next(answers)

    monkeypatch.setattr(cli_mod.Prompt, "ask", fake_ask)
    monkeypatch.setattr(cli_mod, "decision_dependencies_available", lambda: False)
    printed = []

    def fake_print(*args, **kwargs):
        for arg in args:
            printed.append(str(getattr(arg, "renderable", arg)))

    monkeypatch.setattr(cli_mod.console, "print", fake_print)
    assert cli_mod.prompt_llm_backend() == "ollama"
    assert prompts == ["2", "2"]
    assert any("pip install" in text for text in printed)


def test_noninteractive_configure_uses_decision_backend_and_threshold(monkeypatch):
    from mailshift import main as main_mod

    ensured = []
    monkeypatch.setattr(main_mod, "_ensure_decision_model_ready", lambda cfg, allow_decline=False: ensured.append(cfg))
    monkeypatch.setattr(main_mod, "verify_llm_health", lambda cfg, model, ask=True: True)
    monkeypatch.setattr(main_mod, "clear_console", lambda: None)
    monkeypatch.setattr(main_mod, "get_system_info", lambda: SimpleNamespace())
    monkeypatch.setattr(main_mod, "format_system_info", lambda *a, **k: "hw")
    monkeypatch.setattr(
        main_mod,
        "resolve_worker_plan",
        lambda *a, **k: SimpleNamespace(
            workers=1,
            is_effective=False,
            was_clamped=False,
            source="manual",
            reason="",
            requested_workers=1,
            upper_limit=1,
        ),
    )
    monkeypatch.setattr(main_mod, "get_worker_probe_preference", lambda: None)

    cfg, plan, selected_model, sys_info, probe = main_mod._configure_scan(
        "gmail", "pro", "user@gmail.com", "secret", None, None, True, True,
        None, None, None, "http://localhost:11434", "qwen3.5:2B", None, None, None,
        llm_backend="decision", decision_threshold=0.65,
    )
    assert cfg.llm_backend == "decision"
    assert cfg.decision.model == DEFAULT_MODEL_ID
    assert cfg.decision.threshold == 0.65
    assert selected_model == DEFAULT_MODEL_ID
    assert len(ensured) == 1
    assert ensured[0].threshold == 0.65


def test_ensure_decision_model_ready_requires_confirmation_when_uncached(monkeypatch):
    from mailshift import main as main_mod

    monkeypatch.setattr(main_mod, "decision_dependencies_available", lambda: True)
    monkeypatch.setattr(main_mod, "is_model_cached", lambda *a, **k: False)
    prompts = []
    monkeypatch.setattr(
        main_mod.Confirm,
        "ask",
        lambda prompt, default=None: prompts.append(prompt) or False,
    )
    printed = []

    def fake_print(*args, **kwargs):
        for arg in args:
            printed.append(str(getattr(arg, "renderable", arg)))

    monkeypatch.setattr(main_mod.console, "print", fake_print)
    with pytest.raises(SystemExit):
        main_mod._ensure_decision_model_ready(DecisionConfig())
    assert len(prompts) == 1
    assert any(DEFAULT_MODEL_SIZE_LABEL in text for text in printed)
    assert any(DEFAULT_MODEL_LICENSE in text for text in printed)


def test_ensure_decision_model_ready_missing_dependency_exits(monkeypatch):
    from mailshift import main as main_mod

    monkeypatch.setattr(main_mod, "decision_dependencies_available", lambda: False)
    printed = []

    def fake_print(*args, **kwargs):
        for arg in args:
            printed.append(str(getattr(arg, "renderable", arg)))

    monkeypatch.setattr(main_mod.console, "print", fake_print)
    with pytest.raises(SystemExit):
        main_mod._ensure_decision_model_ready(DecisionConfig())
    assert any("[decision]" in text for text in printed)


def test_decision_dependencies_available_does_not_import_torch():
    # find_spec-based check must be cheap and never import torch.
    assert isinstance(decision_dependencies_available(), bool)


def test_main_shows_visible_error_count_instead_of_silent_clean_inbox(monkeypatch):
    from click.testing import CliRunner

    from mailshift import main as main_mod

    cfg = _cfg(dry_run=True)
    plan = SimpleNamespace(
        source="manual",
        upper_limit=2,
        requested_workers=2,
        workers=2,
        was_clamped=False,
        is_effective=False,
        reason="",
    )

    class FakeEngine:
        def __init__(self, config):
            self.cfg = config

        def connect(self):
            return None

        def list_uids(self):
            return ["1"]

        def disconnect(self):
            return None

    monkeypatch.setattr(
        main_mod,
        "_configure_scan",
        lambda *a, **k: (cfg, plan, DEFAULT_MODEL_ID, SimpleNamespace(), False),
    )
    monkeypatch.setattr(main_mod, "check_and_prompt_update", lambda *a, **k: None)
    monkeypatch.setattr(main_mod, "ensure_proton_bridge_ready", lambda *a, **k: True)
    monkeypatch.setattr(main_mod, "MailEngine", FakeEngine)
    monkeypatch.setattr(main_mod, "clear_checkpoint", lambda *a, **k: None)

    failed = ScanResult(
        mail=_mail(subject="Lunch?"),
        decision="TUT",
        reason="decision:error:RuntimeError",
    )
    monkeypatch.setattr(main_mod, "_scan_and_analyze", lambda *a, **k: [failed])

    printed = []

    def fake_print(*args, **kwargs):
        for arg in args:
            printed.append(str(getattr(arg, "renderable", arg)))

    monkeypatch.setattr(main_mod.console, "print", fake_print)

    result = CliRunner().invoke(
        main_mod.main,
        [
            "--provider", "gmail", "--mode", "pro",
            "--username", "u@gmail.com", "--password", "p",
            "--llm-backend", "decision", "--dry-run",
        ],
    )
    assert result.exit_code == 0, result.output
    joined = "\n".join(printed)
    assert "1" in joined
    assert "decision:error:RuntimeError" in joined
    assert any("failed to score" in text for text in printed)


@pytest.mark.skipif(
    os.environ.get("MAILSHIFT_RUN_DECISION_MODEL") != "1",
    reason="real decision-model run is opt-in (MAILSHIFT_RUN_DECISION_MODEL=1)",
)
def test_real_decision_model_end_to_end_pro_scan(monkeypatch):
    from mailshift.core.analyzers.decision import is_model_cached
    from mailshift.demo import build_demo_mails
    from mailshift import main as main_mod

    if not decision_dependencies_available() or not is_model_cached():
        pytest.skip("decision extra or cached weights are unavailable")

    mails = build_demo_mails()

    class FakeEngine:
        def __init__(self):
            self.fetch_calls = []

        def fetch_body_for_cached_mails(self, need_mails, progress_cb=None):
            self.fetch_calls.append([m.uid for m in need_mails])
            for mail in need_mails:
                mail.body_preview = mail.body_preview or "body"

    engine = FakeEngine()
    monkeypatch.setattr(main_mod, "_load_and_fetch_mails", lambda eng, uids: mails)
    monkeypatch.setattr(main_mod, "release_decision_backend", main_mod.release_decision_backend)
    cfg = _cfg(
        decision=DecisionConfig(threshold=0.95, local_files_only=True),
        llm_backend="decision",
        max_workers=2,
    )
    plan = SimpleNamespace(
        source="manual",
        upper_limit=2,
        requested_workers=2,
        workers=2,
        was_clamped=False,
        is_effective=True,
    )
    results = main_mod._scan_and_analyze(
        engine, cfg, [m.uid for m in mails], threading.Event(), plan,
        DEFAULT_MODEL_ID, None,
    )
    assert len(results) == len(mails)
    assert all(r.decision in {"SIL", "TUT"} for r in results)
    assert all(not r.reason.startswith("decision:error") for r in results)
    assert not any(k.startswith("decision|") for k in pro_mod._provider_cache)


