"""Evaluation metrics for PII privacy protection and hybrid GUI execution."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PRFMetrics:
    precision: float
    recall: float
    f1: float
    tp: int
    fp: int
    fn: int


def compute_leakage_rate(raw_secrets: list[str], sanitized_text: str) -> float:
    """Fraction of known synthetic raw secrets still appearing verbatim in sanitized_text."""
    unique = [s for s in dict.fromkeys(raw_secrets) if s]
    if not unique:
        return 0.0
    leaked = sum(1 for s in unique if s in sanitized_text)
    return leaked / len(unique)


def compute_detection_prf(gold_values: list[str], predicted_values: list[str]) -> PRFMetrics:
    gold = set(gold_values)
    pred = set(predicted_values)
    tp = len(gold & pred)
    fp = len(pred - gold)
    fn = len(gold - pred)
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    return PRFMetrics(
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        tp=tp,
        fp=fp,
        fn=fn,
    )
