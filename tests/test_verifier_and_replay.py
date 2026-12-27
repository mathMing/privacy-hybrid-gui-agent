from __future__ import annotations

from pathlib import Path

from gui_agent.action.mock import MockActionExecutor
from gui_agent.config import DenylistConfig, SafetyConfig
from gui_agent.eval.scenarios import build_benchmark_scenarios
from gui_agent.grounding.mock import MockPlanner, MockVisualGrounder
from gui_agent.perception.mock import MockPerceptionProvider, build_synthetic_crm_state
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import Action, ActionType, DemoEvent, PrivacyMode, UIElement
from gui_agent.workflow import ActionVerifier, HybridAgentLoop, WorkflowDistiller, WorkflowReplayer


def test_action_verifier_detects_value_change_and_popup() -> None:
    popup_spec = next(s for s in build_benchmark_scenarios(["crm"]) if "popup_blocker" in s.perturbations)
    before = popup_spec.to_screen_state()
    after = popup_spec.to_screen_state()
    target = next(e for e in after.elements if e.element_id == "e4")
    target.value = "user.crm03@example.invalid"

    verifier = ActionVerifier()
    res_ok = verifier.verify(
        Action(ActionType.TYPE_TEXT, target_element_id="e4", text="user.crm03@example.invalid"),
        before,
        after,
    )
    assert res_ok.verified is True
    assert res_ok.popup_detected is True
    assert res_ok.popup_dismiss_id == "p_close"

    res_fail = verifier.verify(
        Action(ActionType.TYPE_TEXT, target_element_id="e4", text="expected@example.invalid"),
        before,
        before,
    )
    assert res_fail.verified is False
    assert res_fail.reason == "value_unchanged"


def test_agent_loop_with_verifier_succeeds(tmp_path: Path) -> None:
    perception = MockPerceptionProvider(build_synthetic_crm_state(with_unlabeled_icon=True))
    loop = HybridAgentLoop(
        perception=perception,
        privacy=LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER),
        planner=MockPlanner(),
        grounder=MockVisualGrounder(),
        safety=SafetyGuard(SafetyConfig(max_steps=10), DenylistConfig()),
        executor=MockActionExecutor(perception=perception),
        audit=AuditLogger(output_dir=tmp_path, session_id="verified"),
        verifier=ActionVerifier(),
    )
    summary = loop.run("Copy email and export with verification")
    assert summary.completed is True
    assert "verify=value_matched" in summary.records[0].execution_message


def test_workflow_replayer_uia_visual_and_audit_zero_leak(tmp_path: Path) -> None:
    events = [
        DemoEvent(
            timestamp=1.0,
            event_type="type_text",
            window_title="DemoCRM",
            point=(280, 292),
            element_snapshot=UIElement(
                element_id="e4",
                control_type="Edit",
                name="Reply Recipient",
                automation_id="input_recipient_email",
                bbox=(40, 270, 520, 314),
            ),
            text="13800138000",
        ),
        DemoEvent(
            timestamp=2.0,
            event_type="click",
            window_title="DemoCRM",
            point=(430, 434),
            element_snapshot=UIElement(
                element_id="e8",
                control_type="Button",
                name="",
                automation_id="",
                bbox=(400, 412, 460, 456),
                extra={"visual_hint": "export paperclip icon"},
            ),
        ),
        # Step with no selector and no visual match -> exercises normalized coordinate fallback
        DemoEvent(
            timestamp=3.0,
            event_type="click",
            window_title="DemoCRM",
            point=(96, 480),
        ),
    ]
    spec = WorkflowDistiller().distill("demo_replay", "replay test", events, screen_size=(960, 560))
    perception = MockPerceptionProvider(build_synthetic_crm_state(with_unlabeled_icon=True))
    replayer = WorkflowReplayer(
        perception=perception,
        privacy=LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER),
        grounder=MockVisualGrounder(),
        safety=SafetyGuard(SafetyConfig(max_steps=10), DenylistConfig()),
        executor=MockActionExecutor(perception=perception),
        audit=AuditLogger(output_dir=tmp_path, session_id="replay"),
    )
    summary = replayer.replay(spec, params={"phone_cn_1": "13911112222"})
    assert summary.completed is True
    assert summary.uia_hits == 1
    assert summary.visual_hits == 1
    assert summary.coord_fallback_hits == 1
    assert summary.leaked_in_audit == []

    # Real runtime param value was typed into local control, while audit log kept it sanitized
    recipient = next(e for e in perception.state.elements if e.element_id == "e4")
    assert recipient.value == "13911112222"
    audit_text = (tmp_path / "replay" / "audit.jsonl").read_text(encoding="utf-8")
    assert "13911112222" not in audit_text
