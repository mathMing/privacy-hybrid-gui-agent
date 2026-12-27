from __future__ import annotations

from pathlib import Path

from gui_agent.eval.metrics import compute_detection_prf, compute_leakage_rate
from gui_agent.eval.runner import run_privacy_ablation


def test_metrics_leakage_and_prf() -> None:
    assert compute_leakage_rate(["13800138000", "a@b.com"], "hello a@b.com") == 0.5
    assert compute_leakage_rate(["13800138000"], "PHONE_CN#123456") == 0.0
    prf = compute_detection_prf(["a", "b", "c"], ["a", "b", "d"])
    assert prf.tp == 2 and prf.fp == 1 and prf.fn == 1
    assert prf.f1 == 0.6667


def test_privacy_ablation_contrast(tmp_path: Path) -> None:
    results = {r.mode: r for r in run_privacy_ablation(["none", "blackout", "placeholder"], output_dir=tmp_path)}
    assert results["none"].leakage_rate_to_planner == 1.0
    assert results["none"].email_copy_exact_match is True

    assert results["blackout"].leakage_rate_to_planner == 0.0
    assert results["blackout"].email_copy_exact_match is False

    assert results["placeholder"].leakage_rate_to_planner == 0.0
    assert results["placeholder"].email_copy_exact_match is True
    assert results["placeholder"].uia_hits >= 2
    assert results["placeholder"].visual_hits >= 1
