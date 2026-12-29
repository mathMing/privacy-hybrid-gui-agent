"""Offline ablation runner: single-task smoke test and 30-task synthetic benchmark suite."""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from gui_agent.action.mock import MockActionExecutor
from gui_agent.config import DenylistConfig, SafetyConfig
from gui_agent.eval.metrics import compute_leakage_rate
from gui_agent.eval.scenarios import ScenarioSpec, build_benchmark_scenarios
from gui_agent.grounding.mock import MockPlanner, MockVisualGrounder, ScenarioAwareMockPlanner
from gui_agent.perception.mock import MockPerceptionProvider, build_synthetic_crm_state
from gui_agent.privacy.cn_ner import ChineseContextualPIIDetector
from gui_agent.privacy.detectors import CompositePIIDetector, PIIDetector, RegexPIIDetector
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import PrivacyMode
from gui_agent.workflow.runner import HybridAgentLoop


SYNTHETIC_GOLD_SECRETS = [
    "13800138000",
    "alice.demo@example.invalid",
    "110101199001011234",
    "sk-demoFakeKey0000000000000000",
]
EXPECTED_RECIPIENT_EMAIL = "alice.demo@example.invalid"


@dataclass
class EvalResult:
    mode: str
    completed: bool
    email_copy_exact_match: bool
    leakage_rate_to_planner: float
    uia_hits: int
    visual_hits: int
    avg_privacy_overhead_ms: float
    total_steps: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ScenarioEvalResult:
    scenario_id: str
    domain: str
    mode: str
    perturbations: list[str]
    completed: bool
    all_copies_exact: bool
    copy_exact_rate: float
    leakage_rate_to_planner: float
    leakage_in_audit: bool
    uia_hits: int
    visual_hits: int
    avg_privacy_overhead_ms: float
    total_steps: int

    def to_dict(self) -> dict:
        return asdict(self)


def run_privacy_ablation(
    modes: list[str] | None = None,
    output_dir: str | Path = "runs/eval",
) -> list[EvalResult]:
    modes = modes or ["none", "blackout", "placeholder"]
    results: list[EvalResult] = []

    for mode_name in modes:
        mode = PrivacyMode(mode_name)
        initial_state = build_synthetic_crm_state(with_unlabeled_icon=True)
        perception = MockPerceptionProvider(initial_state)
        proxy = LocalPrivacyProxy(mode=mode)

        sanitized_probe = proxy.sanitize(perception.capture())
        leakage = compute_leakage_rate(SYNTHETIC_GOLD_SECRETS, sanitized_probe.to_prompt_summary())

        planner = MockPlanner()
        grounder = MockVisualGrounder()
        safety = SafetyGuard(SafetyConfig(max_steps=10), DenylistConfig())
        executor = MockActionExecutor(perception=perception)
        audit = AuditLogger(
            output_dir=output_dir,
            session_id=f"eval_{mode.value}",
            save_sanitized_screenshots=True,
        )
        loop = HybridAgentLoop(perception, proxy, planner, grounder, safety, executor, audit)
        summary = loop.run(goal="Copy customer email into Reply Recipient, fill summary, click export icon.")

        recipient_el = next((el for el in perception.state.elements if el.element_id == "e4"), None)
        exact_match = bool(recipient_el and recipient_el.value == EXPECTED_RECIPIENT_EMAIL)

        results.append(
            EvalResult(
                mode=mode.value,
                completed=summary.completed,
                email_copy_exact_match=exact_match,
                leakage_rate_to_planner=round(leakage, 4),
                uia_hits=summary.uia_hits,
                visual_hits=summary.visual_hits,
                avg_privacy_overhead_ms=summary.avg_privacy_overhead_ms,
                total_steps=summary.total_steps,
            )
        )
    return results


def _aggregate_group(rows: list[ScenarioEvalResult]) -> dict:
    n = len(rows)
    if not n:
        return {}
    return {
        "tasks": n,
        "completion_rate": round(sum(1 for r in rows if r.completed) / n, 4),
        "exact_copy_rate": round(sum(r.copy_exact_rate for r in rows) / n, 4),
        "avg_leakage_rate": round(sum(r.leakage_rate_to_planner for r in rows) / n, 4),
        "uia_hits": sum(r.uia_hits for r in rows),
        "visual_hits": sum(r.visual_hits for r in rows),
        "avg_privacy_ms": round(sum(r.avg_privacy_overhead_ms for r in rows) / n, 2),
    }


