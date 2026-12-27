"""Lightweight evaluation metrics and synthetic ablation runner."""

from gui_agent.eval.metrics import compute_detection_prf, compute_leakage_rate
from gui_agent.eval.runner import (
    EvalResult,
    ScenarioEvalResult,
    run_benchmark_suite,
    run_privacy_ablation,
)

__all__ = [
    "compute_detection_prf",
    "compute_leakage_rate",
    "EvalResult",
    "ScenarioEvalResult",
    "run_privacy_ablation",
    "run_benchmark_suite",
]
