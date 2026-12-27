"""Run a live local-browser capture -> privacy redaction -> audit demo against the synthetic sandbox.

Reuses system Chrome or Edge via Playwright (`channel="chrome"` or `"msedge"`) so no huge Chromium
download is needed. Install optional dependency first:
    pip install playwright
"""

from __future__ import annotations

import argparse
from pathlib import Path

from gui_agent.eval.playwright_bridge import build_sandbox_url, dom_snapshot_to_screen_state
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.schemas import Action, ActionType, PrivacyMode, StepRecord


_DOM_EXTRACT_JS = """() => {
  const nodes = [];
  const selectors = ['input', 'textarea', 'button', '.pii-box', '.ocr-banner'];
  for (const el of document.querySelectorAll(selectors.join(','))) {
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) continue;
    nodes.push({
      id: el.id || '',
      tag: el.tagName.toLowerCase(),
      aria_label: el.getAttribute('aria-label') || '',
      title: el.getAttribute('title') || '',
      value: el.value || '',
      text: (el.innerText || '').trim().slice(0, 120),
      x: Math.round(r.x),
      y: Math.round(r.y),
      w: Math.round(r.width),
      h: Math.round(r.height),
    });
  }
  return nodes;
}"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Live Playwright sandbox privacy demo")
    parser.add_argument("--domain", choices=["crm", "finance", "medical"], default="crm")
    parser.add_argument("--perturb", default="stripped_aria,popup_blocker")
    parser.add_argument("--browser", choices=["msedge", "chrome", "chromium"], default="msedge")
    parser.add_argument("--privacy-mode", choices=["none", "blackout", "placeholder"], default="placeholder")
    parser.add_argument("--out-dir", default="runs/playwright_demo")
    args = parser.parse_args()

    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Install playwright first (no need to download Chromium if using --browser msedge/chrome): "
            "pip install playwright"
        ) from exc

    perturbs = [p.strip() for p in args.perturb.split(",") if p.strip()]
    url = build_sandbox_url(args.domain, perturbs)
    proxy = LocalPrivacyProxy(mode=PrivacyMode(args.privacy_mode))
    audit = AuditLogger(output_dir=args.out_dir, session_id=f"pw_{args.domain}_{args.privacy_mode}")

    with sync_playwright() as p:
        launch_kwargs = {"headless": True}
        if args.browser in {"msedge", "chrome"}:
            launch_kwargs["channel"] = args.browser
        browser = p.chromium.launch(**launch_kwargs)
        page = browser.new_page(viewport={"width": 1100, "height": 820})
        page.goto(url, wait_until="networkidle")
        dom_nodes = page.evaluate(_DOM_EXTRACT_JS)
        raw_png = page.screenshot(full_page=False)
        title = page.title()
        browser.close()

    state = dom_snapshot_to_screen_state(title, 1100, 820, dom_nodes, screenshot_png=raw_png)
    sanitized = proxy.sanitize(state)
    shot_path = audit.save_screenshot(0, sanitized.screenshot_png, label="sanitized")
    audit.log_step(
        StepRecord(
            step_index=0,
            timestamp=state.timestamp,
            window_title=sanitized.window_title,
            privacy_mode=sanitized.mode.value,
            redacted_count=len(sanitized.redactions),
            planned_action_sanitized=Action(ActionType.DONE, reason="playwright_capture_only").to_dict(),
            risk_level="low",
            approved=True,
            execution_channel="dry_run",
            execution_success=True,
            execution_message=f"Captured {len(state.elements)} DOM nodes, redacted {len(sanitized.redactions)} items",
            privacy_overhead_ms=sanitized.privacy_overhead_ms,
            planner_latency_ms=0.0,
            execution_latency_ms=0.0,
            sanitized_screenshot_path=shot_path,
        )
    )
    summary_path = audit.export_summary({"url": url, "browser": args.browser})
    print(f"Redacted items: {len(sanitized.redactions)}")
    print(f"Sanitized screenshot: {shot_path}")
    print(f"Summary: {summary_path}")


if __name__ == "__main__":
    main()
