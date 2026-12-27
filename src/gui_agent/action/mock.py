"""Dry-run safe mock executor that records actions without touching real mouse/keyboard."""

from __future__ import annotations

import time

from gui_agent.action.base import ActionExecutor
from gui_agent.perception.mock import MockPerceptionProvider
from gui_agent.schemas import Action, ActionType, ExecutionResult, UIElement


class MockActionExecutor(ActionExecutor):
    def __init__(self, perception: MockPerceptionProvider | None = None) -> None:
        self.perception = perception
        self.history: list[tuple[Action, ExecutionResult]] = []

    def execute(self, action: Action, target_element: UIElement | None = None) -> ExecutionResult:
        t0 = time.perf_counter()
        if action.action_type in {ActionType.DONE, ActionType.WAIT, ActionType.ABORT}:
            res = ExecutionResult(True, "noop", f"{action.action_type.value}: {action.reason}", 0.0)
            self.history.append((action, res))
            return res

        # Simulate hybrid channel routing: UIA when element has name/automation_id, else visual fallback
        if target_element and (target_element.automation_id or target_element.name):
            channel = "uia"
            pt = target_element.center()
        elif action.target_point or action.target_bbox:
            channel = "visual"
            if action.target_point:
                pt = action.target_point
            else:
                l, t, r, b = action.target_bbox  # type: ignore[misc]
                pt = ((l + r) // 2, (t + b) // 2)
        else:
            res = ExecutionResult(False, "blocked", "no_target_element_or_coordinates", 0.0, error="missing_target")
            self.history.append((action, res))
            return res

        if action.action_type == ActionType.TYPE_TEXT and self.perception and target_element:
            self.perception.apply_mock_type(target_element.element_id, action.text)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        msg = f"[dry_run] {action.action_type.value} via {channel} at {pt}"
        res = ExecutionResult(True, channel, msg, elapsed_ms, resolved_point=pt)
        self.history.append((action, res))
        return res
