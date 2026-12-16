# Benchmark data

`turkish_mails.json` is a **hand-written, synthetic** dataset of 72 Turkish
emails (36 SIL, 36 TUT) created for evaluation only. No real user email data or
personal information is included.

It intentionally includes traps on the keep side (bank transaction alerts,
OTP/verification codes, e-invoices with discount wording, shipping/return
notices, health appointments, work and official mail) alongside realistic
promotional, newsletter, notification and spam mails on the delete side. Each
item carries `"synthetic": true` and has the schema used by
`tests/test_ai_dataset.json` (`id`, `subject`, `sender`, `body_preview`,
`expected_decision`, `category`).

The English dataset `tests/test_ai_dataset.json` (500 items) is the project's
existing test fixture. It is also synthetic/templated and appears to have been
used to tune the heuristic keyword lists; see `benchmarks/RESULTS.md` for the
resulting limitations.
