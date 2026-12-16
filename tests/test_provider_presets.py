from unittest.mock import MagicMock, patch

import pytest

from mailshift.config.config import (
    AppConfig,
    Mode,
    Provider,
    PROVIDER_LABELS,
    PROVIDER_TRASH_FOLDERS,
    build_imap_config,
)
from mailshift.core.engine import MailEngine, _folder_matches_trash_name
from mailshift.i18n import CATALOG


NEW_PROVIDERS = [
    Provider.ICLOUD,
    Provider.YAHOO,
    Provider.FASTMAIL,
    Provider.ZOHO,
    Provider.GMX,
    Provider.MAILCOM,
]


@pytest.mark.parametrize(
    "provider,host,port,use_ssl",
    [
        (Provider.ICLOUD, "imap.mail.me.com", 993, True),
        (Provider.YAHOO, "imap.mail.yahoo.com", 993, True),
        (Provider.FASTMAIL, "imap.fastmail.com", 993, True),
        (Provider.ZOHO, "imap.zoho.com", 993, True),
        (Provider.GMX, "imap.gmx.com", 993, True),
        (Provider.MAILCOM, "imap.mail.com", 993, True),
    ],
)
def test_new_provider_imap_defaults(provider, host, port, use_ssl):
    cfg = build_imap_config(provider, "user@example.com", "app-password")
    assert cfg.host == host
    assert cfg.port == port
    assert cfg.use_ssl is use_ssl
    assert cfg.username == "user@example.com"
    assert cfg.password.get_secret_value() == "app-password"


def test_new_provider_labels_and_trash_folders():
    assert PROVIDER_LABELS[Provider.ICLOUD] == "iCloud Mail"
    assert PROVIDER_LABELS[Provider.YAHOO] == "Yahoo Mail"
    assert PROVIDER_LABELS[Provider.FASTMAIL] == "Fastmail"
    assert PROVIDER_LABELS[Provider.ZOHO] == "Zoho Mail"
    assert PROVIDER_LABELS[Provider.GMX] == "GMX"
    assert PROVIDER_LABELS[Provider.MAILCOM] == "Mail.com"

    for provider in NEW_PROVIDERS:
        assert PROVIDER_TRASH_FOLDERS[provider] == "Trash"
    assert PROVIDER_TRASH_FOLDERS[Provider.GMAIL] == "[Gmail]/Trash"


def _make_engine(provider: Provider) -> MailEngine:
    imap = build_imap_config(provider, "user@example.com", "p")
    cfg = AppConfig(provider=provider, mode=Mode.FAST, imap=imap)
    return MailEngine(cfg)


def _mock_conn(uidvalidity: str = "10") -> MagicMock:
    conn = MagicMock()
    conn.select.return_value = ("OK", [b"1"])
    conn.untagged_responses = {"UIDVALIDITY": [uidvalidity.encode()]}
    return conn


def _uidplus_copy_store_expunge_side_effect(accepted_folder: str):
    def _side_effect(command, uid, *args):
        if command == "copy":
            folder = args[0]
            return ("OK", [b"copied"]) if folder == accepted_folder else ("NO", [b"no such folder"])
        if command == "store":
            return ("OK", [b"flagged"])
        if command == "expunge":
            return ("OK", [b"expunged"])
        raise AssertionError(f"Unexpected UID command: {command}")

    return _side_effect


@pytest.mark.parametrize("provider", NEW_PROVIDERS)
def test_provider_move_to_trash_uses_trash_folder_and_marks_deleted(provider):
    engine = _make_engine(provider)
    conn = _mock_conn()
    conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    conn.list.return_value = (
        "OK",
        [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Sent) "/" "Sent"',
            b'(\\HasNoChildren \\Trash) "/" "Trash"',
        ],
    )
    conn.uid.side_effect = _uidplus_copy_store_expunge_side_effect('"Trash"')
    engine._conn = conn

    progress: list[str] = []
    moved = engine.move_to_trash(["201"], progress_cb=progress.append)

    assert moved == ["201"]
    assert progress == ["201"]
    conn.uid.assert_any_call("copy", "201", '"Trash"')
    conn.uid.assert_any_call("store", "201", "+FLAGS", r"(\Deleted)")
    conn.uid.assert_any_call("expunge", "201")
    for call in conn.uid.call_args_list:
        assert "[Gmail]" not in str(call)
        assert "[Google Mail]" not in str(call)


