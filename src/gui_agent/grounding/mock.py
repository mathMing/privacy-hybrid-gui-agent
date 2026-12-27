"""Deterministic offline mock planner & grounder for verifying the full closed loop."""

from __future__ import annotations

import re

from gui_agent.grounding.base import Planner, VisualGrounder
from gui_agent.schemas import Action, ActionType, SanitizedScreenState, VisualCandidate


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
        # Extract the email token visible in the sanitized screen (works cleanly in placeholder mode!)
        email_token = None
        for el in state.elements:
            m = re.search(r"EMAIL#[0-9a-f]{6}", el.value)
            if m:
                email_token = m.group(0)
                break
            if "[REDACTED]" in el.value and "Email" in el.value:
                email_token = "[REDACTED]"

        if self._step_cursor == 1:
            if email_token is None:
                # In `none` mode, raw email leaks through; locate raw email to show contrast in eval!
                raw_m = None
                for el in state.elements:
                    raw_m = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", el.value)
                    if raw_m:
                        break
                text_to_type = raw_m.group(0) if raw_m else ""
            else:
                text_to_type = email_token
            return Action(
                action_type=ActionType.TYPE_TEXT,
                target_element_id="e4",
                target_description="Reply Recipient input field",
                text=text_to_type,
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
