"""Regression tests for adversarial review findings."""
from __future__ import annotations

import importlib.util
import ssl
from pathlib import Path

import pytest

from mailshift.config.config import (
    AppConfig,
    Mode,
    Provider,
    RateLimitConfig,
    build_imap_config,
)
from mailshift.core import engine as engine_module
from mailshift.core.engine import MailEngine


def _cfg(rate_limit: RateLimitConfig | None = None) -> AppConfig:
    imap = build_imap_config(Provider.GMAIL, "u@g.com", "p")
    return AppConfig(
        provider=Provider.GMAIL,
        mode=Mode.FAST,
        imap=imap,
        **({"rate_limit": rate_limit} if rate_limit is not None else {}),
    )


class _FakeIMAP:
    def __init__(self, uidvalidity="10", capabilities=(b"IMAP4REV1", b"UIDPLUS")):
        self.capabilities = capabilities
        self.untagged_responses = (
            {"UIDVALIDITY": [str(uidvalidity).encode()]} if uidvalidity is not None else {}
        )
        self.messages = {}
        self.deleted = []
        self.expunged = False
        self.select_calls = 0

    def select(self, mailbox):
        self.select_calls += 1
        return ("OK", [b"1"])

    def logout(self):
        return ("BYE", [b""])

    def uid(self, command, uids, *args):
        command = command.upper()
        if command == "SEARCH":
            return ("OK", [b""])
        if command == "STORE":
            for uid in uids.split(","):
                self.messages.setdefault(uid, {}).setdefault("flags", set()).add("\\Deleted")
            return ("OK", [b""])
        if command == "EXPUNGE":
            for uid in uids.split(","):
                self.deleted.append(self.messages.pop(uid, None))
            self.expunged = True
            return ("OK", [b""])
        raise AssertionError(command)


def test_regression_delete_aborts_when_uidvalidity_changed_after_connect(monkeypatch):
    """UIDVALIDITY changed after connect/scan; delete_mails must not act on stale UIDs."""
    fake = _FakeIMAP(uidvalidity="10")
    fake.messages = {"1": {"subject": "old promo"}}
    monkeypatch.setattr(engine_module, "_connect", lambda *a, **k: fake)
    engine = MailEngine(_cfg())
    engine.connect()
    assert engine._uidvalidity == "10"

    # Mailbox is recreated/reset after scan: UID 1 now belongs to a different email.
    fake.untagged_responses = {"UIDVALIDITY": [b"20"]}
    fake.messages = {"1": {"subject": "important bank mail"}}

    deleted = engine.delete_mails(["1"])

    assert deleted == []
    assert fake.deleted == []
    assert fake.messages["1"]["subject"] == "important bank mail"
    assert "\\Deleted" not in fake.messages["1"].get("flags", set())
    assert engine.action_cancel_reason is not None
    assert "UIDVALIDITY" in engine.action_cancel_reason


def test_regression_delete_aborts_when_uidvalidity_unverifiable_after_connect(monkeypatch):
    """If UIDVALIDITY cannot be re-verified before a delete, the action is aborted."""
    fake = _FakeIMAP(uidvalidity="10")
    fake.messages = {"1": {"subject": "old promo"}}
    monkeypatch.setattr(engine_module, "_connect", lambda *a, **k: fake)
    engine = MailEngine(_cfg())
    engine.connect()

    fake.untagged_responses = {}
    fake.messages = {"1": {"subject": "important bank mail"}}

    deleted = engine.delete_mails(["1"])

    assert deleted == []
    assert fake.deleted == []
    assert "\\Deleted" not in fake.messages["1"].get("flags", set())
    assert engine.action_cancel_reason is not None
    assert "UIDVALIDITY" in engine.action_cancel_reason


def test_regression_reconnect_without_uidvalidity_aborts(monkeypatch):
    """Reconnect must fail closed when the new connection exposes no UIDVALIDITY."""
    old = _FakeIMAP(uidvalidity="10")
    old.messages = {"1": {"subject": "old"}}

    def failing_store(command, uids, *args):
        raise ssl.SSLEOFError("EOF occurred in violation of protocol")

    old.uid = failing_store

    new = _FakeIMAP(uidvalidity=None)

    connections = iter([old, new])
    monkeypatch.setattr(engine_module, "_connect", lambda *a, **k: next(connections))
    engine = MailEngine(_cfg())
    engine.connect()

    deleted = engine.delete_mails(["1"])

    assert deleted == []
    assert new.untagged_responses == {}
    assert new.expunged is False
    assert "\\Deleted" not in new.messages.get("1", {}).get("flags", set())
    assert engine.action_cancel_reason is not None
    assert "UIDVALIDITY" in engine.action_cancel_reason


