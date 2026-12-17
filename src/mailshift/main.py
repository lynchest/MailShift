"""
main.py – MailShift CLI entry point.

Usage examples
--------------
# Interactive (prompts for provider, mode, credentials):
    mailshift

# Non-interactive with all flags:
    mailshift --provider gmail --mode fast --username you@gmail.com \
        --password "app-password" --dry-run

# Actually delete (no dry-run):
    mailshift --provider gmail --mode pro --username you@gmail.com \
        --password "app-password" --no-dry-run

# Running from source checkout:
    python main.py
"""

from __future__ import annotations

import sys
import io
import re
import socket
import time
import threading
import unicodedata
from datetime import date
from typing import Optional, List
from concurrent.futures import ThreadPoolExecutor, as_completed

# Windows Terminal Fix
if sys.platform == "win32":
    import os
    if getattr(sys.stdout, "encoding", "").lower() != "utf-8":
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    if getattr(sys.stderr, "encoding", "").lower() != "utf-8":
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    if "TERM" not in os.environ:
        os.environ["TERM"] = "xterm-256color"

import click
from rich import box
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
)
from rich.prompt import Confirm, Prompt

from .i18n import decision_label, set_language, t
from .config.config import (
    AppConfig,
    DEFAULT_SYSTEM_PROMPT,
    DecisionConfig,
    LMStudioConfig,
    Mode,
    OllamaConfig,
    Provider,
    PROVIDER_LABELS,
    PROVIDER_TRASH_FOLDERS,
    build_imap_config,
)
from .utils.hardware import (
    format_system_info,
    get_system_info,
    persist_worker_profile_run,
    resolve_worker_plan,
    SystemInfo,
    WorkerPlan,
)
from .utils.power_user_settings import (
    get_worker_probe_preference,
    set_worker_probe_preference,
)
from .core.engine import MailEngine, LoginRejectedError, MailMeta, ScanResult, ScanStats
from .core.session import (
    AnalyzeProgressHandler,
    AnalyzeProgressParams,
    FetchProgressHandler,
    FetchProgressParams,
    LLMWorker,
    AdaptiveWorkerController,
)
from .db.database import save_mails_cache, load_mails_cache_by_uids, clear_checkpoint
from .core.analyzers.pro import (
    check_decision_health,
    check_ollama_health,
    check_lm_studio_health,
    close_ollama_session,
    release_decision_backend,
    unload_lm_studio_models,
)
from .core.analyzers.decision import (
    DEFAULT_MODEL_ID as DECISION_MODEL_ID,
    DEFAULT_MODEL_LICENSE,
    DEFAULT_MODEL_SIZE_LABEL,
    decision_dependencies_available,
    is_model_cached,
)
from .core.analyzers.fast import fast_analyze
from .ui.styles import (
    console,
    build_results_table,
    build_stats_panel,
    clear_console,
)
from .utils.updater import check_and_prompt_update
from .utils.history import save_cleanup_log, export_scan_results, print_history
from .utils.logger import log
from .ui.cli import (
    handle_keywords,
    handle_uninstall,
    prompt_credentials,
    prompt_custom_imap_settings,
    prompt_mode, auto_select_mode, resolve_account, remember_account, forget_account, session_state,
    prompt_provider,
    cleanup_ollama_if_it_was_started_by_us,
    cleanup_lm_studio_if_it_was_started_by_us,
)


def _prompt_unsubscribe(to_delete: list, perform_fn=None, dry_run: bool = False) -> None:
    """
    After a scan, offer the user three unsubscribe options for emails
    that carry a List-Unsubscribe HTTP URL.

    Option 1 – auto-unsubscribe from all detected subscriptions.
    Option 2 – pick senders interactively from a numbered list.
    Option 3 – export all links to a file for manual processing.
    """
    from .utils.unsubscribe import build_unsubscribe_entries, export_unsubscribe_links, perform_unsubscribe, unsubscribe_log_host

    entries = build_unsubscribe_entries(to_delete)
    if not entries:
        return

    console.print(Panel(
        t("main.unsub.detected", count=len(entries)),
        title=t("main.unsub.title"),
        border_style="magenta",
        box=box.ROUNDED,
    ))
    if dry_run:
        console.print(Panel(
            t("main.unsub.dry_run.body"),
            title=t("main.unsub.dry_run.title"),
            border_style="yellow",
            box=box.ROUNDED,
        ))
        console.print(t("main.unsub.menu_dry"))
        choice = Prompt.ask(t("main.unsub.choice"), choices=["3", "4"], default="4")
        if choice == "3":
            _do_export_unsubscribe(entries, export_unsubscribe_links)
        else:
            console.print(t("main.unsub.dry_run.not_sent"))
        return

    console.print(t("main.unsub.menu_live"))
    choice = Prompt.ask(t("main.unsub.choice"), choices=["1", "2", "3", "4"], default="4")
    perform_fn = perform_fn or perform_unsubscribe

    if choice == "1":
        _do_unsubscribe_all(entries, perform_fn)
    elif choice == "2":
        _do_unsubscribe_select(entries, perform_fn)
    elif choice == "3":
        _do_export_unsubscribe(entries, export_unsubscribe_links)


def _do_unsubscribe_all(entries, perform_fn) -> None:
    """Send unsubscribe requests to all entries."""
    ok, fail = 0, 0
    with Progress(
        SpinnerColumn(),
        TextColumn(t("main.unsub.sending")),
        BarColumn(),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    ) as progress:
        task = progress.add_task("unsub", total=len(entries))
        for entry in entries:
            success, msg = perform_fn(entry.unsubscribe_url)
            log.info(f"Unsubscribe {'OK' if success else 'FAIL'} host={unsubscribe_log_host(entry.unsubscribe_url)}")
            if success:
                ok += 1
            else:
                fail += 1
            progress.advance(task)

    result_lines = t("main.unsub.ok", ok=ok)
    if fail:
        result_lines += t("main.unsub.fail", fail=fail)
    console.print(Panel(result_lines, title=t("main.unsub.completed"), border_style="magenta", box=box.ROUNDED))


