"""Shared data contracts across perception, privacy, planning, execution, and audit."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


BBox = tuple[int, int, int, int]  # (left, top, right, bottom) in screen pixels


class PrivacyMode(str, Enum):
    NONE = "none"
    BLACKOUT = "blackout"
    PLACEHOLDER = "placeholder"


class ActionType(str, Enum):
    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    TYPE_TEXT = "type_text"
    HOTKEY = "hotkey"
    SCROLL = "scroll"
    WAIT = "wait"
    DONE = "done"
    ABORT = "abort"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass
class UIElement:
    element_id: str
    control_type: str
    name: str
    bbox: BBox
    automation_id: str = ""
    value: str = ""
    enabled: bool = True
    is_password: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def center(self) -> tuple[int, int]:
        l, t, r, b = self.bbox
        return ((l + r) // 2, (t + b) // 2)

    def to_compact_dict(self) -> dict[str, Any]:
        d = {
            "id": self.element_id,
            "type": self.control_type,
            "name": self.name,
            "bbox": list(self.bbox),
        }
        if self.automation_id:
            d["automation_id"] = self.automation_id
        if self.value:
            d["value"] = self.value
        if self.is_password:
            d["is_password"] = True
        return d


@dataclass
class ScreenState:
    window_title: str
    process_name: str
    width: int
    height: int
    elements: list[UIElement]
    screenshot_png: bytes | None = None
    timestamp: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class PIIMatch:
    entity_type: str
    text: str
    start: int
    end: int
    confidence: float = 0.9
    source: str = "regex"


@dataclass
class RedactionRecord:
    placeholder: str
    entity_type: str
    element_id: str
    field_name: str  # name | value | visual_only
    bbox: BBox


@dataclass
class SanitizedScreenState:
    window_title: str
    process_name: str
    width: int
    height: int
    elements: list[UIElement]
    screenshot_png: bytes | None
    mode: PrivacyMode
    redactions: list[RedactionRecord] = field(default_factory=list)
    privacy_overhead_ms: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_prompt_summary(self) -> str:
        lines = [
            f"Window: {self.window_title} ({self.width}x{self.height})",
            f"Privacy mode: {self.mode.value} (redacted items: {len(self.redactions)})",
            "UI Elements:",
        ]
        for el in self.elements:
            parts = [f"- [{el.element_id}] {el.control_type}"]
            if el.name:
                parts.append(f"name={el.name!r}")
            if el.automation_id:
                parts.append(f"aid={el.automation_id!r}")
            if el.value:
                parts.append(f"value={el.value!r}")
            parts.append(f"bbox={list(el.bbox)}")
            lines.append(" ".join(parts))
        return "\n".join(lines)


@dataclass
class Action:
    action_type: ActionType
    target_element_id: str | None = None
    target_bbox: BBox | None = None
    target_point: tuple[int, int] | None = None
    target_description: str = ""
    text: str = ""
    keys: list[str] = field(default_factory=list)
    scroll_delta: int = 0
    reason: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["action_type"] = self.action_type.value
        return d


@dataclass
class ExecutionResult:
    success: bool
    channel: str  # uia | visual | hotkey | noop | blocked | dry_run
    message: str
    latency_ms: float = 0.0
    resolved_point: tuple[int, int] | None = None
    error: str | None = None


@dataclass
class VisualCandidate:
    element_id: str
    label: str
    bbox: BBox
    confidence: float = 0.0
    interactivity: bool = True

    def center(self) -> tuple[int, int]:
        l, t, r, b = self.bbox
        return ((l + r) // 2, (t + b) // 2)


@dataclass
class DemoEvent:
    """Single raw human demonstration event captured during recording."""

    timestamp: float
    event_type: str  # click | double_click | type_text | hotkey | scroll
    window_title: str = ""
    process_name: str = ""
    point: tuple[int, int] | None = None
    element_snapshot: UIElement | None = None
    text: str = ""
    keys: list[str] = field(default_factory=list)
    scroll_delta: int = 0


@dataclass
class WorkflowStep:
    step_id: int
    action_type: ActionType
    uia_selector: dict[str, str] = field(default_factory=dict)
    visual_description: str = ""
    text_template: str = ""
    keys: list[str] = field(default_factory=list)
    expected_window: str = ""
    fallback_point_norm: tuple[float, float] | None = None
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "action_type": self.action_type.value,
            "uia_selector": self.uia_selector,
            "visual_description": self.visual_description,
            "text_template": self.text_template,
            "keys": self.keys,
            "expected_window": self.expected_window,
            "fallback_point_norm": list(self.fallback_point_norm) if self.fallback_point_norm else None,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkflowStep":
        fp = data.get("fallback_point_norm")
        return cls(
            step_id=int(data["step_id"]),
            action_type=ActionType(data["action_type"]),
            uia_selector=dict(data.get("uia_selector") or {}),
            visual_description=str(data.get("visual_description", "")),
            text_template=str(data.get("text_template", "")),
            keys=[str(k) for k in data.get("keys", [])],
            expected_window=str(data.get("expected_window", "")),
            fallback_point_norm=(float(fp[0]), float(fp[1])) if fp else None,
            notes=str(data.get("notes", "")),
        )


@dataclass
class WorkflowSpec:
    name: str
    goal: str
    steps: list[WorkflowStep]
    parameters: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "goal": self.goal,
            "parameters": self.parameters,
            "metadata": self.metadata,
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WorkflowSpec":
        return cls(
            name=str(data["name"]),
            goal=str(data.get("goal", "")),
            parameters=[str(p) for p in data.get("parameters", [])],
            metadata=dict(data.get("metadata") or {}),
            steps=[WorkflowStep.from_dict(s) for s in data.get("steps", [])],
        )


@dataclass
class StepRecord:
    step_index: int
    timestamp: float
    window_title: str
    privacy_mode: str
    redacted_count: int
    planned_action_sanitized: dict[str, Any]
    risk_level: str
    approved: bool
    execution_channel: str
    execution_success: bool
    execution_message: str
    privacy_overhead_ms: float
    planner_latency_ms: float
    execution_latency_ms: float
    sanitized_screenshot_path: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
