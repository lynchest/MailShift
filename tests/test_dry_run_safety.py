from unittest.mock import MagicMock, patch

from mailshift.config.config import AppConfig, Mode, Provider, build_imap_config
from mailshift.models.models import MailMeta, ScanResult, ScanStats
from mailshift import main as main_module


def _make_cfg(dry_run: bool) -> AppConfig:
    return AppConfig(
        provider=Provider.GMAIL,
        mode=Mode.FAST,
        imap=build_imap_config(Provider.GMAIL, "user@gmail.com", "secret"),
        dry_run=dry_run,
    )


def _make_result(uid: str = "1", unsubscribe_url: str | None = None) -> ScanResult:
    return ScanResult(
        mail=MailMeta(
            uid=uid,
            subject="Promo",
            sender="promo@example.com",
            unsubscribe_url=unsubscribe_url,
        ),
        decision="SIL",
        reason="unit-test",
    )


def _collect_prints():
    printed = []
    return printed, lambda *args, **kwargs: printed.extend(args)


def test_delete_or_move_refuses_permanent_delete_in_dry_run():
    cfg = _make_cfg(dry_run=True)
    engine = MagicMock()
    engine.delete_mails.return_value = ["1"]
    engine.move_to_trash.return_value = ["1"]
    result = _make_result()
    printed, capture = _collect_prints()

    with patch("mailshift.main.console.print", side_effect=capture), \
         patch("mailshift.main.save_cleanup_log") as save_log, \
         patch("mailshift.main._prompt_unsubscribe") as prompt_unsub:
        main_module._delete_or_move(engine, [result], ScanStats(), cfg, "1")

    engine.delete_mails.assert_not_called()
    engine.move_to_trash.assert_not_called()
    save_log.assert_not_called()
    prompt_unsub.assert_called_once()
    assert any("--no-dry-run" in str(getattr(item, "renderable", item)) for item in printed)


def test_delete_or_move_refuses_trash_in_dry_run():
    cfg = _make_cfg(dry_run=True)
    engine = MagicMock()
    result = _make_result()
    printed, capture = _collect_prints()

    with patch("mailshift.main.console.print", side_effect=capture), \
         patch("mailshift.main.save_cleanup_log") as save_log, \
         patch("mailshift.main._prompt_unsubscribe"):
        main_module._delete_or_move(engine, [result], ScanStats(), cfg, "2")

    engine.delete_mails.assert_not_called()
    engine.move_to_trash.assert_not_called()
    save_log.assert_not_called()
    assert any("--no-dry-run" in str(getattr(item, "renderable", item)) for item in printed)


def test_post_scan_menu_does_not_offer_delete_in_dry_run():
    cfg = _make_cfg(dry_run=True)
    engine = MagicMock()
    result = _make_result()
    printed, capture = _collect_prints()

    with patch("mailshift.main.console.print", side_effect=capture), \
         patch("mailshift.main.Prompt.ask") as ask, \
         patch("mailshift.main.save_cleanup_log"), \
         patch("mailshift.main._prompt_unsubscribe"):
        main_module._handle_post_scan_action(engine, [result], ScanStats(), cfg)

    ask.assert_not_called()
    engine.delete_mails.assert_not_called()
    engine.move_to_trash.assert_not_called()
    rendered = "\n".join(str(getattr(item, "renderable", item)) for item in printed)
    assert "--no-dry-run" in rendered


def test_post_scan_menu_allows_delete_in_live_mode():
    cfg = _make_cfg(dry_run=False)
    engine = MagicMock()
    engine.delete_mails.return_value = ["1"]
    result = _make_result()

    with patch("mailshift.main.console.print"), \
         patch("mailshift.main.clear_console"), \
         patch("mailshift.main.Prompt.ask", return_value="1") as ask, \
         patch("mailshift.main.save_cleanup_log", return_value="cleanup.log"), \
         patch("mailshift.main._prompt_unsubscribe"):
        main_module._handle_post_scan_action(engine, [result], ScanStats(), cfg)

    assert ask.called
    engine.delete_mails.assert_called_once()
    assert engine.delete_mails.call_args.args[0] == ["1"]


def test_prompt_unsubscribe_does_not_send_requests_in_dry_run():
    result = _make_result(unsubscribe_url="https://example.com/unsubscribe")
    perform = MagicMock()
    printed, capture = _collect_prints()

    with patch.object(main_module, "Prompt") as prompt, \
         patch("mailshift.main.console.print", side_effect=capture):
        prompt.ask.return_value = "1"
        main_module._prompt_unsubscribe([result], perform_fn=perform, dry_run=True)

    perform.assert_not_called()
    assert any("--no-dry-run" in str(getattr(item, "renderable", item)) for item in printed)


def test_configure_scan_passes_explicit_no_dry_run_for_interactive_wizard():
    with patch("mailshift.main.resolve_account", return_value=(Provider.GMAIL, "user@gmail.com")), \
         patch("mailshift.main.prompt_mode", return_value=(Mode.FAST, "qwen3.5:2B", "ollama", None)), \
         patch("mailshift.main.prompt_credentials", return_value=("user@gmail.com", "secret")), \
         patch("mailshift.main.get_worker_probe_preference", return_value=None), \
         patch("mailshift.main.resolve_worker_plan", return_value=MagicMock(workers=1, is_effective=False, was_clamped=False, source="auto")), \
         patch("mailshift.main.clear_console"), \
         patch("mailshift.main.console.print"), \
         patch("mailshift.main.get_system_info"), \
         patch("mailshift.main.format_system_info", return_value=""):
        cfg, *_ = main_module._configure_scan(
            None, None, None, None, None, None, True, False, None, None, None,
            "http://localhost:11434", "qwen3.5:2B", None, None, None,
            choose_mode=True,
        )

    assert cfg.dry_run is False
