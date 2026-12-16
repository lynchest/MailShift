import json
from pathlib import Path

from mailshift.utils import paths


def test_env_override_controls_user_data_path(monkeypatch, tmp_path):
    data_dir = tmp_path / "custom data"
    monkeypatch.setenv("MAILSHIFT_DATA_DIR", str(data_dir))
    monkeypatch.setattr(paths, "LEGACY_DATA_DIR", tmp_path / "legacy-empty")

    assert paths.get_data_dir() == data_dir.resolve()
    result = paths.get_path("mailshift.db")
    assert result == (data_dir / "mailshift.db").resolve()
    assert data_dir.is_dir()


def test_platform_default_data_directories(tmp_path):
    home = tmp_path / "home"
    assert paths.resolve_user_data_dir(
        platform="darwin", env={}, home=home
    ) == (home / "Library" / "Application Support" / "MailShift").resolve()

    local = tmp_path / "LocalAppData"
    assert paths.resolve_user_data_dir(
        platform="win32", env={"LOCALAPPDATA": str(local)}, home=home
    ) == (local / "MailShift").resolve()

    xdg = tmp_path / "xdg"
    assert paths.resolve_user_data_dir(
        platform="linux", env={"XDG_DATA_HOME": str(xdg)}, home=home
    ) == (xdg / "mailshift").resolve()
    assert paths.resolve_user_data_dir(
        platform="linux", env={}, home=home
    ) == (home / ".local" / "share" / "mailshift").resolve()


def test_env_override_wins_over_platform_defaults(monkeypatch, tmp_path):
    override = tmp_path / "override"
    result = paths.resolve_user_data_dir(
        platform="darwin",
        env={"MAILSHIFT_DATA_DIR": str(override), "HOME": str(tmp_path)},
        home=tmp_path,
    )
    assert result == override.resolve()


def test_initialize_migrates_by_copy_and_seeds_keywords(tmp_path):
    legacy = tmp_path / "legacy"
    data_dir = tmp_path / "data"
    (legacy / "logs").mkdir(parents=True)
    (legacy / "logs" / "cleanup_log_1.json").write_text("{}", encoding="utf-8")
    (legacy / "mailshift.db").write_bytes(b"sqlite")
    (legacy / "worker_profiles.json").write_text("{}", encoding="utf-8")
    (legacy / "power_user_settings.json").write_text("{}", encoding="utf-8")
    (legacy / "whitelist.json").write_text('["legacy-keep"]', encoding="utf-8")
    (legacy / "blacklist.json").write_text('{"promotion": ["legacy-junk"]}', encoding="utf-8")
    # Source/package files must never be copied or removed.
    (legacy / "main.py").write_text("print('source')", encoding="utf-8")
    (legacy / ".git").mkdir()
    (legacy / ".git" / "config").write_text("[core]", encoding="utf-8")

    paths.initialize_user_data(data_dir=data_dir, legacy_dir=legacy)

    assert (data_dir / "mailshift.db").read_bytes() == b"sqlite"
    assert (data_dir / "logs" / "cleanup_log_1.json").is_file()
    assert (data_dir / "worker_profiles.json").is_file()
    assert (data_dir / "power_user_settings.json").is_file()
    assert json.loads((data_dir / "whitelist.json").read_text(encoding="utf-8")) == ["legacy-keep"]
    assert json.loads((data_dir / "blacklist.json").read_text(encoding="utf-8")) == {
        "promotion": ["legacy-junk"]
    }
    assert not (data_dir / "main.py").exists()
    assert not (data_dir / ".git").exists()
    # Migration copies, never moves/deletes the legacy files.
    assert (legacy / "mailshift.db").read_bytes() == b"sqlite"
    assert (legacy / "logs" / "cleanup_log_1.json").is_file()
    assert (legacy / "whitelist.json").is_file()


def test_initialize_seeds_packaged_keyword_defaults(tmp_path, monkeypatch):
    package = tmp_path / "package"
    package.mkdir()
    (package / "whitelist.json").write_text('["packaged-keep"]', encoding="utf-8")
    (package / "blacklist.json").write_text('{"promotion": ["packaged-junk"]}', encoding="utf-8")
    legacy = tmp_path / "empty-legacy"
    legacy.mkdir()
    data_dir = tmp_path / "data"

    monkeypatch.setattr(paths, "PACKAGE_DIR", package)
    monkeypatch.setattr(paths, "LEGACY_DATA_DIR", legacy)
    paths.initialize_user_data(data_dir=data_dir, legacy_dir=legacy)

    assert json.loads((data_dir / "whitelist.json").read_text(encoding="utf-8")) == ["packaged-keep"]
    assert json.loads((data_dir / "blacklist.json").read_text(encoding="utf-8")) == {
        "promotion": ["packaged-junk"]
    }


def test_get_path_seeds_and_keeps_traversal_protection(tmp_path, monkeypatch):
    data_dir = tmp_path / "user-data"
    legacy = tmp_path / "legacy-empty"
    legacy.mkdir()
    package = tmp_path / "package"
    package.mkdir()
    (package / "whitelist.json").write_text('["safe"]', encoding="utf-8")
    (package / "blacklist.json").write_text('{"promotion": []}', encoding="utf-8")
    monkeypatch.setenv("MAILSHIFT_DATA_DIR", str(data_dir))
    monkeypatch.setattr(paths, "LEGACY_DATA_DIR", legacy)
    monkeypatch.setattr(paths, "PACKAGE_DIR", package)

    target = paths.get_path("logs/example.log")

    assert target == (data_dir / "logs" / "example.log").resolve()
    assert (data_dir / "whitelist.json").is_file()
    assert not (data_dir / "logs").exists()

    try:
        paths.get_path("../escape.txt")
        raise AssertionError("expected traversal to be rejected")
    except ValueError as exc:
        assert "Path traversal attempt detected" in str(exc)
