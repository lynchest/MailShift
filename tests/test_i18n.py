import re

from mailshift.i18n import CATALOG, decision_label, get_language, set_language, t


def _placeholders(template: str) -> set[str]:
    return set(re.findall(r"\{([^{}]+)\}", template))


def test_catalogs_have_identical_keys_and_placeholders():
    assert set(CATALOG) == {"en", "tr"}
    en, tr = CATALOG["en"], CATALOG["tr"]
    assert set(en) == set(tr)
    for key in sorted(en):
        assert _placeholders(en[key]) == _placeholders(tr[key]), key


def test_default_language_is_english(monkeypatch):
    monkeypatch.delenv("MAILSHIFT_LANG", raising=False)
    set_language(None)
    assert get_language() == "en"
    assert decision_label("SIL") == "DELETE"
    assert decision_label("TUT") == "KEEP"
    assert t("common.unknown") == "(unknown)"


def test_env_selects_turkish(monkeypatch):
    monkeypatch.setenv("MAILSHIFT_LANG", "tr")
    set_language(None)
    try:
        assert get_language() == "tr"
        assert decision_label("SIL") == "SIL"
        assert decision_label("TUT") == "TUT"
        assert t("common.unknown") == "(bilinmiyor)"
        assert t("duration.minutes", minutes=1, sec=5) == "~1 dk 05 sn"
    finally:
        set_language(None)


def test_override_language(monkeypatch):
    monkeypatch.setenv("MAILSHIFT_LANG", "tr")
    set_language("en")
    try:
        assert get_language() == "en"
        assert t("common.unknown") == "(unknown)"
    finally:
        set_language(None)


def test_missing_key_and_placeholder_rendering():
    set_language("en")
    try:
        assert t("main.unsub.detected", count=3).startswith("[bold]3[/bold]")
        assert t("nonexistent.key") == "nonexistent.key"
    finally:
        set_language(None)


def test_cli_lang_flag_selects_turkish(tmp_path, monkeypatch):
    from click.testing import CliRunner
    from mailshift.main import main as main_command

    monkeypatch.setenv("MAILSHIFT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("MAILSHIFT_LANG", raising=False)
    set_language(None)
    try:
        result = CliRunner().invoke(main_command, ["--lang", "tr", "--history"])
        assert result.exit_code == 0, result.output
        assert "Temizlik Geçmişi" in result.output
    finally:
        set_language(None)
