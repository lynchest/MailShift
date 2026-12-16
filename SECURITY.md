# Security Policy

## Supported versions

Security fixes are made against the latest released version on the `main` branch. The current release line is `1.0.x`.

## Reporting a vulnerability

Please report security issues **privately** through GitHub Security Advisories:

<https://github.com/lynchest/MailShift/security/advisories/new>

Do not open a public issue, discussion, or pull request for a vulnerability before a fix is available.

Include:

- A description of the issue and its impact.
- Affected version or commit hash, operating system, and Python version.
- Step-by-step reproduction details or a proof of concept.
- Any suggested mitigation or fix.

Do **not** include real email content, credentials, App Passwords, Bridge passwords, tokens, or unredacted local database/log files. Use synthetic or redacted examples.

## Scope

MailShift handles IMAP credentials, local email metadata caches, and optional unsubscribe HTTP requests. Areas of particular interest include:

- Credential storage and leakage (OS keyring use, prompt/CLI handling, logging).
- Unsafe file path handling (`src/mailshift/utils/paths.py` and JSON/data file access).
- SSRF, redirect handling, and request safety in the unsubscribe feature.
- Unsafe deletion, move-to-trash, or checkpoint behavior that could affect messages not selected by the user.
- Prompt/LLM handling that could cause an email to be deleted when it should be kept (`TUT`).

Out-of-scope reports include vulnerabilities in third-party dependencies that are already fixed upstream, or issues that require an attacker to already control your local account or email server.

## Disclosure

After verifying a report, we will work with you on a fix and coordinate disclosure through the GitHub Security Advisory. Please give us a reasonable opportunity to release a fix before public disclosure.
