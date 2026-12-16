## Summary

<!-- What does this PR change and why? Link related issues. -->

## Changes

-

## Testing

<!-- Commands you ran and their results. -->

```bash
python -m pytest tests/ -q
```

## Checklist

- [ ] Tests pass locally.
- [ ] Added or updated tests for bug fixes / new behavior.
- [ ] Updated `README.md` and/or `AGENTS.md` if commands, flags, paths, conventions, or safety behavior changed.
- [ ] Preserved safety rules: `dry_run=True` default, `SIL`/`TUT` decision strings, `TUT` fallback on errors, attachment keep-guard, and `SecretStr.get_secret_value()` usage.
- [ ] No credentials, tokens, real email content, local databases, or log files are included in the diff.
- [ ] Did not change the project license or license statements unless this PR is specifically an owner-approved licensing change.
