import difflib
import json
import re
from collections import Counter
from pathlib import Path

import pytest


HOLDOUT_PATH = (
    Path(__file__).resolve().parents[1] / "benchmarks" / "data" / "holdout_mails.json"
)
REQUIRED_FIELDS = {
    "id",
    "subject",
    "sender",
    "body_preview",
    "expected_decision",
    "category",
    "lang",
    "hard",
}
ALLOWED_DECISIONS = {"SIL", "TUT"}
ALLOWED_LANGS = {"en", "tr", "de", "es", "fr"}
DELETE_CATEGORIES = {"promotion", "newsletter", "spam", "social_digest"}
# Fold accents and Turkish letters, then keep only alphanumeric tokens so case,
# punctuation, diacritics, and spacing differences do not hide duplicate subjects.
TRANSLATION = str.maketrans(
    {
        "İ": "i", "I": "i", "ı": "i", "ğ": "g", "Ğ": "g", "ş": "s", "Ş": "s",
        "ç": "c", "Ç": "c", "ö": "o", "Ö": "o", "ü": "u", "Ü": "u",
        "á": "a", "à": "a", "â": "a", "ä": "a", "é": "e", "è": "e", "ê": "e",
        "ë": "e", "í": "i", "ì": "i", "î": "i", "ï": "i", "ó": "o", "ò": "o",
        "ô": "o", "ñ": "n", "ú": "u", "ù": "u", "û": "u", "ÿ": "y", "ß": "ss",
        "œ": "oe",
    }
)
NORMALIZE_RE = re.compile(r"[^a-z0-9]+")


@pytest.fixture(scope="module")
def holdout():
    return json.loads(HOLDOUT_PATH.read_text(encoding="utf-8"))


def normalize_subject(subject):
    return NORMALIZE_RE.sub(" ", subject.translate(TRANSLATION).lower()).strip()


def test_holdout_file_exists_and_has_enough_mails(holdout):
    assert HOLDOUT_PATH.is_file()
    assert isinstance(holdout, list)
    assert len(holdout) >= 300


def test_holdout_schema_and_field_types(holdout):
    for mail in holdout:
        assert isinstance(mail, dict)
        assert set(mail.keys()) == REQUIRED_FIELDS, f"unexpected fields for {mail.get('id')}"

        for field in ("id", "subject", "sender", "body_preview", "expected_decision", "category", "lang"):
            assert isinstance(mail[field], str), f"{field} must be a string for {mail['id']}"
            assert mail[field].strip(), f"{field} must be non-empty for {mail['id']}"

        assert isinstance(mail["hard"], bool), f"hard must be bool for {mail['id']}"
        assert mail["expected_decision"] in ALLOWED_DECISIONS, (
            f"invalid decision for {mail['id']}: {mail['expected_decision']}"
        )
        assert mail["lang"] in ALLOWED_LANGS, f"invalid lang for {mail['id']}: {mail['lang']}"


def test_holdout_ids_are_unique_and_well_formed(holdout):
    ids = [mail["id"] for mail in holdout]
    assert len(ids) == len(set(ids)), "duplicate ids found"
    assert all(re.fullmatch(r"h\d{3}", mail_id) for mail_id in ids)
    assert ids == sorted(ids)


def test_holdout_language_distribution_is_about_60_30_10(holdout):
    total = len(holdout)
    counts = Counter(mail["lang"] for mail in holdout)
    english_share = counts["en"] / total
    turkish_share = counts["tr"] / total
    other_share = 1 - english_share - turkish_share

    assert 0.55 <= english_share <= 0.65
    assert 0.25 <= turkish_share <= 0.35
    assert 0.05 <= other_share <= 0.15
    for lang in ("de", "es", "fr"):
        assert counts[lang] >= 5, f"too few {lang} mails"


def test_holdout_has_both_decisions_and_hard_cases_in_both_directions(holdout):
    decisions = Counter(mail["expected_decision"] for mail in holdout)
    assert decisions["SIL"] > 0
    assert decisions["TUT"] > 0

    hard_decisions = Counter(
        mail["expected_decision"] for mail in holdout if mail["hard"]
    )
    assert hard_decisions["SIL"] >= 10
    assert hard_decisions["TUT"] >= 10


def test_holdout_sil_labels_only_use_deletable_categories(holdout):
    for mail in holdout:
        if mail["expected_decision"] == "SIL":
            assert mail["category"] in DELETE_CATEGORIES, (
                f"SIL mail {mail['id']} has non-deletable category {mail['category']}"
            )
        else:
            assert mail["category"] not in DELETE_CATEGORIES, (
                f"TUT mail {mail['id']} has deletable category {mail['category']}"
            )


def test_holdout_uses_synthetic_domains_only(holdout):
    domain_re = re.compile(r"@([A-Za-z0-9.-]+)>?\s*$")
    for mail in holdout:
        sender = mail["sender"].strip()
        match = domain_re.search(sender)
        assert match, f"could not parse sender domain for {mail['id']}: {sender}"
        domain = match.group(1).lower()
        assert domain == "example.com" or domain.endswith(
            (".example.com", ".example.net", ".example.org")
        ), f"non-reserved domain for {mail['id']}: {domain}"


def test_holdout_has_unique_subjects(holdout):
    seen = {}
    for mail in holdout:
        normalized = normalize_subject(mail["subject"])
        assert normalized, f"subject normalized to empty for {mail['id']}"
        assert normalized not in seen, (
            f"duplicate subject: {mail['id']} and {seen[normalized]}"
        )
        seen[normalized] = mail["id"]


def test_holdout_has_no_near_duplicate_subjects(holdout):
    normalized = [(mail["id"], normalize_subject(mail["subject"])) for mail in holdout]
    near_duplicates = []
    for i, (id_a, subject_a) in enumerate(normalized):
        for id_b, subject_b in normalized[i + 1 :]:
            if abs(len(subject_a) - len(subject_b)) > 0.25 * max(
                len(subject_a), len(subject_b)
            ):
                continue
            ratio = difflib.SequenceMatcher(None, subject_a, subject_b).ratio()
            if ratio >= 0.90:
                near_duplicates.append((id_a, id_b, round(ratio, 3)))
    assert not near_duplicates, f"near-duplicate subjects found: {near_duplicates}"


def test_holdout_has_unique_body_previews(holdout):
    previews = [mail["body_preview"].strip().lower() for mail in holdout]
    assert len(previews) == len(set(previews)), "duplicate body previews found"
    for mail in holdout:
        assert len(mail["body_preview"].strip()) >= 30, (
            f"body preview too short for {mail['id']}"
        )
