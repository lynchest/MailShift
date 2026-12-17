# AGENTS.md

Guidance for coding agents working on MailShift. `CLAUDE.md` mirrors the key commands and constraints; keep them consistent when conventions change.

## Commands

```bash
# Editable install with dev dependencies (Python 3.10+; CI runs 3.10, 3.12, 3.14)
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"

# Run all tests
python -m pytest tests/ -q

# Run a single test file
python -m pytest tests/test_fast_analyzer.py

# Run the CLI
mailshift --help

# Build + installed-wheel smoke check
python -m build
python -m venv /tmp/mailshift-wheel-test
/tmp/mailshift-wheel-test/bin/python -m pip install dist/*.whl
/tmp/mailshift-wheel-test/bin/mailshift --help
```

No linter/formatter step is configured. `py -3.14` on Windows or `python3.14` elsewhere is also fine; Python 3.10+ must be supported.

## Architecture

MailShift is a privacy-first Gmail/Proton/custom-IMAP mail cleaner. Entry point: `main.py` (repo root, adds `src` to `sys.path`) → `src/mailshift/main.py` (Click CLI).

**Scan data flow**:
1. `main.py` + `ui/cli.py` — collect provider, credentials (saved to OS keyring when confirmed), scan mode, LLM backend/model.
2. `config/config.py` — frozen Pydantic config (`AppConfig`, `IMAPConfig`, `OllamaConfig`, `LMStudioConfig`, `DecisionConfig`); `PROVIDER_DEFAULTS` maps providers to IMAP hosts; `KeywordManager` loads/compiles keyword JSON.
3. `core/engine.py` (`MailEngine`) — IMAP connect, `list_uids()` (newest-first), `fetch_headers_concurrent()` (chunked, single IMAP connection despite the name), body prefetch for Pro candidates (in `decision` mode for every mail lacking a body preview), delete/trash with retries and UID-scoped expunge.
4. `db/database.py` — SQLite header/body cache + fetch checkpoint in the per-user data directory (`mailshift.db` via `utils/paths.py`).
5. **Fast mode** (`core/analyzers/fast.py`): heuristic only. Decision order: `has_attachment -> whitelist(TUT) -> safety-guard(TUT) -> blacklist(SIL) -> no-match(TUT)`.
6. **Pro mode** (`core/analyzers/pro.py`): two-phase with Ollama or LM Studio — Fast runs first, then local LLM is called only for `SIL` candidates; LLM failures fall back to `TUT`. With `llm_backend="decision"` (`core/analyzers/decision.py`, optional `decision` extra), `LiquidAI/d1-2B` judges every non-hard-protected mail via `decision_analyze` (threshold `SIL` only when `P(junk) > threshold`, default `0.91`); failures fall back to `TUT` with `decision:error:`/`llm-error:` reasons shown as a visible error count/panel.
7. `core/session.py` — `LLMWorker`, adaptive worker controller, Rich progress handlers.
8. `ui/styles.py` + `utils/history.py` — result tables; cleanup JSON logs under `logs/`, CSV/JSON export, history viewer.
9. **Unsubscribe flow** (`utils/unsubscribe.py` + `_prompt_unsubscribe()` in `main.py`): collects HTTP `List-Unsubscribe` URLs from `SIL` candidates, deduplicates by URL, offers auto-all / select / export (`.json` or `.txt`) / skip. Triggered after the post-scan action flow.

**Key files**:
- `blacklist.json` — category map at repo root (e.g. `{"promotion": [...]}`); `whitelist.json` — JSON array at repo root. Wheel builds bundle both via `hatch` `force-include` into `mailshift/`.
- `utils/paths.py` — mutable user data lives in a per-user data directory (`%LOCALAPPDATA%\MailShift`, `~/Library/Application Support/MailShift`, `$XDG_DATA_HOME/mailshift` or `~/.local/share/mailshift`), overridable with `MAILSHIFT_DATA_DIR`. `DATA_DIR`/`ROOT_DIR` point there; `PACKAGE_DIR` and `LEGACY_DATA_DIR` locate packaged defaults and old repo-root/package-directory files. `get_path()` resolves relative to the data directory and rejects traversal (`is_relative_to`). `initialize_user_data()` seeds keyword lists from packaged defaults and copies legacy runtime files without deleting sources. Runtime data (`mailshift.db`, `logs/`, `worker_profiles.json`, `power_user_settings.json`, user keyword lists) lives in the data directory.
- `utils/power_user_settings.py`, `utils/worker_profile_store.py` — persisted probe preference and learned worker profiles.
- `utils/updater.py` — startup check: clean source checkout compares Git commit with GitHub API; pip/pipx install compares installed version with PyPI (prints upgrade instructions). Errors are ignored.

