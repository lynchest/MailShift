"""Compare the old yes/no decision question with the current choice question.

Usage: python benchmarks/tune_decision.py   (needs the ``decision`` extra and
the pinned d1-2B weights, downloaded on first run).
"""

import json
from pathlib import Path

from mailshift.core.analyzers import decision
from mailshift.models.models import MailMeta

ROOT = Path(__file__).resolve().parent.parent
THRESHOLDS = (0.71, 0.80, 0.90, 0.95, 0.98)
YES_NO = {
    "type": "noul",
    "instructions": (
        "Is this email junk or unwanted bulk mail (newsletter, marketing, "
        "promotion, or spam) that the user can safely delete?"
    ),
    "criteria": {
        "true": "Junk: unsolicited newsletter, marketing, promotion, advertisement, "
        "or spam that should be deleted.",
        "false": "Keep: personal, work, transactional, invoice, receipt, shipping, "
        "security alert, verification or OTP code, or other message the user needs to keep.",
    },
}


def load(*names):
    return [item for name in names for item in json.loads((ROOT / name).read_text())]


def main():
    model, torch = decision.LiquidD1Provider()._load()
    datasets = {
        "dev": load("tests/test_ai_dataset.json", "benchmarks/data/turkish_mails.json"),
        "holdout": load("benchmarks/data/holdout_mails.json"),
    }
    for label, question in (("yes/no", YES_NO), ("choice", decision.JUNK_QUESTION)):
        for name, data in datasets.items():
            rows = []
            for item in data:
                mail = MailMeta(
                    uid=str(item["id"]), subject=item["subject"], sender=item["sender"],
                    date="", size_bytes=0, body_preview=item["body_preview"],
                    has_attachment=False,
                )
                score = 0.0
                if not decision.protected_result(mail):
                    with torch.inference_mode():
                        output = model.system_one(
                            decision.build_mail_state(mail), {decision.JUNK_QUESTION_NAME: question}
                        )
                    score = decision.extract_junk_probability(output)
                rows.append((item["expected_decision"] == "SIL", score))
            junk = sum(is_junk for is_junk, _ in rows)
            for threshold in THRESHOLDS:
                hit = sum(1 for is_junk, score in rows if is_junk and score > threshold)
                false = sum(1 for is_junk, score in rows if not is_junk and score > threshold)
                print(f"{label:7} {name:8} th={threshold:.2f} "
                      f"false_deletes={false}/{len(rows) - junk} recall={hit / junk:.3f}")


if __name__ == "__main__":
    main()
