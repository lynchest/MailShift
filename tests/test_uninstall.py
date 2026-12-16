from unittest.mock import MagicMock, patch

import pytest

from mailshift.ui import cli


def _render_prints(printed):
    return "\n".join(str(getattr(item, "renderable", item)) for item in printed)


def _make_fake_checkout(root):
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "config").write_text("[core]", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_app.py").write_text("def test_ok(): pass", encoding="utf-8")
    (root / "src" / "mailshift").mkdir(parents=True)
    (root / "src" / "mailshift" / "main.py").write_text("print('app')", encoding="utf-8")
    for name in [
        "main.py",
        "requirements.txt",
        "README.md",
        "LICENSE",
        ".gitignore",
        "whitelist.json",
        "blacklist.json",
        "mailshift.db",
    ]:
        (root / name).write_text("checkout", encoding="utf-8")
    return root


def _make_user_data(root):
    (root / "logs").mkdir(parents=True)
    (root / "logs" / "mailshift.log").write_text("log", encoding="utf-8")
    (root / "logs" / "cleanup_log_1.json").write_text("{}", encoding="utf-8")
    (root / "mailshift.db").write_bytes(b"sqlite")
    (root / "worker_profiles.json").write_text("{}", encoding="utf-8")
    (root / "power_user_settings.json").write_text("{}", encoding="utf-8")
    (root / "whitelist.json").write_text('["keep"]', encoding="utf-8")
    (root / "blacklist.json").write_text('{"promotion": []}', encoding="utf-8")
    (root / "notes.txt").write_text("unrelated", encoding="utf-8")
    return root


def test_uninstall_target_discovery_ignores_a_checkout(tmp_path):
    checkout = _make_fake_checkout(tmp_path / "checkout")
    (checkout / "pyproject.toml").write_text('[project]\nname = "mailshift"\n', encoding="utf-8")

    assert cli._collect_uninstall_targets(checkout) == []


def test_uninstall_target_discovery_does_not_follow_in_directory_symlinks(tmp_path):
    target = tmp_path / "personal"
    target.mkdir()
    try:
        (tmp_path / "logs").symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("Creating directory symbolic links requires privileges on this platform")

    assert cli._collect_uninstall_targets(tmp_path) == []


def test_uninstall_removes_only_user_data_and_keeps_checkout_files(tmp_path, monkeypatch):
    fake_checkout = _make_fake_checkout(tmp_path / "checkout")
    data_dir = _make_user_data(tmp_path / "user-data")
    monkeypatch.setenv("MAILSHIFT_DATA_DIR", str(data_dir))
    monkeypatch.setattr(cli, "ROOT_DIR", fake_checkout)
    printed = []
    delete_password = MagicMock()

    with patch("mailshift.ui.cli.Confirm.ask", return_value=True), \
         patch("mailshift.ui.cli.keyring.delete_password", delete_password), \
         patch("mailshift.ui.cli.console.print", side_effect=lambda *a, **k: printed.extend(a)):
        cli.handle_uninstall()

    assert not (data_dir / "mailshift.db").exists()
    assert not (data_dir / "logs").exists()
    assert not (data_dir / "worker_profiles.json").exists()
    assert not (data_dir / "power_user_settings.json").exists()
    assert not (data_dir / "whitelist.json").exists()
    assert not (data_dir / "blacklist.json").exists()
    assert (data_dir / "notes.txt").read_text(encoding="utf-8") == "unrelated"

    # Source checkout/package files must remain untouched.
    assert (fake_checkout / "main.py").is_file()
    assert (fake_checkout / "README.md").is_file()
    assert (fake_checkout / "LICENSE").is_file()
    assert (fake_checkout / "requirements.txt").is_file()
    assert (fake_checkout / ".git" / "config").is_file()
    assert (fake_checkout / "tests" / "test_app.py").is_file()
    assert (fake_checkout / "src" / "mailshift" / "main.py").is_file()
    assert (fake_checkout / "whitelist.json").is_file()
    assert (fake_checkout / "blacklist.json").is_file()
    assert (fake_checkout / "mailshift.db").is_file()

    deleted_keys = {(call.args[0], call.args[1]) for call in delete_password.call_args_list}
    assert ("MailShift", "gmail:username") in deleted_keys
    assert ("MailShift", "gmail:password") in deleted_keys
    assert ("MailShift", "proton:username") in deleted_keys
    assert ("MailShift", "proton:password") in deleted_keys
    assert ("MailShift", "custom:username") in deleted_keys
    assert ("MailShift", "custom:password") in deleted_keys

    rendered = _render_prints(printed)
    assert str(data_dir / "mailshift.db") in rendered
    assert "logs" in rendered


def test_uninstall_cancel_lists_items_and_changes_nothing(tmp_path, monkeypatch):
    fake_checkout = _make_fake_checkout(tmp_path / "checkout")
    data_dir = _make_user_data(tmp_path / "user-data")
    # Simulate a partial data directory: only database and logs exist.
    (data_dir / "worker_profiles.json").unlink()
    (data_dir / "power_user_settings.json").unlink()
    (data_dir / "whitelist.json").unlink()
    (data_dir / "blacklist.json").unlink()
    monkeypatch.setenv("MAILSHIFT_DATA_DIR", str(data_dir))
    monkeypatch.setattr(cli, "ROOT_DIR", fake_checkout)
    printed = []
    delete_password = MagicMock()

    with patch("mailshift.ui.cli.Confirm.ask", return_value=False), \
         patch("mailshift.ui.cli.keyring.delete_password", delete_password), \
         patch("mailshift.ui.cli.console.print", side_effect=lambda *a, **k: printed.extend(a)):
        cli.handle_uninstall()

    rendered = _render_prints(printed)
    assert str(data_dir / "mailshift.db") in rendered
    assert str(data_dir / "logs") in rendered
    assert "blacklist.json" not in rendered
    assert "power_user_settings.json" not in rendered
    delete_password.assert_not_called()
    assert (data_dir / "mailshift.db").exists()
    assert (data_dir / "logs").is_dir()
    assert (fake_checkout / "main.py").is_file()


def test_uninstall_survives_missing_keyring_entry(tmp_path, monkeypatch):
    fake_checkout = _make_fake_checkout(tmp_path / "checkout")
    data_dir = _make_user_data(tmp_path / "user-data")
    monkeypatch.setenv("MAILSHIFT_DATA_DIR", str(data_dir))
    monkeypatch.setattr(cli, "ROOT_DIR", fake_checkout)
    error = cli.keyring.errors.PasswordDeleteError("missing")

    with patch("mailshift.ui.cli.Confirm.ask", return_value=True), \
         patch("mailshift.ui.cli.keyring.delete_password", side_effect=error), \
         patch("mailshift.ui.cli.console.print"):
        cli.handle_uninstall()

    assert not (data_dir / "mailshift.db").exists()
    assert (fake_checkout / "main.py").is_file()
