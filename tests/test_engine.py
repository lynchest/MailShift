"""
tests/test_engine.py – Unit tests for heuristic analysis, config helpers,
pro_analyze (mocked Ollama), and MailEngine (mocked IMAP).
"""

from unittest.mock import MagicMock, patch

import pytest
import requests
from email.message import Message

from mailshift.core.analyzers.fast import fast_analyze
from mailshift.core.analyzers.pro import pro_analyze
from mailshift.config.config import (
    AppConfig,
    IMAPConfig,
    Mode,
    OllamaConfig,
    Provider,
    build_imap_config,
)
from mailshift.core.engine import MailEngine, _extract_body_preview, _has_attachment, chunk_list
from mailshift.models.models import MailMeta, ScanResult, ScanStats


# ---------------------------------------------------------------------------
# chunk_list helpers
# ---------------------------------------------------------------------------


def test_chunk_list_perfect_division():
    assert list(chunk_list([1, 2, 3, 4], 2)) == [[1, 2], [3, 4]]

def test_chunk_list_remainder():
    assert list(chunk_list([1, 2, 3, 4, 5], 2)) == [[1, 2], [3, 4], [5]]

def test_chunk_list_empty():
    assert list(chunk_list([], 2)) == []

def test_chunk_list_smaller_than_chunk():
    assert list(chunk_list([1, 2], 5)) == [[1, 2]]

def test_chunk_list_zero_chunk_size():
    with pytest.raises(ValueError, match="range\\(\\) arg 3 must not be zero"):
        list(chunk_list([1, 2], 0))

# ---------------------------------------------------------------------------
# build_imap_config helpers
# ---------------------------------------------------------------------------


def test_build_imap_config_gmail_defaults():
    cfg = build_imap_config(Provider.GMAIL, "user@gmail.com", "secret")
    assert cfg.host == "imap.gmail.com"
    assert cfg.port == 993
    assert cfg.use_ssl is True
    assert cfg.username == "user@gmail.com"
    assert cfg.password.get_secret_value() == "secret"


def test_build_imap_config_proton_defaults():
    cfg = build_imap_config(Provider.PROTON, "user@proton.me", "bridge-pass")
    assert cfg.host == "127.0.0.1"
    assert cfg.port == 1143
    assert cfg.use_ssl is False


def test_build_imap_config_overrides():
    cfg = build_imap_config(
        Provider.GMAIL, "u", "p", host="custom.host", port=1234, use_ssl=False
    )
    assert cfg.host == "custom.host"
    assert cfg.port == 1234
    assert cfg.use_ssl is False


# ---------------------------------------------------------------------------
# fast_analyze – junk detection
# ---------------------------------------------------------------------------


def _make_meta(subject="", sender="", body="", uid="1", size=1024) -> MailMeta:
    return MailMeta(uid=uid, subject=subject, sender=sender, body_preview=body, size_bytes=size)


def test_fast_analyze_unsubscribe_in_body():
    meta = _make_meta(body="Click here to unsubscribe from our mailing list.")
    result = fast_analyze(meta)
    assert result.decision == "SIL"
    assert "unsubscribe" in result.reason


def test_fast_analyze_newsletter_in_subject():
    meta = _make_meta(subject="Our weekly Newsletter for you!")
    result = fast_analyze(meta)
    assert result.decision == "SIL"


def test_fast_analyze_turkish_keyword():
    meta = _make_meta(subject="Büyük kampanya! Kaçırma!")
    result = fast_analyze(meta)
    assert result.decision == "SIL"
    assert "kampanya" in result.reason


def test_fast_analyze_turkish_unsubscribe():
    meta = _make_meta(body="Abonelikten çık için buraya tıklayın.")
    result = fast_analyze(meta)
    assert result.decision == "SIL"


