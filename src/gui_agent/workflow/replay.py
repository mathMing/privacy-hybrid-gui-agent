"""Parameterized replay engine for distilled hybrid UIA + visual fallback workflows."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from gui_agent.action.base import ActionExecutor
from gui_agent.grounding.base import VisualGrounder
from gui_agent.perception.base import PerceptionProvider
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import Action, StepRecord, UIElement, WorkflowSpec, WorkflowStep


_SLOT_RE = re.compile(r"\{\{([a-zA-Z0-9_]+)\}\}")


def render_template(template: str, params: dict[str, str]) -> str:
    if not template:
        return ""
    return _SLOT_RE.sub(lambda m: params.get(m.group(1), m.group(0)), template)


@dataclass
class ReplaySummary:
    workflow_name: str
    completed: bool
    stopped_reason: str
    total_steps: int
    uia_hits: int
    visual_hits: int
    coord_fallback_hits: int
    leaked_in_audit: list[str] = field(default_factory=list)


class WorkflowReplayer:
    """Executes a distilled PII-free WorkflowSpec with UIA -> visual -> normalized-point fallback."""

    def __init__(
        self,
        perception: PerceptionProvider,
        privacy: LocalPrivacyProxy,
        grounder: VisualGrounder | None,
        safety: SafetyGuard,
        executor: ActionExecutor,
        audit: AuditLogger,
    ) -> None:
        self.perception = perception
        self.privacy = privacy
        self.grounder = grounder
        self.safety = safety
        self.executor = executor
        self.audit = audit

    def replay(self, spec: WorkflowSpec, params: dict[str, str] | None = None) -> ReplaySummary:
        self.safety.reset()
        values = params or {}
        uia_hits = 0
        visual_hits = 0
        coord_hits = 0
        leaked_audit: set[str] = set()
        stopped_reason = "completed"
        completed = True

        # Pre-seed vault with runtime parameter values so audit sanitization catches any leak
        for slot, raw in values.items():
            entity_type = slot.rsplit("_", 1)[0].upper() if "_" in slot else "PARAM"
            if raw:
                self.privacy.vault.tokenize(entity_type, raw)

        for idx, step in enumerate(spec.steps):
            win_title, proc_name = self.perception.get_active_window_meta()
            pre = self.safety.check_pre_capture(win_title, proc_name)
            if not pre.allowed:
                completed = False
                stopped_reason = pre.reason
                break

            raw_state = self.perception.capture()
            sanitized = self.privacy.sanitize(raw_state)

            target_el = self._match_uia(step, raw_state.elements)
            filled_text = render_template(step.text_template, values)
            action = Action(
                action_type=step.action_type,
                target_element_id=target_el.element_id if target_el else None,
                target_description=step.visual_description,
                text=filled_text,
                keys=list(step.keys),
                reason=f"replay:{spec.name}:step_{step.step_id}",
            )

            channel_hint = "uia"
            if target_el is None or (not target_el.automation_id and not target_el.name):
                if self.grounder is not None and step.visual_description:
                    cand = self.grounder.locate(step.visual_description, sanitized)
                    if cand is not None:
                        action.target_bbox = cand.bbox
                        action.target_point = cand.center()
                        action.metadata["visual_fallback"] = True
                        channel_hint = "visual"
                if action.target_point is None and step.fallback_point_norm is not None:
                    nx, ny = step.fallback_point_norm
                    action.target_point = (int(nx * raw_state.width), int(ny * raw_state.height))
                    action.metadata["coord_fallback"] = True
                    channel_hint = "coord_fallback"

            decision = self.safety.check_action(idx, action, target_el)
            sanitized_dict = self.privacy.sanitize_for_audit(action)
            leaked_audit.update(self.privacy.vault.contains_raw_value(str(sanitized_dict)))

            if not decision.allowed:
                completed = False
                stopped_reason = decision.reason
                break

            res = self.executor.execute(action, target_element=target_el)
            self.safety.record_outcome(res.success)
            if channel_hint == "coord_fallback":
                coord_hits += 1
            elif res.channel == "visual":
                visual_hits += 1
            elif res.channel == "uia":
                uia_hits += 1

            self.audit.log_step(
                StepRecord(
                    step_index=idx,
                    timestamp=time.time(),
                    window_title=sanitized.window_title,
                    privacy_mode=self.privacy.mode.value,
                    redacted_count=len(sanitized.redactions),
                    planned_action_sanitized=sanitized_dict,
                    risk_level=decision.risk_level.value,
                    approved=True,
                    execution_channel=channel_hint if channel_hint == "coord_fallback" else res.channel,
                    execution_success=res.success,
                    execution_message=res.message,
                    privacy_overhead_ms=sanitized.privacy_overhead_ms,
                    planner_latency_ms=0.0,
                    execution_latency_ms=res.latency_ms,
                    error=res.error,
                )
            )

        return ReplaySummary(
            workflow_name=spec.name,
            completed=completed,
            stopped_reason=stopped_reason,
            total_steps=len(self.audit.records),
            uia_hits=uia_hits,
            visual_hits=visual_hits,
            coord_fallback_hits=coord_hits,
            leaked_in_audit=sorted(leaked_audit),
        )

    @staticmethod
    def _match_uia(step: WorkflowStep, elements: list[UIElement]) -> UIElement | None:
        aid = step.uia_selector.get("automation_id")
        if aid:
            for el in elements:
                if el.automation_id == aid:
                    return el
        name = step.uia_selector.get("name")
        ctype = step.uia_selector.get("control_type")
        if name:
            for el in elements:
                if el.name == name and (not ctype or el.control_type == ctype):
                    return el
        return None
