import json
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

from mailshift.utils import history
from mailshift.models.models import MailMeta, ScanResult, ScanStats


@pytest.fixture
def mock_logs_dir(tmp_path):
    with patch("history.Path") as path_mock:
        # Patch Path so Path('logs') returns our temp dir
        # But we must be careful since Path is used in normal execution
        pass

    # A simpler way to test save_cleanup_log without mocking Path entirely:
    pass


def test_save_cleanup_log(monkeypatch, tmp_path):
    # Monkeypatch get_path so that when it's called with "logs", it returns tmp_path / "logs"
    original_get_path = history.get_path

    def mock_get_path(name):
        if name == "logs":
            return tmp_path / "logs"
        return original_get_path(name)

    monkeypatch.setattr(history, "get_path", mock_get_path)

    stats = ScanStats(
        total_scanned=10,
        marked_for_deletion=5,
        total_size_bytes=1024 * 1024 * 2,
        marked_size_bytes=1024 * 1024 * 1,
    )

    mail1 = MailMeta(uid="1", subject="Subj", sender="Sender", size_bytes=1024, date="2023")
    results = [
        ScanResult(mail=mail1, decision="SIL", reason="Spam"),
    ]

    log_file_path = history.save_cleanup_log(
        deleted_results=results,
        stats=stats,
        provider="gmail",
        mode="pro",
    )

    path = Path(log_file_path)
    assert path.exists()
    assert path.parent == (tmp_path / "logs")

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["provider"] == "gmail"
    assert data["mode"] == "pro"
    assert data["stats"]["total_scanned"] == 10
    assert data["stats"]["deleted_count"] == 1
    assert data["stats"]["space_saved_mb"] == 1.0


def test_save_cleanup_log_dry_run_includes_preview_metadata(monkeypatch, tmp_path):
    original_get_path = history.get_path

    def mock_get_path(name):
        if name == "logs":
            return tmp_path / "logs"
        return original_get_path(name)

    monkeypatch.setattr(history, "get_path", mock_get_path)

    stats = ScanStats(total_scanned=3, marked_for_deletion=2, marked_size_bytes=2048)
    results = [
        ScanResult(
            mail=MailMeta(uid="11", subject="Promo", sender="x", size_bytes=1024, date="2025"),
            decision="SIL",
            reason="promotion",
        )
    ]

    log_file_path = history.save_cleanup_log(
        deleted_results=results,
        stats=stats,
        provider="proton",
        mode="fast",
        dry_run=True,
        action="preview",
    )

    with open(log_file_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert data["is_dry_run"] is True
    assert data["action"] == "preview"
    assert data["stats"]["deleted_count"] == 0
    assert data["stats"]["candidate_count"] == 1
    assert len(data["deleted_messages"]) == 1


def test_export_scan_results_json(tmp_path):
    output_path = tmp_path / "results.json"
    
    mail1 = MailMeta(uid="1", subject="Subj", sender="Sender", size_bytes=1024, date="2023")
    results = [
        ScanResult(mail=mail1, decision="SIL", reason="Spam"),
    ]

    history.export_scan_results(results, str(output_path))

    assert output_path.exists()
    with open(output_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    
    assert len(data) == 1
    assert data[0]["uid"] == "1"
    assert data[0]["decision"] == "SIL"


def test_export_scan_results_csv(tmp_path):
    output_path = tmp_path / "results.csv"
    
    mail1 = MailMeta(uid="1", subject="A subject", sender="A sender", size_bytes=1024, date="2023")
    results = [
        ScanResult(mail=mail1, decision="SIL", reason="Spam"),
    ]

    history.export_scan_results(results, str(output_path))

    assert output_path.exists()
    with open(output_path, "r", encoding="utf-8") as f:
        lines = f.readlines()
        
    assert len(lines) == 2  # header + 1 row
    assert "uid,sender,subject,date,size_bytes,decision,reason" in lines[0]
    assert "1,A sender,A subject,2023,1024,SIL,Spam" in lines[1]


def test_save_cleanup_log_does_not_overwrite_same_second_logs(monkeypatch, tmp_path):
    from datetime import datetime as real_datetime

    class FrozenDateTime:
        @classmethod
        def now(cls):
            return real_datetime(2026, 1, 2, 3, 4, 5)

    monkeypatch.setattr(history, "datetime", FrozenDateTime)
    monkeypatch.setattr(history, "get_path", lambda name: tmp_path / "logs")

    stats = ScanStats(total_scanned=1)
    results = [ScanResult(mail=MailMeta(uid="1", subject="One"), decision="SIL")]
    first = history.save_cleanup_log(results, stats, "gmail", "fast")
    second = history.save_cleanup_log(results, stats, "gmail", "fast")

    assert first != second
    assert Path(first).exists()
    assert Path(second).exists()


def test_export_scan_results_csv_neutralizes_formula_cells(tmp_path):
    output_path = tmp_path / "results.csv"
    results = [
        ScanResult(
            mail=MailMeta(
                uid="7",
                subject="+SUM(A1:A2)",
                sender="=cmd|' /C calc'!A0",
                date="@formula",
                size_bytes=10,
            ),
            decision="SIL",
            reason="-1+1",
        )
    ]

    history.export_scan_results(results, str(output_path))

    import csv

    with open(output_path, "r", encoding="utf-8", newline="") as f:
        row = next(csv.DictReader(f))
    assert row["sender"].startswith("'")
    assert row["subject"].startswith("'")
    assert row["date"].startswith("'")
    assert row["reason"].startswith("'")
