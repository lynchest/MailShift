from unittest.mock import MagicMock, patch

import pytest

from mailshift import main as main_module
from mailshift.config.config import Mode, Provider
from mailshift.core.engine import LoginRejectedError
from mailshift.models.models import ScanStats
from mailshift.ui import cli
from tests.test_dry_run_safety import _make_cfg, _make_result


@pytest.mark.parametrize("address,provider", [
    ("a@gmail.com", Provider.GMAIL),
    ("A@ProtonMail.com", Provider.PROTON),
    ("a@me.com", Provider.ICLOUD),
    ("a@company.example", None),
    ("plain-user", None),
])
def test_detect_provider(address, provider):
    assert cli.detect_provider(address) is provider


def test_resolve_account_asks_only_for_the_address_on_known_domains():
    with patch.object(cli, "load_last_account", return_value=None), \
         patch.object(cli, "_prompt_nonempty", return_value="a@gmail.com"), \
         patch.object(cli, "prompt_provider") as menu:
        assert cli.resolve_account() == (Provider.GMAIL, "a@gmail.com")
    menu.assert_not_called()


def test_resolve_account_reuses_last_account_without_questions():
    with patch.object(cli, "load_last_account", return_value=(Provider.GMAIL, "a@gmail.com")), \
         patch.object(cli, "_prompt_nonempty") as ask:
        assert cli.resolve_account() == (Provider.GMAIL, "a@gmail.com")
    ask.assert_not_called()


def test_last_account_needs_a_matching_saved_password(tmp_path):
    with patch.object(cli, "get_path", lambda name: tmp_path / name):
        cli.remember_account(Provider.GMAIL, "a@gmail.com")
        with patch.object(cli, "_get_saved_credentials", return_value=None):
            assert cli.load_last_account() is None
        with patch.object(cli, "_get_saved_credentials", return_value=("a@gmail.com", "x")):
            assert cli.load_last_account() == (Provider.GMAIL, "a@gmail.com")


def test_auto_mode_falls_back_to_fast_when_no_ai_is_ready():
    with patch.object(cli, "decision_dependencies_available", return_value=False), \
         patch.object(cli, "get_lm_studio_models", return_value=[]), \
         patch.object(cli, "get_ollama_models", return_value=[]):
        assert cli.auto_select_mode()[0] is Mode.FAST


def test_auto_mode_picks_running_ollama_model():
    with patch.object(cli, "decision_dependencies_available", return_value=False), \
         patch.object(cli, "get_lm_studio_models", return_value=[]), \
         patch.object(cli, "get_ollama_models", return_value=["qwen3.5:2b"]), \
         patch.object(cli, "preload_model_in_background"):
        assert cli.auto_select_mode() == (Mode.PRO, "qwen3.5:2b", "ollama", None)


@pytest.mark.parametrize("tty,answer,moved", [(True, True, True), (True, False, False), (False, True, False)])
def test_dry_run_moves_to_trash_only_after_interactive_yes(tty, answer, moved):
    engine = MagicMock()
    engine.move_to_trash.return_value = ["1"]
    cfg = _make_cfg(dry_run=True)
    with patch("mailshift.main.sys.stdin.isatty", return_value=tty), \
         patch("mailshift.main.Confirm.ask", return_value=answer) as confirm, \
         patch("mailshift.main.save_cleanup_log", return_value="log"), \
         patch("mailshift.main._prompt_unsubscribe") as unsubscribe, \
         patch("mailshift.main.console.print"):
        main_module._handle_post_scan_action(engine, [_make_result()], ScanStats(), cfg)
    assert engine.move_to_trash.called is moved
    engine.delete_mails.assert_not_called()
    assert unsubscribe.call_args.kwargs["dry_run"] is True
    assert cfg.dry_run is True
    if tty:
        assert confirm.call_args.kwargs["default"] is False


def test_fast_mode_scan_returns_results():
    result = _make_result()
    engine = MagicMock()
    engine.analyze.side_effect = lambda mails, progress_cb: (progress_cb(result), (None, None))[1]
    with patch("mailshift.main._load_and_fetch_mails", return_value=[result.mail]):
        results = main_module._scan_and_analyze(
            engine, _make_cfg(dry_run=True), ["1"], MagicMock(), MagicMock(), "m", MagicMock()
        )
    assert results == [result]


@pytest.mark.parametrize("used_saved", [True, False])
def test_rejected_saved_password_is_forgotten(used_saved):
    engine = MagicMock()
    engine.connect.side_effect = LoginRejectedError("no")
    with patch.object(main_module.session_state, "used_saved_credentials", used_saved), \
         patch("mailshift.main.forget_account") as forget, \
         patch("mailshift.main.console.print"), pytest.raises(SystemExit):
        main_module._connect_and_list_uids(_make_cfg(dry_run=True), engine)
    assert forget.called is used_saved
