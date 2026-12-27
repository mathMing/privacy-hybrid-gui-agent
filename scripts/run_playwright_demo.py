"""Run a live local-browser capture -> privacy redaction -> audit demo against the synthetic sandbox.

Reuses system Chrome or Edge via Playwright (`channel="chrome"` or `"msedge"`) so no huge Chromium
download is needed. Supports:
  - Z-order modal awareness so lower-layer redaction masks never overwrite an open dialog box.
  - Optional `--enable-ocr` using `RapidOCRProvider` to detect pixel-only PII omitted from DOM/UIA.
"""

from __future__ import annotations

import argparse
import io

from PIL import Image

from gui_agent.eval.playwright_bridge import build_sandbox_url, dom_snapshot_to_screen_state
from gui_agent.privacy.ocr import RapidOCRProvider
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.schemas import Action, ActionType, PrivacyMode, StepRecord


_DOM_EXTRACT_JS = """() => {
  const nodes = [];
  const selectors = ['input', 'textarea', 'button', '.pii-box', '.ocr-banner', '#status-log'];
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
  const modals = [];
  for (const m of document.querySelectorAll('.modal-backdrop .modal')) {
    const style = window.getComputedStyle(m.parentElement);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    const r = m.getBoundingClientRect();
    if (r.width > 1 && r.height > 1) {
      modals.push({
        text: (m.innerText || '').trim(),
        bbox: [Math.round(r.x), Math.round(r.y), Math.round(r.right), Math.round(r.bottom)],
      });
    }
  }
  return { nodes, modals };
}"""


def restore_clean_modal_layers(
    raw_png: bytes,
    sanitized_png: bytes,
    modals: list[dict],
    proxy: LocalPrivacyProxy,
) -> bytes:
    """Prevent lower-layer masks from painting over top-layer modals that contain zero PII."""
    clean_boxes = [
        tuple(int(v) for v in m["bbox"])
        for m in modals
        if not proxy.detector.detect(str(m.get("text", "")))
    ]
    if not clean_boxes:
        return sanitized_png
    with Image.open(io.BytesIO(raw_png)) as raw_img, Image.open(io.BytesIO(sanitized_png)) as san_img:
        canvas = san_img.convert("RGB")
        raw_rgb = raw_img.convert("RGB")
        for l, t, r, b in clean_boxes:
            cl, ct = max(0, l), max(0, t)
            cr, cb = min(canvas.width, r), min(canvas.height, b)
            if cr > cl and cb > ct:
                canvas.paste(raw_rgb.crop((cl, ct, cr, cb)), (cl, ct))
        buf = io.BytesIO()
        canvas.save(buf, format="PNG")
        return buf.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description="Live Playwright sandbox privacy demo")
    parser.add_argument("--domain", choices=["crm", "finance", "medical"], default="crm")
    parser.add_argument("--perturb", default="stripped_aria,popup_blocker")
    parser.add_argument("--browser", choices=["msedge", "chrome", "chromium"], default="msedge")
    parser.add_argument("--privacy-mode", choices=["none", "blackout", "placeholder"], default="placeholder")
    parser.add_argument("--enable-ocr", action="store_true", help="Fuse RapidOCR pixel-only PII detection")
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
    ocr_provider = RapidOCRProvider() if args.enable_ocr else None
    proxy = LocalPrivacyProxy(mode=PrivacyMode(args.privacy_mode), ocr_provider=ocr_provider)
    suffix = "_ocr" if args.enable_ocr else ""
    audit = AuditLogger(output_dir=args.out_dir, session_id=f"pw_{args.domain}_{args.privacy_mode}{suffix}")

    with sync_playwright() as p:
        launch_kwargs = {"headless": True}
        if args.browser in {"msedge", "chrome"}:
            launch_kwargs["channel"] = args.browser
        browser = p.chromium.launch(**launch_kwargs)
        page = browser.new_page(viewport={"width": 1100, "height": 820})
        page.goto(url, wait_until="networkidle")
        extracted = page.evaluate(_DOM_EXTRACT_JS)
        raw_png = page.screenshot(full_page=False)
        title = page.title()
        browser.close()

    dom_nodes = extracted["nodes"]
    modals = extracted["modals"]
    state = dom_snapshot_to_screen_state(title, 1100, 820, dom_nodes, screenshot_png=raw_png)
    sanitized = proxy.sanitize(state)
    final_png = sanitized.screenshot_png
    if final_png and modals and sanitized.mode != PrivacyMode.NONE:
        final_png = restore_clean_modal_layers(raw_png, final_png, modals, proxy)

    shot_path = audit.save_screenshot(0, final_png, label="sanitized")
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
            execution_message=(
                f"Captured {len(state.elements)} DOM nodes, modals={len(modals)}, "
                f"redacted={len(sanitized.redactions)}, ocr_extra={sanitized.metadata.get('ocr_redacted_count', 0)}"
            ),
            privacy_overhead_ms=sanitized.privacy_overhead_ms,
            planner_latency_ms=0.0,
            execution_latency_ms=0.0,
            sanitized_screenshot_path=shot_path,
        )
    )
    summary_path = audit.export_summary(
        {
            "url": url,
            "browser": args.browser,
            "ocr_enabled": args.enable_ocr,
            "ocr_redacted_count": sanitized.metadata.get("ocr_redacted_count", 0),
        }
    )
    print(
        f"Redacted items: {len(sanitized.redactions)} "
        f"(ocr_extra={sanitized.metadata.get('ocr_redacted_count', 0)}), "
        f"privacy_ms={sanitized.privacy_overhead_ms:.1f}"
    )
    print(f"Sanitized screenshot: {shot_path}")
    print(f"Summary: {summary_path}")


if __name__ == "__main__":
    main()