def _do_unsubscribe_select(entries, perform_fn) -> None:
    """Show a numbered list; user enters comma-separated choices."""
    from rich.table import Table as RichTable

    tbl = RichTable(box=box.SIMPLE, show_header=True, padding=(0, 1))
    tbl.add_column("#", style="dim", width=4)
    tbl.add_column(t("main.unsub.col.sender"), style="cyan", max_width=40, no_wrap=True)
    tbl.add_column("Mail", style="yellow", justify="right", width=6)
    tbl.add_column("Unsubscribe URL", style="dim", max_width=50, no_wrap=True)
    for idx, e in enumerate(entries, start=1):
        tbl.add_row(str(idx), e.sender[:40], str(e.mail_count), e.unsubscribe_url[:50])
    console.print(tbl)

    raw = Prompt.ask(t("main.unsub.select_prompt")).strip()

    if raw.lower() in {"all", "hepsi", "tümü", "tumu"}:
        selected = entries
    else:
        chosen: list = []
        for part in raw.split(","):
            part = part.strip()
            if part.isdigit():
                idx = int(part) - 1
                if 0 <= idx < len(entries):
                    chosen.append(entries[idx])
        selected = chosen

    if not selected:
        console.print(t("main.unsub.none_selected"))
        return

    _do_unsubscribe_all(selected, perform_fn)


def _do_export_unsubscribe(entries, export_fn) -> None:
    """Prompt for output path and export unsubscribe links."""
    from .utils.paths import get_path

    default_path = str(get_path("logs") / "unsubscribe_links.json")
    output_path = Prompt.ask(
        t("main.unsub.export_path_prompt"),
        default=default_path,
    )
    try:
        export_fn(entries, output_path)
        console.print(Panel(
            t("main.unsub.export_saved", count=len(entries), output_path=output_path),
            title=t("main.unsub.exported_title"),
            border_style="magenta",
            box=box.ROUNDED,
        ))
    except Exception as exc:
        console.print(t("main.unsub.export_failed", error=exc))


def clean_text(text: Optional[str], max_len: int = 35) -> str:
    """Normalize progress labels to avoid wrapped/duplicated-looking bars on narrow terminals."""
    if not text:
        return t("common.unknown")

    normalized = unicodedata.normalize("NFKC", text)
    normalized = re.sub(r"[\x00-\x1f\x7f]", " ", normalized)
    normalized = "".join(
        ch for ch in normalized
        if unicodedata.category(ch) not in {"Mn", "Me", "Cf", "Cs"}
    )

    cleaned = " ".join(normalized.split())
    return (cleaned[:max_len] + "…") if len(cleaned) > max_len else (cleaned or t("common.unknown"))


def format_duration(seconds: float) -> str:
    """Format a duration in seconds as a short human-readable label."""
    total = max(0, int(round(seconds)))
    minutes, sec = divmod(total, 60)
    return (
        t("duration.minutes", minutes=minutes, sec=sec)
        if minutes
        else t("duration.seconds", sec=sec)
    )


def _run_llm_candidate(worker: LLMWorker, payload: tuple[int, ScanResult]) -> tuple[int, ScanResult, float]:
    """Execute one LLM candidate and include elapsed latency for adaptive worker control."""
    started = time.perf_counter()
    idx, result = worker(payload)
    elapsed = max(0.0, time.perf_counter() - started)
    return idx, result, elapsed


def _is_decision_error_reason(reason: Optional[str]) -> bool:
    """Return True when a decision-backend result failed to produce a score."""
    text = reason or ""
    return (
        text.startswith("decision:error")
        or text.startswith("llm-error")
        or text == "llm-timeout"
    )


_IMAP_MONTH_TO_NUM = {
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}
_IMAP_NUM_TO_MONTH = {v: k for k, v in _IMAP_MONTH_TO_NUM.items()}


def parse_cli_date(raw_value: Optional[str], option_name: str) -> Optional[date]:
    """Parse CLI date text into a date object (supports YYYY-MM-DD and IMAP DD-Mon-YYYY)."""
    if raw_value is None:
        return None

    candidate = raw_value.strip()
    if not candidate:
        return None

    try:
        return date.fromisoformat(candidate)
    except ValueError:
        pass

    imap_match = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})", candidate)
    if imap_match:
        day_s, mon_s, year_s = imap_match.groups()
        month = _IMAP_MONTH_TO_NUM.get(mon_s.capitalize())
        if month is None:
            raise click.BadParameter(
                t("main.date.invalid_month", option_name=option_name, raw_value=raw_value)
            )
        try:
            return date(int(year_s), month, int(day_s))
        except ValueError as exc:
            raise click.BadParameter(t("main.date.invalid", option_name=option_name, raw_value=raw_value)) from exc

    for sep in ("/", "."):
        parts = candidate.split(sep)
        if len(parts) == 3 and all(p.isdigit() for p in parts):
            day_i, month_i, year_i = (int(parts[0]), int(parts[1]), int(parts[2]))
            try:
                return date(year_i, month_i, day_i)
            except ValueError as exc:
                raise click.BadParameter(t("main.date.invalid", option_name=option_name, raw_value=raw_value)) from exc

    raise click.BadParameter(
        t("main.date.invalid_format", option_name=option_name, raw_value=raw_value)
    )


def format_imap_date(value: Optional[date]) -> Optional[str]:
    """Convert a date object to locale-independent IMAP date format (DD-Mon-YYYY)."""
    if value is None:
        return None
    month = _IMAP_NUM_TO_MONTH[value.month]
    return f"{value.day:02d}-{month}-{value.year:04d}"


