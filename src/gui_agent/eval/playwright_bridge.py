"""Optional Playwright bridge for driving the synthetic HTML sandbox in a real browser.

Requires optional extras: `pip install -e ".[browser]" && playwright install chromium`.
Pure DOM-to-UIElement normalization (`dom_snapshot_to_screen_state`) has zero browser dependency.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from gui_agent.schemas import ScreenState, UIElement


def build_sandbox_url(
    domain: str = "crm",
    perturbations: list[str] | None = None,
    html_path: str | Path | None = None,
) -> str:
    """Build a `file://` URL opening the local synthetic sandbox with domain & perturbation flags."""
    target = Path(html_path) if html_path else Path(__file__).parent / "sandbox_app" / "index.html"
    uri = target.resolve().as_uri()
    params: dict[str, str] = {"domain": domain}
    if perturbations:
        params["perturb"] = ",".join(perturbations)
    return f"{uri}?{urlencode(params)}"


def dom_snapshot_to_screen_state(
    window_title: str,
    width: int,
    height: int,
    dom_nodes: list[dict[str, Any]],
    screenshot_png: bytes | None = None,
) -> ScreenState:
    """Normalize raw browser DOM node dicts into framework `ScreenState` / `UIElement` objects."""
    elements: list[UIElement] = []
    for idx, node in enumerate(dom_nodes, start=1):
        x = int(node.get("x", 0))
        y = int(node.get("y", 0))
        w = max(1, int(node.get("w", 1)))
        h = max(1, int(node.get("h", 1)))
        tag = str(node.get("tag", "")).lower()
        ctype = "Edit" if tag in {"input", "textarea"} else ("Button" if tag == "button" else "Text")
        elements.append(
            UIElement(
                element_id=str(node.get("id") or f"dom_{idx}"),
                control_type=ctype,
                name=str(node.get("aria_label") or node.get("label") or ""),
                automation_id=str(node.get("id") or ""),
                value=str(node.get("value") or node.get("text") or ""),
                bbox=(x, y, x + w, y + h),
                extra={"tag": tag, "title": str(node.get("title") or "")},
            )
        )
    return ScreenState(
        window_title=window_title,
        process_name="chromium",
        width=width,
        height=height,
        elements=elements,
        screenshot_png=screenshot_png,
        timestamp=time.time(),
        metadata={"backend": "playwright"},
    )
