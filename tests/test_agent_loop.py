from __future__ import annotations

from pathlib import Path

from gui_agent.action.mock import MockActionExecutor
from gui_agent.config import DenylistConfig, SafetyConfig
from gui_agent.grounding.mock import MockPlanner, MockVisualGrounder
from gui_agent.grounding.openai_compat import extract_json_object
from gui_agent.perception.mock import MockPerceptionProvider, build_synthetic_crm_state
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import PrivacyMode
from gui_agent.workflow.runner import HybridAgentLoop


def test_agent_loop_placeholder_zero_leak_and_hybrid_fallback(tmp_path: Path) -> None:
    perception = MockPerceptionProvider(build_synthetic_crm_state(with_unlabeled_icon=True))
    proxy = LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER)
    loop = HybridAgentLoop(
        perception=perception,
        privacy=proxy,
        planner=MockPlanner(),
        grounder=MockVisualGrounder(),
        safety=SafetyGuard(SafetyConfig(max_steps=10), DenylistConfig()),
        executor=MockActionExecutor(perception=perception),
        audit=AuditLogger(output_dir=tmp_path, session_id="s1", save_sanitized_screenshots=True),
    )
    summary = loop.run("Copy email and export")
    assert summary.completed is True
    assert summary.leaked_entity_types_to_planner == []
    assert summary.leaked_entity_types_in_audit == []
    assert summary.uia_hits >= 2
    assert summary.visual_hits >= 1

    # Verify raw email was accurately resolved inside local memory during execution
    recipient = next(el for el in perception.state.elements if el.element_id == "e4")
    assert recipient.value == "alice.demo@example.invalid"

    # Verify persisted audit log file itself contains zero raw PII
    audit_text = (tmp_path / "s1" / "audit.jsonl").read_text(encoding="utf-8")
    assert "alice.demo@example.invalid" not in audit_text
    assert "13800138000" not in audit_text
    assert "sk-demoFakeKey0000000000000000" not in audit_text


def test_agent_loop_blocks_before_capture_on_denylisted_window(tmp_path: Path) -> None:
    class _SpyPerception(MockPerceptionProvider):
        capture_called = False

        def capture(self):
            self.capture_called = True
            return super().capture()

    blocked_state = build_synthetic_crm_state(window_title="1Password - Personal Vault")
    perception = _SpyPerception(blocked_state)
    loop = HybridAgentLoop(
        perception=perception,
        privacy=LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER),
        planner=MockPlanner(),
        grounder=MockVisualGrounder(),
        safety=SafetyGuard(
            SafetyConfig(max_steps=5),
            DenylistConfig(blocked_window_keywords=["1Password"]),
        ),
        executor=MockActionExecutor(perception=perception),
        audit=AuditLogger(output_dir=tmp_path, session_id="blocked"),
    )
    summary = loop.run("Should abort immediately")
    assert summary.completed is False
    assert "1Password" in summary.stopped_reason
    assert perception.capture_called is False


def test_extract_json_object_handles_markdown_fences() -> None:
    raw = 'Here is the next action:\n```json\n{"action_type": "click", "target_element_id": "e6"}\n```'
    obj = extract_json_object(raw)
    assert obj["action_type"] == "click"
    assert obj["target_element_id"] == "e6"
