from __future__ import annotations

from pathlib import Path

from gui_agent.eval.runner import run_benchmark_suite
from gui_agent.eval.scenarios import build_benchmark_scenarios
from gui_agent.eval.scenarios.schema import VALID_DOMAINS, VALID_PERTURBATIONS


def test_benchmark_has_30_tasks_covering_domains_and_perturbations() -> None:
    suite = build_benchmark_scenarios()
    assert len(suite) == 30
    ids = [s.scenario_id for s in suite]
    assert len(set(ids)) == 30

    for d in VALID_DOMAINS:
        assert sum(1 for s in suite if s.domain == d) == 10
    for p in VALID_PERTURBATIONS:
        assert sum(1 for s in suite if p in s.perturbations) >= 12
    # Ensure all synthetic emails use reserved .invalid TLD
    for s in suite:
        for secret in s.gold_secrets:
            if "@" in secret:
                assert secret.endswith("@example.invalid")


def test_benchmark_suite_exports_reports_and_shows_expected_contrast(tmp_path: Path) -> None:
    rows, paths = run_benchmark_suite(
        modes=["none", "blackout", "placeholder"],
        output_dir=tmp_path,
        save_screenshots=False,
    )
    assert len(rows) == 90
    assert paths["json"].is_file()
    assert paths["csv"].is_file()
    assert paths["markdown"].is_file()

    by_mode = {m: [r for r in rows if r.mode == m] for m in ("none", "blackout", "placeholder")}
    none_leak = sum(r.leakage_rate_to_planner for r in by_mode["none"]) / 30
    ph_leak = sum(r.leakage_rate_to_planner for r in by_mode["placeholder"]) / 30
    blk_exact = sum(r.copy_exact_rate for r in by_mode["blackout"]) / 30
    ph_exact = sum(r.copy_exact_rate for r in by_mode["placeholder"]) / 30

    assert none_leak == 1.0
    assert ph_leak < none_leak
    assert ph_exact == 1.0
    assert blk_exact == 0.0
    assert all(not r.leakage_in_audit for r in by_mode["placeholder"])
    # Tasks with stripped_aria must trigger visual fallback channel
    assert sum(r.visual_hits for r in by_mode["placeholder"]) >= 12
    # Unprefixed Chinese PII honestly reveals regex baseline leakage > 0
    unprefixed = [r for r in by_mode["placeholder"] if "unprefixed_cn_pii" in r.perturbations]
    clean = [r for r in by_mode["placeholder"] if "unprefixed_cn_pii" not in r.perturbations]
    assert sum(r.leakage_rate_to_planner for r in clean) == 0.0
    assert sum(r.leakage_rate_to_planner for r in unprefixed) > 0.0
