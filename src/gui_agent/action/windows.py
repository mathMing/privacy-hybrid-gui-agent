"""Windows native hybrid action executor (UIA handle first, pyautogui pixel fallback).

Requires optional extras: `pip install -e ".[windows]"`
"""

from __future__ import annotations

import time

from gui_agent.action.base import ActionExecutor
from gui_agent.schemas import Action, ActionType, ExecutionResult, UIElement


class WindowsActionExecutor(ActionExecutor):
    def __init__(
        self,
        dry_run: bool = True,
        uia_first: bool = True,
        enable_failsafe: bool = True,
        post_action_wait_sec: float = 0.35,
    ) -> None:
        self.dry_run = dry_run
        self.uia_first = uia_first
        self.enable_failsafe = enable_failsafe
        self.post_action_wait_sec = post_action_wait_sec

    def _require_pyautogui(self):
        try:
            import pyautogui  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "Windows execution requires optional dependencies. Install with: "
                "pip install -e '.[windows]'"
            ) from exc
        pyautogui.FAILSAFE = self.enable_failsafe
        return pyautogui

    def execute(self, action: Action, target_element: UIElement | None = None) -> ExecutionResult:
        t0 = time.perf_counter()
        if action.action_type in {ActionType.DONE, ActionType.WAIT, ActionType.ABORT}:
            return ExecutionResult(True, "noop", f"{action.action_type.value}: {action.reason}", 0.0)

        point = self._resolve_point(action, target_element)
        channel = "uia" if (self.uia_first and target_element and target_element.automation_id) else "visual"

        if self.dry_run:
            elapsed = (time.perf_counter() - t0) * 1000.0
            return ExecutionResult(
                True,
                "dry_run",
                f"[dry_run] would {action.action_type.value} via {channel} at {point}",
                elapsed,
                resolved_point=point,
            )

        # 1) Try native UIA Invoke/Value pattern first when available
        if self.uia_first and target_element and target_element.automation_id:
            ok, msg = self._try_uia_action(action, target_element)
            if ok:
                time.sleep(self.post_action_wait_sec)
                return ExecutionResult(True, "uia", msg, (time.perf_counter() - t0) * 1000.0, resolved_point=point)

        # 2) Fallback to coordinate-based execution via pyautogui
        pyautogui = self._require_pyautogui()
        try:
            if action.action_type == ActionType.CLICK and point:
                pyautogui.click(point[0], point[1])
            elif action.action_type == ActionType.DOUBLE_CLICK and point:
                pyautogui.doubleClick(point[0], point[1])
            elif action.action_type == ActionType.TYPE_TEXT:
                if point:
                    pyautogui.click(point[0], point[1])
                pyautogui.write(action.text, interval=0.02)
            elif action.action_type == ActionType.HOTKEY and action.keys:
                pyautogui.hotkey(*action.keys)
            elif action.action_type == ActionType.SCROLL:
                pyautogui.scroll(action.scroll_delta)
            else:
                return ExecutionResult(
                    False,
                    "blocked",
                    f"unsupported_or_missing_point:{action.action_type.value}",
                    (time.perf_counter() - t0) * 1000.0,
                    error="missing_point",
                )
            time.sleep(self.post_action_wait_sec)
            return ExecutionResult(
                True,
                "visual",
                f"{action.action_type.value} at {point}",
                (time.perf_counter() - t0) * 1000.0,
                resolved_point=point,
            )
        except Exception as exc:
            return ExecutionResult(
                False,
                "visual",
                f"execution_failed: {exc}",
                (time.perf_counter() - t0) * 1000.0,
                resolved_point=point,
                error=str(exc),
            )

    def _resolve_point(self, action: Action, el: UIElement | None) -> tuple[int, int] | None:
        if action.target_point:
            return action.target_point
        if action.target_bbox:
            l, t, r, b = action.target_bbox
            return ((l + r) // 2, (t + b) // 2)
        if el:
            return el.center()
        return None

    def _try_uia_action(self, action: Action, el: UIElement) -> tuple[bool, str]:
        try:
            import uiautomation as auto  # type: ignore

            win = auto.GetForegroundControl()
            if win is None:
                return (False, "no_foreground_window")
            ctrl = win.Control(searchDepth=10, AutomationId=el.automation_id)
            if not ctrl.Exists(0.3, 0.05):
                return (False, f"uia_not_found:{el.automation_id}")
            if action.action_type == ActionType.CLICK:
                try:
                    ctrl.GetInvokePattern().Invoke()
                except Exception:
                    ctrl.Click(simulateMove=False)
                return (True, f"uia_click:{el.automation_id}")
            if action.action_type == ActionType.TYPE_TEXT:
                try:
                    ctrl.GetValuePattern().SetValue(action.text)
                    return (True, f"uia_set_value:{el.automation_id}")
                except Exception:
                    ctrl.Click(simulateMove=False)
                    ctrl.SendKeys(action.text)
                    return (True, f"uia_send_keys:{el.automation_id}")
        except Exception as exc:
            return (False, f"uia_error:{exc}")
        return (False, "uia_unsupported_action")
