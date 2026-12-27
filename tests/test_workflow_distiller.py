from __future__ import annotations

from pathlib import Path

from gui_agent.schemas import DemoEvent, UIElement
from gui_agent.workflow.distiller import WorkflowDistiller, load_workflow_yaml, save_workflow_yaml


def test_distiller_parameterizes_pii_and_roundtrips_yaml(tmp_path: Path) -> None:
    events = [
        DemoEvent(
            timestamp=1.0,
            event_type="type_text",
            window_title="DemoCRM",
            point=(200, 300),
            element_snapshot=UIElement(
                element_id="e4",
                control_type="Edit",
                name="Phone Input",
                automation_id="input_phone",
                bbox=(100, 280, 300, 320),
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
    ]
    spec = WorkflowDistiller().distill(
        name="demo_crm_export",
        goal="Fill phone and click export icon",
        events=events,
        screen_size=(960, 560),
    )
    assert spec.parameters == ["phone_cn_1"]
    assert spec.steps[0].text_template == "{{phone_cn_1}}"
    assert "13800138000" not in spec.steps[0].text_template
    assert spec.steps[0].uia_selector["automation_id"] == "input_phone"
    assert spec.steps[0].notes == "uia_primary"
    assert spec.steps[1].visual_description == "export paperclip icon"
    assert spec.steps[1].notes == "visual_fallback_preferred"

    out = save_workflow_yaml(spec, tmp_path / "wf.yaml")
    reloaded = load_workflow_yaml(out)
    assert reloaded.to_dict() == spec.to_dict()
