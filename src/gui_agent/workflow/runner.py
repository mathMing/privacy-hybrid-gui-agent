"""Main closed-loop hybrid GUI agent orchestrator."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from gui_agent.action.base import ActionExecutor
from gui_agent.grounding.base import Planner, VisualGrounder
from gui_agent.perception.base import PerceptionProvider
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import ActionType, StepRecord, UIElement
from gui_agent.workflow.verifier import ActionVerifier


@dataclass
class RunSummary:
    goal: str
    completed: bool
    stopped_reason: str
    total_steps: int
    uia_hits: int
    visual_hits: int
    leaked_entity_types_to_planner: list[str] = field(default_factory=list)
    leaked_entity_types_in_audit: list[str] = field(default_factory=list)
    avg_privacy_overhead_ms: float = 0.0
    session_dir: str = ""
    summary_path: str = ""
    records: list[StepRecord] = field(default_factory=list)


class HybridAgentLoop:
    """Executes: PreCaptureGuard -> PrivacyProxy -> Planner -> VisualFallback -> SafetyGate -> Resolve -> Execute -> Audit."""

    def __init__(
        self,
        perception: PerceptionProvider,
        privacy: LocalPrivacyProxy,
        planner: Planner,
        grounder: VisualGrounder | None,
        safety: SafetyGuard,
        executor: ActionExecutor,
        audit: AuditLogger,
        verifier: ActionVerifier | None = None,
    ) -> None:
        self.perception = perception
        self.privacy = privacy
        self.planner = planner
        self.grounder = grounder
        self.safety = safety
        self.executor = executor
        self.audit = audit
        self.verifier = verifier

    def run(self, goal: str) -> RunSummary:
        self.safety.reset()
        history_summary: list[str] = []
        leaked_to_planner: set[str] = set()
        leaked_in_audit: set[str] = set()
        completed = False
        stopped_reason = "finished"

        for step_index in range(self.safety.cfg.max_steps + 1):
            # 0) Circuit breaker check
            cb = self.safety.check_circuit_breaker(step_index)
            if not cb.allowed:
                stopped_reason = cb.reason
                break

            # 1) Hard denylist check BEFORE taking screenshots
            win_title, proc_name = self.perception.get_active_window_meta()
            pre = self.safety.check_pre_capture(win_title, proc_name)
            if not pre.allowed:
                stopped_reason = pre.reason
                rec = StepRecord(
                    step_index=step_index,
                    timestamp=time.time(),
                    window_title=self.privacy.sanitize_text(win_title, "window", "title"),
                    privacy_mode=self.privacy.mode.value,
                    redacted_count=0,
                    planned_action_sanitized={"action_type": "abort", "reason": pre.reason},
                    risk_level=pre.risk_level.value,
                    approved=False,
                    execution_channel="blocked",
                    execution_success=False,
                    execution_message=pre.reason,
                    privacy_overhead_ms=0.0,
                    planner_latency_ms=0.0,
                    execution_latency_ms=0.0,
                    error=pre.reason,
                )
                self.audit.log_step(rec)
                break

            # 2) Capture raw screen & sanitize locally before any planner call
            raw_state = self.perception.capture()
            sanitized = self.privacy.sanitize(raw_state)

            # Audit whether any vaulted raw value would leak into the planner prompt summary
            leaked_to_planner.update(self.privacy.vault.contains_raw_value(sanitized.to_prompt_summary()))
            shot_path = self.audit.save_screenshot(step_index, sanitized.screenshot_png, label="sanitized")

            # 3) Plan strictly from sanitized screen state
            t_plan = time.perf_counter()
            action = self.planner.plan(goal, sanitized, history_summary)
            plan_ms = (time.perf_counter() - t_plan) * 1000.0

            # 4) Find UI element & trigger visual grounding fallback when unlabeled/missing
            target_el = self._find_element(raw_state.elements, action.target_element_id)
            if (
                action.action_type in {ActionType.CLICK, ActionType.DOUBLE_CLICK, ActionType.TYPE_TEXT}
                and self.grounder is not None
                and (target_el is None or (not target_el.automation_id and not target_el.name))
                and action.target_description
            ):
                cand = self.grounder.locate(action.target_description, sanitized)
                if cand is not None:
                    action.target_bbox = cand.bbox
                    action.target_point = cand.center()
                    action.metadata["visual_fallback"] = True
                    action.metadata["grounder_confidence"] = cand.confidence

            # 5) Safety & human-approval gate
            decision = self.safety.check_action(step_index, action, target_el)
            sanitized_action_dict = self.privacy.sanitize_for_audit(action)
            leaked_in_audit.update(self.privacy.vault.contains_raw_value(str(sanitized_action_dict)))

            if not decision.allowed:
                self.safety.record_outcome(False)
                rec = StepRecord(
                    step_index=step_index,
                    timestamp=time.time(),
                    window_title=sanitized.window_title,
                    privacy_mode=self.privacy.mode.value,
                    redacted_count=len(sanitized.redactions),
                    planned_action_sanitized=sanitized_action_dict,
                    risk_level=decision.risk_level.value,
                    approved=False,
                    execution_channel="blocked",
                    execution_success=False,
                    execution_message=decision.reason,
                    privacy_overhead_ms=sanitized.privacy_overhead_ms,
                    planner_latency_ms=plan_ms,
                    execution_latency_ms=0.0,
                    sanitized_screenshot_path=shot_path,
                    error=decision.reason,
                )
                self.audit.log_step(rec)
                stopped_reason = decision.reason
                break

            # 6) Resolve typed placeholders back into real values strictly inside local memory
            exec_action = self.privacy.resolve_action(action)
            exec_res = self.executor.execute(exec_action, target_element=target_el)
            verify_note = ""
            effective_ok = exec_res.success
            if self.verifier is not None and exec_res.success and action.action_type not in {ActionType.DONE, ActionType.WAIT, ActionType.ABORT}:
                after_state = self.perception.capture()
                v_res = self.verifier.verify(exec_action, raw_state, after_state)
                effective_ok = effective_ok and v_res.verified
                verify_note = f" | verify={v_res.reason}"
                if v_res.popup_detected:
                    verify_note += f" (popup={v_res.popup_dismiss_id})"
            self.safety.record_outcome(effective_ok)

            rec = StepRecord(
                step_index=step_index,
                timestamp=time.time(),
                window_title=sanitized.window_title,
                privacy_mode=self.privacy.mode.value,
                redacted_count=len(sanitized.redactions),
                planned_action_sanitized=sanitized_action_dict,
                risk_level=decision.risk_level.value,
                approved=True,
                execution_channel=exec_res.channel,
                execution_success=effective_ok,
                execution_message=exec_res.message + verify_note,
                privacy_overhead_ms=sanitized.privacy_overhead_ms,
                planner_latency_ms=plan_ms,
                execution_latency_ms=exec_res.latency_ms,
                sanitized_screenshot_path=shot_path,
                error=exec_res.error,
            )
            self.audit.log_step(rec)
            history_summary.append(
                f"step {step_index}: {action.action_type.value} target={action.target_element_id or action.target_description} "
                f"channel={exec_res.channel} ok={exec_res.success}"
            )

            if action.action_type == ActionType.DONE:
                completed = True
                stopped_reason = "done"
                break
            if action.action_type == ActionType.ABORT:
                stopped_reason = f"planner_abort:{action.reason}"
                break

        records = self.audit.records
        total = len(records)
        uia_hits = sum(1 for r in records if r.execution_channel == "uia")
        visual_hits = sum(1 for r in records if r.execution_channel == "visual")
        avg_priv = sum(r.privacy_overhead_ms for r in records) / total if total else 0.0
        summary_path: Path = self.audit.export_summary(
            {
                "goal": goal,
                "completed": completed,
                "stopped_reason": stopped_reason,
                "leaked_entity_types_to_planner": sorted(leaked_to_planner),
                "leaked_entity_types_in_audit": sorted(leaked_in_audit),
            }
        )
        return RunSummary(
            goal=goal,
            completed=completed,
            stopped_reason=stopped_reason,
            total_steps=total,
            uia_hits=uia_hits,
            visual_hits=visual_hits,
            leaked_entity_types_to_planner=sorted(leaked_to_planner),
            leaked_entity_types_in_audit=sorted(leaked_in_audit),
            avg_privacy_overhead_ms=round(avg_priv, 3),
            session_dir=str(self.audit.session_dir),
            summary_path=str(summary_path),
            records=records,
        )

    @staticmethod
    def _find_element(elements: list[UIElement], element_id: str | None) -> UIElement | None:
        if not element_id:
            return None
        for el in elements:
            if el.element_id == element_id:
                return el
        return None