def test_fast_analyze_whitelist_invoice_overrides_junk():
    """Even if the body has 'unsubscribe', a whitelist keyword should keep it."""
    meta = _make_meta(
        subject="Your invoice #1234",
        body="Please unsubscribe if you don't want updates.",
    )
    result = fast_analyze(meta)
    assert result.decision == "TUT"
    assert result.reason.startswith("whitelist:")
    assert "invoice" in result.reason


def test_fast_analyze_whitelist_otp():
    meta = _make_meta(subject="Your OTP code is 123456")
    result = fast_analyze(meta)
    assert result.decision == "TUT"


def test_fast_analyze_whitelist_security():
    meta = _make_meta(subject="Security alert: new login detected")
    result = fast_analyze(meta)
    assert result.decision == "TUT"


def test_fast_analyze_whitelist_order():
    meta = _make_meta(subject="Your order has been shipped")
    result = fast_analyze(meta)
    assert result.decision == "TUT"


def test_fast_analyze_no_match_keeps_mail():
    meta = _make_meta(subject="Hey, are you around this weekend?", body="Let me know!")
    result = fast_analyze(meta)
    assert result.decision == "TUT"
    assert result.reason == "no match"


def test_fast_analyze_promotion_keyword():
    meta = _make_meta(body="Exclusive promotion just for you – 50% off!")
    result = fast_analyze(meta)
    assert result.decision == "SIL"


def test_fast_analyze_case_insensitive():
    meta = _make_meta(subject="UNSUBSCRIBE FROM THIS LIST")
    result = fast_analyze(meta)
    assert result.decision == "SIL"


# ---------------------------------------------------------------------------
# OllamaConfig defaults
# ---------------------------------------------------------------------------


def test_ollama_config_defaults():
    cfg = OllamaConfig()
    assert cfg.base_url == "http://localhost:11434"
    assert cfg.model == "qwen3.5:0.8B"
    assert cfg.max_body_chars == 250
    assert "SIL" in cfg.system_prompt
    assert "TUT" in cfg.system_prompt


# ---------------------------------------------------------------------------
# AppConfig construction
# ---------------------------------------------------------------------------


def test_app_config_dry_run_default():
    imap = build_imap_config(Provider.GMAIL, "u@g.com", "p")
    cfg = AppConfig(provider=Provider.GMAIL, mode=Mode.FAST, imap=imap)
    assert cfg.dry_run is True


def test_app_config_scan_limit_none_by_default():
    imap = build_imap_config(Provider.GMAIL, "u@g.com", "p")
    cfg = AppConfig(provider=Provider.GMAIL, mode=Mode.FAST, imap=imap)
    assert cfg.scan_limit is None


def test_list_uids_respects_scan_limit():
    imap = build_imap_config(Provider.GMAIL, "u@g.com", "p")
    cfg = AppConfig(provider=Provider.GMAIL, mode=Mode.FAST, imap=imap, scan_limit=5)

    mock_conn = MagicMock()
    mock_conn.uid.return_value = ("OK", [b"10 9 8 7 6 5 4 3 2 1"])

    engine = MailEngine(cfg)
    engine._conn = mock_conn

    uids = engine.list_uids()

    assert uids == ["1", "2", "3", "4", "5"]
    assert len(uids) == 5


def test_list_uids_without_scan_limit_returns_all():
    imap = build_imap_config(Provider.GMAIL, "u@g.com", "p")
    cfg = AppConfig(provider=Provider.GMAIL, mode=Mode.FAST, imap=imap, scan_limit=None)

    mock_conn = MagicMock()
    mock_conn.uid.return_value = ("OK", [b"10 9 8 7 6 5 4 3 2 1"])

    engine = MailEngine(cfg)
    engine._conn = mock_conn

    uids = engine.list_uids()

    assert uids == ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"]
    assert len(uids) == 10


