"""Post-action state verifier and popup detector for self-healing GUI execution."""

from __future__ import annotations

from dataclasses import dataclass

from gui_agent.schemas import Action, ActionType, ScreenState


@dataclass
class VerificationResult:
    verified: bool
    reason: str
    popup_detected: bool = False
    popup_dismiss_id: str | None = None


class ActionVerifier:
    """Checks whether a GUI action produced the expected state transition."""

    def detect_popup(self, state: ScreenState) -> str | None:
        """Return element_id of a dismiss button if a transient modal popup is visible."""
        for el in state.elements:
            if el.extra.get("dismisses") or str(el.extra.get("style", "")).lower() == "popup":
                return el.element_id
        for el in state.elements:
            name_low = (el.name or "").lower()
            if el.control_type == "Button" and any(
                kw in name_low for kw in ("dismiss", "我知道了", "关闭弹窗", "close notice")
            ):
                return el.element_id
        return None

    def verify(
        self,
        action: Action,
        before: ScreenState,
        after: ScreenState,
    ) -> VerificationResult:
        popup_btn = self.detect_popup(after)
        if action.action_type in {ActionType.DONE, ActionType.WAIT, ActionType.ABORT}:
            return VerificationResult(True, "noop_action", bool(popup_btn), popup_btn)

        if action.action_type == ActionType.TYPE_TEXT and action.target_element_id:
            b_el = next((e for e in before.elements if e.element_id == action.target_element_id), None)
            a_el = next((e for e in after.elements if e.element_id == action.target_element_id), None)
            if a_el is not None and action.text:
                if a_el.value == action.text:
                    return VerificationResult(True, "value_matched", bool(popup_btn), popup_btn)
                if b_el is not None and a_el.value != b_el.value:
                    return VerificationResult(True, "value_changed", bool(popup_btn), popup_btn)
                return VerificationResult(False, "value_unchanged", bool(popup_btn), popup_btn)

        # For clicks/hotkeys, verify any structural change in screenshot bytes or UI element values
        if before.elements != after.elements or before.screenshot_png != after.screenshot_png:
            return VerificationResult(True, "state_changed", bool(popup_btn), popup_btn)
        return VerificationResult(True, "no_observable_diff_assumed_ok", bool(popup_btn), popup_btn)