def test_regression_expunge_refusal_clears_only_our_deleted_flags():
    """When guarded global EXPUNGE refuses, our \\Deleted flags are undone; foreign ones stay."""
    conn = _FakeIMAP(uidvalidity="10", capabilities=(b"IMAP4REV1",))
    conn.messages = {
        "1": {"subject": "ours", "flags": set()},
        "999": {"subject": "foreign", "flags": {"\\Deleted"}},
    }
    searches = []

    def uid(command, uids, *args):
        command = command.upper()
        if command == "SEARCH":
            searches.append(uids)
            # Pre-check sees no deleted flags; before expunge another client flagged 999.
            return ("OK", [b"" if len(searches) == 1 else b"1 999"])
        if command == "STORE":
            mode = args[0].upper()
            for uid_value in uids.split(","):
                flags = conn.messages.setdefault(uid_value, {}).setdefault("flags", set())
                if mode == "+FLAGS":
                    flags.add("\\Deleted")
                elif mode == "-FLAGS":
                    flags.discard("\\Deleted")
                else:
                    raise AssertionError(mode)
            return ("OK", [b""])
        raise AssertionError(command)

    conn.uid = uid
    conn.expunge = lambda: (_ for _ in ()).throw(AssertionError("expunge must not run"))
    engine = MailEngine(_cfg())
    engine._conn = conn
    engine._uidvalidity = "10"

    result = engine.delete_mails(["1"])

    assert result == []
    assert conn.expunged is False
    assert "\\Deleted" not in conn.messages["1"]["flags"]
    assert "\\Deleted" in conn.messages["999"]["flags"]
    assert engine.action_cancel_reason is not None


def test_regression_expunge_refusal_reports_failed_flag_cleanup():
    """If undoing our \\Deleted flags fails, the cancellation reason says so clearly."""
    conn = _FakeIMAP(uidvalidity="10", capabilities=(b"IMAP4REV1",))
    conn.messages = {"1": {"subject": "ours", "flags": set()}}
    searches = []

    def uid(command, uids, *args):
        command = command.upper()
        if command == "SEARCH":
            searches.append(uids)
            return ("OK", [b"" if len(searches) == 1 else b"1 999"])
        if command == "STORE":
            mode = args[0].upper()
            if mode == "-FLAGS":
                return ("NO", [b"cannot clear flags"])
            for uid_value in uids.split(","):
                conn.messages.setdefault(uid_value, {}).setdefault("flags", set()).add(
                    "\\Deleted"
                )
            return ("OK", [b""])
        raise AssertionError(command)

    conn.uid = uid
    conn.expunge = lambda: (_ for _ in ()).throw(AssertionError("expunge must not run"))
    rl = RateLimitConfig(max_retries=1, retry_backoff=0.0)
    engine = MailEngine(_cfg(rate_limit=rl))
    engine._conn = conn
    engine._uidvalidity = "10"

    result = engine.delete_mails(["1"])

    assert result == []
    assert "\\Deleted" in conn.messages["1"]["flags"]
    reason = (engine.action_cancel_reason or "").lower()
    assert "flags" in reason or "cleanup" in reason or "deleted" in reason
    assert "cleanup" in reason or "temporary deletion flags" in reason or "removing" in reason


