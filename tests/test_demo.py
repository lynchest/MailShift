import importlib
import re
import socket
import urllib.request
from pathlib import Path

import click
import keyring
import pytest
from click.testing import CliRunner

from mailshift.core.analyzers.fast import fast_analyze
from mailshift.demo import build_demo_mails, load_demo_data
from mailshift.ui import cli as ui_cli
from mailshift.utils.paths import get_data_dir


def _snapshot_files(root: Path) -> dict[str, tuple[int, int]]:
    snapshot: dict[str, tuple[int, int]] = {}
    if not root.exists():
        return snapshot
    for path in sorted(root.rglob("*")):
        if path.is_file():
            stat = path.stat()
            snapshot[path.relative_to(root).as_posix()] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


def test_demo_data_is_synthetic_and_covers_expected_cases() -> None:
    records = load_demo_data()
    assert records
    uids = [item["uid"] for item in records]
    assert len(uids) == len(set(uids))
    assert all(".example>" in item["sender"] for item in records)
    assert any("Doğrulama" in item["subject"] or "bülten" in item["subject"] or "kampanya" in item["subject"] for item in records)
    assert any(bool(item["has_attachment"]) for item in records)

    results = [fast_analyze(mail) for mail in build_demo_mails()]
    assert all(result.decision in {"SIL", "TUT"} for result in results)
    assert any(result.reason == "has_attachment" for result in results)
    assert any(result.decision == "TUT" and "verification" in result.reason for result in results)
    assert any(result.decision == "TUT" and "invoice" in result.reason for result in results)
    assert any(result.decision == "TUT" and "doğrulama" in result.reason for result in results)
    assert any(result.decision == "SIL" and ":newsletter:" in result.reason for result in results)
    assert any(result.decision == "SIL" and ":promotion:" in result.reason for result in results)
    assert any(result.decision == "SIL" and ":newsletter:" in result.reason and "bülten" in result.reason for result in results)
    assert any(result.decision == "SIL" and ":promotion:" in result.reason and "kampanya" in result.reason for result in results)
    assert any(result.decision == "TUT" and result.reason == "no match" for result in results)


def test_demo_cli_is_offline_and_writes_no_history_or_database(monkeypatch: pytest.MonkeyPatch) -> None:
    main_module = importlib.import_module("mailshift.main")
    data_dir = get_data_dir()
    before = _snapshot_files(data_dir)

    def forbidden(*args, **kwargs):
        raise AssertionError("Offline demo attempted a forbidden call")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(keyring, "get_password", forbidden)
    monkeypatch.setattr(keyring, "set_password", forbidden)
    monkeypatch.setattr(keyring, "delete_password", forbidden)
    monkeypatch.setattr(main_module, "check_and_prompt_update", forbidden)
    monkeypatch.setattr(main_module, "MailEngine", forbidden)
    monkeypatch.setattr(main_module, "save_mails_cache", forbidden)
    monkeypatch.setattr(main_module, "save_cleanup_log", forbidden)
    monkeypatch.setattr(ui_cli, "prompt_credentials", forbidden)
    monkeypatch.setattr(ui_cli, "prompt_provider", forbidden)
    monkeypatch.setattr(ui_cli, "prompt_mode", forbidden)

    result = CliRunner().invoke(main_module.main, ["--demo"], color=False)
    output = click.unstyle(result.output)

    assert result.exit_code == 0, result.output
    assert "Offline Demo" in result.output
    assert "synthetic" in result.output
    assert "Messages marked for deletion" in result.output
    assert "Messages kept" in result.output
    assert "Scan Statistics" in result.output
    assert re.search(r"Total scanned:\s+9\b", output)
    assert re.search(r"Marked for deletion:\s+4\b", output)
    assert "Demo complete." in result.output
    assert _snapshot_files(data_dir) == before
    assert not (data_dir / "mailshift.db").exists()
    logs_dir = data_dir / "logs"
    assert not logs_dir.exists() or not list(logs_dir.glob("cleanup_log_*.json"))
