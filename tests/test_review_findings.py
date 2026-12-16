"""Regression tests for adversarial review findings."""
from __future__ import annotations

import ssl

from mailshift.config.config import AppConfig, Mode, Provider, build_imap_config
from mailshift.core import engine as engine_module
from mailshift.core.engine import MailEngine


def _cfg() -> AppConfig:
    imap = build_imap_config(Provider.GMAIL, "u@g.com", "p")
    return AppConfig(provider=Provider.GMAIL, mode=Mode.FAST, imap=imap)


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
