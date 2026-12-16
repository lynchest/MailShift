import json
from pathlib import Path


def test_turkish_synthetic_dataset_is_valid_and_labelled_synthetic():
    path = Path(__file__).resolve().parents[1] / "benchmarks" / "data" / "turkish_mails.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    assert len(data) >= 60
    ids = [item["id"] for item in data]
    assert len(ids) == len(set(ids))
    decisions = {item["expected_decision"] for item in data}
    assert decisions == {"SIL", "TUT"}
    sil = sum(1 for item in data if item["expected_decision"] == "SIL")
    tut = sum(1 for item in data if item["expected_decision"] == "TUT")
    assert sil >= 20 and tut >= 20
    for item in data:
        assert item.get("synthetic") is True
        for key in ("subject", "sender", "body_preview", "category"):
            assert isinstance(item[key], str) and item[key].strip()
