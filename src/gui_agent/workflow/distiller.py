"""Distills raw human demo trajectories into parameterized hybrid UIA + visual workflows."""

from __future__ import annotations

from pathlib import Path

import yaml

from gui_agent.privacy.cn_ner import build_detector
from gui_agent.privacy.detectors import PIIDetector
from gui_agent.schemas import ActionType, DemoEvent, WorkflowSpec, WorkflowStep


class WorkflowDistiller:
    """Converts a single human demonstration into a reusable hybrid WorkflowSpec.

    Automatically:
      1. Extracts deterministic UIA selectors (automation_id, control_type, name).
      2. Preserves visual descriptions and normalized fallback coordinates for drift/missing labels.
      3. Parameterizes detected PII literals into named slots (e.g. `{{phone_cn_1}}`) so workflows
         never hard-code sensitive user data on disk.
    """

    def __init__(self, detector: PIIDetector | None = None) -> None:
        self.detector = detector or build_detector("composite_cn")

    def distill(
        self,
        name: str,
        goal: str,
        events: list[DemoEvent],
        screen_size: tuple[int, int] = (1920, 1080),
    ) -> WorkflowSpec:
        sw, sh = max(1, screen_size[0]), max(1, screen_size[1])
        steps: list[WorkflowStep] = []
        params: list[str] = []
        param_counters: dict[str, int] = {}

        for idx, ev in enumerate(events, start=1):
            action_type = self._map_action_type(ev.event_type)
            selector: dict[str, str] = {}
            visual_desc = ""
            if ev.element_snapshot is not None:
                el = ev.element_snapshot
                if el.automation_id:
                    selector["automation_id"] = el.automation_id
                if el.control_type:
                    selector["control_type"] = el.control_type
                if el.name:
                    selector["name"] = el.name
                visual_desc = el.name or str(el.extra.get("visual_hint", "")) or el.control_type

            text_template = self._parameterize_text(ev.text, param_counters, params)
            norm_pt = None
            if ev.point is not None:
                norm_pt = (round(ev.point[0] / sw, 4), round(ev.point[1] / sh, 4))
            elif ev.element_snapshot is not None:
                cx, cy = ev.element_snapshot.center()
                norm_pt = (round(cx / sw, 4), round(cy / sh, 4))

            steps.append(
                WorkflowStep(
                    step_id=idx,
                    action_type=action_type,
                    uia_selector=selector,
                    visual_description=visual_desc,
                    text_template=text_template,
                    keys=list(ev.keys),
                    expected_window=ev.window_title,
                    fallback_point_norm=norm_pt,
                    notes="uia_primary" if selector.get("automation_id") or selector.get("name") else "visual_fallback_preferred",
                )
            )

        return WorkflowSpec(
            name=name,
            goal=goal,
            steps=steps,
            parameters=params,
            metadata={"source_event_count": len(events), "screen_size": [sw, sh]},
        )

    def _map_action_type(self, raw: str) -> ActionType:
        mapping = {
            "click": ActionType.CLICK,
            "double_click": ActionType.DOUBLE_CLICK,
            "type_text": ActionType.TYPE_TEXT,
            "hotkey": ActionType.HOTKEY,
            "scroll": ActionType.SCROLL,
        }
        return mapping.get(raw.lower(), ActionType.CLICK)

    def _parameterize_text(
        self,
        text: str,
        counters: dict[str, int],
        params: list[str],
    ) -> str:
        if not text:
            return ""
        matches = self.detector.detect(text)
        if not matches:
            return text
        parts: list[str] = []
        cursor = 0
        for m in matches:
            parts.append(text[cursor : m.start])
            key = m.entity_type.lower()
            counters[key] = counters.get(key, 0) + 1
            slot = f"{key}_{counters[key]}"
            params.append(slot)
            parts.append(f"{{{{{slot}}}}}")
            cursor = m.end
        parts.append(text[cursor:])
        return "".join(parts)


def save_workflow_yaml(spec: WorkflowSpec, path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(spec.to_dict(), allow_unicode=True, sort_keys=False), encoding="utf-8")
    return out


def load_workflow_yaml(path: str | Path) -> WorkflowSpec:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return WorkflowSpec.from_dict(data)
