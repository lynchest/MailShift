# MailShift

<div align="center">

**Privacy-first newsletter & junk mail cleaner for Gmail, Proton Mail, and IMAP providers.**  
Scan and clean your inbox with local heuristic matching or local AI verification (optional LiquidAI d1 decision model, Ollama, or LM Studio). Local by default, interactive confirmation before actions.

[![PyPI Version](https://img.shields.io/pypi/v/mailshift.svg?color=blue)](https://pypi.org/project/mailshift/)
[![Python Version](https://img.shields.io/pypi/pyversions/mailshift.svg)](https://pypi.org/project/mailshift/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/lynchest/MailShift/blob/main/LICENSE)
[![Local by default](https://img.shields.io/badge/Privacy-Local%20by%20default-success.svg)](#privacy--safety)

</div>

---

## Screenshots

### Provider Selection

![MailShift provider selection](https://raw.githubusercontent.com/lynchest/MailShift/main/first.png)

### Scan Mode and Local AI Selection

![MailShift scan mode and local AI backend selection](https://raw.githubusercontent.com/lynchest/MailShift/main/second.png)

---

## Features

- **Gmail, Proton Mail and IMAP provider presets**
  - Gmail over SSL with a Google App Password.
  - Proton Mail through Proton Mail Bridge at `127.0.0.1:1143` (paid Proton plan required).
  - Built-in presets for iCloud Mail, Yahoo Mail, Fastmail, Zoho Mail, GMX, and Mail.com (app passwords; Mail.com requires Premium).
  - Any standard IMAP server with the custom provider, with SSL or without SSL.
- **Two scan modes**
  - **Fast**: local keyword matching against `whitelist.json` and `blacklist.json`, no AI needed.
  - **Pro**: local AI verification. With Ollama or LM Studio the fast heuristic runs first and only `SIL` (delete) candidates are sent to the model; with the optional `decision` backend, `LiquidAI/d1-2B` scores every non-protected mail.
  - Decisions are `SIL` (delete) or `TUT` (keep). LLM/analysis errors always fall back to `TUT`.
- **Safety guards**
  - Emails with attachments are always kept (`TUT`).
  - Fast mode has built-in keep-guards for verification/OTP codes, subscription/plan expiry notices, and cloud storage fullness alerts.
  - Sender addresses are excluded from blacklist matching so legitimate automated senders are not flagged by address alone.
  - Turkish `İ` → `i` normalization is applied before keyword matching.
  - Credentials are stored in the OS keyring (Windows Credential Manager, macOS Keychain, Linux Secret Service) when you choose to save them; no plaintext password file is written.
- **Post-scan actions**
  - Preview matched messages and stats, then choose permanent delete, move to Trash, or cancel.
  - Export flagged candidates to CSV or JSON; dry-run previews are also written to `logs/`.
- **Unsubscribe assistant**
  - Extracts HTTP `List-Unsubscribe` URLs from scanned candidates and offers auto-all, per-sender selection, export (`.json` / `.txt`), or skip.
  - Uses GET first, then an RFC 8058 one-click POST fallback. Blocks private/local hosts and non-HTTP(S) URLs, validates redirects, and pins resolved addresses.
- **Local hardware tuning (Pro mode)**
  - Detects Apple Silicon/Intel Mac GPUs, NVIDIA GPUs via NVML or `nvidia-smi`, and Intel/AMD GPUs on Windows via `Win32_VideoController`.
  - Sizes parallel workers from VRAM, RAM, and CPU; manual `--workers` values are clamped to a safe upper limit.
  - Learns from Pro runs in `worker_profiles.json` and persists the optional `--power-worker-probe` preference in `power_user_settings.json`.

---

## Installation

### pipx (recommended)

```bash
pipx install mailshift
pipx upgrade mailshift
```

Optional NVIDIA GPU helpers: `pipx install "mailshift[nvidia]"`

Optional LiquidAI d1 decision-model backend: `pipx install "mailshift[decision]"` (or `pip install "mailshift[decision]"`). The `~3.6 GB` weights download from Hugging Face on first use after confirmation; they are under the LFM Open License v1.0 (not OSI-approved, commercial use limited to entities under USD 10M annual revenue).

### pip

```bash
pip install mailshift
```

### From source (development)

Python 3.10 or newer is required.

```bash
git clone https://github.com/lynchest/MailShift.git
cd MailShift

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"

mailshift --help
python -m pytest tests/ -q
```

`requirements.txt` is a shortcut for `pip install -r requirements.txt` (it installs `-e .[dev]`). For the optional decision backend use `python -m pip install -e ".[dev,decision]"`. `uv` works too: `uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -e ".[dev]"`.

---

## Email Provider Setup

### Gmail

Gmail requires an App Password, not your normal account password:

1. Enable 2-Step Verification at <https://myaccount.google.com/security>.
2. Create an App Password at <https://myaccount.google.com/apppasswords> (app: **Mail**).
3. Use the 16-character generated password when MailShift prompts for it.

Server defaults: `imap.gmail.com:993` with SSL.

### Proton Mail (paid plan required)

> **Important:** Free Proton accounts cannot use Proton Mail Bridge or IMAP. MailShift's Proton integration only works with an active paid Proton plan (for example Plus, Unlimited, Family, Duo, or Business).

1. Install and sign in to [Proton Mail Bridge](https://proton.me/mail/bridge).
2. In Bridge, open your account's **Mailbox details** to find the IMAP port and the Bridge-generated password.
3. Keep Bridge running in the background while scanning.
4. Run `mailshift` and enter your Proton address and Bridge password. MailShift checks `127.0.0.1:1143` (no SSL) before connecting.

### iCloud Mail

iCloud Mail requires an app-specific password and two-factor authentication on your Apple Account.

1. Sign in at <https://account.apple.com> and open **Sign-In and Security → App-Specific Passwords**.
2. Generate a new app-specific password and use it instead of your Apple Account password.
3. Run `mailshift` and enter your iCloud Mail address and app-specific password.

Server defaults: `imap.mail.me.com:993` with SSL. Apple documents the username as usually the part before `@icloud.com`, with the full iCloud Mail address as fallback. Deleted mail goes to the Trash mailbox; iCloud lets you change that destination in **Mailbox Behavior**, so MailShift discovers the server's `\Trash` folder (and localized deleted-folder names) before falling back to `Trash`.

### Yahoo Mail

Yahoo Mail uses a third-party app password for external IMAP clients; the option is not available on every Yahoo account.

1. Sign in to your Yahoo Account Security page and open **External connections → Create app password**.
2. Generate a password and use it instead of your Yahoo password.
3. Run `mailshift` and enter your Yahoo address and app password.

Server defaults: `imap.mail.yahoo.com:993` with SSL. Deleted messages are moved to the Trash folder; Yahoo automatically empties Trash after 7 days.

### Fastmail

Fastmail requires a separate app password for every third-party mail app; Basic plans do not include IMAP or app passwords.

1. In Fastmail, open **Settings → Privacy & Security → Connected apps & API tokens**.
2. Click **Manage app passwords and access → New app password**, choose mail access, and generate a password.
3. Run `mailshift` and enter your Fastmail address and app password.

Server defaults: `imap.fastmail.com:993` with SSL. Deleted mail is moved to the Trash folder (Fastmail does not allow subfolders of Trash or Spam).

### Zoho Mail

Zoho Mail requires IMAP access to be enabled in the mailbox settings. If two-factor authentication is enabled, IMAP clients must use a 12-digit app-specific password instead of the normal password.

1. In Zoho Mail, open **Settings → Mail Accounts → your address → IMAP Access** and enable IMAP.
2. If 2FA is enabled, generate an app-specific password from Zoho account security settings.
3. Run `mailshift` and enter your Zoho address and password/app-specific password.

Server defaults: `imap.zoho.com:993` with SSL for personal and free-organization accounts. Paid organization accounts on custom domains use `imappro.zoho.com`, and regional data centers may use another host shown in your account's server configuration details; use `--provider custom --host <host>` for those accounts. Deleted mail is moved to the Trash folder.

### GMX

1. In GMX account settings, activate POP3/IMAP access.
2. Open **Security Options → Manage application-specific passwords**, create a password, and use it for external mail programs.
3. Run `mailshift` and enter your GMX address and app-specific password.

Server defaults: `imap.gmx.com:993` with SSL (port `143` with STARTTLS is available as a fallback). Deleted mail goes to the Trash folder.

### Mail.com

> **Important:** Mail.com limits POP3, IMAP, and SMTP to Mail.com Premium accounts.

1. With a Mail.com Premium account, open **Settings → POP3 & IMAP** and enable access.
2. Under **Security Options → Manage application-specific passwords**, create an app-specific password for external mail programs.
3. Run `mailshift` and enter your Mail.com address and app-specific password.

Server defaults: `imap.mail.com:993` with SSL. Deleted mail goes to the Trash folder. Free Mail.com accounts cannot use this preset; use the web interface or upgrade to Premium.

### Custom IMAP

```bash
mailshift --provider custom \
  --host imap.example.com \
  --port 993 \
  --username "you@example.com" \
  --password "your-password"
```

Add `--no-ssl` for a plaintext local server. To use a non-993 port, pass `--port`.
Saved credentials are tied to the host, port, and TLS setting. After upgrading, enter a previously saved custom IMAP password once so MailShift can associate it with the server you select.

Providers that require OAuth for third-party IMAP clients (for example Outlook.com / Microsoft 365) are not included as presets because MailShift does not implement OAuth login.

---

## Scan Modes & Local AI

### Fast mode

Pure local matching against the keyword JSON files. Whitelist matches return `TUT`. Blacklist matches check subject + body preview only (the sender is excluded) and return `SIL`. Nothing else is sent anywhere.

### Pro mode

Choose a local backend with `--choose-mode` or pass `--llm-backend`:

- **Decision model (optional `decision` extra)**. `LiquidAI/d1-2B` scores mail that passes the attachment, whitelist, and safety guards. It returns `SIL` only when `P(junk) > threshold`, with a default of `0.91` and a `--decision-threshold` override. On the 320-message synthetic multilingual holdout, this setting flagged 76 of 120 junk messages and zero of 200 wanted messages. The development set had one false delete. See [Why a decision model, and how safe is it](#why-a-decision-model-and-how-safe-is-it).
  On first use, MailShift asks for confirmation before downloading about 3.6 GB from Hugging Face. The model uses the LFM Open License v1.0, which lacks OSI approval. MailShift executes the model's custom code from a commit-hash-pinned revision and frees the model after scanning. Scoring failures keep the mail and appear in the scan error count. The interactive menu recommends the decision model when its optional dependencies are available and defaults to Ollama otherwise.
- **Ollama**: Phase 1 runs the fast heuristic; Phase 2 sends only `SIL` candidates (and fetches their body previews if needed) to local Ollama. The model returns JSON with `decision` (`SIL` or `TUT`) and a short reason; invalid output or request errors fall back to `TUT`. Non-interactive `--mode pro` defaults to Ollama with `--ollama-model` (default `qwen3.5:2B`). Recommended interactive choices are `qwen3.5:0.8B`, `qwen3.5:2B`, and `qwen3.5:4B`; missing recommended models are downloaded and verified from the selection screen. If Ollama is missing, MailShift offers installation/startup guidance and falls back to Fast mode if it cannot continue.
- **LM Studio**: Phase 1 runs the fast heuristic; Phase 2 sends only `SIL` candidates to the local LM Studio server. MailShift lists models from `http://localhost:1234/v1/models`, can start the local server with `lms server start` when available, can trigger a Hugging Face model download through the LM Studio API, and unloads the model after Pro analysis. LM Studio can be installed via `winget` on Windows or `brew install --cask lm-studio` on macOS; on Linux install it manually.

Without `--mode`, the backend is picked automatically; use `--choose-mode` for the menu.

### Why a decision model, and how safe is it

A chat model answers in free text, and MailShift has to parse a verdict out of it. A decision model returns a probability for each option, so MailShift can set one explicit bar: a mail is flagged only above `0.91`. The bar and the question were chosen on a development set and on one real inbox; the test set below was also checked while choosing them.

How the question is asked matters as much as the model. The first version asked d1-2B "is this junk?" and caught 38% of the junk. Asking which type of mail it is (promotion, newsletter, spam, keep) raised that to 68% with the same model. The current, longer version of that question catches fewer of these synthetic mails (63%) but far more of the junk in the real inbox it was tuned on ([details](https://github.com/lynchest/MailShift/blob/main/benchmarks/TUNING.md)).

#### Measured

Every row judged the same 320 synthetic mails (200 wanted, 120 junk; English, Turkish, German, Spanish, French) after the same hard protections. Apple M5, 2026-12-16.

| Model | Wanted mail flagged (of 200) | Junk caught (of 120) | Median seconds per mail |
| :--- | ---: | ---: | ---: |
| Fast rules, no model | 3 | 49 (41%) | under 0.001 |
| qwen3.5:0.8b | 34 | 103 (86%) | 0.17 |
| qwen3.5:2b | 24 | 94 (78%) | 0.49 |
| qwen3.5:4b | 5 | 100 (83%) | 0.63 |
| GS1-2B | 0 | 77 (64%) | 0.51 |
| **d1-2B (used by MailShift)** | **0** | **76 (63%)** | **0.11** |
| GLiDE-2B | 1 | 89 (74%) | 0.18 |

- The qwen rows show each model on its own. In MailShift, Ollama and LM Studio only see mails that Fast mode already flagged, so they cannot catch more junk than Fast mode does.
- d1-2B is shown at MailShift's `0.91`. GS1-2B and GLiDE-2B are shown at thresholds picked on the development set (`0.9935` and `0.905`).
- GLiDE-2B caught 13 more junk mails than d1-2B and flagged one wanted mail. MailShift does not use it yet: it has not been checked against the real inbox used for tuning, and it ships its own loading code that its authors validated on CUDA only.

Reproduce with [`benchmarks/compare_models.py`](https://github.com/lynchest/MailShift/blob/main/benchmarks/compare_models.py).

#### What the code guarantees, whatever a model says

- Scans are dry runs by default. After the results, MailShift asks whether to move the matches to Trash (default: no; only in an interactive terminal). Permanent deletion needs `--no-dry-run`.
- Mails with attachments, whitelist matches and safety-guard matches (such as codes, invoices and appointments) are kept without asking the model.
- A model error or timeout keeps the mail and shows up in the error count.
- Permanent deletion removes only the selected messages (IMAP `UID EXPUNGE`), and reading previews does not mark mail as read.

#### What the numbers do not show

- The test mail below is synthetic and short. The one real inbox was used for tuning, so it is not an independent measurement.
- Zero of 200 is not zero risk. With 200 wanted mails, a true error rate of up to about 1.5% is still compatible with that result (95% confidence). The development set had 1 false delete in 335.
- The test set was looked at several times while the question and the safety rules were developed, so treat these numbers as optimistic.
- Some groups are tiny: German, Spanish and French have 4 junk mails each. Turkish junk recall was 18 of 36.

For your first runs, move mail to Trash instead of deleting it permanently, and look through the list first.

---

### Tuned on a real Turkish inbox

MailShift's protection rules for Fast mode and the question it asks the decision model were tuned against mistakes found on a real Turkish/English Gmail inbox of about 5,800 mails. Password resets, sign-up confirmations, storage and quota warnings, expiry notices and "sent you a message" alerts are now kept.

This is a single inbox, so your results will differ. Run a dry run first and review the list before deleting anything. No mail from that inbox is included in this repository.

## Usage

### Interactive mode

```bash
mailshift
```

Prompts for provider, mode/backend/model, credentials, then scans and shows results before any action.

### Non-interactive examples

```bash
# Preview a Gmail scan (Fast mode)
mailshift --provider gmail --mode fast \
  --username "you@gmail.com" --password "your-app-password"

# Proton Mail Fast scan (Bridge must be running)
mailshift --provider proton --mode fast \
  --username "you@proton.me" --password "bridge-password"

# Fastmail Fast scan with an app password
mailshift --provider fastmail --mode fast \
  --username "you@fastmail.com" --password "app-password"

# Pro mode with Ollama
mailshift --provider gmail --mode pro \
  --username "you@gmail.com" --password "your-app-password" \
  --ollama-model "qwen3.5:2B"

# Pro mode with the optional LiquidAI/d1-2B decision model
# (first run asks for confirmation before the ~3.6 GB download)
mailshift --provider gmail --mode pro \
  --username "you@gmail.com" --password "your-app-password" \
  --llm-backend decision --decision-threshold 0.91

# Limit to newest 500 messages and a date range
mailshift --provider gmail --mode fast \
  --username "you@gmail.com" --password "your-app-password" \
  --scan-limit 500 --since 2025-01-01 --before 2026-01-01

# Export flagged candidates to CSV or JSON
mailshift --provider gmail --mode fast \
  --username "you@gmail.com" --password "your-app-password" \
  --export scan_results.csv

# History and keyword management (no login required)
mailshift --history
mailshift --list-keywords
```

Passing `--mode pro` without `--username`/`--password` still prompts for credentials, but uses the non-interactive backend selection: Ollama with `--ollama-model` by default, or the backend selected with `--llm-backend` (`lmstudio` needs `--lm-studio-model`; `decision` requires the optional `decision` extra).

### Offline demo

```bash
mailshift --demo
```

Scans a small built-in set of synthetic sample emails (fictional senders, English and Turkish, including newsletters, promotions, an attachment, OTP codes and invoices) through the Fast analyzer and shows the normal results tables and summary. It is fully offline: no account, IMAP connection, credential prompt, keyring access, startup update check, deletions, or history/database writes.

### CLI options

| Option | Description |
| :--- | :--- |
| `--provider [gmail\|proton\|icloud\|yahoo\|fastmail\|zoho\|gmx\|mailcom\|custom]` | Mail provider. Prompted if omitted. |
| `--mode [fast\|pro]` | Scan mode. If omitted, MailShift picks the best local AI that is ready (decision model, then LM Studio, then Ollama) and otherwise uses Fast. |
| `--choose-mode` | Pick scan mode and AI backend from a menu. |
| `--username TEXT` | IMAP username / email address. Prompted if missing. |
| `--password TEXT` | IMAP password / App Password / Bridge password. Prompted if missing. |
| `--host TEXT` | Custom IMAP hostname. Prompted for custom provider if omitted. |
| `--port INTEGER` | Custom IMAP port (default `993`). |
| `--use-ssl / --no-ssl` | Use SSL for a custom IMAP connection (default: enabled). |
| `--dry-run / --no-dry-run` | Dry-run flag, default enabled. Dry run writes a preview log, never sends unsubscribe requests and never deletes permanently; it can move matches to Trash only after you answer yes to a prompt that defaults to no. |
| `--scan-limit INTEGER` | Maximum number of messages to scan, newest first. Default: all. |
| `--since TEXT` | Inclusive date filter, `YYYY-MM-DD` or `DD-Mon-YYYY`. |
| `--before TEXT` | Exclusive date filter, `YYYY-MM-DD` or `DD-Mon-YYYY`; must be after `--since`. |
| `--ollama-url TEXT` | Ollama API base URL (default `http://localhost:11434`). |
| `--ollama-model TEXT` | Ollama model name (default `qwen3.5:2B`). |
| `--ollama-prompt TEXT` | Custom system prompt for the LLM classifier. |
| `--llm-backend [ollama\|lmstudio\|decision]` | Pro-mode backend for non-interactive runs (default: `ollama`). `decision` requires the optional `decision` extra. |
| `--lm-studio-model TEXT` | LM Studio model name for non-interactive `--llm-backend lmstudio` runs. |
| `--decision-threshold FLOAT` | Decision-model delete threshold in `[0, 1]` (default: `0.91`; `SIL` only when `P(junk) > threshold`). |
| `-w, --workers INTEGER` | Pro-mode worker count hint; clamped to hardware limits. Not used by Fast mode. |
| `--power-worker-probe / --no-power-worker-probe` | Enable/disable and save the power-user hardware probe preference for worker tuning. |
| `--export TEXT` | Export flagged (`SIL`) candidates to a `.csv` or `.json` file. |
| `--history` | Show cleanup logs and statistics saved under `logs/`. |
| `--list-keywords` | Print active whitelist and blacklist keywords. |
| `--add-whitelist TEXT` | Add a keyword to the whitelist. |
| `--remove-whitelist TEXT` | Remove a keyword from the whitelist. |
| `--add-blacklist TEXT` | Add a keyword to the blacklist. |
| `--remove-blacklist TEXT` | Remove a keyword from the blacklist. |
| `--uninstall` | List and remove only MailShift's own user data (database, logs, settings, user keyword lists, keyring credentials) from the per-user data directory after confirmation; never deletes source or package files. |
| `-h, --help` | Show help and exit. |

Startup also runs a version check: source checkouts compare the local Git commit with GitHub when the working tree is clean; pip/pipx installs compare the installed version with PyPI and show upgrade instructions. Errors are ignored silently.

---

## Keywords

- `whitelist.json` is a JSON array of keywords.
- `blacklist.json` is a JSON object mapping categories (for example `promotion`) to arrays of keywords.

Keywords are matched as escaped literals, case-insensitively (not as regular expressions). You can edit the JSON files directly or use the CLI (`--add-whitelist`, `--remove-whitelist`, `--add-blacklist`, `--remove-blacklist`). CLI changes are saved to the JSON files and reloaded; a separate already-running MailShift process would need to be restarted to see external file edits.

Mutable user data lives in a per-user data directory: `%LOCALAPPDATA%\MailShift` on Windows, `~/Library/Application Support/MailShift` on macOS, and `$XDG_DATA_HOME/mailshift` (fallback `~/.local/share/mailshift`) on Linux. Set `MAILSHIFT_DATA_DIR` to override it. On first use MailShift seeds `whitelist.json` and `blacklist.json` from the packaged defaults and copies any legacy files from an older repo-root or package-directory location without deleting the originals; your edits are stored in the user data directory.

If Git blocks an upgrade because you edited the tracked keyword lists in the old checkout, keep that checkout and create a fresh one. Copy your edited keyword lists to the new checkout before running MailShift there for the first time. MailShift will copy them to the user data directory.

---

## Unsubscribe Assistant

After a scan, MailShift collects `SIL` candidates with an HTTP(S) `List-Unsubscribe` header URL, deduplicates by URL, and offers:

1. Auto-unsubscribe from all detected URLs.
2. Select specific senders by number.
3. Export links to a file (default prompt: `logs/unsubscribe_links.json`; a `.txt` path produces a plain-text list).
4. Skip.

`mailto:` unsubscribe headers are ignored. Requests use only the HTTP(S) URLs you choose to act on.

---

## Project Layout

```text
MailShift/
├── src/mailshift/
│   ├── main.py                  # Click CLI entry point and scan orchestration
│   ├── config/config.py         # Pydantic config, providers, keyword manager
│   ├── core/
│   │   ├── engine.py            # IMAP engine, caching, delete/trash retries
│   │   ├── session.py           # Worker controller and progress handlers
│   │   └── analyzers/
│   │       ├── base.py
│   │       ├── fast.py          # Heuristic keyword analyzer
│   │       ├── decision.py      # Optional LiquidAI d1 decision-model backend
│   │       └── pro.py           # Ollama / LM Studio / decision analyzer
│   ├── db/database.py           # SQLite cache and fetch checkpoint
│   ├── models/models.py         # Data models
│   ├── ui/
│   │   ├── cli.py               # Interactive prompts and install helpers
│   │   └── styles.py            # Rich tables/panels
│   └── utils/
│       ├── hardware.py          # GPU/CPU detection and worker planning
│       ├── history.py           # Cleanup logs and CSV/JSON export
│       ├── unsubscribe.py       # List-Unsubscribe handling
│       ├── updater.py           # Git/PyPI update check
│       ├── paths.py             # Root path resolution and traversal guard
│       └── ...
├── blacklist.json               # Default blacklist keywords by category
├── whitelist.json               # Default whitelist keywords
├── pyproject.toml               # Package metadata and build config
├── requirements.txt             # Editable dev install shortcut
├── benchmarks/                  # Local benchmark scripts
└── tests/                       # pytest suite
```

Runtime files (inside the per-user data directory described above): `mailshift.db` (SQLite cache), `logs/` (`mailshift.log`, `cleanup_log_*.json`, optional unsubscribe exports), `worker_profiles.json`, `power_user_settings.json`, and your `whitelist.json`/`blacklist.json`. Delete `mailshift.db` to force a fresh header/body fetch.

---

## Privacy & Safety

- **Local analysis**: email subjects, senders, and body previews are processed locally by the heuristic analyzer and, in Pro mode, by your local Ollama/LM Studio endpoint or local cached decision model. MailShift has no cloud service. If you set `--ollama-url` to a remote server, it receives the mail sent for verification.
- **Decision model downloads and remote code**: on first use the optional `decision` backend downloads `~3.6 GB` weights from Hugging Face after confirmation. Its `trust_remote_code=True` custom code is executed locally from a commit-hash-pinned revision, and no email content is sent to Hugging Face. The model is under the LFM Open License v1.0 (not OSI-approved).
- **Network activity**: the CLI contacts GitHub API or PyPI for the startup version check (metadata only), Hugging Face on an approved first decision-model download, your chosen IMAP server, and unsubscribe URLs only if you choose to send requests.
- **Credentials**: if you save credentials, they go to the OS keyring. Passing `--password` on the command line can expose it in shell history; prefer interactive prompts.
- **Explicit actions**: scans show results first; deletion or moving to Trash requires your answer to the post-scan prompt. Emails with attachments are always kept. LLM/analysis failures default to `TUT`.
- **IMAP deletion support**. Permanent deletion requires an IMAP connection that offers UID EXPUNGE, through UIDPLUS or IMAP4rev2 support. Moving to Trash also works on servers that offer UID MOVE. Servers without these capabilities still support scans and previews.
- **Cache and logs**: `mailshift.db` and `logs/` contain email metadata (sender, subject, dates, snippets, decisions) locally. Protect or remove these files if you share a machine.

---

## Contributing & Security

See [CONTRIBUTING.md](https://github.com/lynchest/MailShift/blob/main/CONTRIBUTING.md) for development setup and pull request guidelines, [SECURITY.md](https://github.com/lynchest/MailShift/blob/main/SECURITY.md) for private vulnerability reporting, and [CHANGELOG.md](https://github.com/lynchest/MailShift/blob/main/CHANGELOG.md) for release history.

---

## License

MailShift is released under the [MIT License](https://github.com/lynchest/MailShift/blob/main/LICENSE).
