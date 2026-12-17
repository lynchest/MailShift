# Changelog

All notable changes to MailShift are documented here. This file is derived from the repository's git history.

Git tags exist from `v1.0.2` onwards; earlier versions reflect release markers that appear in commit messages.

## 1.1.2 – 2026-12-17

### Fixed
- Fast mode crashed during analysis (`cannot access local variable 'scan_results'`).

### Changed
- A run now asks only for your e-mail address and password: the provider comes from the address, the best ready local AI is picked automatically (`--choose-mode` restores the menu), the worker question and the "press Enter" steps are gone, and a saved account signs in directly.
- A dry run now offers to move the matches to Trash (default: no). Permanent deletion still needs `--no-dry-run`.

## 1.1.1 – 2026-12-16

### Changed
- New question for the decision model, default threshold `0.91` (was `0.95`), tuned on synthetic data and one real Turkish/English inbox.

### Fixed
- Keep account, security, quota, expiry and message notifications that were flagged as junk.
- The dry-run results screen no longer says you can delete from it.

## 1.1.0 – 2026-12-16

### Added
- Optional decision-model Pro backend (`--llm-backend decision`, `LiquidAI/d1-2B`, `decision` extra) with a pinned model revision and a first-download confirmation.
- Offline demo (`mailshift --demo`) that needs no account or network.
- IMAP presets for iCloud, Yahoo, Fastmail, Zoho, GMX and Mail.com (checked against provider documentation, not against live accounts).
- English interface by default, Turkish with `--lang tr` or `MAILSHIFT_LANG=tr`.
- Evaluation data (synthetic), benchmark scripts and results under `benchmarks/`.

### Fixed
- Dry run now blocks deletion, trashing and unsubscribe requests.
- Delete/trash re-check `UIDVALIDITY` and abort when it changed or cannot be verified.
- A refused or failed expunge no longer leaves our `\Deleted` flags behind.
- Cache and checkpoints are scoped by account, mailbox and `UIDVALIDITY`.
- `--uninstall` removes only MailShift user data, after confirmation.
- Fast mode keeps far more transactional and personal mail.
- Attachment detection, unknown charset handling, export overwrite and CSV formula injection.
- Permanent deletion no longer runs a mailbox-wide `EXPUNGE`, which could remove messages you had not selected; it requires `UID EXPUNGE`, and Trash falls back to `UID MOVE`.
- Scans no longer mark mail as read.
- Caches are kept separate per server port and transport.

### Security
- Cleartext IMAP login is refused for non-loopback hosts (`MAILSHIFT_ALLOW_PLAINTEXT=1` overrides).
- Unsubscribe URL tokens are redacted from logs and more non-public address ranges are blocked; self-update is limited to official clones.
- SSRF IP pinning for unsubscribe requests.
- Saved credentials are bound to host, port and TLS setting, and login errors no longer echo the password.

### Changed
- User data lives in a per-user data directory; older files are copied there, never deleted.
- License file is now MIT, matching the README and package metadata.
- Refactored scan orchestration, moved packaging into `pyproject.toml`, added CI and publish workflows, rewrote documentation and added contribution/security files.

### Upgrade note
- Custom IMAP users need to enter a previously saved password once.
- Permanent deletion is unavailable on servers without `UID EXPUNGE` (UIDPLUS or IMAP4rev2).
- Keyword lists are copied into your data directory once. If you have lists from an older version, compare them with the new defaults: the old, broader blacklist deletes more legitimate mail.

## 1.0.2 – 2026-09-09

### Added
- Automatic update checks: source checkouts compare with GitHub when clean; pip/pipx installs compare against PyPI and show upgrade commands.
- GitHub Actions CI test matrix and trusted-publishing PyPI workflow with tag/version verification and clean-environment wheel smoke test.
- Unsubscribe assistant: extracts HTTP `List-Unsubscribe` URLs, supports batch/select/export, stores URL metadata in the cache, and adds SSRF protections (blocked private/local hosts, redirect validation, pinned addresses).
- IMAP date filtering via `--since` and `--before`, Proton Bridge preflight check, and dry-run preview logging.
- Adaptive worker planning, worker profile learning, and power-user hardware probe preference.
- LM Studio backend support with model listing, server start, model download, and post-analysis VRAM unload; Ollama model preloading and improved install/start guidance.
- OS keyring credential storage and reuse for Gmail/Proton Mail.
- Categorized blacklist JSON format and categorized keyword matching.
- macOS/Linux compatibility improvements, including Apple Silicon/Intel Mac GPU detection and Windows Intel/AMD GPU detection.

### Fixed
- Path traversal guard in `get_path`.
- SSRF vulnerability in unsubscribe requests.
- Windows terminal encoding handling and cross-platform process cleanup helpers.
- Various performance improvements in regex compilation and database connection handling.

### Tests
- Added coverage for CLI date parsing, Ollama checks, unsubscribe export, Gmail delete/trash behavior, path utilities, logger, database helpers, keyword manager, and main/engine flows.

## 0.4.4 – 2026-03-14

- Enhanced email filtering with an expanded blacklist and improved system prompts.

## 0.4.3 – 2026-03-14

- Updated documentation and UI for progress stability and model selection.

## 0.4.2 – 2026-03-14

- Updated documentation and blacklist for improved Turkish junk-mail detection.

## 0.4.1 – 2026-03-14

- Added credential persistence and reuse for Gmail/Proton Mail login.

## 0.4.0 – 2026-03-14

- Added Intel/AMD GPU detection on Windows for Pro-mode worker sizing.
- Reorganized CLI utilities and improved Ollama integration.

## 0.3.2 – 2026-03-14

- Added UTF-8 encoding to console output and logging handlers for Windows compatibility.

## 0.3.1 – 2026-03-14

- Updated model selection and verification flow.

## 0.3.0 – 2026-03-14

- Added Turkish language support, improved CLI prompts, and progress tracking.

## 0.2.0 – 2026-03-13

- Restructured CLI flow and added system hardware info display.

## 0.1.0 – 2026-03-13

- Initial MailShift commit.
