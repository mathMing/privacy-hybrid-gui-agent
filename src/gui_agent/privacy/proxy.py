"""LocalPrivacyProxy: sanitizes UI tree + screenshots before planner calls and resolves actions locally."""

from __future__ import annotations

import io
import time
from copy import deepcopy

from PIL import Image, ImageDraw

from gui_agent.privacy.detectors import PIIDetector, RegexPIIDetector
from gui_agent.privacy.fusion import fuse_ocr_redactions
from gui_agent.privacy.ocr import OCRProvider
from gui_agent.privacy.vault import PrivacyVault
from gui_agent.schemas import (
    Action,
    BBox,
    PrivacyMode,
    RedactionRecord,
    SanitizedScreenState,
    ScreenState,
    UIElement,
)


class LocalPrivacyProxy:
    """Implements the 'available-but-invisible' local middleware pattern.

    Supports three evaluation modes:
      - none: passthrough baseline (no redaction)
      - blackout: replaces sensitive text with [REDACTED] and blacks out screenshot boxes
      - placeholder: replaces sensitive spans with typed reversible tokens (e.g. EMAIL#a1b2c3)
    """

    def __init__(
        self,
        mode: PrivacyMode | str = PrivacyMode.PLACEHOLDER,
        detector: PIIDetector | None = None,
        vault: PrivacyVault | None = None,
        ocr_provider: OCRProvider | None = None,
        redact_screenshots: bool = True,
        redact_ui_tree: bool = True,
    ) -> None:
        self.mode = PrivacyMode(mode)
        self.detector = detector or RegexPIIDetector()
        self.vault = vault or PrivacyVault()
        self.ocr_provider = ocr_provider
        self.redact_screenshots = redact_screenshots
        self.redact_ui_tree = redact_ui_tree

    def sanitize_text(
        self,
        text: str,
        element_id: str = "",
        field_name: str = "text",
        bbox: BBox = (0, 0, 0, 0),
        records: list[RedactionRecord] | None = None,
    ) -> str:
        if not text or self.mode == PrivacyMode.NONE:
            return text

        matches = self.detector.detect(text)
        if not matches:
            return text

        parts: list[str] = []
        cursor = 0
        for m in matches:
            parts.append(text[cursor : m.start])
            if self.mode == PrivacyMode.BLACKOUT:
                replacement = "[REDACTED]"
            else:
                replacement = self.vault.tokenize(m.entity_type, m.text)
            parts.append(replacement)
            cursor = m.end
            if records is not None:
                records.append(
                    RedactionRecord(
                        placeholder=replacement,
                        entity_type=m.entity_type,
                        element_id=element_id,
                        field_name=field_name,
                        bbox=bbox,
                    )
                )
        parts.append(text[cursor:])
        return "".join(parts)

    def sanitize(self, state: ScreenState) -> SanitizedScreenState:
        t0 = time.perf_counter()
        redactions: list[RedactionRecord] = []
        sanitized_elements: list[UIElement] = []
        boxes_to_mask: list[tuple[BBox, str]] = []

        for el in state.elements:
            new_el = deepcopy(el)
            if self.mode != PrivacyMode.NONE and self.redact_ui_tree:
                if el.is_password and el.value:
                    token = "[REDACTED]" if self.mode == PrivacyMode.BLACKOUT else self.vault.tokenize("PASSWORD", el.value)
                    new_el.value = token
                    rec = RedactionRecord(token, "PASSWORD", el.element_id, "value", el.bbox)
                    redactions.append(rec)
                    boxes_to_mask.append((el.bbox, token))
                else:
                    before_len = len(redactions)
                    new_el.name = self.sanitize_text(el.name, el.element_id, "name", el.bbox, redactions)
                    new_el.value = self.sanitize_text(el.value, el.element_id, "value", el.bbox, redactions)
                    if len(redactions) > before_len:
                        labels = " | ".join(r.placeholder for r in redactions[before_len:])
                        boxes_to_mask.append((el.bbox, labels))
            sanitized_elements.append(new_el)

        title = (
            self.sanitize_text(state.window_title, "window", "title", (0, 0, 0, 0), redactions)
            if self.mode != PrivacyMode.NONE and self.redact_ui_tree
            else state.window_title
        )

        # Fuse pixel-only PII detected by optional local OCR provider (IoU deduplicated vs UIA boxes)
        ocr_redacted_count = 0
        if self.ocr_provider is not None and self.mode != PrivacyMode.NONE and state.screenshot_png:
            ocr_spans = self.ocr_provider.extract(state.screenshot_png, state.width, state.height)
            uia_boxes = [box for box, _ in boxes_to_mask]
            ocr_records, ocr_masks = fuse_ocr_redactions(
                ocr_spans=ocr_spans,
                existing_boxes=uia_boxes,
                detector=self.detector,
                vault=self.vault,
                mode=self.mode,
            )
            redactions.extend(ocr_records)
            boxes_to_mask.extend(ocr_masks)
            ocr_redacted_count = len(ocr_records)

        screenshot_bytes = state.screenshot_png
        if (
            screenshot_bytes
            and self.mode != PrivacyMode.NONE
            and self.redact_screenshots
            and boxes_to_mask
        ):
            screenshot_bytes = self._mask_screenshot(screenshot_bytes, boxes_to_mask)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        meta = dict(state.metadata)
        meta["ocr_redacted_count"] = ocr_redacted_count
        return SanitizedScreenState(
            window_title=title,
            process_name=state.process_name,
            width=state.width,
            height=state.height,
            elements=sanitized_elements,
            screenshot_png=screenshot_bytes,
            mode=self.mode,
            redactions=redactions,
            privacy_overhead_ms=elapsed_ms,
            metadata=meta,
        )

    def _mask_screenshot(self, png_bytes: bytes, boxes: list[tuple[BBox, str]]) -> bytes:
        with Image.open(io.BytesIO(png_bytes)) as img:
            canvas = img.convert("RGB")
            draw = ImageDraw.Draw(canvas)
            for (l, t, r, b), label in boxes:
                cl = max(0, min(l, canvas.width - 1))
                ct = max(0, min(t, canvas.height - 1))
                cr = max(cl + 1, min(r, canvas.width))
                cb = max(ct + 1, min(b, canvas.height))
                if self.mode == PrivacyMode.BLACKOUT:
                    draw.rectangle([cl, ct, cr, cb], fill=(0, 0, 0))
                else:
                    draw.rectangle([cl, ct, cr, cb], fill=(28, 37, 54), outline=(56, 189, 248), width=2)
                    max_chars = max(12, (cr - cl - 8) // 6)
                    draw.text((cl + 4, ct + 12), label[:max_chars], fill=(224, 242, 254))
            buf = io.BytesIO()
            canvas.save(buf, format="PNG")
            return buf.getvalue()

    def resolve_action(self, action: Action) -> Action:
        """Resolve typed placeholders inside action text back into real values strictly in local memory."""
        resolved = deepcopy(action)
        if self.mode == PrivacyMode.PLACEHOLDER and resolved.text:
            resolved.text = self.vault.resolve_text(resolved.text)
        return resolved

    def sanitize_for_audit(self, action: Action) -> dict:
        """Ensure audit payloads never contain raw secrets from the vault."""
        payload = action.to_dict()
        if payload.get("text"):
            payload["text"] = self.sanitize_text(str(payload["text"]), element_id="audit", field_name="text")
        if payload.get("reason"):
            payload["reason"] = self.sanitize_text(str(payload["reason"]), element_id="audit", field_name="reason")
        return payload
