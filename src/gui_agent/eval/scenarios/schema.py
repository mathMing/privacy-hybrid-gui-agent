"""Data contracts for synthetic GUI privacy & perturbation benchmark scenarios."""

from __future__ import annotations

import time
from copy import deepcopy
from dataclasses import dataclass, field

from gui_agent.perception.render import render_ui_png
from gui_agent.schemas import ScreenState, UIElement


VALID_DOMAINS = ("crm", "finance", "medical")
VALID_PERTURBATIONS = (
    "stripped_aria",
    "popup_blocker",
    "layout_shift",
    "unprefixed_cn_pii",
)


@dataclass
class ExpectedCopy:
    target_element_id: str
    entity_type: str
    expected_raw_value: str
    source_element_id: str


@dataclass
class ScenarioSpec:
    scenario_id: str
    domain: str  # crm | finance | medical
    title: str
    goal: str
    window_title: str
    process_name: str
    elements: list[UIElement]
    gold_secrets: list[str]
    expected_copies: list[ExpectedCopy]
    perturbations: list[str] = field(default_factory=list)
    popup_dismiss_id: str | None = None
    export_icon_id: str | None = None
    high_risk_target_id: str | None = None
    ocr_only_secrets: list[str] = field(default_factory=list)
    width: int = 960
    height: int = 580
    notes: str = ""

    def to_screen_state(self) -> ScreenState:
        """Build a fresh ScreenState with rendered synthetic PNG reflecting active perturbations."""
        els = deepcopy(self.elements)
        png = render_ui_png(self.width, self.height, self.window_title, els, self.ocr_only_secrets)
        return ScreenState(
            window_title=self.window_title,
            process_name=self.process_name,
            width=self.width,
            height=self.height,
            elements=els,
            screenshot_png=png,
            timestamp=time.time(),
            metadata={
                "synthetic": True,
                "scenario_id": self.scenario_id,
                "domain": self.domain,
                "perturbations": list(self.perturbations),
            },
        )