## Critical conventions

- **Zero-question flow**: the user should only have to install and type the mail password. `resolve_account()` infers the provider from the address and reuses `last_account.json` + keyring; `auto_select_mode()` picks decision → LM Studio → Ollama → Fast without asking (the menu is behind `--choose-mode`); workers are automatic (`--workers` overrides). Don't add prompts to the default path.
- **Decision strings are Turkish**: `"SIL"` (delete), `"TUT"` (keep). Never use English equivalents in `ScanResult.decision`.
- **`dry_run=True` is the immutable default** (`AppConfig`, `--dry-run/--no-dry-run`). Never change the default; destructive actions require explicit confirmation. Dry run never deletes permanently and never sends unsubscribe requests. Its only allowed mutation is Move to Trash, after an interactive (TTY) confirmation that defaults to no; `_delete_or_move()` itself still refuses when `cfg.dry_run` is true.
- **Any LLM/analysis error falls back to `"TUT"`**, never `"SIL"`. Safety-first. In decision mode errors must also be counted/printed (`decision:error:`/`llm-error:`); never leave a failed scoring invisible as a clean inbox.
- **Emails with `has_attachment=True` always return `"TUT"`** (guard in `core/analyzers/fast.py`). Do not remove it.
- **Fast analyzer text split**: whitelist + safety-guard check `full_text` (subject + sender + body preview); blacklist checks `content_text` (subject + body preview only, sender excluded) to avoid false positives from legitimate automated senders such as `no-reply@github.com`.
- **Turkish normalization**: `fast._normalize()` replaces `İ` (U+0130) with `i` then lowercases. Regex matches produce lowercase tokens in `ScanResult.reason`.
- **Keyword matching is literal**: keywords are escaped with `re.escape`, compiled case-insensitively; CLI `--add-*`/`--remove-*` save JSON and reload the manager. External edits require a process restart in already-running analyzers. `JUNK_PATTERN` / `WHITELIST_PATTERN` may be `None` when lists are empty — guard with `if pattern:` before `.search()`.
- **`IMAPConfig.password` is `SecretStr`**: always use `.get_secret_value()`, never direct attribute access.
- **Console output**: use Rich `console` from `mailshift.ui.styles`; avoid bare `print()`. Keep progress labels short/sanitized and prefer ASCII `SIL`/`TUT` tags.
- **Logger stream**: keep console logs on `sys.stderr` so Rich progress on stdout stays clean.
- **Frozen models**: `AppConfig`, `IMAPConfig`, `OllamaConfig`, `LMStudioConfig`, `DecisionConfig`, `RateLimitConfig` are frozen Pydantic models — do not mutate in place.
- **Decision backend safety**: default threshold is `0.91` (`SIL` only when `P(junk) > threshold`, equality keeps `TUT`); do not lower it casually — evaluation is on synthetic data with low recall by design. `LiquidD1Provider` uses `trust_remote_code=True`, so it must stay pinned to a commit-hash revision (`PINNED_MODEL_REVISIONS`); never allow unpinned remote code. One cached model instance is shared by the worker pool and inference is serialised with a lock; release it after scanning (`release_decision_backend()`). First-run download (size `~3.6 GB`, LFM Open License v1.0 / not OSI-approved) requires explicit confirmation. Do not edit `core/analyzers/fast.py`, keyword JSONs, or `benchmarks/` for backend wiring.
- **App data is JSON**; GitHub Actions workflows are YAML; `requirements.txt` delegates to `pyproject.toml` (`-e .[dev]`).
- **Python 3.10+** compatibility is required (CI matrix includes 3.10).

## Safety and change constraints

