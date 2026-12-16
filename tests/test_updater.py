from unittest.mock import MagicMock, patch
from mailshift.utils.updater import (
    _parse_version,
    _get_installed_version,
    _get_pypi_version,
    check_and_prompt_update,
)


def test_parse_version():
    assert _parse_version("1.0.1") == (1, 0, 1)
    assert _parse_version("1.0.2") > _parse_version("1.0.1")
    assert _parse_version("2.0.0") > _parse_version("1.9.9")
    assert _parse_version("1.0.1") == _parse_version("1.0.1")
    assert _parse_version("1.0.0b1") == (1, 0, 0)


def test_pipx_update_prompt_when_newer_version_available():
    mock_console = MagicMock()

    with patch("mailshift.utils.updater._get_local_commit", return_value=None), \
         patch("mailshift.utils.updater._get_installed_version", return_value="1.0.1"), \
         patch("mailshift.utils.updater._get_pypi_version", return_value="1.0.2"):

        check_and_prompt_update(mock_console)

        assert mock_console.print.called
        panel = mock_console.print.call_args[0][0]
        content = str(panel.renderable)
        assert "pipx upgrade mailshift" in content
        assert "1.0.2" in content


def test_pipx_no_prompt_when_up_to_date():
    mock_console = MagicMock()

    with patch("mailshift.utils.updater._get_local_commit", return_value=None), \
         patch("mailshift.utils.updater._get_installed_version", return_value="1.0.1"), \
         patch("mailshift.utils.updater._get_pypi_version", return_value="1.0.1"):

        check_and_prompt_update(mock_console)

        assert not mock_console.print.called


def test_official_origin_check_rejects_untrusted_remotes():
    from mailshift.utils.updater import _is_official_origin

    assert _is_official_origin("https://github.com/lynchest/MailShift.git") is True
    assert _is_official_origin("git@github.com:lynchest/MailShift.git") is True
    assert _is_official_origin("https://github.com/attacker/MailShift.git") is False
    assert _is_official_origin("https://evil.example/lynchest/MailShift.git") is False


def _install_fake_git(monkeypatch, repo_root, origin_url, calls):
    import subprocess
    import mailshift.utils.updater as updater

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        if cmd[:3] == ["git", "rev-parse", "--show-toplevel"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=f"{repo_root}\n", stderr="")
        if cmd[:4] == ["git", "remote", "get-url", "origin"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=f"{origin_url}\n", stderr="")
        if cmd[:3] == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="deadbeef\n", stderr="")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if cmd[:4] == ["git", "rev-list", "--count", "--left-only"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="0\n", stderr="")
        if cmd[:2] == ["git", "pull"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    monkeypatch.setattr(updater.subprocess, "run", fake_run)


def test_updater_does_not_pull_in_unrelated_git_repo(monkeypatch, tmp_path):
    from mailshift.utils import updater

    calls = []
    _install_fake_git(
        monkeypatch,
        repo_root=tmp_path,
        origin_url="https://github.com/lynchest/MailShift.git",
        calls=calls,
    )
    with patch("mailshift.utils.updater._get_installed_version", return_value=None), \
         patch("mailshift.utils.updater._get_remote_commit", return_value="cafebabe"):
        check_and_prompt_update(MagicMock())

    assert updater._get_local_commit() is None
    assert not any(cmd[:2] == ["git", "pull"] for cmd, _ in calls)
    assert updater._get_local_commit() is None


def test_updater_does_not_pull_from_untrusted_origin(monkeypatch, tmp_path):
    from mailshift.utils import updater

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    (repo_root / "pyproject.toml").write_text(
        '[project]\nname = "mailshift"\n', encoding="utf-8"
    )
    (repo_root / "src" / "mailshift").mkdir(parents=True)

    calls = []
    _install_fake_git(
        monkeypatch,
        repo_root=repo_root,
        origin_url="https://evil.example/lynchest/MailShift.git",
        calls=calls,
    )
    with patch("mailshift.utils.updater._get_installed_version", return_value=None), \
         patch("mailshift.utils.updater._get_remote_commit", return_value="cafebabe"):
        check_and_prompt_update(MagicMock())

    assert updater._get_local_commit() is None
    assert not any(cmd[:2] == ["git", "pull"] for cmd, _ in calls)
