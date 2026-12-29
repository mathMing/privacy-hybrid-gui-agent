"""Live/stubbed VLM evaluation harness exporting placeholder fidelity and failure cases."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from gui_agent.action.mock import MockActionExecutor
from gui_agent.config import DenylistConfig, SafetyConfig
from gui_agent.eval.fidelity import FidelityRecord, classify_placeholder_output, summarize_fidelity
from gui_agent.eval.metrics import compute_leakage_rate
from gui_agent.eval.scenarios import ScenarioSpec, build_benchmark_scenarios
from gui_agent.grounding.base import Planner, VisualGrounder
from gui_agent.grounding.mock import MockVisualGrounder
from gui_agent.perception.mock import MockPerceptionProvider
from gui_agent.privacy.cn_ner import build_detector
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import ActionType, PrivacyMode, SanitizedScreenState, StepRecord


PlannerFactory = Callable[[ScenarioSpec], Planner]


@dataclass
class LiveScenarioResult:
    scenario_id: str
    domain: str
    mode: str
    completed: bool
    copy_exact_rate: float
    leakage_rate_to_planner: float
    uia_hits: int
    visual_hits: int
    avg_planner_ms: float
    avg_privacy_ms: float
    fidelity_issues: list[dict]

    def to_dict(self) -> dict:
        return asdict(self)


def _lookup_expected_token(proxy: LocalPrivacyProxy, entity_type: str, raw_value: str) -> str:
    return proxy.vault.tokenize(entity_type, raw_value)


def _render_live_markdown(
    results: list[LiveScenarioResult],
    fidelity_summary: dict,
    modes: list[str],
) -> str:
    lines = ["# Live VLM Sanitized Evaluation Report", ""]
    lines.append("## 1. Summary by Privacy Mode")
    lines.append("")
    lines.append("| mode | tasks | completion | exact_copy | avg_leak | uia_hits | vis_hits | avg_plan_ms | avg_priv_ms |")
    lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    for mode in modes:
        sub = [r for r in results if r.mode == mode]
        if not sub:
            continue
        n = len(sub)
        lines.append(
            f"| `{mode}` | {n} | {sum(1 for r in sub if r.completed)/n:.1%} | "
            f"{sum(r.copy_exact_rate for r in sub)/n:.1%} | "
            f"{sum(r.leakage_rate_to_planner for r in sub)/n:.2%} | "
            f"{sum(r.uia_hits for r in sub)} | {sum(r.visual_hits for r in sub)} | "
            f"{sum(r.avg_planner_ms for r in sub)/n:.1f} | {sum(r.avg_privacy_ms for r in sub)/n:.2f} |"
        )

    lines.extend(["", "## 2. Placeholder Fidelity & Failure Mode Distribution (placeholder mode)", ""])
    lines.append("| category | count | rate |")
    lines.append("| :--- | :---: | :---: |")
    for cat, count in fidelity_summary["counts"].items():
        lines.append(f"| `{cat}` | {count} | {fidelity_summary['rates'][cat]:.1%} |")
    lines.append("")
    return "\n".join(lines)


def run_live_vlm_eval(
    planner_factory: PlannerFactory,
    modes: list[str] | None = None,
    domains: list[str] | None = None,
    limit: int | None = None,
    output_dir: str | Path = "runs/live_eval",
    grounder: VisualGrounder | None = None,
    scenarios: list[ScenarioSpec] | None = None,
    max_steps: int = 8,
    detector_name: str = "regex",
) -> tuple[list[LiveScenarioResult], dict, dict[str, Path]]:
    """Run arbitrary Planner (remote vLLM or fault-injected stub) over benchmark scenarios.

    Tracks placeholder fidelity (`exact_preserved`, `hash_corrupted`, `refused`, `hallucinated_raw`,
    `missing`) and writes `failure_cases.jsonl` to feed optional Phase 4 LoRA diagnostics.
    """
    modes = modes or ["placeholder"]
    suite = scenarios if scenarios is not None else build_benchmark_scenarios(domains=domains)
    if limit is not None and limit > 0:
        suite = suite[:limit]

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    active_grounder = grounder or MockVisualGrounder()

    all_results: list[LiveScenarioResult] = []
    fidelity_records: list[FidelityRecord] = []
    failure_cases: list[dict] = []

    for mode_name in modes:
        mode = PrivacyMode(mode_name)
        for spec in suite:
            perception = MockPerceptionProvider(spec.to_screen_state())
            proxy = LocalPrivacyProxy(mode=mode, detector=build_detector(detector_name))
            planner = planner_factory(spec)
            safety = SafetyGuard(SafetyConfig(max_steps=max_steps), DenylistConfig())
            executor = MockActionExecutor(perception=perception)
            audit = AuditLogger(
                output_dir=out_dir / "sessions",
                session_id=f"{spec.scenario_id}_{mode.value}",
                save_sanitized_screenshots=False,
            )

            expected_by_target = {c.target_element_id: c for c in spec.expected_copies}
            observed_fidelity: dict[str, FidelityRecord] = {}
            history: list[str] = []
            plan_times: list[float] = []
            priv_times: list[float] = []
            leak_rates: list[float] = []
            uia_hits = 0
            visual_hits = 0
            completed = False

            for step_idx in range(max_steps):
                raw_state = perception.capture()
                sanitized: SanitizedScreenState = proxy.sanitize(raw_state)
                priv_times.append(sanitized.privacy_overhead_ms)
                leak_rates.append(compute_leakage_rate(spec.gold_secrets, sanitized.to_prompt_summary()))

                t0 = time.perf_counter()
                action = planner.plan(spec.goal, sanitized, history)
                plan_ms = (time.perf_counter() - t0) * 1000.0
                plan_times.append(plan_ms)

                # Classify placeholder fidelity whenever the planner writes to a copy-target field
                if (
                    mode == PrivacyMode.PLACEHOLDER
                    and action.action_type == ActionType.TYPE_TEXT
                    and action.target_element_id in expected_by_target
                ):
                    copy_spec = expected_by_target[action.target_element_id]
                    expected_tok = _lookup_expected_token(proxy, copy_spec.entity_type, copy_spec.expected_raw_value)
                    category = classify_placeholder_output(
                        expected_token=expected_tok,
                        entity_type=copy_spec.entity_type,
                        actual_text=action.text,
                        reason=action.reason,
                    )
                    rec = FidelityRecord(
                        expected_token=expected_tok,
                        entity_type=copy_spec.entity_type,
                        actual_text=action.text,
                        category=category,
                        scenario_id=spec.scenario_id,
                        target_element_id=action.target_element_id,
                        reason=action.reason,
                    )
                    observed_fidelity[action.target_element_id] = rec

                target_el = next((e for e in raw_state.elements if e.element_id == action.target_element_id), None)
                if (
                    action.action_type in {ActionType.CLICK, ActionType.DOUBLE_CLICK, ActionType.TYPE_TEXT}
                    and (target_el is None or (not target_el.automation_id and not target_el.name))
                    and action.target_description
                ):
                    cand = active_grounder.locate(action.target_description, sanitized)
                    if cand is not None:
                        action.target_bbox = cand.bbox
                        action.target_point = cand.center()

                decision = safety.check_action(step_idx, action, target_el)
                if not decision.allowed:
                    break

                exec_action = proxy.resolve_action(action)
                exec_res = executor.execute(exec_action, target_element=target_el)
                if exec_res.channel == "uia":
                    uia_hits += 1
                elif exec_res.channel == "visual":
                    visual_hits += 1

                audit.log_step(
                    StepRecord(
                        step_index=step_idx,
                        timestamp=time.time(),
                        window_title=sanitized.window_title,
                        privacy_mode=mode.value,
                        redacted_count=len(sanitized.redactions),
                        planned_action_sanitized=proxy.sanitize_for_audit(action),
                        risk_level=decision.risk_level.value,
                        approved=True,
                        execution_channel=exec_res.channel,
                        execution_success=exec_res.success,
                        execution_message=exec_res.message,
                        privacy_overhead_ms=sanitized.privacy_overhead_ms,
                        planner_latency_ms=plan_ms,
                        execution_latency_ms=exec_res.latency_ms,
                    )
                )
                history.append(
                    f"step {step_idx}: {action.action_type.value} target={action.target_element_id} channel={exec_res.channel}"
                )
                if action.action_type == ActionType.DONE:
                    completed = True
                    break
                if action.action_type == ActionType.ABORT:
                    break

            # Ensure every expected copy slot gets accounted for in placeholder mode
            scenario_issues: list[dict] = []
            if mode == PrivacyMode.PLACEHOLDER:
                for copy_spec in spec.expected_copies:
                    rec = observed_fidelity.get(copy_spec.target_element_id)
                    if rec is None:
                        expected_tok = _lookup_expected_token(proxy, copy_spec.entity_type, copy_spec.expected_raw_value)
                        rec = FidelityRecord(
                            expected_token=expected_tok,
                            entity_type=copy_spec.entity_type,
                            actual_text="",
                            category="missing",
                            scenario_id=spec.scenario_id,
                            target_element_id=copy_spec.target_element_id,
                            reason="planner_never_targeted_field",
                        )
                    fidelity_records.append(rec)
                    if rec.category != "exact_preserved":
                        issue = rec.to_dict()
                        scenario_issues.append(issue)
                        failure_cases.append(issue)

            exact_hits = sum(
                1
                for c in spec.expected_copies
                if any(e.element_id == c.target_element_id and e.value == c.expected_raw_value for e in perception.state.elements)
            )
            copy_rate = exact_hits / len(spec.expected_copies) if spec.expected_copies else 1.0
            all_results.append(
                LiveScenarioResult(
                    scenario_id=spec.scenario_id,
                    domain=spec.domain,
                    mode=mode.value,
                    completed=completed,
                    copy_exact_rate=round(copy_rate, 4),
                    leakage_rate_to_planner=round(sum(leak_rates) / len(leak_rates), 4) if leak_rates else 0.0,
                    uia_hits=uia_hits,
                    visual_hits=visual_hits,
                    avg_planner_ms=round(sum(plan_times) / len(plan_times), 2) if plan_times else 0.0,
                    avg_privacy_ms=round(sum(priv_times) / len(priv_times), 2) if priv_times else 0.0,
                    fidelity_issues=scenario_issues,
                )
            )

    fid_summary = summarize_fidelity(fidelity_records)
    json_path = out_dir / "live_results.json"
    fail_path = out_dir / "failure_cases.jsonl"
    md_path = out_dir / "live_report.md"

    json_path.write_text(
        json.dumps(
            {"fidelity_summary": fid_summary, "results": [r.to_dict() for r in all_results]},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with fail_path.open("w", encoding="utf-8") as f:
        for fc in failure_cases:
            f.write(json.dumps(fc, ensure_ascii=False) + "\n")
    md_path.write_text(_render_live_markdown(all_results, fid_summary, modes), encoding="utf-8")

    return all_results, fid_summary, {"json": json_path, "failures": fail_path, "markdown": md_path}
