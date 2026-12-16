from unittest.mock import MagicMock, patch

import ssl

from mailshift.config.config import AppConfig, Mode, Provider, build_imap_config
from mailshift.core.engine import MailEngine


def _make_app_cfg() -> AppConfig:
    imap = build_imap_config(Provider.GMAIL, "u@g.com", "p")
    return AppConfig(provider=Provider.GMAIL, mode=Mode.FAST, imap=imap)


def test_delete_mails_reconnects_after_ssl_eof() -> None:
    cfg = _make_app_cfg()
    engine = MailEngine(cfg)

    original_conn = MagicMock()
    original_conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    original_conn.uid.side_effect = ssl.SSLEOFError("EOF occurred in violation of protocol")
    original_conn.logout.return_value = "BYE"

    reconnected_conn = MagicMock()
    reconnected_conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    reconnected_conn.uid.return_value = ("OK", [b"done"])

    engine._conn = original_conn

    with patch("mailshift.core.engine._connect", return_value=reconnected_conn) as mock_connect:
        deleted = engine.delete_mails(["1", "2"])

    assert deleted == ["1", "2"]
    assert mock_connect.call_count >= 1
    reconnected_conn.select.assert_called_with("INBOX")


def test_delete_mails_returns_empty_when_expunge_fails_after_retries() -> None:
    cfg = _make_app_cfg()
    engine = MailEngine(cfg)

    conn = MagicMock()
    conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    conn.uid.side_effect = [
        ("OK", [b"done"]),
        ssl.SSLEOFError("EOF occurred in violation of protocol"),
    ]

    reconnect_conn = MagicMock()
    reconnect_conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    reconnect_conn.uid.side_effect = ssl.SSLEOFError("EOF occurred in violation of protocol")

    engine._conn = conn

    with patch("mailshift.core.engine._connect", return_value=reconnect_conn) as mock_connect:
        deleted = engine.delete_mails(["1"])

    assert deleted == []
    assert mock_connect.call_count >= 1

def test_force_reconnect_ignores_logout_exception() -> None:
    cfg = _make_app_cfg()
    engine = MailEngine(cfg)

    original_conn = MagicMock()
    original_conn.logout.side_effect = Exception("Simulated logout failure")

    reconnected_conn = MagicMock()
    reconnected_conn.select.return_value = ("OK", [b"1"])

    engine._conn = original_conn

    with patch("mailshift.core.engine._connect", return_value=reconnected_conn) as mock_connect:
        engine._force_reconnect("test_label", 1)

    # original connection logout was called
    original_conn.logout.assert_called_once()

    # _connect was called to establish a new connection
    mock_connect.assert_called_once_with(cfg.imap, timeout=cfg.rate_limit.connect_timeout)

    # new connection selected INBOX
    reconnected_conn.select.assert_called_once_with("INBOX")

    # engine now uses the new connection
    assert engine._conn is reconnected_conn


def test_connect_closes_connection_when_inbox_select_fails() -> None:
    engine = MailEngine(_make_app_cfg())
    conn = MagicMock()
    conn.select.return_value = ("NO", [b"denied"])
    with patch("mailshift.core.engine._connect", return_value=conn):
        try:
            engine.connect()
        except RuntimeError:
            pass
        else:
            raise AssertionError("select failure should propagate")
    conn.logout.assert_called_once()
    assert engine._conn is None


def test_delete_mails_aborts_when_uidvalidity_changes_on_reconnect() -> None:
    cfg = _make_app_cfg()
    engine = MailEngine(cfg)

    original_conn = MagicMock()
    original_conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    original_conn.untagged_responses = {"UIDVALIDITY": [b"10"]}
    original_conn.uid.side_effect = ssl.SSLEOFError("EOF occurred in violation of protocol")

    reconnected_conn = MagicMock()
    reconnected_conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    reconnected_conn.untagged_responses = {"UIDVALIDITY": [b"11"]}
    reconnected_conn.uid.return_value = ("OK", [b"done"])

    engine._conn = original_conn
    with patch("mailshift.core.engine._connect", return_value=reconnected_conn):
        deleted = engine.delete_mails(["1"])

    assert deleted == []
    reconnected_conn.uid.assert_not_called()
    assert engine.action_cancel_reason is not None
    assert "UIDVALIDITY" in engine.action_cancel_reason
