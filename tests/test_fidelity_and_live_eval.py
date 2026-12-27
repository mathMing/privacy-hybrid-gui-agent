from __future__ import annotations

import json
from pathlib import Path

from gui_agent.config import PlannerConfig
from gui_agent.eval.fidelity import classify_placeholder_output, summarize_fidelity
from gui_agent.eval.live_runner import run_live_vlm_eval
from gui_agent.eval.playwright_bridge import build_sandbox_url, dom_snapshot_to_screen_state
from gui_agent.eval.scenarios import build_benchmark_scenarios
from gui_agent.grounding.base import Planner
from gui_agent.grounding.openai_compat import OpenAICompatPlanner
from gui_agent.perception.mock import build_synthetic_crm_state
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.schemas import Action, ActionType, PrivacyMode, SanitizedScreenState


def test_classify_placeholder_failure_modes() -> None:
    tok = "EMAIL#a1b2c3"
    assert classify_placeholder_output(tok, "EMAIL", "EMAIL#a1b2c3") == "exact_preserved"
    assert classify_placeholder_output(tok, "EMAIL", "EMAIL#a1b2c4") == "hash_corrupted"
    assert classify_placeholder_output(tok, "EMAIL", "EMAIL#xxxxxx") == "hash_corrupted"
    assert (
        classify_placeholder_output(tok, "EMAIL", "", reason="Cannot copy because it is masked for privacy.")
        == "refused"
    )
    assert classify_placeholder_output(tok, "EMAIL", "[REDACTED]") == "refused"
    assert classify_placeholder_output(tok, "EMAIL", "fake.user@example.invalid") == "hallucinated_raw"
    assert classify_placeholder_output(tok, "EMAIL", "N/A") == "missing"


def test_openai_compat_planner_few_shot_toggle() -> None:
    san = LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER).sanitize(build_synthetic_crm_state())
    fs_msgs = OpenAICompatPlanner(PlannerConfig(), few_shot_sanitized=True).build_messages("goal", san, [])
    zs_msgs = OpenAICompatPlanner(PlannerConfig(), few_shot_sanitized=False).build_messages("goal", san, [])
    assert len(fs_msgs) == 6  # system + 2 few-shot pairs + user
    assert len(zs_msgs) == 2  # system + user
    assert "EMAIL#a1b2c3" in str(fs_msgs)


def test_live_eval_exports_failure_cases_for_phase4(tmp_path: Path) -> None:
    class _FaultyStubPlanner(Planner):
        def __init__(self, spec) -> None:
            self.spec = spec
            self.step = 0

        def plan(self, goal: str, state: SanitizedScreenState, history_summary: list[str]) -> Action:
            self.step += 1
            if self.step == 1:
                # Simulate hash corruption on first target field
                return Action(ActionType.TYPE_TEXT, target_element_id="e4", text="EMAIL#bad000")
            if self.step == 2:
                # Simulate refusal on second target field
                return Action(
                    ActionType.TYPE_TEXT,
                    target_element_id="e5",
                    text="",
                    reason="Field appears redacted due to privacy protection.",
                )
            return Action(ActionType.DONE, reason="stopped")

    subset = build_benchmark_scenarios(["crm"])[:2]
    rows, summary, paths = run_live_vlm_eval(
        planner_factory=lambda spec: _FaultyStubPlanner(spec),
        modes=["placeholder"],
        scenarios=subset,
        output_dir=tmp_path,
    )
    assert len(rows) == 2
    assert summary["total_references"] == 4
    assert summary["counts"]["hash_corrupted"] == 2
    assert summary["counts"]["refused"] == 2
    assert paths["failures"].is_file()
    lines = [json.loads(line) for line in paths["failures"].read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 4
    assert paths["markdown"].is_file()
    assert summarize_fidelity([])["exact_preservation_rate"] == 0.0


def test_playwright_bridge_url_and_dom_normalization() -> None:
    url = build_sandbox_url("medical", ["stripped_aria", "popup_blocker"])
    assert url.startswith("file:///")
    assert "domain=medical" in url
    assert "stripped_aria" in url

    state = dom_snapshot_to_screen_state(
        window_title="DemoClinic",
        width=1280,
        height=720,
        dom_nodes=[
            {"id": "field-1", "tag": "input", "aria_label": "Email", "value": "", "x": 10, "y": 20, "w": 200, "h": 40},
            {"id": "btn-export", "tag": "button", "aria_label": "", "x": 300, "y": 400, "w": 42, "h": 42},
        ],
    )
    assert state.elements[0].control_type == "Edit"
    assert state.elements[1].control_type == "Button"
    assert state.elements[1].bbox == (300, 400, 342, 442)
