# Contributing to MailShift

Thanks for taking the time to improve MailShift. Bug reports, focused fixes, tests, and documentation updates are welcome.

## Development setup

Python 3.10 or newer is required. The test suite is run on Python 3.10, 3.12, and 3.14 in CI.

```bash
git clone https://github.com/lynchest/MailShift.git
cd MailShift

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -e ".[dev]"

# Run the full test suite
python -m pytest tests/ -q

# Run one test file
python -m pytest tests/test_fast_analyzer.py

# Check the CLI
mailshift --help
```

No linter or formatter is configured; match the style of the surrounding code.

## Safety and repository conventions

These rules matter more than stylistic preferences:

- Decision strings in `ScanResult.decision` are Turkish: `"SIL"` (delete) and `"TUT"` (keep). Do not introduce English equivalents.
- `dry_run=True` is the immutable default. Do not change it.
- On any LLM or analysis error, fall back to `"TUT"`, never `"SIL"`.
- Emails with `has_attachment=True` must always return `"TUT"`. Keep this guard in `core/analyzers/fast.py`.
- Preserve fast-analyzer order: `has_attachment -> whitelist(TUT) -> safety-guard(TUT) -> blacklist(SIL) -> no match(TUT)`.
- `IMAPConfig.password` is a Pydantic `SecretStr`; access it only through `.get_secret_value()`.
- Use the Rich `console` (`mailshift.ui.styles.console`) for terminal output instead of bare `print()`.
- Keep console logger output on `sys.stderr` so Rich progress stays clean on stdout.
- Application data files are JSON; GitHub Actions workflows are YAML.

More detailed architecture notes and gotchas are in [AGENTS.md](AGENTS.md).

## Reporting bugs and requesting features

Use the issue templates in `.github/ISSUE_TEMPLATE/`. Include your OS, Python version, MailShift version (`pip show mailshift` or the commit hash), provider/mode, and exact steps to reproduce.

**Never paste passwords, App Passwords, Bridge passwords, OAuth/API tokens, full email bodies, or unredacted logs.** For security vulnerabilities, follow [SECURITY.md](SECURITY.md) instead of opening a public issue.

## Pull requests

1. Open an issue first for larger behavior changes or refactors so the approach can be discussed.
2. Keep changes focused and include tests for bug fixes or new behavior.
3. Run `python -m pytest tests/ -q` before opening the PR; all tests must pass.
4. Update `README.md` or `AGENTS.md` when you add a command, flag, path, convention, or safety-relevant behavior.
5. Fill out the pull request template and confirm you did not commit secrets, local databases, logs, or generated build artifacts.

For release publication, maintainers bump the version in `pyproject.toml`, update `CHANGELOG.md`, and push a matching `vX.Y.Z` tag. The publish workflow checks the tag against `pyproject.toml` and builds/tests the distributions before publishing to PyPI.
