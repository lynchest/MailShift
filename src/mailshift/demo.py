"""
demo.py | Offline demo scan using built-in synthetic sample messages.
"""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

from rich import box
from rich.panel import Panel

from .core.analyzers.fast import fast_analyze
from .i18n import t
from .models.models import MailMeta, ScanResult, ScanStats
from .ui.styles import build_results_table, build_stats_panel, console, print_banner

_DEMO_DATA_PATH = ("data", "demo_mails.json")


def load_demo_data() -> list[dict[str, Any]]:
    """Load the built-in synthetic demo message definitions."""
    resource = resources.files("mailshift").joinpath(*_DEMO_DATA_PATH)
    with resource.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, list):
        raise ValueError("Demo data must be a JSON list of messages.")
    return data


def build_demo_mails() -> list[MailMeta]:
    """Convert demo data records into MailMeta objects."""
    mails: list[MailMeta] = []
    for item in load_demo_data():
        mails.append(
            MailMeta(
                uid=str(item["uid"]),
                subject=str(item.get("subject", "")),
                sender=str(item.get("sender", "")),
                date=str(item.get("date", "")),
                size_bytes=int(item.get("size_bytes", 0)),
                body_preview=str(item.get("body_preview", "")),
                has_attachment=bool(item.get("has_attachment", False)),
            )
        )
    return mails


def run_demo() -> list[ScanResult]:
    """Run the Fast analyzer against built-in sample messages and print results."""
    print_banner()
    console.print(
        Panel(
            t("demo.intro"),
            title=t("demo.title"),
            border_style="cyan",
            box=box.ROUNDED,
        )
    )

    mails = build_demo_mails()
    results = [fast_analyze(mail) for mail in mails]

    stats = ScanStats()
    for result in results:
        stats.total_scanned += 1
        stats.total_size_bytes += result.mail.size_bytes
        if result.decision == "SIL":
            stats.marked_for_deletion += 1
            stats.marked_size_bytes += result.mail.size_bytes

    to_delete = [result for result in results if result.decision == "SIL"]
    kept = [result for result in results if result.decision != "SIL"]

    console.print(build_results_table(to_delete))
    console.print(build_results_table(kept, title=t("demo.kept_title"), border_style="green"))
    console.print(build_stats_panel(stats, dry_run=True))
    console.print(Panel(t("demo.done"), border_style="green", box=box.ROUNDED))
    return results