def test_engine_run_clears_only_completed_account_checkpoint():
    imap = build_imap_config(Provider.GMAIL, "u@g.com", "p")
    cfg = AppConfig(provider=Provider.GMAIL, mode=Mode.FAST, imap=imap)
    engine = MailEngine(cfg)
    engine.connect = MagicMock()
    engine.disconnect = MagicMock()
    engine.list_uids = MagicMock(return_value=["1"])
    engine.fetch_headers_concurrent = MagicMock(return_value=[])
    engine.analyze = MagicMock(return_value=([], ScanStats()))

    with patch("mailshift.db.database.clear_checkpoint") as clear_checkpoint:
        assert engine.run() == ([], engine.analyze.return_value[1])

    clear_checkpoint.assert_called_once_with("u@g.com", "imaps://[imap.gmail.com]:993", "INBOX")


# ---------------------------------------------------------------------------
# pro_analyze – Ollama LLM (mocked HTTP)
# ---------------------------------------------------------------------------


def _make_ollama_cfg() -> OllamaConfig:
    return OllamaConfig(base_url="http://localhost:11434", model="qwen3.5:2B")


def _mock_ollama_response(response_text: str):
    """Helper that creates a mocked requests.Response."""
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    mock_resp.json.return_value = {"message": {"content": response_text}}
    return mock_resp


def test_pro_analyze_sil_decision():
    meta = _make_meta(subject="Big sale newsletter!", body="Unsubscribe here")
    with patch("mailshift.core.analyzers.pro._get_session") as mock_session_fn:
        mock_session = MagicMock()
        mock_session_fn.return_value = mock_session
        mock_session.post.return_value = _mock_ollama_response('{"decision":"SIL","reason":"pazarlama"}')
        result = pro_analyze(meta, _make_ollama_cfg())
    assert result.decision == "SIL"
    assert "SIL" in result.reason
    mock_session.post.assert_called_once()


def test_pro_analyze_tut_decision():
    meta = _make_meta(subject="Meeting notes", body="Please review the attached agenda.")
    with patch("mailshift.core.analyzers.pro._get_session") as mock_session_fn:
        mock_session = MagicMock()
        mock_session_fn.return_value = mock_session
        mock_session.post.return_value = _mock_ollama_response('{"decision":"TUT","reason":"toplantı notu"}')
        result = pro_analyze(meta, _make_ollama_cfg())
    assert result.decision == "TUT"
    assert "TUT" in result.reason


def test_pro_analyze_falls_back_to_tut_on_error():
    """Any network / API error must default to TUT (keep) to protect important mail."""
    meta = _make_meta(subject="Important update")
    with patch("mailshift.core.analyzers.pro._get_session") as mock_session_fn:
        mock_session = MagicMock()
        mock_session_fn.return_value = mock_session
        mock_session.post.side_effect = requests.ConnectionError("refused")
        result = pro_analyze(meta, _make_ollama_cfg())
    assert result.decision == "TUT"
    assert "llm-error" in result.reason


def test_pro_analyze_truncates_body_to_max_chars():
    """Body preview sent to LLM must not exceed max_body_chars."""
    long_body = "x" * 2000
    meta = _make_meta(body=long_body)
    cfg = OllamaConfig(max_body_chars=500)
    captured_payload = {}

    def capture_post(url, json, timeout):
        captured_payload.update(json)
        return _mock_ollama_response('{"decision":"TUT","reason":"ok"}')

    with patch("mailshift.core.analyzers.pro._get_session") as mock_session_fn:
        mock_session = MagicMock()
        mock_session_fn.return_value = mock_session
        mock_session.post.side_effect = capture_post
        pro_analyze(meta, cfg)

    messages = captured_payload.get("messages", [])
    user_msg = messages[1]["content"] if len(messages) > 1 else ""
    # Header + body + prompt yapısı gereği 500 char body, prompt ile 900 civarı eder
    assert len(user_msg) <= 1200


# ---------------------------------------------------------------------------
# MailEngine – analyze pipeline (no real IMAP)
# ---------------------------------------------------------------------------


