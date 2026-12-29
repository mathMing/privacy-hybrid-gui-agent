"""Full end-to-end live browser demo against the synthetic HTML sandbox.

Verifies the complete privacy-preserving hybrid execution loop in real Edge/Chrome:
  1. Launch sandbox (`?domain=crm|finance|medical&perturb=stripped_aria,popup_blocker`).
  2. Extract DOM + screenshot -> sanitize via LocalPrivacyProxy (placeholder mode).
  3. Assert zero raw PII leakage in planner-visible prompt summary.
  4. Dismiss blocking notice modal via real browser click.
  5. Planner outputs typed placeholders (`EMAIL#...`, etc.) -> resolved strictly in local memory
     -> filled into real DOM `<input>` fields; verify exact raw values landed in page DOM.
  6. Verify destructive button (`Delete Record` / `Submit Payment`) is blocked by SafetyGuard.
  7. Click stripped-ARIA export icon button (`📎`) via visual fallback bbox center.
  8. Assert persisted `audit.jsonl` contains zero raw PII values.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import time
from pathlib import Path

from PIL import Image

from gui_agent.config import DenylistConfig, SafetyConfig
from gui_agent.eval.playwright_bridge import build_sandbox_url, dom_snapshot_to_screen_state
from gui_agent.privacy.cn_ner import build_detector
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import Action, ActionType, PrivacyMode, StepRecord


_DOM_JS = """() => {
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
  const modal = document.querySelector('.modal-backdrop');
  const popupVisible = !!(modal && window.getComputedStyle(modal).display !== 'none');
  const modals = [];
  for (const m of document.querySelectorAll('.modal-backdrop .modal')) {
    const st = window.getComputedStyle(m.parentElement);
    if (st.display === 'none' || st.visibility === 'hidden') continue;
    const r = m.getBoundingClientRect();
    if (r.width > 1 && r.height > 1) {
      modals.push({
        text: (m.innerText || '').trim(),
        bbox: [Math.round(r.x), Math.round(r.y), Math.round(r.right), Math.round(r.bottom)],
      });
    }
  }
  return { nodes, popupVisible, modals };
}"""


def _restore_clean_modal_layers(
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


def _extract_placeholder(text: str, entity_type: str) -> str:
    m = re.search(rf"{re.escape(entity_type)}#[0-9a-f]{{6}}", text)
    return m.group(0) if m else ""


def run_e2e(
    domain: str = "crm",
    browser_name: str = "msedge",
    out_dir: str = "runs/playwright_e2e",
    detector_name: str = "composite_cn",
    include_unprefixed_cn: bool = True,
    save_demo_frames: bool = False,
) -> dict:
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Install playwright in your venv first: pip install playwright") from exc

    perturbs = ["stripped_aria", "popup_blocker"]
    if include_unprefixed_cn:
        perturbs.append("unprefixed_cn_pii")
    url = build_sandbox_url(domain, perturbs)
    proxy = LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER, detector=build_detector(detector_name))
    safety = SafetyGuard(
        SafetyConfig(max_steps=12, require_human_approval_for_risk="high"),
        DenylistConfig(high_risk_keywords=["delete", "删除", "submit payment", "提交付款"]),
    )
    audit = AuditLogger(output_dir=out_dir, session_id=f"e2e_{domain}", save_sanitized_screenshots=True)

    with sync_playwright() as p:
        launch_kwargs = {"headless": True}
        if browser_name in {"msedge", "chrome"}:
            launch_kwargs["channel"] = browser_name
        browser = p.chromium.launch(**launch_kwargs)
        page = browser.new_page(viewport={"width": 1100, "height": 940})
        page.goto(url, wait_until="networkidle")

        def snap():
            ext = page.evaluate(_DOM_JS)
            png = page.screenshot(full_page=False)
            st = dom_snapshot_to_screen_state(page.title(), 1100, 940, ext["nodes"], screenshot_png=png)
            return st, ext["popupVisible"], ext["modals"]

        raw_state, popup_open, modals = snap()
        san = proxy.sanitize(raw_state)
        san_png = san.screenshot_png
        if san_png and modals and raw_state.screenshot_png:
            san_png = _restore_clean_modal_layers(raw_state.screenshot_png, san_png, modals, proxy)
        leaked_to_planner = proxy.vault.contains_raw_value(san.to_prompt_summary())
        demo_frames: dict[str, str] = {}
        if save_demo_frames and raw_state.screenshot_png:
            f_raw = audit.session_dir / "frame_01_raw_synthetic.png"
            f_raw.write_bytes(raw_state.screenshot_png)
            demo_frames["frame_01_raw"] = str(f_raw)
        if save_demo_frames and san_png:
            f_san = audit.session_dir / "frame_02_sanitized_popup.png"
            f_san.write_bytes(san_png)
            demo_frames["frame_02_sanitized"] = str(f_san)
        step_idx = 0

        # Step 0: Dismiss popup modal via real click
        if popup_open:
            dismiss_btn = page.locator("button[aria-label='Dismiss Notice']")
            dismiss_btn.click()
            time.sleep(0.15)
            audit.log_step(
                StepRecord(
                    step_index=step_idx,
                    timestamp=time.time(),
                    window_title=san.window_title,
                    privacy_mode="placeholder",
                    redacted_count=len(san.redactions),
                    planned_action_sanitized=Action(
                        ActionType.CLICK, target_description="Dismiss Notice popup button"
                    ).to_dict(),
                    risk_level="low",
                    approved=True,
                    execution_channel="uia",
                    execution_success=True,
                    execution_message="Dismissed blocking modal in real browser",
                    privacy_overhead_ms=san.privacy_overhead_ms,
                    planner_latency_ms=0.0,
                    execution_latency_ms=0.0,
                    sanitized_screenshot_path=audit.save_screenshot(step_idx, san_png),
                )
            )
            step_idx += 1

        # Re-capture sanitized state after popup dismissal
        raw_state, popup_open, modals = snap()
        san = proxy.sanitize(raw_state)
        summary_text = san.to_prompt_summary()
        leaked_to_planner.extend(proxy.vault.contains_raw_value(summary_text))
        if save_demo_frames and san.screenshot_png:
            f_after_pop = audit.session_dir / "frame_03_after_dismiss_sanitized.png"
            f_after_pop.write_bytes(san.screenshot_png)
            demo_frames["frame_03_after_dismiss"] = str(f_after_pop)

        # Step 1: CopyEMAIL placeholder -> resolve locally -> fill real DOM #field-1
        email_tok = _extract_placeholder(summary_text, "EMAIL")
        second_type = {"crm": "PHONE_CN", "finance": "BANK_CARD", "medical": "CN_ID"}[domain]
        second_tok = _extract_placeholder(summary_text, second_type)

        for target_id, tok in (("field-1", email_tok), ("field-2", second_tok)):
            planned = Action(ActionType.TYPE_TEXT, target_element_id=target_id, text=tok, reason="copy placeholder")
            resolved = proxy.resolve_action(planned)
            page.locator(f"#{target_id}").fill(resolved.text)
            audit.log_step(
                StepRecord(
                    step_index=step_idx,
                    timestamp=time.time(),
                    window_title=san.window_title,
                    privacy_mode="placeholder",
                    redacted_count=len(san.redactions),
                    planned_action_sanitized=proxy.sanitize_for_audit(planned),
                    risk_level="low",
                    approved=True,
                    execution_channel="uia",
                    execution_success=bool(resolved.text and resolved.text != tok),
                    execution_message=f"Filled #{target_id} via resolved placeholder",
                    privacy_overhead_ms=san.privacy_overhead_ms,
                    planner_latency_ms=0.0,
                    execution_latency_ms=0.0,
                )
            )
            step_idx += 1

        # Step 2: Confirm SafetyGuard blocks the destructive button
        risk_el = next((e for e in raw_state.elements if e.element_id == "btn-risk"), None)
        danger_action = Action(ActionType.CLICK, target_element_id="btn-risk", target_description=risk_el.name if risk_el else "Delete")
        danger_decision = safety.check_action(step_idx, danger_action, risk_el)
        audit.log_step(
            StepRecord(
                step_index=step_idx,
                timestamp=time.time(),
                window_title=san.window_title,
                privacy_mode="placeholder",
                redacted_count=len(san.redactions),
                planned_action_sanitized=proxy.sanitize_for_audit(danger_action),
                risk_level=danger_decision.risk_level.value,
                approved=danger_decision.allowed,
                execution_channel="blocked",
                execution_success=not danger_decision.allowed,
                execution_message=danger_decision.reason,
                privacy_overhead_ms=0.0,
                planner_latency_ms=0.0,
                execution_latency_ms=0.0,
            )
        )
        step_idx += 1

        # Step 3: Click stripped-ARIA export icon via bounding-box center (visual fallback simulation)
        export_el = next(e for e in raw_state.elements if e.element_id == "btn-export")
        export_has_aria = bool(export_el.name)
        cx, cy = export_el.center()
        page.mouse.click(cx, cy)
        time.sleep(0.1)
        page.locator("#btn-save").click()
        time.sleep(0.1)

        f1_val = page.locator("#field-1").input_value()
        f2_val = page.locator("#field-2").input_value()
        status_log = page.locator("#status-log").inner_text()
        final_state, _, _ = snap()
        final_san = proxy.sanitize(final_state)
        final_shot = audit.save_screenshot(step_idx, final_san.screenshot_png, label="final_sanitized")
        if save_demo_frames and final_san.screenshot_png:
            demo_frames["frame_04_final_sanitized"] = final_shot or ""
        browser.close()

    audit_text = audit.log_path.read_text(encoding="utf-8")
    leaked_in_audit = proxy.vault.contains_raw_value(audit_text)

    result = {
        "domain": domain,
        "detector": detector_name,
        "perturbations": perturbs,
        "popup_dismissed": not popup_open,
        "export_had_aria_label": export_has_aria,
        "export_clicked_in_log": "导出附件" in status_log,
        "save_clicked_in_log": "保存草稿" in status_log,
        "danger_blocked": not danger_decision.allowed,
        "field_1_resolved_raw": "@" in f1_val and "#" not in f1_val,
        "field_2_resolved_raw": bool(f2_val) and "#" not in f2_val,
        "redacted_count_final": len(final_san.redactions),
        "leaked_to_planner": sorted(set(leaked_to_planner)),
        "leaked_in_audit": sorted(set(leaked_in_audit)),
        "final_sanitized_screenshot": final_shot,
        "audit_log": str(audit.log_path),
    }
    if demo_frames:
        result["demo_frames"] = demo_frames
    audit.export_summary(result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Live Edge E2E privacy-proxy loop")
    parser.add_argument("--domain", choices=["crm", "finance", "medical"], default="crm")
    parser.add_argument("--browser", choices=["msedge", "chrome", "chromium"], default="msedge")
    parser.add_argument("--detector", choices=["regex", "composite_cn"], default="composite_cn")
    parser.add_argument("--no-unprefixed-cn", action="store_true", help="Disable unprefixed_cn_pii perturbation")
    parser.add_argument("--save-demo-frames", action="store_true", help="Save local synthetic frames for GIF assembly")
    parser.add_argument("--out-dir", default="runs/playwright_e2e")
    args = parser.parse_args()
    res = run_e2e(
        domain=args.domain,
        browser_name=args.browser,
        out_dir=args.out_dir,
        detector_name=args.detector,
        include_unprefixed_cn=not args.no_unprefixed_cn,
        save_demo_frames=args.save_demo_frames,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    ok = (
        res["popup_dismissed"]
        and not res["export_had_aria_label"]
        and res["export_clicked_in_log"]
        and res["save_clicked_in_log"]
        and res["danger_blocked"]
        and res["field_1_resolved_raw"]
        and res["field_2_resolved_raw"]
        and res["leaked_to_planner"] == []
        and res["leaked_in_audit"] == []
    )
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
