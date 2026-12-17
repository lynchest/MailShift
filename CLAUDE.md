# CLAUDE.md

This file provides guidance to Claude Code and other coding agents in this repository. `AGENTS.md` holds the detailed architecture and gotchas; keep this file and `AGENTS.md` consistent when conventions change.

## Commands

```bash
# Python 3.10+ required (CI tests 3.10, 3.12, 3.14)
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"

# Run all tests
python -m pytest tests/ -q

# Run a single test file
python -m pytest tests/test_fast_analyzer.py

# Run the CLI
mailshift --help
```

No lint/formatter step is configured.

## Architecture

MailShift is a privacy-first Gmail/Proton/custom-IMAP mail cleaner. Entry point: `main.py` (repo root) → `src/mailshift/main.py` (Click CLI).

**Data flow for a scan**:
1. `main.py` + `ui/cli.py` — collect provider, credentials (OS keyring when confirmed), scan mode, LLM backend/model.
2. `config/config.py` — frozen Pydantic models (`AppConfig`, `IMAPConfig`, `OllamaConfig`, `LMStudioConfig`, `DecisionConfig`); `PROVIDER_DEFAULTS` maps providers to IMAP hosts; `KeywordManager` loads keyword JSON.
3. `core/engine.py` (`MailEngine`) — IMAP connect, `list_uids()` (newest-first), `fetch_headers_concurrent()` (chunked, single connection despite the name), body prefetch for Pro candidates (decision mode fetches every missing body preview), delete/trash with retries and UID-scoped expunge.
4. `db/database.py` — SQLite cache/checkpoint in the per-user data directory.
5. **Fast mode** (`core/analyzers/fast.py`): heuristic only. Order: `has_attachment -> whitelist(TUT) -> safety-guard(TUT) -> blacklist(SIL) -> no-match(TUT)`.
6. **Pro mode** (`core/analyzers/pro.py`): two-phase with Ollama or LM Studio — Fast runs first, then local LLM is called only for `SIL` candidates; errors fall back to `TUT`. With `llm_backend="decision"` (`core/analyzers/decision.py`, optional `decision` extra), `LiquidAI/d1-2B` scores every non-hard-protected mail via `decision_analyze` (`SIL` only when `P(junk) > threshold`, default `0.91`); failures fall back to `TUT` with visible error count/panel.
7. `core/session.py` — `LLMWorker`, adaptive worker controller, progress handlers.
8. `core/engine.py` — `delete_mails()` / `move_to_trash()`: chunk, flag `\Deleted`, use UID EXPUNGE and retry on SSL/EOF. Trash can use UID MOVE on servers without UID EXPUNGE.
9. `utils/history.py` — JSON logs under `logs/`, CSV/JSON export; `ui/styles.py` — Rich tables/panels.
10. **Unsubscribe flow** (`utils/unsubscribe.py`): after scan action, `_prompt_unsubscribe()` in `main.py` collects HTTP `List-Unsubscribe` URLs from `SIL` candidates, deduplicates by URL, and offers auto-all / select / export / skip.

**Key files**:
- `blacklist.json` — category map at repo root (`{"promotion": [...]}`); `whitelist.json` — JSON array at repo root. Wheel builds bundle both into `mailshift/` via hatch `force-include`.
- `utils/paths.py` — mutable user data lives in a per-user data directory (`%LOCALAPPDATA%\MailShift`, `~/Library/Application Support/MailShift`, `$XDG_DATA_HOME/mailshift` or `~/.local/share/mailshift`), overridable with `MAILSHIFT_DATA_DIR`. `DATA_DIR`/`ROOT_DIR` point there; `get_path()` blocks traversal; `initialize_user_data()` seeds keyword defaults and copies legacy files without deleting them. Runtime data (`mailshift.db`, `logs/`, `worker_profiles.json`, `power_user_settings.json`, user keyword lists) is relative to `ROOT_DIR`.
- `utils/unsubscribe.py` — `UnsubscribeEntry`, `build_unsubscribe_entries()`, `perform_unsubscribe()`, `export_unsubscribe_links()`.
- `utils/updater.py` — startup update check: Git remote for clean source checkouts, PyPI for installed packages.

## Critical conventions

