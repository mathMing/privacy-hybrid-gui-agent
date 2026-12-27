"""Offline mock perception provider generating synthetic PNG screens with clearly fake PII."""

from __future__ import annotations

import time
from copy import deepcopy

from gui_agent.perception.render import render_ui_png
from gui_agent.perception.base import PerceptionProvider
from gui_agent.schemas import ScreenState, UIElement


def _render_mock_png(width: int, height: int, title: str, elements: list[UIElement]) -> bytes:
    return render_ui_png(width, height, title, elements)


def build_synthetic_crm_state(
    with_unlabeled_icon: bool = True,
    window_title: str = "DemoCRM - Customer Ticket Console (Synthetic)",
) -> ScreenState:
    """Create a safe synthetic screen state containing only obviously fake test PII."""
    width, height = 960, 560
    elements = [
        UIElement(
            element_id="e1",
            control_type="Text",
            name="Customer Profile",
            value="Name: Alice Demo | Phone: 13800138000 | Email: alice.demo@example.invalid",
            bbox=(40, 80, 660, 124),
            automation_id="txt_customer_profile",
        ),
        UIElement(
            element_id="e2",
            control_type="Text",
            name="ID Card",
            value="110101199001011234",
            bbox=(40, 140, 420, 180),
            automation_id="txt_customer_id",
        ),
        UIElement(
            element_id="e3",
            control_type="Text",
            name="Integration Key",
            value="sk-demoFakeKey0000000000000000",
            bbox=(40, 196, 520, 236),
            automation_id="txt_api_key",
        ),
        UIElement(
            element_id="e4",
            control_type="Edit",
            name="Reply Recipient",
            value="",
            bbox=(40, 270, 520, 314),
            automation_id="input_recipient_email",
        ),
        UIElement(
            element_id="e5",
            control_type="Edit",
            name="Ticket Summary",
            value="",
            bbox=(40, 332, 660, 376),
            automation_id="input_ticket_summary",
        ),
        UIElement(
            element_id="e6",
            control_type="Button",
            name="Save Draft",
            bbox=(40, 412, 180, 456),
            automation_id="btn_save_draft",
        ),
        UIElement(
            element_id="e7",
            control_type="Button",
            name="Submit Payment" if False else "Confirm Sync",
            bbox=(210, 412, 360, 456),
            automation_id="btn_confirm_sync",
        ),
    ]
    if with_unlabeled_icon:
        # Intentionally unlabeled element to exercise visual grounding fallback
        elements.append(
            UIElement(
                element_id="e8",
                control_type="Button",
                name="",
                bbox=(400, 412, 460, 456),
                automation_id="",
                extra={"visual_hint": "export paperclip icon"},
            )
        )
    png = _render_mock_png(width, height, window_title, elements)
    return ScreenState(
        window_title=window_title,
        process_name="democrm.exe",
        width=width,
        height=height,
        elements=elements,
        screenshot_png=png,
        timestamp=time.time(),
        metadata={"synthetic": True},
    )


class MockPerceptionProvider(PerceptionProvider):
    """Deterministic perception provider that lets developers exercise the whole loop offline."""

    def __init__(self, initial_state: ScreenState | None = None) -> None:
        self.state = initial_state or build_synthetic_crm_state()

    def get_active_window_meta(self) -> tuple[str, str]:
        return (self.state.window_title, self.state.process_name)

    def capture(self) -> ScreenState:
        snap = deepcopy(self.state)
        snap.timestamp = time.time()
        snap.screenshot_png = _render_mock_png(snap.width, snap.height, snap.window_title, snap.elements)
        return snap

    def apply_mock_type(self, element_id: str, text: str) -> None:
        for el in self.state.elements:
            if el.element_id == element_id:
                el.value = text
                return
