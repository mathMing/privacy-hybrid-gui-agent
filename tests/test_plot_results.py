from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


def test_plot_results_generates_png_figures(tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    from plot_results import plot_benchmark_figures, plot_fidelity_figure

    bench_path = tmp_path / "benchmark_results.json"
    bench_path.write_text(
        json.dumps(
            [
                {
                    "mode": "none",
                    "copy_exact_rate": 1.0,
                    "leakage_rate_to_planner": 1.0,
                    "avg_privacy_overhead_ms": 0.2,
                    "perturbations": [],
                    "visual_hits": 0,
                },
                {
                    "mode": "blackout",
                    "copy_exact_rate": 0.0,
                    "leakage_rate_to_planner": 0.1,
                    "avg_privacy_overhead_ms": 15.0,
                    "perturbations": ["unprefixed_cn_pii"],
                    "visual_hits": 0,
                },
                {
                    "mode": "placeholder",
                    "copy_exact_rate": 1.0,
                    "leakage_rate_to_planner": 0.1,
                    "avg_privacy_overhead_ms": 16.0,
                    "perturbations": ["stripped_aria", "unprefixed_cn_pii"],
                    "visual_hits": 2,
                },
            ]
        ),
        encoding="utf-8",
    )
    figs = plot_benchmark_figures(bench_path, tmp_path / "figs")
    assert len(figs) == 2
    assert all(f.is_file() and f.stat().st_size > 1000 for f in figs)

    live_path = tmp_path / "live_results.json"
    live_path.write_text(
        json.dumps(
            {
                "fidelity_summary": {
                    "total_references": 10,
                    "counts": {
                        "exact_preserved": 6,
                        "hash_corrupted": 2,
                        "refused": 1,
                        "hallucinated_raw": 1,
                        "missing": 0,
                    },
                    "rates": {
                        "exact_preserved": 0.6,
                        "hash_corrupted": 0.2,
                        "refused": 0.1,
                        "hallucinated_raw": 0.1,
                        "missing": 0.0,
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    f3 = plot_fidelity_figure(live_path, tmp_path / "figs")
    assert f3.is_file() and f3.stat().st_size > 1000
