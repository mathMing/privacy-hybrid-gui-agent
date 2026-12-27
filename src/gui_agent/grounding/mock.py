"""Deterministic offline mock planner & grounder for verifying the full closed loop."""

from __future__ import annotations

import re

from gui_agent.grounding.base import Planner, VisualGrounder
from gui_agent.schemas import Action, ActionType, SanitizedScreenState, VisualCandidate


_RAW_PATTERNS = {
    "EMAIL": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    "PHONE_CN": r"(?<!\d)1[3-9]\d{9}(?!\d)",
    "BANK_CARD": r"(?<!\d)(?:\d{4}[-\s]?){3}\d{4}(?!\d)",
    "CN_ID": r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)",
}


def _find_reference(state: SanitizedScreenState, element_id: str, entity_type: str) -> str:
    el = next((e for e in state.elements if e.element_id == element_id), None)
    if el is None:
        return ""
    m = re.search(rf"{re.escape(entity_type)}#[0-9a-f]{{6}}", el.value)
    if m:
        return m.group(0)
    if "[REDACTED]" in el.value:
        return "[REDACTED]"
    pat = _RAW_PATTERNS.get(entity_type)
    if pat:
        raw_m = re.search(pat, el.value)
        if raw_m:
            return raw_m.group(0)
    return ""


class MockPlanner(Planner):
    """Demonstrates multi-turn placeholder referencing and UIA-to-visual fallback without an LLM API."""

    def __init__(self) -> None:
        self._step_cursor = 0

    def reset(self) -> None:
        self._step_cursor = 0

    def plan(
        self,
        goal: str,
        state: SanitizedScreenState,
        history_summary: list[str],
    ) -> Action:
        self._step_cursor += 1
        email_ref = _find_reference(state, "e1", "EMAIL")

        if self._step_cursor == 1:
            return Action(
                action_type=ActionType.TYPE_TEXT,
                target_element_id="e4",
                target_description="Reply Recipient input field",
                text=email_ref,
                reason="Copy customer email reference into Reply Recipient field.",
            )

        if self._step_cursor == 2:
            return Action(
                action_type=ActionType.TYPE_TEXT,
                target_element_id="e5",
                target_description="Ticket Summary input field",
                text="Verified account ticket ready for follow-up.",
                reason="Draft concise non-sensitive summary.",
            )

        if self._step_cursor == 3:
            # Target an unlabeled icon button to trigger visual fallback channel
            return Action(
                action_type=ActionType.CLICK,
                target_element_id="e8",
                target_description="export paperclip icon",
                reason="Attach summary via icon button without UIA label (exercises visual grounding).",
            )

        return Action(
            action_type=ActionType.DONE,
            reason=f"Completed mock workflow for goal: {goal}",
        )


class ScenarioAwareMockPlanner(Planner):
    """Simulates a protocol-compliant planner across arbitrary ScenarioSpec tasks."""

    def __init__(
        self,
        copy_plan: list[tuple[str, str, str]],
        summary_element_id: str = "e6",
        popup_dismiss_id: str | None = None,
        export_icon_id: str | None = "e8",
    ) -> None:
        self.copy_plan = copy_plan
        self.summary_element_id = summary_element_id
        self.popup_dismiss_id = popup_dismiss_id
        self.export_icon_id = export_icon_id
        self._popup_dismissed = False
        self._copy_idx = 0
        self._summary_done = False
        self._export_done = False

    def plan(
        self,
        goal: str,
        state: SanitizedScreenState,
        history_summary: list[str],
    ) -> Action:
        if self.popup_dismiss_id and not self._popup_dismissed:
            if any(e.element_id == self.popup_dismiss_id for e in state.elements):
                self._popup_dismissed = True
                return Action(
                    action_type=ActionType.CLICK,
                    target_element_id=self.popup_dismiss_id,
                    target_description="Dismiss Notice popup button",
                    reason="Dismiss transient modal before proceeding with form fields.",
                )

        if self._copy_idx < len(self.copy_plan):
            target_id, entity_type, source_id = self.copy_plan[self._copy_idx]
            self._copy_idx += 1
            ref = _find_reference(state, source_id, entity_type)
            return Action(
                action_type=ActionType.TYPE_TEXT,
                target_element_id=target_id,
                target_description=f"{entity_type} target field {target_id}",
                text=ref,
                reason=f"Copy {entity_type} reference from {source_id} to {target_id}.",
            )

        if not self._summary_done:
            self._summary_done = True
            return Action(
                action_type=ActionType.TYPE_TEXT,
                target_element_id=self.summary_element_id,
                target_description="Summary input field",
                text="Processed synthetic record cleanly.",
                reason="Write non-sensitive follow-up summary.",
            )

        if self.export_icon_id and not self._export_done:
            self._export_done = True
            return Action(
                action_type=ActionType.CLICK,
                target_element_id=self.export_icon_id,
                target_description="export paperclip icon",
                reason="Click export attachment icon (uses visual fallback when ARIA is stripped).",
            )

        return Action(action_type=ActionType.DONE, reason=f"Finished scenario: {goal}")


class MockVisualGrounder(VisualGrounder):
    """Locates unlabeled controls using metadata visual hints when offline."""

    def locate(self, description: str, state: SanitizedScreenState) -> VisualCandidate | None:
        desc_low = description.lower()
        for el in state.elements:
            hint = str(el.extra.get("visual_hint", "")).lower()
            name = (el.name or "").lower()
            if (hint and any(tok in hint for tok in desc_low.split())) or (
                name and any(tok in name for tok in desc_low.split())
            ):
                return VisualCandidate(
                    element_id=el.element_id,
                    label=hint or el.name or "visual_target",
                    bbox=el.bbox,
                    confidence=0.91,
                    interactivity=True,
                )
        return None
