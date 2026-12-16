from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ..i18n import t
from ..models.models import ScanResult, ScanStats

console = Console()


def clear_console() -> None:
    """Terminali temizleyerek daha minimal bir yapı sunar."""
    console.clear()
    print_banner()


BANNER = r"""
 __  __      _ _ ____  _  __ _   
|  \/  | __ _(_) / ___||(_)/ _| |_ 
| |\/| |/ _` | | \___ \| | | |_| __|
| |  | | (_| | | |___) | | |  _| |_ 
|_|  |_|\__,_|_|_|____/|_|_|_|  \__|
"""


def print_banner() -> None:
    console.print(
        Panel(
            Text(BANNER, style="bold cyan", justify="center"),
            subtitle=t("styles.banner.subtitle"),
            border_style="cyan",
            box=box.DOUBLE_EDGE,
        )
    )


def build_results_table(
    results: list[ScanResult], title: str | None = None, border_style: str = "red"
) -> Table:
    """Tarama sonuçlarını tablo olarak oluşturur.

    Dar terminallerde Tarih sütunu atlanır; aksi halde Rich son sütunları sıfır
    genişliğe sıkıştırır ve kararın gerekçesi görünmez olur.
    """
    narrow = console.width < 120

    table = Table(
        title=title or t("styles.results.title"),
        box=box.ROUNDED,
        border_style=border_style,
        show_lines=True,
    )

    # Sütun tanımlamaları
    table.add_column("#", style="dim", width=3)
    table.add_column(t("styles.results.col.from"), style="cyan", max_width=35, ratio=3, no_wrap=True)
    table.add_column(t("styles.results.col.subject"), style="white", max_width=50, ratio=4, no_wrap=True)
    if not narrow:
        table.add_column(t("styles.results.col.date"), style="dim", max_width=22)
    table.add_column(t("styles.results.col.size"), style="yellow", justify="right", no_wrap=True)
    table.add_column(t("styles.results.col.reason"), style="magenta", max_width=24, min_width=14, overflow="fold")
    table.expand = True

    for idx, result in enumerate(results, start=1):
        m = result.mail
        # Boyut formatlaması için yardımcı fonksiyon
        size_str = (
            f"{m.size_bytes / 1024:.1f} KB"
            if m.size_bytes < 1024 * 1024
            else f"{m.size_bytes / (1024*1024):.2f} MB"
        )

        row = [
            str(idx),
            m.sender[:35] if m.sender else t("styles.results.unknown"),
            m.subject[:50] if m.subject else t("styles.results.no_subject"),
        ]
        if not narrow:
            row.append(m.date[:22] if m.date else "")
        row += [size_str, result.reason]
        table.add_row(*row)

    return table


def build_stats_panel(stats: ScanStats, dry_run: bool) -> Panel:
    """Toplam istatistikleri özetleyen paneli oluşturur."""
    
    mode_tag = t("styles.stats.dry_run") if dry_run else t("styles.stats.live")
    
    table = Table(box=None, show_header=False, padding=(0, 1))
    table.add_column(style="bold", min_width=24)
    table.add_column()
    table.add_row(t("styles.stats.total_scanned"), str(stats.total_scanned))
    table.add_row(t("styles.stats.marked"), str(stats.marked_for_deletion))
    table.add_row(t("styles.stats.space_saved"), f"{stats.space_saved_mb:.2f} MB")
    table.add_row(t("styles.stats.errors"), str(len(stats.errors)))
    table.add_row(t("styles.stats.mode"), mode_tag)
    
    return Panel(
        table,
        title=t("styles.stats.title"),
        border_style="green",
        box=box.ROUNDED,
    )
