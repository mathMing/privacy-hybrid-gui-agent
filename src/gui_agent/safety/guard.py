"""SafetyGuard: blocks sensitive windows, enforces approval gates, and trips circuit breakers."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

from gui_agent.config import DenylistConfig, SafetyConfig
from gui_agent.schemas import Action, ActionType, RiskLevel, UIElement


ApprovalCallback = Callable[[Action, RiskLevel, str], bool]


@dataclass
class SafetyDecision:
    allowed: bool
    risk_level: RiskLevel
    reason: str


class SafetyGuard:
    """Deterministic runtime safety layer surrounding every capture and execution step."""

    def __init__(
        self,
        safety_cfg: SafetyConfig,
        denylist: DenylistConfig,
        approval_cb: ApprovalCallback | None = None,
    ) -> None:
        self.cfg = safety_cfg
        self.denylist = denylist
        self.approval_cb = approval_cb
        self._start_time = time.monotonic()
        self._consecutive_failures = 0

    def reset(self) -> None:
        self._start_time = time.monotonic()
        self._consecutive_failures = 0

    def record_outcome(self, success: bool) -> None:
        if success:
            self._consecutive_failures = 0
        else:
            self._consecutive_failures += 1

    def check_pre_capture(self, window_title: str, process_name: str = "") -> SafetyDecision:
        title_low = (window_title or "").lower()
        proc_low = (process_name or "").lower()
        for kw in self.denylist.blocked_window_keywords:
            if kw.lower() in title_low:
                return SafetyDecision(False, RiskLevel.HIGH, f"blocked_window_keyword:{kw}")
        for proc in self.denylist.blocked_processes:
            if proc and proc == proc_low:
                return SafetyDecision(False, RiskLevel.HIGH, f"blocked_process:{proc}")
        return SafetyDecision(True, RiskLevel.LOW, "capture_allowed")

    def check_circuit_breaker(self, step_index: int) -> SafetyDecision:
        if step_index >= self.cfg.max_steps:
            return SafetyDecision(False, RiskLevel.HIGH, f"max_steps_exceeded:{self.cfg.max_steps}")
        elapsed = time.monotonic() - self._start_time
        if elapsed > self.cfg.max_runtime_sec:
            return SafetyDecision(False, RiskLevel.HIGH, f"max_runtime_exceeded:{elapsed:.1f}s")
        if self._consecutive_failures >= self.cfg.max_consecutive_failures:
            return SafetyDecision(
                False,
                RiskLevel.HIGH,
                f"max_consecutive_failures:{self._consecutive_failures}",
            )
        return SafetyDecision(True, RiskLevel.LOW, "ok")

    def assess_risk(self, action: Action, target_element: UIElement | None = None) -> RiskLevel:
        if action.action_type in {ActionType.WAIT, ActionType.DONE, ActionType.ABORT, ActionType.SCROLL}:
            return RiskLevel.LOW

        haystack_parts = [action.target_description, action.reason]
        if target_element is not None:
            haystack_parts.extend([target_element.name, target_element.automation_id])
        haystack = " ".join(haystack_parts).lower()

        for kw in self.denylist.high_risk_keywords:
            if kw.lower() in haystack:
                return RiskLevel.HIGH
        if action.action_type == ActionType.HOTKEY and {"ctrl", "alt", "del"}.issubset(
            {k.lower() for k in action.keys}
        ):
            return RiskLevel.HIGH
        for kw in self.denylist.medium_risk_keywords:
            if kw.lower() in haystack:
                return RiskLevel.MEDIUM
        return RiskLevel.LOW

    def check_action(
        self,
        step_index: int,
        action: Action,
        target_element: UIElement | None = None,
    ) -> SafetyDecision:
        cb = self.check_circuit_breaker(step_index)
        if not cb.allowed:
            return cb

        risk = self.assess_risk(action, target_element)
        threshold = self.cfg.require_human_approval_for_risk.lower()
        needs_approval = (
            (threshold == "high" and risk == RiskLevel.HIGH)
            or (threshold == "medium" and risk in {RiskLevel.MEDIUM, RiskLevel.HIGH})
        )
        if not needs_approval:
            return SafetyDecision(True, risk, "auto_approved")

        if self.approval_cb is None:
            return SafetyDecision(False, risk, f"approval_required_but_no_callback:{risk.value}")

        approved = bool(self.approval_cb(action, risk, f"risk={risk.value} target={action.target_description}"))
        if approved:
            return SafetyDecision(True, risk, "human_approved")
        return SafetyDecision(False, risk, "human_denied")