- Proton Mail requires Bridge running locally at `127.0.0.1:1143` (no SSL). Gmail is `imap.gmail.com:993` (SSL). Set in `PROVIDER_DEFAULTS`.
- Permanent deletion requires UID EXPUNGE (UIDPLUS or IMAP4rev2). Trash can also use UID MOVE. Never use mailbox-wide EXPUNGE because other clients may flag messages concurrently.
- Delete/trash chunk operations and expunge are retry-protected; on socket/SSL EOF-style errors MailEngine reconnects and re-selects `INBOX` before retrying. Gmail delete/trash behavior is covered by `tests/test_google_delete_trash.py`.
- `fetch_headers_concurrent` is sequential at IMAP level (single connection, chunked). Do not add per-thread IMAP connections without careful locking.
- Fast analyzer safety guards force `TUT` for verification/OTP codes, plan/subscription expiry notices, and cloud storage fullness alerts before junk matching. Keep them intact.
- `perform_unsubscribe()` uses stdlib `urllib.request` with SSRF protections (blocks non-http(s) and private/local hosts, validates redirects, pins resolved IPs) and tries GET then RFC 8058 one-click POST (`List-Unsubscribe=One-Click`). Do not replace with bare `requests`.
- `hardware.py` detects Apple Silicon (unified memory/Metal) and Intel Macs (`system_profiler`), NVIDIA GPUs (`pynvml` or `nvidia-smi`) on non-macOS, and Intel/AMD GPUs on Windows via `Win32_VideoController` (CIM query) with shared-VRAM estimation from RAM.
- Worker policy source of truth is `resolve_worker_plan()` in `utils/hardware.py`; `calculate_optimal_workers()` is a compatibility wrapper. Manual workers are clamped to the safe upper limit and CLI shows a warning. Fast mode does not use workers.
- Auto worker runs in Pro mode can persist learned recommendations in `worker_profiles.json` (hashed device signature + backend/model keys); warm-start applies only to auto plans and obeys limits/manual overrides.
- `--power-worker-probe/--no-power-worker-probe` persists a preference in `power_user_settings.json` and can seed an initial `auto-probe` recommendation.
- `--uninstall` (`handle_uninstall()` in `ui/cli.py`) lists and removes only MailShift user data under the per-user data directory (`mailshift.db*`, `logs/`, `worker_profiles.json`, `power_user_settings.json`, `whitelist.json`, `blacklist.json`) plus keyring credentials after confirmation; never delete source or package files.

## Known gotchas

- `ScanStats.errors` is initialized in `__post_init__` (mutable default), not as a class-level list.
- `database.py` resolves `DB_FILE` via `get_path("mailshift.db")` (per-user data directory), not relative to CWD; tests changing directory do not relocate it.
- `list_uids()` returns UIDs newest-first (`[::-1]`); `scan_limit` skips oldest messages.
- `MailMeta.unsubscribe_url` is populated from the HTTP `List-Unsubscribe` header during header fetch; `mailto:` entries are ignored. `database.py` auto-migrates old DBs with `ALTER TABLE mails_cache ADD COLUMN unsubscribe_url ...` when absent.
- `pro.py` decision parsing accepts plain-text/JSON-like outputs and normalizes Turkish dotted/dotless `i` (`SİL/SIL/sıl`). Keep the `TUT` fallback when no valid decision is found.
- `pro.py` uses Ollama `/api/chat` with a JSON decision schema, reads `message.content` first (then `response`), and sends `think: false` plus a higher `num_predict` budget for `qwen3.5` models to avoid empty content from hidden reasoning.
- LM Studio models are unloaded after Pro analysis via `POST /api/v1/models/unload`. Ollama on Windows often runs without a visible window/tray; `stop_ollama()` uses `taskkill /F /IM ollama.exe` on Windows and `pkill -f ollama` elsewhere.
- LLM backend selection (`prompt_llm_backend()` in `ui/cli.py`) offers the optional LiquidAI d1 decision model first (recommended only when `decision_dependencies_available()` is true), LM Studio, and Ollama (default when the extra is absent, with install hint); `prompt_mode()` returns `(Mode, model_name, llm_backend, manual_workers)`. Non-interactive `--mode pro` uses Ollama with `--ollama-model` unless `--llm-backend {ollama,lmstudio,decision}` is passed (`--decision-threshold` for decision, `--lm-studio-model` for LM Studio).
- In decision mode `_scan_and_analyze` skips the fast phase, fetches body previews for every mail lacking one, and `decision_analyze` handles hard-protected attachment/whitelist/safety-guard mails itself; the cached provider is keyed by `decision|model|threshold|revision` and released in both the scan and `main()` cleanup paths.
- `is_model_cached()` uses `huggingface_hub.snapshot_download(..., local_files_only=True)`; `decision_dependencies_available()` uses `importlib.util.find_spec` so it never imports torch. Keep CLI output for missing extras (install `.[decision]` / `mailshift[decision]`) and the first-run size/license confirmation panel intact.
- Recommended Ollama models include `qwen3.5:0.8B` (`Lightweight` label); missing recommended models are auto-downloaded/verified from the selection screen. Keep post-install "next steps" guidance visible on fallback-to-fast paths.

## Current known gaps

- None known.
