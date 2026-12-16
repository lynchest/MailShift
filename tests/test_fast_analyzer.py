import re
import pytest
from unittest.mock import patch
from mailshift.models.models import MailMeta
from mailshift.core.analyzers import fast as fast_analyzer


@pytest.fixture
def mock_patterns():
    with patch("mailshift.core.analyzers.fast.WHITELIST_PATTERN", re.compile("important|urgent", re.IGNORECASE)), \
         patch("mailshift.core.analyzers.fast.JUNK_PATTERN", re.compile("discount|offer", re.IGNORECASE)):
        yield


def test_fast_analyze_attachment():
    meta = MailMeta(uid="1", subject="Discount offer", sender="spam@domain.com", has_attachment=True)
    # Should return TUT despite the "discount" because attachment has priority
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "TUT"
    assert "attachment" in result.reason.lower()


def test_fast_analyze_whitelist(mock_patterns):
    meta = MailMeta(uid="1", subject="An important offer for you", sender="boss@company.com")
    # Both whitelist ("important") and junk ("offer") are present
    # whitelist should win because it is checked first
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "TUT"
    assert "whitelist:important" in result.reason


def test_fast_analyze_junk(mock_patterns):
    meta = MailMeta(uid="1", subject="Special discount inside!", sender="promo@spam.com")
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "SIL"
    assert result.reason.endswith(":discount")
    assert result.reason.startswith("heuristic:")


def test_extract_fast_category_from_reason():
    assert fast_analyzer.extract_fast_category("heuristic:promotion:discount") == "promotion"
    assert fast_analyzer.extract_fast_category("heuristic:discount") == "uncategorized"
    assert fast_analyzer.extract_fast_category("whitelist:important") == ""


def test_fast_analyze_no_match(mock_patterns):
    meta = MailMeta(uid="1", subject="Hello friend", sender="friend@example.com")
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "TUT"
    assert result.reason == "no match"


def test_fast_analyze_whitelist_priority_over_other_rules():
    with patch("mailshift.core.analyzers.fast.WHITELIST_PATTERN", re.compile("important", re.IGNORECASE)), \
         patch("mailshift.core.analyzers.fast.JUNK_PATTERN", re.compile("offer|no-reply", re.IGNORECASE)):
        meta = MailMeta(
            uid="100",
            subject="important verification code",
            sender="no-reply@example.com",
            body_preview="Your verification code is 123456",
        )
        result = fast_analyzer.fast_analyze(meta)
        assert result.decision == "TUT"
        assert result.reason == "whitelist:important"


@patch("mailshift.core.analyzers.fast.keyword_manager.whitelist_pattern", None)
@patch("mailshift.core.analyzers.fast.WHITELIST_PATTERN", None)
@patch("mailshift.core.analyzers.fast.JUNK_PATTERN", re.compile("no-reply|offer", re.IGNORECASE))
def test_fast_analyze_premium_expiry_is_kept():
    meta = MailMeta(
        uid="101",
        subject="YouTube Premium: Deneme sureniz bitiyor",
        sender="no-reply@youtube.com",
        body_preview="Premium uyeliginiz 3 gun icinde bitecek.",
    )
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "TUT"
    assert result.reason.startswith("safe-guard:")


@patch("mailshift.core.analyzers.fast.keyword_manager.whitelist_pattern", None)
@patch("mailshift.core.analyzers.fast.WHITELIST_PATTERN", None)
@patch("mailshift.core.analyzers.fast.JUNK_PATTERN", re.compile("no-reply|offer", re.IGNORECASE))
def test_fast_analyze_verification_code_is_kept():
    meta = MailMeta(
        uid="102",
        subject="Dogrulama kodu: 927481",
        sender="no-reply@discord.com",
        body_preview="Bu kod 10 dakika icinde gecerlidir.",
    )
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "TUT"
    assert result.reason.startswith("safe-guard:")


@patch("mailshift.core.analyzers.fast.keyword_manager.whitelist_pattern", None)
@patch("mailshift.core.analyzers.fast.WHITELIST_PATTERN", None)
@patch("mailshift.core.analyzers.fast.JUNK_PATTERN", re.compile("no-reply|offer", re.IGNORECASE))
def test_fast_analyze_drive_storage_alert_is_kept():
    meta = MailMeta(
        uid="103",
        subject="Google Drive depolama alani dolmak uzere",
        sender="no-reply@google.com",
        body_preview="Depolama alaninizin %95'i dolu.",
    )
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "TUT"
    assert result.reason.startswith("safe-guard:")


@patch("mailshift.core.analyzers.fast.keyword_manager.whitelist_pattern", None)
@patch("mailshift.core.analyzers.fast.WHITELIST_PATTERN", None)
@patch("mailshift.core.analyzers.fast.JUNK_PATTERN", re.compile("no-reply|noreply", re.IGNORECASE))
def test_fast_analyze_noreply_sender_not_flagged():
    """Blacklist must not match 'no-reply' tokens that only appear in the sender address."""
    meta = MailMeta(
        uid="104",
        subject="Your order has been confirmed",
        sender="no-reply@shop.example.com",
        body_preview="Thank you for your purchase.",
    )
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "TUT"
    # The transactional guard may keep an order confirmation before the junk
    # pattern runs; what matters is that the sender token was not the reason.
    assert "no-reply" not in result.reason


@patch("mailshift.core.analyzers.fast.keyword_manager.whitelist_pattern", None)
@patch("mailshift.core.analyzers.fast.WHITELIST_PATTERN", None)
@patch("mailshift.core.analyzers.fast.JUNK_PATTERN", re.compile("indirim", re.IGNORECASE))
def test_fast_analyze_turkish_dotted_i_normalized():
    """Turkish İ (U+0130) must be folded to 'i' before matching."""
    meta = MailMeta(
        uid="105",
        subject="İndirim Fırsatları",
        sender="promo@shop.com",
        body_preview="",
    )
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "SIL"
    assert result.reason.startswith("heuristic:")


@patch("mailshift.core.analyzers.fast.keyword_manager.whitelist_pattern", None)
@patch("mailshift.core.analyzers.fast.WHITELIST_PATTERN", None)
@patch("mailshift.core.analyzers.fast.JUNK_PATTERN", re.compile("offer|discount", re.IGNORECASE))
def test_fast_analyze_phishing_is_kept():
    """Phishing keywords in _ALWAYS_KEEP_PATTERN should return TUT to avoid false positives."""
    meta = MailMeta(
        uid="106",
        subject="URGENT: Verify your identity",
        sender="security@trustme.com",
        body_preview="Your account is suspended. Click here to verify.",
    )
    result = fast_analyzer.fast_analyze(meta)
    assert result.decision == "TUT"
    assert result.reason.startswith("safe-guard:")
