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
from mailshift.ui import cli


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


def test_regression_rollback_does_not_store_after_uidvalidity_change():
    conn = _FakeIMAP(uidvalidity="10")
    engine = MailEngine(_cfg())
    engine._conn = conn
    engine._uidvalidity = "10"
    store_calls = []

    def uid(command, uids, *args):
        store_calls.append((command, uids, args))
        conn.untagged_responses = {"UIDVALIDITY": [b"20"]}
        return ("OK", [b""])

    conn.uid = uid

    assert engine.delete_mails(["1"]) == []
    assert store_calls == [("store", "1", ("+FLAGS", r"(\Deleted)"))]


def test_regression_fetching_a_preview_preserves_unread_status():
    conn = _FakeIMAP()
    seen = False

    def uid(command, uids, query):
        nonlocal seen
        assert command == "fetch"
        seen = "BODY.PEEK[]" not in query
        return ("OK", [(b"1 (UID 1 RFC822.SIZE 42", b"Subject: Promo\r\n\r\nHi")])

    conn.uid = uid

    assert engine_module._fetch_mails_bulk(conn, ["1"], fetch_body=True)[0].body_preview == "Hi"
    assert not seen


@pytest.mark.parametrize("cleanup_succeeds", [True, False])
def test_regression_failed_uid_expunge_cleans_up_flags(cleanup_succeeds):
    conn = _FakeIMAP(uidvalidity="10")
    conn.messages = {
        "1": {"subject": "ours", "flags": set()},
        "999": {"subject": "foreign", "flags": {"\\Deleted"}},
    }

    def uid(command, uid, *args):
        if command == "expunge":
            return ("NO", [b"cannot expunge"])
        assert command == "store"
        flags = conn.messages[uid]["flags"]
        if args[0] == "+FLAGS":
            flags.add("\\Deleted")
        elif cleanup_succeeds:
            flags.remove("\\Deleted")
        else:
            return ("NO", [b"cannot clear flags"])
        return ("OK", [b""])

    conn.uid = uid
    rl = RateLimitConfig(max_retries=1, retry_backoff=0.0)
    engine = MailEngine(_cfg(rate_limit=rl))
    engine._conn = conn
    engine._uidvalidity = "10"

    assert engine.delete_mails(["1"]) == []
    assert ("\\Deleted" in conn.messages["1"]["flags"]) != cleanup_succeeds
    assert "\\Deleted" in conn.messages["999"]["flags"]
    if not cleanup_succeeds:
        assert "temporary deletion flags" in engine.action_cancel_reason.lower()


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


def test_regression_login_error_does_not_expose_password(monkeypatch):
    class RefusingIMAP:
        def __init__(self, *args, **kwargs):
            pass

        def login(self, username, password):
            raise engine_module.imaplib.IMAP4.error(f"Rejected {password}")

    monkeypatch.setattr(engine_module.imaplib, "IMAP4_SSL", RefusingIMAP)
    cfg = build_imap_config(Provider.GMAIL, "alice", "fake-password")

    with pytest.raises(RuntimeError, match="IMAP login failed") as err:
        engine_module._connect(cfg)

    assert "fake-password" not in str(err.value)
    assert err.value.__suppress_context__


def test_regression_custom_keyring_credentials_require_same_endpoint(monkeypatch):
    keyring_entries = {
        "custom:username": "alice",
        "custom:password": "old-password",
    }
    monkeypatch.setattr(cli.keyring, "get_password", lambda service, key: keyring_entries.get(key))
    monkeypatch.setattr(
        cli.keyring, "set_password", lambda service, key, value: keyring_entries.update({key: value})
    )
    original = ("imap.example.org", 993, True)

    # A legacy custom entry contains no information about which server owns it.
    assert cli._get_saved_credentials(Provider.CUSTOM) is None
    assert cli._save_credentials(Provider.CUSTOM, "alice", "new-password", original)
    assert cli._get_saved_credentials(Provider.CUSTOM, original) == ("alice", "new-password")
    assert cli._get_saved_credentials(Provider.CUSTOM, ("imap.other.test", 993, True)) is None
    assert cli._get_saved_credentials(Provider.CUSTOM, ("imap.example.org", 1993, True)) is None
    assert cli._get_saved_credentials(Provider.CUSTOM, ("imap.example.org", 993, False)) is None


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "127.0.0.2", "::1"])
def test_regression_loopback_plaintext_imap_login_is_allowed(monkeypatch, host):
    calls = {"plain": None, "login": None}

    class FakePlain:
        capabilities = ("IMAP4REV1",)

        def __init__(self, host_arg, port, timeout=30):
            calls["plain"] = (host_arg, port)

        def login(self, username, password):
            calls["login"] = (username, password)
            return "OK", [b""]

        def capability(self):
            assert calls["login"] is not None
            return "OK", [b"IMAP4rev1 UIDPLUS"]

    monkeypatch.setattr(engine_module.imaplib, "IMAP4", FakePlain)
    cfg = build_imap_config(
        Provider.CUSTOM,
        "alice",
        "bridge-pass",
        host=host,
        port=1143,
        use_ssl=False,
    )

    connection = engine_module._connect(cfg)

    assert "UIDPLUS" in connection.capabilities

    assert calls["plain"] == (host, 1143)
    assert calls["login"] == ("alice", "bridge-pass")


def test_regression_plaintext_remote_requires_explicit_env_opt_out(monkeypatch):
    calls = {"plain": None, "login": None}

    class FakePlain:
        capabilities = ("IMAP4REV1",)

        def __init__(self, host, port, timeout=30):
            calls["plain"] = (host, port)

        def login(self, username, password):
            calls["login"] = (username, password)
            return "OK", [b""]

        def capability(self):
            assert calls["login"] is not None
            return "OK", [b"IMAP4rev1 UIDPLUS"]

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

    connection = engine_module._connect(cfg)

    assert "UIDPLUS" in connection.capabilities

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
