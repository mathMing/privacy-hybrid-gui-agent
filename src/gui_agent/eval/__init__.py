"""Lightweight evaluation metrics and synthetic ablation runner."""

from gui_agent.eval.fidelity import (
    FAILURE_CATEGORIES,
    FidelityRecord,
    classify_placeholder_output,
    summarize_fidelity,
)
from gui_agent.eval.live_runner import LiveScenarioResult, run_live_vlm_eval
from gui_agent.eval.metrics import compute_detection_prf, compute_leakage_rate
from gui_agent.eval.playwright_bridge import build_sandbox_url, dom_snapshot_to_screen_state
from gui_agent.eval.runner import (
    EvalResult,
    ScenarioEvalResult,
    run_benchmark_suite,
    run_privacy_ablation,
)

__all__ = [
    "FAILURE_CATEGORIES",
    "FidelityRecord",
    "classify_placeholder_output",
    "summarize_fidelity",
    "LiveScenarioResult",
    "run_live_vlm_eval",
    "compute_detection_prf",
    "compute_leakage_rate",
    "build_sandbox_url",
    "dom_snapshot_to_screen_state",
    "EvalResult",
    "ScenarioEvalResult",
    "run_privacy_ablation",
    "run_benchmark_suite",
]