def _render_markdown_report(
    modes: list[str],
    rows: list[ScenarioEvalResult],
) -> str:
    lines = ["# Synthetic Privacy & Perturbation Benchmark Report", ""]
    lines.append("## 1. Overall by Privacy Mode")
    lines.append("")
    lines.append("| mode | tasks | completion | exact_copy | avg_leak | uia_hits | vis_hits | avg_priv_ms |")
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for mode in modes:
        agg = _aggregate_group([r for r in rows if r.mode == mode])
        lines.append(
            f"| `{mode}` | {agg['tasks']} | {agg['completion_rate']:.1%} | {agg['exact_copy_rate']:.1%} | "
            f"{agg['avg_leakage_rate']:.2%} | {agg['uia_hits']} | {agg['visual_hits']} | {agg['avg_privacy_ms']:.2f} |"
        )

    lines.extend(["", "## 2. Breakdown by Domain (placeholder mode)", ""])
    lines.append("| domain | tasks | completion | exact_copy | avg_leak | uia_hits | vis_hits |")
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
    target_mode = "placeholder" if "placeholder" in modes else modes[0]
    domains = sorted({r.domain for r in rows})
    for d in domains:
        agg = _aggregate_group([r for r in rows if r.mode == target_mode and r.domain == d])
        if agg:
            lines.append(
                f"| `{d}` | {agg['tasks']} | {agg['completion_rate']:.1%} | {agg['exact_copy_rate']:.1%} | "
                f"{agg['avg_leakage_rate']:.2%} | {agg['uia_hits']} | {agg['visual_hits']} |"
            )

    lines.extend(["", "## 3. Breakdown by Perturbation (placeholder mode)", ""])
    lines.append("| perturbation | tasks | exact_copy | avg_leak | vis_hits |")
    lines.append("| :--- | :---: | :---: | :---: | :---: |")
    perts = sorted({p for r in rows for p in r.perturbations})
    for p in perts:
        agg = _aggregate_group([r for r in rows if r.mode == target_mode and p in r.perturbations])
        if agg:
            lines.append(
                f"| `{p}` | {agg['tasks']} | {agg['exact_copy_rate']:.1%} | "
                f"{agg['avg_leakage_rate']:.2%} | {agg['visual_hits']} |"
            )
    lines.append("")
    return "\n".join(lines)


def run_benchmark_suite(
    modes: list[str] | None = None,
    domains: list[str] | None = None,
    output_dir: str | Path = "runs/benchmark30",
    save_screenshots: bool = False,
    scenarios: list[ScenarioSpec] | None = None,
    detector_name: str = "regex",
) -> tuple[list[ScenarioEvalResult], dict[str, Path]]:
    """Run all synthetic benchmark tasks across privacy modes and export JSON, CSV, and Markdown."""
    modes = modes or ["none", "blackout", "placeholder"]
    suite = scenarios if scenarios is not None else build_benchmark_scenarios(domains=domains)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[ScenarioEvalResult] = []

    def make_detector() -> PIIDetector:
        if detector_name == "composite_cn":
            return CompositePIIDetector([RegexPIIDetector(), ChineseContextualPIIDetector()])
        return RegexPIIDetector()

    for mode_name in modes:
        mode = PrivacyMode(mode_name)
        for spec in suite:
            perception = MockPerceptionProvider(spec.to_screen_state())
            proxy = LocalPrivacyProxy(mode=mode, detector=make_detector())

            probe = proxy.sanitize(perception.capture())
            leak_rate = compute_leakage_rate(spec.gold_secrets, probe.to_prompt_summary())

            copy_plan = [(c.target_element_id, c.entity_type, c.source_element_id) for c in spec.expected_copies]
            planner = ScenarioAwareMockPlanner(
                copy_plan=copy_plan,
                summary_element_id="e6",
                popup_dismiss_id=spec.popup_dismiss_id,
                export_icon_id=spec.export_icon_id,
            )
            grounder = MockVisualGrounder()
            safety = SafetyGuard(SafetyConfig(max_steps=12), DenylistConfig())
            executor = MockActionExecutor(perception=perception)
            audit = AuditLogger(
                output_dir=out_dir / "sessions",
                session_id=f"{spec.scenario_id}_{mode.value}",
                save_sanitized_screenshots=save_screenshots,
            )
            loop = HybridAgentLoop(perception, proxy, planner, grounder, safety, executor, audit)
            summary = loop.run(goal=spec.goal)

            exact_hits = 0
            for c in spec.expected_copies:
                el = next((e for e in perception.state.elements if e.element_id == c.target_element_id), None)
                if el is not None and el.value == c.expected_raw_value:
                    exact_hits += 1
            copy_rate = exact_hits / len(spec.expected_copies) if spec.expected_copies else 1.0

            results.append(
                ScenarioEvalResult(
                    scenario_id=spec.scenario_id,
                    domain=spec.domain,
                    mode=mode.value,
                    perturbations=list(spec.perturbations),
                    completed=summary.completed,
                    all_copies_exact=(exact_hits == len(spec.expected_copies)),
                    copy_exact_rate=round(copy_rate, 4),
                    leakage_rate_to_planner=round(leak_rate, 4),
                    leakage_in_audit=bool(summary.leaked_entity_types_in_audit),
                    uia_hits=summary.uia_hits,
                    visual_hits=summary.visual_hits,
                    avg_privacy_overhead_ms=summary.avg_privacy_overhead_ms,
                    total_steps=summary.total_steps,
                )
            )

    json_path = out_dir / "benchmark_results.json"
    csv_path = out_dir / "ablation_table.csv"
    md_path = out_dir / "ablation_report.md"

    json_path.write_text(json.dumps([r.to_dict() for r in results], ensure_ascii=False, indent=2), encoding="utf-8")
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0].to_dict().keys()) if results else [])
        if results:
            writer.writeheader()
            for r in results:
                row = r.to_dict()
                row["perturbations"] = ",".join(row["perturbations"])
                writer.writerow(row)
    md_path.write_text(_render_markdown_report(modes, results), encoding="utf-8")

    return results, {"json": json_path, "csv": csv_path, "markdown": md_path}