def _can_open_tcp(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ensure_proton_bridge_ready(cfg: AppConfig, max_checks: int = 5) -> bool:
    """Probe Proton Bridge TCP endpoint and guide the user before IMAP login."""
    if cfg.provider != Provider.PROTON:
        return True

    host, port = cfg.imap.host, cfg.imap.port
    if _can_open_tcp(host, port):
        return True

    console.print(
        Panel(
            t("main.bridge.not_running", host=host, port=port),
            title=t("main.bridge.title"),
            border_style="yellow",
            box=box.ROUNDED,
        )
    )

    for attempt in range(1, max_checks + 1):
        answer = Prompt.ask(t("main.bridge.retry_prompt"), default="").strip().lower()
        if answer in {"q", "quit", "exit"}:
            return False
        if _can_open_tcp(host, port):
            console.print(t("main.bridge.detected"))
            return True
        if attempt < max_checks:
            console.print(t("main.bridge.still_unreachable", attempt=attempt, max_checks=max_checks))

    return False


def verify_llm_health(cfg: AppConfig, selected_model: str, ask: bool = True) -> bool:
    """Checks LLM backend health and prompts fallback if offline. Returns True if backend is healthy/kept."""
    if cfg.llm_backend == "decision":
        backend_name = t("main.llm.backend.decision")
        with console.status(t("main.llm.checking", backend_name=backend_name), spinner="dots"):
            ok, msg = check_decision_health(cfg.decision)
    elif cfg.llm_backend == "lm_studio":
        backend_name = "LM Studio"
        with console.status(t("main.llm.checking", backend_name=backend_name), spinner="dots"):
            ok, msg = check_lm_studio_health(cfg.lm_studio.base_url, selected_model)
    else:
        backend_name = "Ollama"
        with console.status(t("main.llm.checking", backend_name=backend_name), spinner="dots"):
            ok, msg = check_ollama_health(cfg.ollama.base_url, selected_model)

    if ok:
        console.print(f"[green]✔ {msg}[/green]")
        return True

    console.print(f"[bold red]✘ {msg}[/bold red]")
    if ask and not Confirm.ask(t("main.llm.continue_without", backend_name=backend_name), default=False):
        sys.exit(1)

    console.print(t("main.llm.switched_to_fast"))
    cfg.mode = Mode.FAST
    if cfg.llm_backend == "lm_studio":
        cfg.llm_backend = "ollama"  # fallback
    return False


def _ensure_decision_model_ready(cfg: DecisionConfig, allow_decline: bool = False) -> Optional[bool]:
    """Announce a first-run download (size + license) and require confirmation.

    Returns True when the model is already cached (so the caller can keep the
    subsequent load offline with ``local_files_only=True``) and False when a
    confirmed first-run download is needed. A declined download exits, unless
    ``allow_decline`` (automatic mode) asks for None so the scan can go on.
    """
    if not decision_dependencies_available():
        console.print(Panel(
            t("main.decision.dependency_missing"),
            title=t("main.decision.dependency_missing_title"),
            border_style="red",
            box=box.ROUNDED,
        ))
        sys.exit(1)
    if is_model_cached(cfg.model, cfg.revision):
        return True
    console.print(Panel(
        t(
            "main.decision.download_body",
            model=cfg.model,
            size=DEFAULT_MODEL_SIZE_LABEL,
            license=DEFAULT_MODEL_LICENSE,
        ),
        title=t("main.decision.download_title"),
        border_style="yellow",
        box=box.ROUNDED,
    ))
    if not Confirm.ask(t("main.decision.download_confirm"), default=True):
        if allow_decline:
            console.print(t("cli.auto.fast"))
            return None
        console.print(t("main.decision.download_declined"))
        sys.exit(1)
    return False


def _configure_scan(
    provider, mode, username, password, host, port, use_ssl, dry_run, scan_limit,
    since, before, ollama_url, ollama_model, ollama_prompt, workers, power_worker_probe,
    llm_backend=None, decision_threshold=None, lm_studio_model=None, choose_mode=False,
):
    """Run the  configure scan stage."""
    # Resolution & Setup
    if provider:
        resolved_provider = Provider(provider)
    else:
        resolved_provider, username = resolve_account(username)

    if llm_backend and not mode:
        mode = Mode.PRO.value
    auto = not mode and not choose_mode

    if mode:
        resolved_mode = Mode(mode)
        manual_workers = workers
        resolved_backend = (llm_backend or "ollama").lower().replace("lmstudio", "lm_studio")
        if resolved_mode != Mode.PRO:
            resolved_backend = "ollama"
            selected_model = ollama_model
        elif resolved_backend == "decision":
            selected_model = DECISION_MODEL_ID
        elif resolved_backend == "lm_studio":
            selected_model = lm_studio_model or LMStudioConfig().model
        else:
            resolved_backend = "ollama"
            selected_model = ollama_model
        llm_backend = resolved_backend
    else:
        resolved_mode, selected_model, llm_backend, manual_workers = (
            prompt_mode() if choose_mode else auto_select_mode()
        )
        manual_workers = workers if workers is not None else manual_workers

    custom_host, custom_port, custom_use_ssl = host, port, use_ssl if resolved_provider == Provider.CUSTOM else None
    if resolved_provider == Provider.CUSTOM and not custom_host:
        custom_host, custom_port, custom_use_ssl = prompt_custom_imap_settings()

    imap_cfg = build_imap_config(
        resolved_provider, username or "", password or "", host=custom_host, port=custom_port, use_ssl=custom_use_ssl,
    )
    if not username or not password:
        username, password = prompt_credentials(
            resolved_provider,
            preset_username=username,
            preset_password=password,
            endpoint=(imap_cfg.host, imap_cfg.port, imap_cfg.use_ssl),
        )
        imap_cfg = build_imap_config(
            resolved_provider, username, password, host=custom_host, port=custom_port, use_ssl=custom_use_ssl,
        )

    since_date = parse_cli_date(since, "--since")
    before_date = parse_cli_date(before, "--before")
    if since_date and before_date and before_date <= since_date:
        raise click.BadParameter(t("main.date.before_after_since"))

    since_imap = format_imap_date(since_date)
    before_imap = format_imap_date(before_date)
    
    sys_prompt = ollama_prompt or DEFAULT_SYSTEM_PROMPT
    ollama_cfg = OllamaConfig(
        base_url=ollama_url,
        model=selected_model if llm_backend == "ollama" else "qwen3.5:2B",
        system_prompt=sys_prompt,
    )
    lm_studio_cfg = LMStudioConfig(model=selected_model if llm_backend == "lm_studio" else "", system_prompt=sys_prompt)
    threshold = DecisionConfig().threshold if decision_threshold is None else float(decision_threshold)
    decision_cfg = DecisionConfig(threshold=threshold)
    if resolved_mode == Mode.PRO and llm_backend == "decision":
        model_cached = _ensure_decision_model_ready(decision_cfg, allow_decline=auto)
        if auto and model_cached is None:
            resolved_mode, llm_backend, selected_model = Mode.FAST, "ollama", ollama_model
        elif model_cached:
            # Cached weights load offline; only a confirmed first run downloads.
            decision_cfg = DecisionConfig(threshold=threshold, local_files_only=True)

    if power_worker_probe is None:
        stored_probe_pref = get_worker_probe_preference()
        power_worker_probe_enabled = bool(stored_probe_pref) if stored_probe_pref is not None else False
    else:
        power_worker_probe_enabled = set_worker_probe_preference(bool(power_worker_probe))

    worker_plan = resolve_worker_plan(
        selected_model,
        resolved_mode.value,
        manual_workers=manual_workers,
        backend=llm_backend,
        power_worker_probe=power_worker_probe_enabled,
    )
    resolved_workers = worker_plan.workers

    cfg = AppConfig(
        provider=resolved_provider, mode=resolved_mode, imap=imap_cfg,
        ollama=ollama_cfg, lm_studio=lm_studio_cfg, decision=decision_cfg,
        llm_backend=llm_backend,
        dry_run=dry_run, scan_limit=scan_limit, since=since_imap,
        before=before_imap, max_workers=resolved_workers,
    )

    clear_console()

    # Pre-flight Configuration Summary
    sys_info = get_system_info()
    backend_display = {
        "lm_studio": "LM Studio",
        "decision": t("main.llm.backend.decision"),
    }.get(llm_backend, "Ollama")
    model_display = (
        t("main.config.mode_pro", backend=backend_display, model=selected_model)
        if resolved_mode == Mode.PRO
        else t("main.config.mode_fast")
    )
    hardware_info = format_system_info(sys_info, resolved_mode.value, selected_model)
    if worker_plan.is_effective:
        if worker_plan.source.startswith("manual"):
            worker_mode = "[yellow](manual)[/yellow]"
        elif worker_plan.source == "auto-probe":
            worker_mode = "[green](auto-probe)[/green]"
        elif worker_plan.source == "auto-profile":
            worker_mode = "[cyan](auto-profile)[/cyan]"
        else:
            worker_mode = "[dim](auto)[/dim]"
        worker_line = f"[bold]Workers:[/bold]  {resolved_workers} {worker_mode}"
    else:
        worker_line = t("main.worker.not_used")

    if worker_plan.was_clamped:
        console.print(
            Panel(
                t(
                    "main.worker.clamped",
                    requested=worker_plan.requested_workers,
                    used=worker_plan.workers,
                    reason=worker_plan.reason,
                ),
                title=t("main.worker.clamped_title"),
                border_style="yellow",
                box=box.ROUNDED,
            )
        )

    date_filter_lines: List[str] = []
    if since_imap:
        date_filter_lines.append(f"[bold]{t('main.config.since')}[/bold]    {since_imap}")
    if before_imap:
        date_filter_lines.append(f"[bold]{t('main.config.before')}[/bold]   {before_imap}")
    date_filter_block = ("\n" + "\n".join(date_filter_lines)) if date_filter_lines else ""
    
    console.print(
        Panel(
            f"[bold]{t('main.config.provider')}[/bold] {PROVIDER_LABELS[resolved_provider]}\n"
            f"[bold]{t('main.config.mode')}[/bold]     {model_display}\n"
            f"[bold]{t('main.config.user')}[/bold]     {username}\n"
            f"{worker_line}\n"
            f"{hardware_info}\n"
            f"[bold]{t('main.config.dry_run')}[/bold]  "
            + (
                f"[yellow]{t('main.config.dry_run_yes')}[/yellow]"
                if dry_run
                else f"[red]{t('main.config.dry_run_no')}[/red]"
            )
            + f"{date_filter_block}",
            title=t("main.config.title"), border_style="blue", box=box.ROUNDED,
        )
    )

    if resolved_mode == Mode.PRO:
        tip_status = t("main.tips.status_on") if power_worker_probe_enabled else t("main.tips.status_off")
        console.print(t("main.tips.power_probe", status=tip_status))

    if cfg.mode == Mode.PRO:
        verify_llm_health(cfg, selected_model, ask=not auto)


    return cfg, worker_plan, selected_model, sys_info, power_worker_probe_enabled


def _connect_and_list_uids(cfg: AppConfig, engine: MailEngine):
    """Run the  connect and list uids stage."""
    # ---- Connect & Fetch UIDs ----
    with console.status("[cyan]Connecting to IMAP server…[/cyan]", spinner="dots"):
        try:
            engine.connect()
        except Exception as exc:
            console.print(f"[bold red]Connection failed:[/bold red] {exc}")
            if isinstance(exc, LoginRejectedError) and session_state.used_saved_credentials:
                forget_account(cfg.provider)
                console.print(t("main.creds.rejected"))
            sys.exit(1)

    if cfg.provider != Provider.CUSTOM:
        remember_account(cfg.provider, cfg.imap.username)

    with console.status("[cyan]Listing messages…[/cyan]", spinner="dots"):
        current_uids = engine.list_uids()

    if not current_uids:
        clear_checkpoint(cfg.imap.username, cfg.imap.cache_endpoint, "INBOX")
        return engine, []

    console.print(f"[green]Found [bold]{len(current_uids)}[/bold] message(s) in INBOX.[/green]")
    return engine, current_uids


def _load_and_fetch_mails(engine: MailEngine, current_uids: list[str]) -> list[MailMeta]:
    """Load cached mail headers and fetch any missing headers."""
    # ---- Cache Management ----
    with console.status("[cyan]Loading matching cache rows…[/cyan]", spinner="dots"):
        cached_mails = load_mails_cache_by_uids(current_uids)
        
    cached_dict = {m.uid: m for m in cached_mails}
    missing_uids = [uid for uid in current_uids if uid not in cached_dict]
    mails = [cached_dict[uid] for uid in current_uids if uid in cached_dict]
    
    if mails:
        console.print(t("main.mail.cache_loaded", count=len(mails)))

    # ---- Fetch Missing Headers ----
    if missing_uids:
        console.print(t("main.mail.fetching_headers", count=len(missing_uids)))
        
        with Progress(
            SpinnerColumn(), TextColumn("[bold cyan]Fetching Headers[/bold cyan]"),
            BarColumn(), TaskProgressColumn(), TextColumn("[dim]{task.fields[current]}[/dim]"),
            TimeElapsedColumn(), console=console, transient=True
        ) as progress:
            task = progress.add_task("fetch", total=len(missing_uids), current="Starting…")
            fetch_params = FetchProgressParams(
                progress=progress,
                task_id=task,
                total_count=len(missing_uids),
                clean_text_fn=clean_text,
                format_duration_fn=format_duration,
            )
            fetch_handler = FetchProgressHandler(mails=mails, params=fetch_params)
            engine.fetch_headers_concurrent(missing_uids, progress_cb=fetch_handler)
        console.print(t("main.mail.headers_added"))

    save_mails_cache(mails)

    return mails


def _run_fast_analysis(mails: list[MailMeta]) -> tuple[list[ScanResult], list[ScanResult], list[ScanResult]]:
    """Run the Pro mode heuristic phase and collect its candidate groups."""
    # Phase 1: Fast heuristic scan
    fast_results: List[ScanResult] = []
    with Progress(
        SpinnerColumn(), TextColumn("[bold cyan]Phase 1 | Heuristic Scan[/bold cyan]"),
        BarColumn(), TaskProgressColumn(), TextColumn("[dim]{task.fields[current]}[/dim]"),
        TimeElapsedColumn(), TimeRemainingColumn(), console=console, transient=True
    ) as progress:
        task = progress.add_task("fast", total=len(mails), current="Starting…")

        for idx, mail in enumerate(mails, start=1):
            res = fast_analyze(mail)
            fast_results.append(res)
            icon = decision_label(res.decision)
            subj = clean_text(mail.subject, max_len=24)

            if idx % 20 == 0 or idx == len(mails):
                progress.update(task, advance=(idx % 20) or 20, current=f"{icon} {subj}")

    sil_candidates = [r for r in fast_results if r.decision == "SIL"]
    tut_results = [r for r in fast_results if r.decision == "TUT"]
    console.print(t("main.phase1.done", suspects=len(sil_candidates), safe=len(tut_results)))

    return fast_results, sil_candidates, tut_results


def _verify_pro_candidates(
    engine: MailEngine, cfg: AppConfig, fast_results: list[ScanResult],
    sil_candidates: list[ScanResult], tut_results: list[ScanResult],
    cancel_event: threading.Event, worker_plan: WorkerPlan, selected_model: str,
    sys_info: SystemInfo,
) -> list[ScanResult]:
    """Verify heuristic delete candidates with the configured LLM.

    In decision-model mode ``fast_results`` contains every scanned mail (the
    decision model judges all non-protected mails, not only fast ``SIL``
    candidates) and ``tut_results`` is empty.
    """
    decision_mode = cfg.llm_backend == "decision"
    candidates = fast_results if decision_mode else sil_candidates
    if candidates:
        need_body_mails = [r.mail for r in candidates if not r.mail.body_preview]
        if need_body_mails:
            if decision_mode:
                console.print(t("main.decision.fetching_bodies", count=len(need_body_mails)))
            with console.status(t("main.pro.fetching_bodies", count=len(need_body_mails), decision=decision_label("SIL")), spinner="dots"):
                engine.fetch_body_for_cached_mails(need_body_mails, progress_cb=lambda m: None)

        llm_verified: List[ScanResult] = []
        max_workers = max(1, cfg.max_workers or 1)
        if cfg.llm_backend == "decision":
            llm_timeout_s = 120
        elif cfg.llm_backend == "lm_studio":
            llm_timeout_s = cfg.lm_studio.timeout
        else:
            llm_timeout_s = cfg.ollama.timeout
        adaptive_workers = AdaptiveWorkerController(
            initial_workers=max_workers,
            max_workers=max_workers,
            min_workers=1,
            backend=cfg.llm_backend,
            timeout_seconds=llm_timeout_s,
        )
        indexed_candidates = list(enumerate(candidates))

        phase2_title = (
            t("main.decision.phase2_title")
            if decision_mode
            else "[bold magenta]Phase 2 | LLM Verification[/bold magenta]"
        )
        with Progress(
            SpinnerColumn(), TextColumn(phase2_title),
            BarColumn(), TaskProgressColumn(), TextColumn("[dim]{task.fields[current]}[/dim]"),
            console=console, transient=True
        ) as progress:
            task = progress.add_task(
                "llm",
                total=len(candidates),
                current=t("main.decision.starting") if decision_mode else "Starting…",
            )
            phase2_start = time.perf_counter()
            llm_worker = LLMWorker(cfg=cfg, cancel_event=cancel_event)

            temp_results = [None] * len(candidates)
            done_count = 0
            cursor = 0

            while cursor < len(indexed_candidates):
                batch_workers = adaptive_workers.current_workers
                remaining_candidates = len(indexed_candidates) - cursor
                batch_size = min(remaining_candidates, max(batch_workers * 2, batch_workers))
                batch_items = indexed_candidates[cursor:cursor + batch_size]
                cursor += batch_size

                with ThreadPoolExecutor(max_workers=batch_workers) as executor:
                    futures = {
                        executor.submit(_run_llm_candidate, llm_worker, (idx, candidate)): idx
                        for idx, candidate in batch_items
                    }
                    submitted_at = {future: time.perf_counter() for future in futures}

                    for future in as_completed(futures):
                        try:
                            idx, res, latency_s = future.result()
                            temp_results[idx] = res
                            adaptive_workers.observe(latency_s, res.reason)

                            subj = clean_text(res.mail.subject, max_len=24)
                            icon = decision_label(res.decision)
                            done_count += 1
                            elapsed = max(0.001, time.perf_counter() - phase2_start)
                            remaining = max(0.0, (len(candidates) - done_count) * (elapsed / done_count))
                            progress.update(
                                task,
                                advance=1,
                                current=t(
                                    "main.phase2.remaining",
                                    icon=icon,
                                    subject=subj,
                                    workers=batch_workers,
                                    remaining=format_duration(remaining),
                                ),
                            )
                        except Exception as exc:
                            idx = futures[future]
                            elapsed_s = max(0.0, time.perf_counter() - submitted_at[future])
                            fallback = ScanResult(mail=candidates[idx].mail, decision="TUT", reason=f"llm-error:{exc}")
                            temp_results[idx] = fallback
                            adaptive_workers.observe(elapsed_s, fallback.reason)

                            done_count += 1
                            elapsed = max(0.001, time.perf_counter() - phase2_start)
                            remaining = max(0.0, (len(candidates) - done_count) * (elapsed / done_count))
                            progress.update(
                                task,
                                advance=1,
                                current=t(
                                    "main.phase2.error",
                                    icon=decision_label("TUT"),
                                    workers=batch_workers,
                                    remaining=format_duration(remaining),
                                ),
                            )

                next_workers, adaptation_reason, snapshot = adaptive_workers.evaluate_window()
                if next_workers != batch_workers:
                    log.warning(
                        "Adaptive worker update: %s -> %s (timeout=%s, error=%s, p95=%.2fs; %s)",
                        batch_workers,
                        next_workers,
                        f"{snapshot.timeout_rate:.1%}",
                        f"{snapshot.error_rate:.1%}",
                        snapshot.p95_latency_s,
                        adaptation_reason,
                    )
                else:
                    log.debug(
                        "Adaptive worker hold=%s (timeout=%s, error=%s, p95=%.2fs; %s)",
                        batch_workers,
                        f"{snapshot.timeout_rate:.1%}",
                        f"{snapshot.error_rate:.1%}",
                        snapshot.p95_latency_s,
                        adaptation_reason,
                    )

            llm_verified = [r for r in temp_results if r is not None]
            phase2_elapsed_s = max(0.001, time.perf_counter() - phase2_start)

        llm_confirmed = sum(1 for r in llm_verified if r.decision == "SIL")
        if decision_mode:
            decision_errors = sum(
                1 for r in llm_verified if _is_decision_error_reason(r.reason)
            )
            console.print(
                t(
                    "main.decision.done",
                    scored=len(llm_verified),
                    junk=llm_confirmed,
                    errors=decision_errors,
                )
            )
        else:
            console.print(t("main.phase2.done", confirmed=llm_confirmed, rescued=len(llm_verified) - llm_confirmed))
        phase2_snapshot = adaptive_workers.overall_snapshot()
        console.print(
            t(
                "main.adaptive.summary",
                start=max_workers,
                end=adaptive_workers.current_workers,
                timeout=f"{phase2_snapshot.timeout_rate:.1%}",
                error=f"{phase2_snapshot.error_rate:.1%}",
                p95=f"{phase2_snapshot.p95_latency_s:.1f}",
            )
        )

        if worker_plan.source.startswith("auto"):
            learned_worker = persist_worker_profile_run(
                model_name=selected_model,
                used_workers=adaptive_workers.current_workers,
                upper_limit=worker_plan.upper_limit,
                sample_count=phase2_snapshot.sample_count,
                timeout_rate=phase2_snapshot.timeout_rate,
                error_rate=phase2_snapshot.error_rate,
                p95_latency_s=phase2_snapshot.p95_latency_s,
                throughput=(phase2_snapshot.sample_count / phase2_elapsed_s),
                backend=cfg.llm_backend,
                mode=cfg.mode.value,
                system_info=sys_info,
            )
            if learned_worker is not None:
                console.print(
                    t("main.profile.learning", workers=learned_worker)
                )

        scan_results = llm_verified if decision_mode else (tut_results + llm_verified)

        if cfg.llm_backend == "lm_studio":
            with console.status(t("main.lmstudio.unloading"), spinner="dots"):
                unload_lm_studio_models(cfg.lm_studio.base_url, selected_model)
        elif decision_mode:
            console.print(t("main.decision.releasing"))
            release_decision_backend()
    else:
        scan_results = [] if decision_mode else fast_results

    return scan_results


def _scan_and_analyze(
    engine: MailEngine, cfg: AppConfig, current_uids: list[str],
    cancel_event: threading.Event, worker_plan: WorkerPlan,
    selected_model: str, sys_info: SystemInfo,
) -> list[ScanResult]:
    """Run the  scan and analyze stage."""
    mails = _load_and_fetch_mails(engine, current_uids)

    # ---- Analysis Phase ----
    if cfg.mode == Mode.PRO and cfg.llm_backend == "decision":
        # The decision model judges every mail that is not hard-protected.
        pending = [
            ScanResult(mail=mail, decision="TUT", reason="decision:pending")
            for mail in mails
        ]
        scan_results = _verify_pro_candidates(
            engine, cfg, pending, [], [], cancel_event,
            worker_plan, selected_model, sys_info,
        )

    elif cfg.mode == Mode.PRO:
        fast_results, sil_candidates, tut_results = _run_fast_analysis(mails)

        # Phase 2: LLM Verification
        scan_results = _verify_pro_candidates(
            engine, cfg, fast_results, sil_candidates, tut_results, cancel_event,
            worker_plan, selected_model, sys_info,
        )

    else:
        # Fast Mode Analysis
        scan_results = []
        with Progress(
            SpinnerColumn(), TextColumn("[bold cyan]Analyzing[/bold cyan]"),
            BarColumn(), TaskProgressColumn(), TextColumn("[dim]{task.fields[current]}[/dim]"),
            TimeElapsedColumn(), console=console, transient=True
        ) as progress:
            task = progress.add_task("analyze", total=len(mails), current="Starting…")
            analyze_params = AnalyzeProgressParams(
                progress=progress,
                task_id=task,
                total_count=len(mails),
                clean_text_fn=clean_text,
            )
            analyze_handler = AnalyzeProgressHandler(
                scan_results=scan_results, params=analyze_params
            )
            _, raw_stats = engine.analyze(mails, progress_cb=analyze_handler)


    return scan_results


def _display_results(to_delete: List[ScanResult], stats: ScanStats, cfg: AppConfig, export_file: Optional[str]) -> None:
    """Present scan results and save the optional preview log."""
    console.print(build_results_table(to_delete))
    console.print(build_stats_panel(stats, cfg.dry_run))
    if export_file:
        export_scan_results(to_delete, export_file)
    if cfg.dry_run:
        log_file = save_cleanup_log(
            to_delete, stats, cfg.provider.value, cfg.mode.value, dry_run=True, action="preview",
        )
        console.print(Panel(
            t("main.results.dry_run_body", count=len(to_delete), log_file=log_file),
            title=t("main.results.dry_run_title"), border_style="yellow", box=box.ROUNDED,
        ))


def _delete_or_move(engine: MailEngine, to_delete: List[ScanResult], stats: ScanStats, cfg: AppConfig, choice: str, unsubscribe_dry_run: bool = False) -> None:
    """Delete messages, move them to trash, or skip the action."""
    if choice in ("1", "2") and cfg.dry_run:
        console.print(Panel(
            t("main.dry_run.protected"),
            title=t("main.dry_run.protected_title"),
            border_style="yellow",
            box=box.ROUNDED,
        ))
        _prompt_unsubscribe(to_delete, dry_run=True)
        return

    if choice in ("1", "2"):
        trash_folder = PROVIDER_TRASH_FOLDERS.get(cfg.provider, "Trash")
        delete_uids = [r.mail.uid for r in to_delete]
        action_label = t("main.action.delete_label") if choice == "1" else t("main.action.trash_label")

        with Progress(
            SpinnerColumn(), TextColumn(f"[bold red]{action_label}[/bold red]"),
            BarColumn(), TaskProgressColumn(), TimeElapsedColumn(), console=console, transient=True
        ) as progress:
            del_task = progress.add_task("action", total=len(delete_uids))
            cb = lambda _uid: progress.advance(del_task)

            deleted = engine.delete_mails(delete_uids, progress_cb=cb) if choice == "1" else \
                      engine.move_to_trash(delete_uids, trash_folder, progress_cb=cb)

        deleted_results = [r for r in to_delete if r.mail.uid in deleted]
        log_file = save_cleanup_log(
            deleted_results,
            stats,
            cfg.provider.value,
            cfg.mode.value,
            dry_run=False,
            action="delete" if choice == "1" else "trash",
        )

        if not deleted:
            reason = getattr(engine, "action_cancel_reason", None)
            detail = f"\n[bold yellow]{reason}[/bold yellow]" if reason else ""
            console.print(Panel(
                t("main.action.failed", detail=detail, log_file=log_file),
                title=t("main.action.failed_title"), border_style="red", box=box.ROUNDED
            ))
        else:
            outcome = t("main.action.outcome_deleted") if choice == "1" else t("main.action.outcome_trashed")
            console.print(Panel(
                t("main.action.success", count=len(deleted), outcome=outcome, log_file=log_file),
                title=t("main.action.success_title"), border_style="green", box=box.ROUNDED
            ))
        _prompt_unsubscribe(to_delete, dry_run=unsubscribe_dry_run)
    else:
        _prompt_unsubscribe(to_delete, dry_run=cfg.dry_run)
        console.print(t("main.action.cancelled"))



def _handle_post_scan_action(
    engine: MailEngine, to_delete: List[ScanResult], stats: ScanStats, cfg: AppConfig,
) -> None:
    """Offer post-scan actions; dry runs never expose delete/trash actions."""
    if cfg.dry_run:
        console.print(Panel(
            t("main.post_scan.dry_run"),
            title=t("main.results.dry_run_title"),
            border_style="yellow",
            box=box.ROUNDED,
        ))
        if sys.stdin.isatty() and Confirm.ask(
            t("main.post_scan.trash_confirm", count=len(to_delete)), default=False
        ):
            # Explicit consent for the recoverable action only; permanent
            # deletion still needs --no-dry-run.
            live = cfg.model_copy(update={"dry_run": False})
            _delete_or_move(engine, to_delete, stats, live, "2", unsubscribe_dry_run=True)
        else:
            _prompt_unsubscribe(to_delete, dry_run=True)
        return

    console.print(t("main.post_scan.menu"))
    choice = Prompt.ask(
        t("main.post_scan.prompt", count=len(to_delete)),
        choices=["1", "2", "3"],
        default="3",
    )
    clear_console()
    _delete_or_move(engine, to_delete, stats, cfg, choice)


def _apply_language(ctx, param, value):
    if value:
        set_language(value)


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.option(
    "--lang",
    type=click.Choice(["en", "tr"], case_sensitive=False),
    default=None,
    expose_value=False,
    is_eager=True,
    callback=_apply_language,
    help="Interface language (en or tr; defaults to MAILSHIFT_LANG or en).",
)
@click.option("--provider", type=click.Choice([p.value for p in Provider]), default=None, help="Mail provider.")
@click.option("--mode", type=click.Choice(["fast", "pro"]), default=None, help="Scan mode.")
@click.option("--username", default=None, help="IMAP username / email address.")
@click.option("--password", default=None, help="IMAP password.")
@click.option("--host", default=None, help="Custom IMAP server host.")
@click.option("--port", default=None, type=int, help="Custom IMAP server port.")
@click.option("--use-ssl/--no-ssl", default=True, help="Use SSL for IMAP connection.")
@click.option("--dry-run/--no-dry-run", default=True, show_default=True, help="Dry run (default: enabled).")
@click.option("--scan-limit", default=None, type=int, help="Max number of messages to scan.")
@click.option("--since", default=None, help="Scan only messages on/after date (YYYY-MM-DD or DD-Mon-YYYY).")
@click.option("--before", default=None, help="Scan only messages before date (YYYY-MM-DD or DD-Mon-YYYY).")
@click.option("--ollama-url", default="http://localhost:11434", show_default=True, help="Ollama API base URL.")
@click.option("--ollama-model", default="qwen3.5:2B", show_default=True, help="Ollama model name.")
@click.option("--ollama-prompt", default=None, help="Custom system prompt for Ollama.")
@click.option(
    "--llm-backend",
    type=click.Choice(["ollama", "lmstudio", "decision"]),
    default=None,
    help="Pro mode backend for non-interactive runs (default: ollama).",
)
@click.option(
    "--lm-studio-model",
    default=None,
    help="LM Studio model name for non-interactive runs.",
)
@click.option(
    "--decision-threshold",
    type=click.FloatRange(0.0, 1.0),
    default=None,
    help="Delete only when P(junk) is above this threshold (default: 0.91).",
)
@click.option("--choose-mode", is_flag=True, help="Pick scan mode and AI backend from a menu instead of automatically.")
@click.option("--uninstall", is_flag=True, help="Remove MailShift user data (database, logs, settings, saved credentials).")
@click.option("--demo", is_flag=True, help="Run offline demo with built-in synthetic sample messages.")
@click.option("--history", is_flag=True, help="Show cleanup history from log files.")
@click.option("--add-whitelist", "add_whitelist", default=None, help="Add a keyword to the whitelist.")
@click.option("--remove-whitelist", "remove_whitelist", default=None, help="Remove a keyword from the whitelist.")
@click.option("--add-blacklist", "add_blacklist", default=None, help="Add a keyword to the blacklist.")
@click.option("--remove-blacklist", "remove_blacklist", default=None, help="Remove a keyword from the blacklist.")
@click.option("--list-keywords", "list_keywords_flag", is_flag=True, help="List all whitelist and blacklist keywords.")
@click.option("--export", "export_file", default=None, help="Export scan results to CSV or JSON file.")
@click.option("--workers", "-w", type=int, default=None, help="Number of workers for parallel processing.")
@click.option(
    "--power-worker-probe/--no-power-worker-probe",
    default=None,
    help="Power-user hardware probe for worker auto tuning (saved for future runs).",
)
def main(
    provider: Optional[str], mode: Optional[str], username: Optional[str],
    password: Optional[str], host: Optional[str], port: Optional[int],
    use_ssl: bool, dry_run: bool, scan_limit: Optional[int],
    since: Optional[str], before: Optional[str],
    ollama_url: str, ollama_model: str, ollama_prompt: Optional[str],
    uninstall: bool, history: bool, add_whitelist: Optional[str],
    remove_whitelist: Optional[str], add_blacklist: Optional[str],
    remove_blacklist: Optional[str], list_keywords_flag: bool,
    export_file: Optional[str], workers: Optional[int],
    power_worker_probe: Optional[bool],
    demo: bool = False,
    llm_backend: Optional[str] = None,
    lm_studio_model: Optional[str] = None,
    decision_threshold: Optional[float] = None,
    choose_mode: bool = False,
) -> None:
    """MailShift | privacy-first newsletter purger for Gmail, Proton Mail, and IMAP providers."""
    if demo:
        from .demo import run_demo
        return run_demo()
    log.info("Starting MailShift CLI")

    # Early exits
    if history:
        return print_history()
    if handle_keywords(list_keywords_flag, add_whitelist, remove_whitelist, add_blacklist, remove_blacklist):
        return
    if uninstall:
        return handle_uninstall()

    check_and_prompt_update(console)

    cfg, worker_plan, selected_model, sys_info, power_worker_probe_enabled = _configure_scan(
        provider, mode, username, password, host, port, use_ssl, dry_run, scan_limit,
        since, before, ollama_url, ollama_model, ollama_prompt, workers, power_worker_probe,
        llm_backend=llm_backend, decision_threshold=decision_threshold,
        lm_studio_model=lm_studio_model, choose_mode=choose_mode,
    )

    # Core Execution Initialization
    engine: Optional[MailEngine] = None
    cancel_event = threading.Event()
    stats = ScanStats()
    scan_results: List[ScanResult] = []

    try:
        if not ensure_proton_bridge_ready(cfg):
            console.print(t("main.bridge.failed_cancel"))
            sys.exit(1)
        engine = MailEngine(cfg)
        _, current_uids = _connect_and_list_uids(cfg, engine)
        if not current_uids:
            return console.print(t("main.no_messages"))

        scan_results = _scan_and_analyze(
            engine, cfg, current_uids, cancel_event, worker_plan, selected_model, sys_info
        )

        # Build final stats object
        clear_checkpoint(cfg.imap.username, cfg.imap.cache_endpoint, "INBOX")
        for r in scan_results:
            stats.total_scanned += 1
            stats.total_size_bytes += r.mail.size_bytes
            if r.decision == "SIL":
                stats.marked_for_deletion += 1
                stats.marked_size_bytes += r.mail.size_bytes

        decision_errors = [
            r for r in scan_results
            if cfg.llm_backend == "decision"
            and _is_decision_error_reason(r.reason)
        ]
        if decision_errors:
            stats.errors.extend(r.reason for r in decision_errors)
            first_error = decision_errors[0]
            console.print(Panel(
                t(
                    "main.decision.errors",
                    count=len(decision_errors),
                    subject=clean_text(first_error.mail.subject, max_len=40),
                    reason=first_error.reason,
                ),
                title=t("main.decision.errors_title"),
                border_style="red",
                box=box.ROUNDED,
            ))

        # ---- Display and Action ----
        to_delete = [r for r in scan_results if r.decision == "SIL"]

        if not to_delete:
            if decision_errors:
                console.print(t("main.decision.no_junk_with_errors", count=len(decision_errors)))
                return
            return console.print(Panel(t("main.no_junk"), border_style="green", box=box.ROUNDED))
            
        _display_results(to_delete, stats, cfg, export_file)

        _handle_post_scan_action(engine, to_delete, stats, cfg)

    except KeyboardInterrupt:
        log.warning("Process interrupted by user (KeyboardInterrupt)")
        cancel_event.set()
        console.print(t("main.interrupted"))
    except Exception as e:
        log.exception("An unexpected error occurred during execution.")
        console.print(t("main.unexpected_error", error=e))
    finally:
        log.info("Cleaning up and exiting MailShift")
        if engine is not None:
            engine.disconnect()

        # Güvenli VRAM ve İşlem Temizliği (Scope hataları giderildi)
        if cfg and cfg.mode == Mode.PRO:
            if cfg.llm_backend == "ollama":
                cleanup_ollama_if_it_was_started_by_us(model_name=cfg.ollama.model)
            elif cfg.llm_backend == "lm_studio":
                unload_lm_studio_models(cfg.lm_studio.base_url, cfg.lm_studio.model)
            elif cfg.llm_backend == "decision":
                release_decision_backend()

        close_ollama_session()
        cleanup_lm_studio_if_it_was_started_by_us()

if __name__ == "__main__":
    clear_console()
    main()