@pytest.mark.parametrize(
    "provider,localized_folder",
    [
        (Provider.ICLOUD, "Messages supprimés"),
        (Provider.YAHOO, "Corbeille"),
        (Provider.FASTMAIL, "Papierkorb"),
        (Provider.ZOHO, "Çöp Kutusu"),
        (Provider.GMX, "Gelöschte Objekte"),
        (Provider.MAILCOM, "Papelera"),
    ],
)
def test_special_use_trash_flag_finds_localized_folder(provider, localized_folder):
    engine = _make_engine(provider)
    conn = _mock_conn()
    conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    conn.list.return_value = (
        "OK",
        [
            b'(\\HasNoChildren \\Trash) "/" "' + localized_folder.encode("utf-8") + b'"',
            b'(\\HasNoChildren \\Sent) "/" "Sent"',
        ],
    )
    conn.uid.side_effect = _uidplus_copy_store_expunge_side_effect(f'"{localized_folder}"')
    engine._conn = conn

    moved = engine.move_to_trash(["301"], trash_folder="Trash")

    assert moved == ["301"]
    conn.uid.assert_any_call("copy", "301", '"Trash"')
    conn.uid.assert_any_call("copy", "301", f'"{localized_folder}"')
    conn.uid.assert_any_call("store", "301", "+FLAGS", r"(\Deleted)")
    conn.uid.assert_any_call("expunge", "301")


@pytest.mark.parametrize(
    "folder_name",
    [
        "Deleted Messages",
        "Deleted Items",
        "Gelöschte Objekte",
        "Çöp Kutusu",
        "Silinmiş Öğeler",
        "Corbeille",
        "Papelera",
        "Cestino",
        "INBOX.Trash",
        "Корзина",
    ],
)
def test_localized_trash_names_without_special_use_flag(folder_name):
    engine = _make_engine(Provider.GMX)
    conn = _mock_conn()
    conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    conn.list.return_value = (
        "OK",
        [f'(\\HasNoChildren) "/" "{folder_name}"'.encode("utf-8")],
    )
    conn.uid.side_effect = _uidplus_copy_store_expunge_side_effect(f'"{folder_name}"')
    engine._conn = conn

    moved = engine.move_to_trash(["401"], trash_folder="Trash")

    assert moved == ["401"]
    conn.uid.assert_any_call("copy", "401", f'"{folder_name}"')
    conn.uid.assert_any_call("store", "401", "+FLAGS", r"(\Deleted)")
    conn.uid.assert_any_call("expunge", "401")


def test_billing_folder_is_not_mistaken_for_bin():
    assert _folder_matches_trash_name("Billing") is False
    assert _folder_matches_trash_name("Binance") is False
    assert _folder_matches_trash_name("Bin") is True
    assert _folder_matches_trash_name("INBOX.Trash") is True


def test_non_gmail_never_uses_gmail_trash_fallbacks():
    engine = _make_engine(Provider.FASTMAIL)
    conn = _mock_conn()
    conn.capabilities = (b"IMAP4REV1", b"UIDPLUS")
    conn.list.return_value = ("NO", [b"list failed"])
    conn.uid.return_value = ("NO", [b"bad destination"])
    engine._conn = conn

    assert engine.move_to_trash(["501"], trash_folder="Trash") == []
    copy_calls = [call for call in conn.uid.call_args_list if call.args[0] == "copy"]
    assert copy_calls
    assert all(call.args[2] == '"Trash"' for call in copy_calls)
    for call in conn.uid.call_args_list:
        assert "[Gmail]" not in str(call)
        assert "[Google Mail]" not in str(call)


@pytest.mark.parametrize("provider", NEW_PROVIDERS)
def test_provider_delete_without_uidplus_guards_expunge(provider):
    engine = _make_engine(provider)
    conn = _mock_conn()
    conn.capabilities = (b"IMAP4REV1",)
    search_calls = []

    def _uid_side_effect(command, uid, *args):
        if command == "search":
            search_calls.append(uid)
            return ("OK", [b"" if len(search_calls) == 1 else b"601"])
        if command == "store":
            return ("OK", [b"flagged"])
        raise AssertionError(f"Unexpected UID command: {command}")

    conn.uid.side_effect = _uid_side_effect
    conn.expunge.return_value = ("OK", [b"expunged"])
    engine._conn = conn

    assert engine.delete_mails(["601"]) == ["601"]
    conn.uid.assert_any_call("store", "601", "+FLAGS", r"(\Deleted)")
    conn.expunge.assert_called_once_with()
    assert len(search_calls) == 2


def test_provider_menu_lists_all_presets():
    from mailshift.ui import cli as ui_cli

    with patch.object(ui_cli.Prompt, "ask", return_value="8") as ask, \
         patch.object(ui_cli, "clear_console"), \
         patch.object(ui_cli.console, "print"):
        provider = ui_cli.prompt_provider()

    assert provider == Provider.MAILCOM
    assert ask.call_args.kwargs["choices"] == [str(i) for i in range(1, 10)]


def test_new_provider_credential_help_exists_in_both_languages():
    for language in ("en", "tr"):
        catalog = CATALOG[language]
        for provider in NEW_PROVIDERS:
            prefix = f"cli.creds.{provider.value}"
            assert f"{prefix}.email_label" in catalog
            assert f"{prefix}.help_title" in catalog
            assert f"{prefix}.help" in catalog
            assert f"cli.provider.{provider.value}" in catalog