def _make_app_cfg(mode: Mode = Mode.FAST, dry_run: bool = True) -> AppConfig:
    imap = build_imap_config(Provider.GMAIL, "u@g.com", "p")
    return AppConfig(provider=Provider.GMAIL, mode=mode, imap=imap, dry_run=dry_run)


def test_engine_run_connect_failure_calls_disconnect():
    cfg = _make_app_cfg(mode=Mode.FAST)
    engine = MailEngine(cfg)

    with patch.object(engine, "connect", side_effect=RuntimeError("Connection failed")), \
         patch.object(engine, "disconnect") as mock_disconnect:
        with pytest.raises(RuntimeError, match="Connection failed"):
            engine.run()

        mock_disconnect.assert_called_once()


def test_engine_analyze_fast_mode():
    cfg = _make_app_cfg(mode=Mode.FAST)
    engine = MailEngine(cfg)
    mails = [
        _make_meta(uid="1", subject="Newsletter", body="Unsubscribe here", size=512),
        _make_meta(uid="2", subject="Hello friend", body="Let's catch up", size=256),
    ]
    results, stats = engine.analyze(mails)

    assert stats.total_scanned == 2
    assert stats.marked_for_deletion == 1
    assert stats.marked_size_bytes == 512

    decisions = {r.mail.uid: r.decision for r in results}
    assert decisions["1"] == "SIL"
    assert decisions["2"] == "TUT"


def test_engine_analyze_pro_mode_passes_fast_category_to_llm():
    from mailshift.core.analyzers.fast import extract_fast_category

    cfg = _make_app_cfg(mode=Mode.PRO)
    engine = MailEngine(cfg)
    mails = [_make_meta(uid="1", body="Click here to unsubscribe from our mailing list.")]
    expected_category = extract_fast_category(fast_analyze(mails[0]).reason)
    assert expected_category
    captured = {}

    def fake_pro(meta, llm_cfg, backend="ollama", fast_reason="", fast_category="", cancel_event=None):
        captured["fast_category"] = fast_category
        return ScanResult(mail=meta, decision="TUT", reason="llm:TUT - keep")

    with patch("mailshift.core.analyzers.pro.pro_analyze", side_effect=fake_pro):
        engine.analyze(mails)

    assert captured["fast_category"] == expected_category


def test_engine_analyze_pro_mode_uses_llm_for_flagged():
    """In Pro mode, emails flagged by heuristic should be sent to the LLM."""
    cfg = _make_app_cfg(mode=Mode.PRO)
    engine = MailEngine(cfg)
    mails = [_make_meta(uid="1", body="unsubscribe – big sale!")]

    with patch("mailshift.core.analyzers.pro._get_session") as mock_session_fn:
        mock_session = MagicMock()
        mock_session_fn.return_value = mock_session
        mock_session.post.return_value = _mock_ollama_response('{"decision":"SIL","reason":"pazarlama"}')
        results, stats = engine.analyze(mails)

    assert stats.marked_for_deletion == 1
    assert results[0].decision == "SIL"


def test_engine_analyze_pro_mode_llm_overrides_heuristic_tut():
    """In Pro mode, if LLM says TUT even for heuristic-flagged mail, keep it."""
    cfg = _make_app_cfg(mode=Mode.PRO)
    engine = MailEngine(cfg)
    mails = [_make_meta(uid="1", body="unsubscribe")]

    with patch("mailshift.core.analyzers.pro._get_session") as mock_session_fn:
        mock_session = MagicMock()
        mock_session_fn.return_value = mock_session
        mock_session.post.return_value = _mock_ollama_response('{"decision":"TUT","reason":"ok"}')
        results, stats = engine.analyze(mails)

    assert stats.marked_for_deletion == 0
    assert results[0].decision == "TUT"


def test_scan_stats_space_saved_mb():
    stats = ScanStats(marked_size_bytes=2 * 1024 * 1024)
    assert stats.space_saved_mb == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# HTML email body extraction