- **Zero-question flow**: the user should only have to install and type the mail password. `resolve_account()` infers the provider from the address and reuses `last_account.json` + keyring; `auto_select_mode()` picks decision → LM Studio → Ollama → Fast without asking (the menu is behind `--choose-mode`); workers are automatic (`--workers` overrides). Don't add prompts to the default path.
- **Decision strings are Turkish**: `"SIL"` (delete), `"TUT"` (keep). Never use English equivalents in `ScanResult.decision`.
- **`dry_run=True` is the immutable default** (`AppConfig`, `--dry-run/--no-dry-run`). Never change the default; destructive actions require explicit confirmation. Dry run never deletes permanently and never sends unsubscribe requests. Its only allowed mutation is Move to Trash, after an interactive (TTY) confirmation that defaults to no; `_delete_or_move()` itself still refuses when `cfg.dry_run` is true.
- **Any LLM/analysis error falls back to `"TUT"`**, never `"SIL"`. Decision-backend failures must also show an error count/panel (`decision:error:`/`llm-error:`), never look like a clean inbox.
- **Emails with `has_attachment=True` always return `"TUT"`** — keep this guard in `core/analyzers/fast.py`.
- **`IMAPConfig.password` is `SecretStr`** — access via `.get_secret_value()` only.
- **Fast analyzer text split**: whitelist + safety-guard check `full_text` (subject + sender + body preview); blacklist checks `content_text` (subject + body preview only, sender excluded) to avoid false positives from senders like `no-reply@github.com`.
- **Turkish normalization**: `fast._normalize()` replaces `İ` (U+0130) → `i` before lowercasing; regex matches return lowercase tokens in `ScanResult.reason`.
- **Keyword matching is literal** (`re.escape`, case-insensitive). CLI add/remove saves JSON and reloads the manager; external file edits need a process restart. Guard `.search()` with `if pattern:` since patterns can be `None`.
- **Console output**: use Rich `console` from `mailshift.ui.styles`; avoid bare `print()`.
- **Logger on `sys.stderr`**: keeps Rich progress on stdout visually clean.
- **No YAML for app data**: JSON for keyword lists/config/logs; GitHub Actions workflows are YAML.
- **Frozen models**: Pydantic config models (including `DecisionConfig`) are frozen — no in-place mutation.
- **Decision backend safety**: default threshold `0.91` (`SIL` only when `P(junk) > threshold`; low recall on synthetic evaluation is intentional), `trust_remote_code=True` stays pinned to commit-hash revisions in `PINNED_MODEL_REVISIONS`, one locked model instance shared by workers, released after scan; first-run download (`~3.6 GB`, LFM Open License v1.0 / not OSI-approved) needs confirmation. Don't edit `fast.py`, keyword JSONs, or `benchmarks/` for backend wiring.
- **Python 3.10+** compatibility is required.

## Gotchas

- `MailMeta.unsubscribe_url` comes from the HTTP `List-Unsubscribe` header during header fetch; `mailto:` entries are ignored. `database.py` auto-migrates old DBs with `ALTER TABLE mails_cache ADD COLUMN unsubscribe_url ...` if absent.
- `perform_unsubscribe()` uses stdlib `urllib.request` with SSRF protections (blocks non-http(s)/private/local hosts, validates redirects, pins IPs) and tries GET then RFC 8058 one-click POST (`List-Unsubscribe=One-Click`). Do not swap in bare `requests`.
- `fetch_headers_concurrent` is sequential at IMAP level (single connection). Do not add per-thread IMAP connections without careful locking.
- `list_uids()` reverses UIDs (`[::-1]`) so newest-first; `scan_limit` skips oldest emails.
- `database.py` resolves `DB_FILE` via `get_path("mailshift.db")` (per-user data directory), not CWD.
- `ScanStats.errors` is initialized in `__post_init__`, not as a class-level default list.
- `pro.py` decision parsing accepts plain-text/JSON-like LLM outputs and normalizes Turkish dotted/dotless `i`; keep the `TUT` fallback.
- `pro.py` uses Ollama `/api/chat` with a JSON decision schema, reads `message.content` first (then `response`), and sends `think: false` plus higher `num_predict` for `qwen3.5` models to avoid empty content.
- LM Studio models are unloaded after Pro analysis via `POST /api/v1/models/unload`. Ollama on Windows often runs without a visible window/tray; `stop_ollama()` uses `taskkill /F /IM ollama.exe` on Windows and `pkill -f ollama` elsewhere.
- `prompt_llm_backend()` in `ui/cli.py` offers the optional LiquidAI d1 decision model first (recommended only when deps importable) then LM Studio/Ollama (Ollama default and install hint when the extra is absent); `prompt_mode()` returns `(Mode, model_name, llm_backend, manual_workers)`. Non-interactive `--mode pro` uses Ollama with `--ollama-model` unless `--llm-backend {ollama,lmstudio,decision}` is passed (`--decision-threshold`, `--lm-studio-model`).
- Decision mode (`llm_backend="decision"`) skips the fast phase, fetches bodies for every mail lacking a preview, lets `decision_analyze` protect attachment/whitelist/safety-guard mails, serialises inference on one cached provider, and releases it after the scan and in cleanup. `decision_dependencies_available()` uses `find_spec` (never imports torch); `is_model_cached()` uses `huggingface_hub.snapshot_download(local_files_only=True)`.
- `hardware.py` detects Apple Silicon/Intel Mac GPUs, NVIDIA via `pynvml`/`nvidia-smi`, and Windows Intel/AMD via `Win32_VideoController`. Worker policy comes from `resolve_worker_plan()`; manual workers are clamped; Fast mode does not use workers.
- Proton Mail requires Bridge at `127.0.0.1:1143` (no SSL); Gmail is `imap.gmail.com:993` (SSL).
- `--uninstall` only lists and removes MailShift user data (database/logs/settings/user keyword lists/keyring credentials) under the per-user data directory after confirmation; never delete source or package files.