def test_regression_remote_plaintext_imap_login_is_refused(monkeypatch):
    """Custom remote host with --no-ssl must not send credentials in cleartext."""
    calls = {"plain": None, "ssl": None, "login": None}

    class FakePlain:
        def __init__(self, host, port, timeout=30):
            calls["plain"] = (host, port)

        def login(self, username, password):
            calls["login"] = (username, password)
            return "OK", [b""]

    class FakeSSL:
        def __init__(self, *a, **k):
            calls["ssl"] = (a, k)

    monkeypatch.setattr(engine_module.imaplib, "IMAP4", FakePlain)
    monkeypatch.setattr(engine_module.imaplib, "IMAP4_SSL", FakeSSL)
    cfg = build_imap_config(
        Provider.CUSTOM,
        "alice",
        "super-secret-password",
        host="imap.example.com",
        port=143,
        use_ssl=False,
    )

    with pytest.raises(ValueError, match="plaintext"):
        engine_module._connect(cfg)

    assert calls["ssl"] is None
    assert calls["plain"] is None
    assert calls["login"] is None


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "127.0.0.2", "::1"])
def test_regression_loopback_plaintext_imap_login_is_allowed(monkeypatch, host):
    calls = {"plain": None, "login": None}

    class FakePlain:
        def __init__(self, host_arg, port, timeout=30):
            calls["plain"] = (host_arg, port)

        def login(self, username, password):
            calls["login"] = (username, password)
            return "OK", [b""]

    monkeypatch.setattr(engine_module.imaplib, "IMAP4", FakePlain)
    cfg = build_imap_config(
        Provider.CUSTOM,
        "alice",
        "bridge-pass",
        host=host,
        port=1143,
        use_ssl=False,
    )

    engine_module._connect(cfg)

    assert calls["plain"] == (host, 1143)
    assert calls["login"] == ("alice", "bridge-pass")


def test_regression_plaintext_remote_requires_explicit_env_opt_out(monkeypatch):
    calls = {"plain": None, "login": None}

    class FakePlain:
        def __init__(self, host, port, timeout=30):
            calls["plain"] = (host, port)

        def login(self, username, password):
            calls["login"] = (username, password)
            return "OK", [b""]

    monkeypatch.setattr(engine_module.imaplib, "IMAP4", FakePlain)
    monkeypatch.setenv("MAILSHIFT_ALLOW_PLAINTEXT", "1")
    cfg = build_imap_config(
        Provider.CUSTOM,
        "alice",
        "legacy-pass",
        host="imap.example.com",
        port=143,
        use_ssl=False,
    )

    engine_module._connect(cfg)

    assert calls["plain"] == ("imap.example.com", 143)
    assert calls["login"] == ("alice", "legacy-pass")


def test_regression_installed_wheel_migrates_both_legacy_locations(tmp_path):
    """Installed wheels migrate from both site-packages/mailshift and its old parent root."""
    prefix = tmp_path / "venv"
    package_dir = prefix / "lib" / "python3.13" / "site-packages" / "mailshift"
    utils_dir = package_dir / "utils"
    utils_dir.mkdir(parents=True)
    paths_copy = utils_dir / "paths.py"
    paths_copy.write_text(
        Path("src/mailshift/utils/paths.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    # Bundled wheel keyword defaults (what get_default_keyword_path sees).
    (package_dir / "whitelist.json").write_text('["packaged-default"]', encoding="utf-8")
    (package_dir / "blacklist.json").write_text('{"promotion": ["default"]}', encoding="utf-8")

    # Data written by the pre-change code: Path(__file__).parent.parent.parent.parent
    # from site-packages/mailshift/utils/paths.py == lib/python3.13.
    old_root = Path(paths_copy).parent.parent.parent.parent.resolve()
    assert old_root == (prefix / "lib" / "python3.13").resolve()
    (old_root / "logs").mkdir()
    (old_root / "logs" / "cleanup_log_old.json").write_text("{}", encoding="utf-8")
    (old_root / "mailshift.db").write_bytes(b"legacy-db")
    (old_root / "worker_profiles.json").write_text('{"profile": 1}', encoding="utf-8")
    (old_root / "whitelist.json").write_text('["user-protected-sender"]', encoding="utf-8")

    spec = importlib.util.spec_from_file_location("paths_installed_review", paths_copy)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod._IS_SOURCE_CHECKOUT is False
    data_dir = prefix / "user-data"
    mod.initialize_user_data(data_dir=data_dir)

    assert (data_dir / "mailshift.db").read_bytes() == b"legacy-db"
    assert (data_dir / "logs" / "cleanup_log_old.json").is_file()
    assert (data_dir / "worker_profiles.json").read_text(encoding="utf-8") == '{"profile": 1}'
    # User data from the old install location wins over packaged defaults.
    assert (data_dir / "whitelist.json").read_text(encoding="utf-8") == '["user-protected-sender"]'
    assert (data_dir / "blacklist.json").read_text(encoding="utf-8") == '{"promotion": ["default"]}'
    # Copy only: legacy sources remain untouched.
    assert (old_root / "mailshift.db").read_bytes() == b"legacy-db"
    assert (old_root / "whitelist.json").read_text(encoding="utf-8") == '["user-protected-sender"]'
