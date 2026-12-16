#!/usr/bin/env python3
"""Evaluate MailShift decision backends on the English + Turkish test datasets.

Providers:
  * probability providers (d1-2B, d1-omni-600M, d1-3B, decider-2b/4b,
    gliclass-modern-base-v3.0, mdeberta-xnli): raw P(junk) scores are collected
    once per mail, then scored offline with protections; threshold is selected
    on a deterministic dev split (false deletes first, then recall, then F1)
    and reported on the held-out split. Fast heuristics and the heuristic+model
    hybrid are reported on the same splits.
  * generative Pro baseline (qwen3.5:0.8b/2b/4b): runs the real project
    two-phase Pro path (fast_analyze first; pro_analyze with real prompt and
    parser only for fast SIL candidates via Ollama).

No real email data is used; both datasets are repository test fixtures.
Run one provider per process so peak memory is attributable.
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import os
import platform
import random
import resource
import statistics
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mailshift.core.analyzers.decision import protected_result  # noqa: E402
from mailshift.core.analyzers.fast import extract_fast_category, fast_analyze  # noqa: E402
from mailshift.models.models import MailMeta  # noqa: E402
from eval_providers import PROVIDER_CATALOG, make_provider  # noqa: E402

SEED = 42
OLLAMA_URL = "http://localhost:11434"
GENERATIVE = {"qwen3.5:0.8b", "qwen3.5:2b", "qwen3.5:4b"}
PROBABILITY_PROVIDERS = {
    "d1-2B",
    "d1-omni-600M",
    "d1-3B",
    "decider-2b",
    "decider-4b",
    "gliclass-modern-base-v3.0",
    "mdeberta-xnli",
}


def load_dataset(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list) or not data:
        raise ValueError(f"Dataset must be a non-empty list: {path}")
    for item in data:
        if item.get("expected_decision") not in ("SIL", "TUT"):
            raise ValueError(f"Invalid expected_decision in {path}: {item.get('id')}")
    return data


def make_meta(item: dict[str, Any]) -> MailMeta:
    return MailMeta(
        uid=str(item.get("id", "")),
        subject=str(item.get("subject", "")),
        sender=str(item.get("sender", "")),
        body_preview=str(item.get("body_preview", "")),
    )


def stratified_split(items: list[dict[str, Any]], seed: int = SEED) -> tuple[set[str], set[str]]:
    """Deterministic per-class 50/50 split; returns (dev_ids, holdout_ids)."""
    sil = sorted((x for x in items if x["expected_decision"] == "SIL"), key=lambda x: str(x["id"]))
    tut = sorted((x for x in items if x["expected_decision"] == "TUT"), key=lambda x: str(x["id"]))
    rng = random.Random(seed)
    rng.shuffle(sil)
    rng.shuffle(tut)
    half_total = len(items) // 2
    dev_sil_n = len(sil) // 2
    dev_tut_n = min(len(tut), half_total - dev_sil_n)
    dev_sil_n = min(len(sil), half_total - dev_tut_n)
    dev_ids = {str(x["id"]) for x in sil[:dev_sil_n]} | {str(x["id"]) for x in tut[:dev_tut_n]}
    holdout_ids = {str(x["id"]) for x in items} - dev_ids
    return dev_ids, holdout_ids


def is_protected_fast_result(fast_res) -> bool:
    reason = fast_res.reason or ""
    return fast_res.decision == "TUT" and (
        reason == "has_attachment"
        or reason.startswith("whitelist:")
        or reason.startswith("safe-guard:")
    )


def compute_metrics(records: list[dict[str, Any]], pred_fn) -> dict[str, Any]:
    tp = fp = fn = tn = 0
    for rec in records:
        expected = rec["expected"] == "SIL"
        predicted = pred_fn(rec) == "SIL"
        if expected and predicted:
            tp += 1
        elif expected and not predicted:
            fn += 1
        elif not expected and predicted:
            fp += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    total = tp + fp + fn + tn
    return {
        "n": total,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "false_deletes": fp,
        "precision_sil": round(precision, 4),
        "recall_sil": round(recall, 4),
        "f1_sil": round(f1, 4),
        "accuracy": round((tp + tn) / total, 4) if total else 0.0,
    }


def model_pred(threshold: float, mode: str):
    def _pred(rec: dict[str, Any]) -> str:
        if mode == "hybrid" and rec.get("fast_decision") == "SIL":
            return "SIL"
        if rec.get("protected"):
            return "TUT"
        p = rec.get("p")
        if p is None:
            return "TUT"
        return "SIL" if p > threshold else "TUT"

    return _pred


def fast_pred(rec: dict[str, Any]) -> str:
    return rec["fast_decision"]


def compute_breakdown(records: list[dict[str, Any]], pred_fn) -> dict[str, Any]:
    """Break metrics down by language and hard flag when those fields exist."""
    out: dict[str, Any] = {}
    langs = sorted({r["lang"] for r in records if r.get("lang")})
    if langs:
        out["by_lang"] = {
            lang: compute_metrics([r for r in records if r.get("lang") == lang], pred_fn)
            for lang in langs
        }
    hard_values = sorted({r["hard"] for r in records if isinstance(r.get("hard"), bool)})
    if hard_values:
        out["by_hard"] = {
            "hard" if h else "not_hard": compute_metrics(
                [r for r in records if r.get("hard") is h], pred_fn
            )
            for h in hard_values
        }
    return out


def linear_quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def latency_stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {"mean_ms": 0.0, "median_ms": 0.0, "p95_ms": 0.0, "total_s": 0.0}
    return {
        "mean_ms": round(statistics.fmean(values), 3),
        "median_ms": round(statistics.median(values), 3),
        "p95_ms": round(linear_quantile(values, 0.95), 3),
        "total_s": round(sum(values) / 1000.0, 3),
    }


def model_latencies(records: list[dict[str, Any]], mode: str) -> list[float]:
    out = []
    for rec in records:
        fast_ms = rec.get("fast_ms", 0.0)
        model_ms = rec.get("model_ms", 0.0)
        if mode == "model":
            use_model = not rec.get("protected")
        else:
            use_model = (not rec.get("protected")) and rec.get("fast_decision") != "SIL"
        out.append(fast_ms + (model_ms if use_model else 0.0))
    return out


def mps_allocated_bytes() -> int:
    try:
        import torch

        if torch.backends.mps.is_available():
            return int(max(torch.mps.current_allocated_memory(), torch.mps.driver_allocated_memory()))
    except Exception:
        pass
    return 0


class MemorySampler:
    def __init__(self):
        self.process = psutil.Process(os.getpid())
        self.peak = 0
        self.peak_mps = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            try:
                rss = self.process.memory_info().rss
                if rss > self.peak:
                    self.peak = rss
                mps = mps_allocated_bytes()
                if mps > self.peak_mps:
                    self.peak_mps = mps
            except Exception:
                pass
            self._stop.wait(0.02)

    def start(self):
        self.peak = self.process.memory_info().rss
        self.peak_mps = mps_allocated_bytes()
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=2)


def peak_rss_bytes() -> int:
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes, Linux reports KiB
    return raw if sys.platform == "darwin" else raw * 1024


def rss_mb() -> float:
    return round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 1)


def collect_probability_records(provider_name: str, items: list[dict[str, Any]], provider) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    sampler = MemorySampler()
    sampler.start()
    # Warmup outside latency records.
    warmup_meta = MailMeta(
        uid="warmup",
        subject="Weekly newsletter with special offers",
        sender="news@example.com",
        body_preview="Check out this week's deals and discounts.",
    )
    warmup_error = None
    t_warm = time.perf_counter()
    try:
        provider.score(warmup_meta)
    except Exception as exc:
        warmup_error = f"{type(exc).__name__}: {exc}"
    warmup_ms = (time.perf_counter() - t_warm) * 1000.0

    records: list[dict[str, Any]] = []
    for item in items:
        meta = make_meta(item)
        t0 = time.perf_counter()
        fast_res = fast_analyze(meta)
        fast_ms = (time.perf_counter() - t0) * 1000.0
        protected = is_protected_fast_result(fast_res)
        p = None
        model_ms = 0.0
        error = None
        if not protected:
            t1 = time.perf_counter()
            try:
                value = float(provider.score(meta))
                if not math.isfinite(value) or value < 0.0 or value > 1.0:
                    raise ValueError(f"invalid probability: {value}")
                p = value
            except Exception as exc:
                error = type(exc).__name__
            model_ms = (time.perf_counter() - t1) * 1000.0
        records.append(
            {
                "id": str(item["id"]),
                "expected": item["expected_decision"],
                "category": item.get("category", ""),
                "lang": item.get("lang") or item.get("language") or "",
                "hard": item.get("hard") if isinstance(item.get("hard"), bool) else None,
                "fast_decision": fast_res.decision,
                "fast_reason": fast_res.reason,
                "protected": protected,
                "p": p,
                "error": error,
                "fast_ms": fast_ms,
                "model_ms": model_ms,
            }
        )
    sampler.stop()
    peak = max(sampler.peak, peak_rss_bytes())
    peak_mps = max(sampler.peak_mps, mps_allocated_bytes())
    meta_info = {
        "peak_rss_mb": round(peak / (1024 * 1024), 1),
        "peak_rss_sampled_mb": round(sampler.peak / (1024 * 1024), 1),
        "peak_mps_allocated_mb": round(peak_mps / (1024 * 1024), 1),
        "rss_after_mb": rss_mb(),
        "warmup_ms": round(warmup_ms, 2),
        "warmup_error": warmup_error,
        "errors": sum(1 for r in records if r["error"]),
    }
    return records, meta_info


def threshold_grid() -> list[float]:
    values = [round(i / 100.0, 2) for i in range(0, 101)]
    values.extend([0.995, 0.999])
    return sorted(set(values))


def select_threshold(dev_records: list[dict[str, Any]]) -> tuple[float, list[dict[str, Any]]]:
    sweep = []
    for thr in threshold_grid():
        m = compute_metrics(dev_records, model_pred(thr, "model"))
        sweep.append({"threshold": thr, **m})
    # Safety-first: fewest false deletes, then highest recall, then highest F1, then higher threshold.
    best = min(
        sweep,
        key=lambda r: (r["false_deletes"], -r["recall_sil"], -r["f1_sil"], -r["threshold"]),
    )
    return float(best["threshold"]), sweep


def evaluate_probability(
    provider_name: str,
    en_items: list[dict[str, Any]],
    tr_items: list[dict[str, Any]],
    fixed_threshold: float | None = None,
) -> dict[str, Any]:
    provider = make_provider(provider_name)
    t_load = time.perf_counter()
    provider.load()
    load_s = time.perf_counter() - t_load
    rss_after_load = rss_mb()
    mps_after_load = round(mps_allocated_bytes() / (1024 * 1024), 1)

    en_records, en_meta = collect_probability_records(provider_name, en_items, provider)
    tr_records, tr_meta = collect_probability_records(provider_name, tr_items, provider)

    # Free before taking final numbers (child process exits anyway).
    provider = None
    gc.collect()
    try:
        import torch

        if torch.backends.mps.is_available():
            torch.mps.empty_cache()
    except Exception:
        pass

    dev_ids, holdout_ids = stratified_split(en_items)
    en_by_id = {r["id"]: r for r in en_records}
    dev_records = [en_by_id[i] for i in sorted(dev_ids)]
    holdout_records = [en_by_id[i] for i in sorted(holdout_ids)]
    assert len(dev_records) + len(holdout_records) == len(en_records)

    if fixed_threshold is not None:
        selected_thr = float(fixed_threshold)
        dev_sweep = []
        criterion = "fixed threshold supplied via --threshold (dev tuning skipped)"
    else:
        selected_thr, dev_sweep = select_threshold(dev_records)
        criterion = "dev: min false_deletes, then max recall, then max F1, then higher threshold"

    def summarize(records: list[dict[str, Any]], thr: float) -> dict[str, Any]:
        return {
            "fast": compute_metrics(records, fast_pred),
            "model": compute_metrics(records, model_pred(thr, "model")),
            "hybrid": compute_metrics(records, model_pred(thr, "hybrid")),
        }

    # Keep a compact sweep at human-readable thresholds + all points in JSON.
    sweep_thresholds = sorted(set([round(i / 20.0, 2) for i in range(1, 21)] + [0.85, 0.90, 0.95, 0.97, 0.99, selected_thr]))
    holdout_sweep = []
    tr_sweep = []
    for thr in sweep_thresholds:
        holdout_sweep.append(
            {
                "threshold": thr,
                "model": compute_metrics(holdout_records, model_pred(thr, "model")),
                "hybrid": compute_metrics(holdout_records, model_pred(thr, "hybrid")),
            }
        )
        tr_sweep.append(
            {
                "threshold": thr,
                "model": compute_metrics(tr_records, model_pred(thr, "model")),
                "hybrid": compute_metrics(tr_records, model_pred(thr, "hybrid")),
            }
        )

    total_latency = {
        "fast": latency_stats([r["fast_ms"] for r in en_records]),
        "model": latency_stats(model_latencies(en_records, "model")),
        "hybrid": latency_stats(model_latencies(en_records, "hybrid")),
        "model_call_only": latency_stats([r["model_ms"] for r in en_records if not r["protected"]]),
    }
    tr_latency = {
        "fast": latency_stats([r["fast_ms"] for r in tr_records]),
        "model": latency_stats(model_latencies(tr_records, "model")),
        "hybrid": latency_stats(model_latencies(tr_records, "hybrid")),
        "model_call_only": latency_stats([r["model_ms"] for r in tr_records if not r["protected"]]),
    }

    return {
        "provider": provider_name,
        "kind": "probability",
        "meta": {
            **PROVIDER_CATALOG[provider_name].__dict__,
            "load_seconds": round(load_s, 3),
            "rss_after_load_mb": rss_after_load,
            "mps_after_load_mb": mps_after_load,
            "peak_rss_mb": max(en_meta["peak_rss_mb"], tr_meta["peak_rss_mb"]),
            "peak_mps_allocated_mb": max(en_meta["peak_mps_allocated_mb"], tr_meta["peak_mps_allocated_mb"]),
            "warmup_ms_en": en_meta["warmup_ms"],
            "warmup_ms_tr": tr_meta["warmup_ms"],
            "warmup_error": en_meta["warmup_error"],
            "errors_en": en_meta["errors"],
            "errors_tr": tr_meta["errors"],
        },
        "split": {
            "seed": SEED,
            "dev_n": len(dev_records),
            "holdout_n": len(holdout_records),
            "dev_sil_n": sum(1 for r in dev_records if r["expected"] == "SIL"),
            "holdout_sil_n": sum(1 for r in holdout_records if r["expected"] == "SIL"),
        },
        "selected_threshold": selected_thr,
        "selection_criterion": criterion,
        "dev": summarize(dev_records, selected_thr),
        "holdout": summarize(holdout_records, selected_thr),
        "english_full": summarize(en_records, selected_thr),
        "turkish_synthetic": summarize(tr_records, selected_thr),
        "sweep_dev_full": dev_sweep,
        "sweep_holdout": holdout_sweep,
        "sweep_turkish": tr_sweep,
        "breakdowns_english_full": {
            "fast": compute_breakdown(en_records, fast_pred),
            "model": compute_breakdown(en_records, model_pred(selected_thr, "model")),
            "hybrid": compute_breakdown(en_records, model_pred(selected_thr, "hybrid")),
        },
        "breakdowns_turkish": {
            "fast": compute_breakdown(tr_records, fast_pred),
            "model": compute_breakdown(tr_records, model_pred(selected_thr, "model")),
            "hybrid": compute_breakdown(tr_records, model_pred(selected_thr, "hybrid")),
        },
        "latency_en_full": total_latency,
        "latency_turkish": tr_latency,
        "en_records": en_records,
        "tr_records": tr_records,
    }


def ollama_ps_info() -> dict[str, Any]:
    import urllib.request

    info: dict[str, Any] = {"models": [], "ollama_process_rss_mb": None}
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/ps", timeout=5) as resp:
            data = json.load(resp)
        for m in data.get("models", []):
            info["models"].append(
                {
                    "name": m.get("name"),
                    "size": m.get("size"),
                    "size_vram": m.get("size_vram"),
                    "details": m.get("details"),
                }
            )
    except Exception as exc:
        info["ps_error"] = f"{type(exc).__name__}: {exc}"
    try:
        total = 0
        for proc in psutil.process_iter(["name"]):
            name = (proc.info.get("name") or "").lower()
            if "ollama" in name:
                try:
                    total += proc.memory_info().rss
                except Exception:
                    pass
        info["ollama_process_rss_mb"] = round(total / (1024 * 1024), 1) if total else None
    except Exception:
        pass
    return info


def collect_pro_generative_records(model_name: str, items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from mailshift.config.config import OllamaConfig
    from mailshift.core.analyzers.pro import pro_analyze

    cfg = OllamaConfig(model=model_name)
    warmup_meta = MailMeta(
        uid="warmup",
        subject="Weekly newsletter with special offers",
        sender="news@example.com",
        body_preview="Check out this week's deals and discounts.",
    )
    t_warm = time.perf_counter()
    try:
        pro_analyze(
            warmup_meta,
            cfg,
            backend="ollama",
            fast_reason="heuristic:promotion:indirim",
            fast_category="promotion",
        )
        warmup_error = None
    except Exception as exc:
        warmup_error = f"{type(exc).__name__}: {exc}"
    warmup_s = time.perf_counter() - t_warm
    ps_after_warmup = ollama_ps_info()

    records: list[dict[str, Any]] = []
    for item in items:
        meta = make_meta(item)
        t0 = time.perf_counter()
        fast_res = fast_analyze(meta)
        fast_ms = (time.perf_counter() - t0) * 1000.0
        final_decision = fast_res.decision
        final_reason = fast_res.reason
        llm_called = False
        llm_ms = 0.0
        error = None
        if fast_res.decision == "SIL":
            llm_called = True
            t1 = time.perf_counter()
            try:
                res = pro_analyze(
                    meta,
                    cfg,
                    backend="ollama",
                    fast_reason=fast_res.reason,
                    fast_category=extract_fast_category(fast_res.reason),
                )
                final_decision = res.decision if res.decision in ("SIL", "TUT") else "TUT"
                final_reason = res.reason
                if final_reason.startswith("llm-error") or final_reason == "llm-timeout":
                    error = final_reason
            except Exception as exc:
                final_decision = "TUT"
                final_reason = f"decision:error:{type(exc).__name__}"
                error = type(exc).__name__
            llm_ms = (time.perf_counter() - t1) * 1000.0
        records.append(
            {
                "id": str(item["id"]),
                "expected": item["expected_decision"],
                "category": item.get("category", ""),
                "lang": item.get("lang") or item.get("language") or "",
                "hard": item.get("hard") if isinstance(item.get("hard"), bool) else None,
                "fast_decision": fast_res.decision,
                "final_decision": final_decision,
                "final_reason": final_reason,
                "llm_called": llm_called,
                "llm_ms": llm_ms,
                "fast_ms": fast_ms,
                "total_ms": fast_ms + llm_ms,
                "error": error,
            }
        )
    ps_after_eval = ollama_ps_info()
    meta_info = {
        "warmup_seconds": round(warmup_s, 3),
        "warmup_error": warmup_error,
        "ollama_ps_after_warmup": ps_after_warmup,
        "ollama_ps_after_eval": ps_after_eval,
        "errors": sum(1 for r in records if r["error"]),
        "llm_calls": sum(1 for r in records if r["llm_called"]),
    }
    return records, meta_info


def evaluate_generative(
    provider_name: str,
    en_items: list[dict[str, Any]],
    tr_items: list[dict[str, Any]],
) -> dict[str, Any]:
    en_records, en_meta = collect_pro_generative_records(provider_name, en_items)
    tr_records, tr_meta = collect_pro_generative_records(provider_name, tr_items)

    dev_ids, holdout_ids = stratified_split(en_items)
    en_by_id = {r["id"]: r for r in en_records}
    dev_records = [en_by_id[i] for i in sorted(dev_ids)]
    holdout_records = [en_by_id[i] for i in sorted(holdout_ids)]

    def gen_pred(rec: dict[str, Any]) -> str:
        return rec["final_decision"]

    def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "fast": compute_metrics(records, fast_pred),
            "pro": compute_metrics(records, gen_pred),
        }

    latency_en = {
        "fast": latency_stats([r["fast_ms"] for r in en_records]),
        "pro_end_to_end": latency_stats([r["total_ms"] for r in en_records]),
        "llm_calls_only": latency_stats([r["llm_ms"] for r in en_records if r["llm_called"]]),
    }
    latency_tr = {
        "fast": latency_stats([r["fast_ms"] for r in tr_records]),
        "pro_end_to_end": latency_stats([r["total_ms"] for r in tr_records]),
        "llm_calls_only": latency_stats([r["llm_ms"] for r in tr_records if r["llm_called"]]),
    }
    return {
        "provider": provider_name,
        "kind": "generative_pro",
        "meta": {
            **PROVIDER_CATALOG[provider_name].__dict__,
            "warmup_seconds": en_meta["warmup_seconds"],
            "warmup_error": en_meta["warmup_error"],
            "ollama_ps_after_warmup": en_meta["ollama_ps_after_warmup"],
            "ollama_ps_after_eval": en_meta["ollama_ps_after_eval"],
            "errors_en": en_meta["errors"],
            "errors_tr": tr_meta["errors"],
            "llm_calls_en": en_meta["llm_calls"],
            "llm_calls_tr": tr_meta["llm_calls"],
        },
        "split": {
            "seed": SEED,
            "dev_n": len(dev_records),
            "holdout_n": len(holdout_records),
            "dev_sil_n": sum(1 for r in dev_records if r["expected"] == "SIL"),
            "holdout_sil_n": sum(1 for r in holdout_records if r["expected"] == "SIL"),
        },
        "dev": summarize(dev_records),
        "holdout": summarize(holdout_records),
        "english_full": summarize(en_records),
        "turkish_synthetic": summarize(tr_records),
        "breakdowns_english_full": {
            "fast": compute_breakdown(en_records, fast_pred),
            "pro": compute_breakdown(en_records, gen_pred),
        },
        "breakdowns_turkish": {
            "fast": compute_breakdown(tr_records, fast_pred),
            "pro": compute_breakdown(tr_records, gen_pred),
        },
        "latency_en_full": latency_en,
        "latency_turkish": latency_tr,
        "en_records": en_records,
        "tr_records": tr_records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--provider",
        default="d1-2B",
        choices=sorted(set(PROBABILITY_PROVIDERS) | GENERATIVE),
    )
    parser.add_argument(
        "--data",
        "--dataset",
        dest="dataset",
        default=str(ROOT / "tests" / "test_ai_dataset.json"),
        help="Any labelled dataset JSON with the test_ai_dataset.json schema",
    )
    parser.add_argument(
        "--turkish",
        default=str(ROOT / "benchmarks" / "data" / "turkish_mails.json"),
        help="Secondary labelled dataset (default: synthetic Turkish mails); pass 'none' to skip",
    )
    parser.add_argument("--out", default=None)
    parser.add_argument("--limit", type=int, default=0, help="Smoke-test only: limit each dataset")
    parser.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="Fixed probability threshold (skips dev tuning; use only with a threshold already chosen on dev)",
    )
    args = parser.parse_args()

    en_items = load_dataset(Path(args.dataset))
    if str(args.turkish).strip().lower() in {"none", "off", ""}:
        tr_items: list[dict[str, Any]] = []
    else:
        tr_items = load_dataset(Path(args.turkish))
    if args.limit:
        en_items = en_items[: args.limit]
        tr_items = tr_items[: max(1, args.limit // 3)] if tr_items else []

    print(
        f"provider={args.provider} en={len(en_items)} tr={len(tr_items)} "
        f"python={sys.version.split()[0]} platform={platform.platform()}",
        flush=True,
    )
    t0 = time.perf_counter()
    if args.provider in GENERATIVE:
        result = evaluate_generative(args.provider, en_items, tr_items)
    else:
        result = evaluate_probability(args.provider, en_items, tr_items, fixed_threshold=args.threshold)
    result["elapsed_seconds"] = round(time.perf_counter() - t0, 2)
    result["environment"] = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
    }
    try:
        import torch

        result["environment"]["torch"] = torch.__version__
    except Exception:
        pass
    try:
        import transformers

        result["environment"]["transformers"] = transformers.__version__
    except Exception:
        pass

    out_path = Path(args.out) if args.out else ROOT / "benchmarks" / "results" / f"{args.provider.replace(':', '_')}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    # Compact console summary
    if result["kind"] == "probability":
        print(
            f"threshold={result['selected_threshold']} "
            f"holdout.model={result['holdout']['model']} "
            f"holdout.hybrid={result['holdout']['hybrid']} "
            f"tr.model={result['turkish_synthetic']['model']}",
            flush=True,
        )
    else:
        print(
            f"holdout.pro={result['holdout']['pro']} "
            f"tr.pro={result['turkish_synthetic']['pro']}",
            flush=True,
        )
    print(f"wrote {out_path} elapsed={result['elapsed_seconds']}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