# ---------------------------------------------------------------------------


def _make_email_msg(content: str, content_type: str = "text/plain") -> Message:
    msg = Message()
    msg["Content-Type"] = content_type
    msg.set_payload(content)
    return msg


def _make_multipart_msg(plain: str = None, html: str = None) -> Message:
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText

    msg = MIMEMultipart("alternative")
    if plain:
        msg.attach(MIMEText(plain, "plain"))
    if html:
        msg.attach(MIMEText(html, "html"))
    return msg


def test_extract_body_preview_plain_text():
    msg = _make_email_msg("Hello, this is a plain text email.", "text/plain")
    result = _extract_body_preview(msg)
    assert result == "Hello, this is a plain text email."


def test_extract_body_preview_html_only():
    html = '<html><body><div style="font-size:12px">Click here to unsubscribe from our newsletter.</div></body></html>'
    msg = _make_email_msg(html, "text/html")
    result = _extract_body_preview(msg)
    assert "unsubscribe" in result.lower()
    assert "<" not in result


def test_extract_body_preview_multipart_prefers_plain():
    plain = "This is plain text with unsubscribe keyword."
    html = '<html><body><div>This is HTML unsubscribe</div></body></html>'
    msg = _make_multipart_msg(plain=plain, html=html)
    result = _extract_body_preview(msg)
    assert result.strip() == plain


def test_extract_body_preview_truncates():
    long_text = "A" * 1000
    msg = _make_email_msg(long_text, "text/plain")
    result = _extract_body_preview(msg, max_chars=500)
    assert len(result) == 500


def test_extract_body_preview_empty_on_no_content():
    msg = Message()
    result = _extract_body_preview(msg)
    assert result == ""


def test_extract_body_preview_unknown_charset_falls_back():
    msg = Message()
    msg["Content-Type"] = "text/plain; charset=x-unknown-bogus"
    msg.set_payload("Hello body")
    result = _extract_body_preview(msg)
    assert result == "Hello body"


# ---------------------------------------------------------------------------
# _has_attachment helpers
# ---------------------------------------------------------------------------

def test_has_attachment_single_part_no_attachment():
    msg = _make_email_msg("Hello world", "text/plain")
    assert _has_attachment(msg) is False

def test_has_attachment_single_part_with_attachment():
    msg = _make_email_msg("Attachment content", "application/pdf")
    msg.add_header("Content-Disposition", "attachment; filename=\"doc.pdf\"")
    assert _has_attachment(msg) is True

def test_has_attachment_multipart_no_attachment():
    msg = _make_multipart_msg(plain="Plain text", html="<html><body>HTML</body></html>")
    assert _has_attachment(msg) is False

def test_has_attachment_multipart_with_attachment():
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.mime.application import MIMEApplication

    msg = MIMEMultipart("mixed")
    msg.attach(MIMEText("Body text", "plain"))

    pdf_part = MIMEApplication(b"fake pdf content", "pdf")
    pdf_part.add_header("Content-Disposition", "attachment; filename=\"file.pdf\"")
    msg.attach(pdf_part)

    assert _has_attachment(msg) is True

def test_has_attachment_case_insensitive():
    msg = _make_email_msg("Attachment content", "application/pdf")
    msg.add_header("Content-Disposition", "AtTaChMeNt; filename=\"doc.pdf\"")
    assert _has_attachment(msg) is True


def test_has_attachment_detects_filename_without_disposition():
    from email import message_from_bytes

    msg = message_from_bytes(
        b"Subject: x\r\nContent-Type: application/pdf; name=\"invoice.pdf\"\r\n\r\nbody"
    )
    assert _has_attachment(msg) is True


def test_has_attachment_detects_inline_part_with_filename():
    from email import message_from_bytes

    msg = message_from_bytes(
        b"Subject: x\r\nContent-Type: image/png\r\n"
        b"Content-Disposition: inline; filename=\"photo.png\"\r\n\r\nbody"
    )
    assert _has_attachment(msg) is True


