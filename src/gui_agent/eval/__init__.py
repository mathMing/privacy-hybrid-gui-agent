"""Lightweight evaluation metrics and synthetic ablation runner."""

from gui_agent.eval.metrics import compute_detection_prf, compute_leakage_rate
from gui_agent.eval.runner import EvalResult, run_privacy_ablation

__all__ = [
    "compute_detection_prf",
    "compute_leakage_rate",
    "EvalResult",
    "run_privacy_ablation",
]
