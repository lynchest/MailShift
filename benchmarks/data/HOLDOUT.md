# MailShift Holdout Evaluation Set

`holdout_mails.json` is an independent, adversarial holdout set for evaluating MailShift's classifiers. It contains 320 synthetic mails written individually by an LLM (a test sub-agent) without reading `blacklist.json`, `whitelist.json`, `src/mailshift/core/analyzers/`, or `tests/test_ai_dataset.json`. The set is not derived from real user mail, scraped inboxes, or the project's existing keyword lists and test dataset.

## Composition

- **Total:** 320 mails (IDs `h001`–`h320`)
- **Languages:** English 192 (60%), Turkish 96 (30%), Other 32 (10%: German 11, Spanish 11, French 10)
- **Decisions:** `SIL` 120, `TUT` 200
- **Hard cases:** 73 (`hard: true`): 23 hard `SIL`, 50 hard `TUT`

| Language | SIL | TUT | Total |
| --- | ---: | ---: | ---: |
| English | 72 | 120 | 192 |
| Turkish | 36 | 60 | 96 |
| German | 4 | 7 | 11 |
| Spanish | 4 | 7 | 11 |
| French | 4 | 6 | 10 |
| **Total** | **120** | **200** | **320** |

## Schema

Each object has the required fields:

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | string | Unique identifier (`h001`–`h320`) |
| `subject` | string | Mail subject |
| `sender` | string | Display name and address on reserved `example.com`/`example.net`/`example.org` domains |
| `body_preview` | string | Short plain-text preview of the body |
| `expected_decision` | string | `SIL` or `TUT` (project convention: `SIL` = delete, `TUT` = keep) |
| `category` | string | Primary mail type (e.g. `promotion`, `newsletter`, `receipt`, `otp`, `personal`) |
| `lang` | string | `en`, `tr`, `de`, `es`, or `fr` |
| `hard` | boolean | Whether the mail is deliberately adversarial/ambiguous under keyword heuristics |

## Labeling rule

Mails were labeled with one rule: **delete (`SIL`) only mail a typical user would never need again** — promotional offers, editorial/marketing newsletters, spam, and social-network digests. Everything else is `TUT` (transactional mail, receipts, shipping, invoices, bank statements, OTP/verification, password resets, security alerts, subscription renewal/price-change notices, legal/policy notices, appointments, job-application replies, school, government, bookings, utilities, medical records, and personal correspondence). When in doubt, the label is `TUT`.

Hard cases were included in both directions:

- **Hard `SIL`:** newsletters written in a personal first-person voice; promotions disguised as account or membership notices; spam with a transactional-looking subject.
- **Hard `TUT`:** receipts, shipping notices, invoices, bank statements, OTPs, password resets, security alerts, subscription notices, legal notices, appointment reminders, job replies, school and government mail, and personal mail that contains marketing language, sale mentions, or discount codes.

## Authorship and independence

Every mail was authored individually by hand-prompted generation, with varied wording, lengths, brands, and scenarios. No template loops or near-duplicate subjects were used; `tests/test_holdout_data.py` enforces schema, uniqueness, language balance, and absence of near-duplicate subjects. All brands, people, order numbers, and domains are fictional and use reserved `example.com`-style domains.

## Limits

- **Synthetic, not real mail.** Real inboxes contain messier MIME structures, quoted threads, tracking footers, malformed encodings, attachments, and calendar invites that plain JSON previews do not capture.
- **LLM-written bias.** Wording may reflect the writing model's style and may not match the vocabulary distribution of real users or spammers. Hard cases are opinionated rather than ground truth from user behavior.
- **Small, non-probability sample.** 320 mails are useful for a quick holdout check, not for precise production accuracy estimates. The language mix is fixed (60/30/10), not representative of any real inbox.
- **Translation-flavored non-English mail.** German, Spanish, and French samples are few and may not reflect local idioms, provider conventions, or regional legal wording.
- **Some boundary labels are debatable.** Examples include bank promotional offers, school/government program promotions with discounts, and personal-tone newsletters. The rule above ("delete only what a typical user would never need again; if in doubt, `TUT`") resolves these consistently, but another annotator could disagree.
- **No personalization or threading context.** A mail is judged in isolation; real decisions can depend on whether a thread is ongoing or whether a user expects an invoice.
- **Contamination risk.** Because this file is committed to the repository, it should be treated as a holdout and not used repeatedly for rule tuning; doing so erodes its value as an independent check.