def test_has_attachment_header_only_multipart_mixed_is_conservative():
    from email import message_from_bytes

    header_only = message_from_bytes(
        b"Subject: x\r\nContent-Type: multipart/mixed; boundary=\"b\"\r\n\r\n"
    )
    assert _has_attachment(header_only) is True


def test_fetch_body_for_cached_mails_updates_attachment_flag():
    from unittest.mock import MagicMock, patch
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.mime.application import MIMEApplication

    full_msg = MIMEMultipart("mixed")
    full_msg.attach(MIMEText("Body text", "plain"))
    attachment = MIMEApplication(b"pdf-bytes", "pdf")
    attachment.add_header("Content-Disposition", "attachment", filename="doc.pdf")
    full_msg.attach(attachment)

    engine = MailEngine(_make_app_cfg(mode=Mode.FAST))
    conn = MagicMock()
    conn.uid.return_value = (
        "OK",
        [(b"1 (UID 7 RFC822.SIZE 1000)", full_msg.as_bytes())],
    )
    engine._conn = conn
    mails = [MailMeta(uid="7")]

    with patch("mailshift.db.database.save_mails_cache"):
        engine.fetch_body_for_cached_mails(mails)

    assert mails[0].body_preview == "Body text"
    assert mails[0].has_attachment is True


def test_engine_connect_scopes_cache_by_endpoint_account_and_uidvalidity(tmp_path):
    from unittest.mock import patch
    from mailshift.db import database

    class FakeConnection:
        capabilities = ("IMAP4REV1",)

        def __init__(self, uidvalidity):
            self.untagged_responses = {"UIDVALIDITY": [str(uidvalidity).encode()]}

        def select(self, mailbox):
            return ("OK", [b"1"])

        def logout(self):
            return ("BYE", [b""])

    def make_engine(username, port=None):
        imap = build_imap_config(Provider.GMAIL, username, "p", port=port)
        cfg = AppConfig(provider=Provider.GMAIL, mode=Mode.FAST, imap=imap)
        return MailEngine(cfg)

    with patch("mailshift.db.database.DB_FILE", tmp_path / "cache.db"), \
         patch("mailshift.db.database._DB_INITIALIZED", False):
        database.set_active_cache_scope(None)
        try:
            engine_a = make_engine("a@example.com")
            with patch("mailshift.core.engine._connect", return_value=FakeConnection("10")):
                engine_a.connect()
            database.save_mails_cache([MailMeta(uid="1", subject="From A")])
            engine_a.disconnect()
            assert database.load_mails_cache_by_uids(["1"]) == []

            engine_b = make_engine("b@example.com")
            with patch("mailshift.core.engine._connect", return_value=FakeConnection("10")):
                engine_b.connect()
            assert database.load_mails_cache_by_uids(["1"]) == []
            engine_b.disconnect()

            other_port = make_engine("a@example.com", port=1993)
            with patch("mailshift.core.engine._connect", return_value=FakeConnection("10")):
                other_port.connect()
            assert database.load_mails_cache_by_uids(["1"]) == []
            other_port.disconnect()

            engine_a_reset = make_engine("a@example.com")
            with patch("mailshift.core.engine._connect", return_value=FakeConnection("11")):
                engine_a_reset.connect()
            with patch("mailshift.db.database.DB_FILE", tmp_path / "cache.db"):
                assert database.load_mails_cache_by_uids(["1"]) == []
            engine_a_reset.disconnect()

            engine_a_same = make_engine("a@example.com")
            with patch("mailshift.core.engine._connect", return_value=FakeConnection("10")):
                engine_a_same.connect()
            assert [m.subject for m in database.load_mails_cache_by_uids(["1"])] == ["From A"]
            engine_a_same.disconnect()
        finally:
            database.set_active_cache_scope(None)
