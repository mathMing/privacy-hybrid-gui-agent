from __future__ import annotations

from gui_agent.config import DenylistConfig, SafetyConfig
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import Action, ActionType, RiskLevel, UIElement


def _make_guard(approval_cb=None, max_steps=5, max_failures=2) -> SafetyGuard:
    denylist = DenylistConfig(
        blocked_window_keywords=["1Password", "网银"],
        blocked_processes=["keepass.exe"],
        high_risk_keywords=["delete", "删除", "pay"],
        medium_risk_keywords=["submit", "保存"],
    )
    cfg = SafetyConfig(
        max_steps=max_steps,
        max_runtime_sec=60.0,
        max_consecutive_failures=max_failures,
        require_human_approval_for_risk="high",
    )
    return SafetyGuard(cfg, denylist, approval_cb=approval_cb)


def test_denylist_blocks_window_and_process() -> None:
    g = _make_guard()
    assert not g.check_pre_capture("My Vault - 1Password", "chrome.exe").allowed
    assert not g.check_pre_capture("工商网银转账", "msedge.exe").allowed
    assert not g.check_pre_capture("Notes", "KeePass.exe").allowed
    assert g.check_pre_capture("DemoCRM Console", "democrm.exe").allowed


def test_high_risk_action_requires_approval() -> None:
    danger_el = UIElement("e9", "Button", "Delete Ticket", (0, 0, 10, 10))
    act = Action(ActionType.CLICK, target_element_id="e9", target_description="Delete Ticket")

    assert not _make_guard(approval_cb=None).check_action(0, act, danger_el).allowed
    assert not _make_guard(approval_cb=lambda a, r, m: False).check_action(0, act, danger_el).allowed
    ok = _make_guard(approval_cb=lambda a, r, m: True).check_action(0, act, danger_el)
    assert ok.allowed and ok.risk_level == RiskLevel.HIGH


def test_circuit_breaker_trips_on_steps_and_failures() -> None:
    g = _make_guard(max_steps=2, max_failures=2)
    assert g.check_circuit_breaker(0).allowed
    assert not g.check_circuit_breaker(2).allowed

    g.record_outcome(False)
    assert g.check_circuit_breaker(0).allowed
    g.record_outcome(False)
    assert not g.check_circuit_breaker(0).allowed
