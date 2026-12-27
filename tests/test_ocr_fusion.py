from __future__ import annotations

import io

from PIL import Image

from gui_agent.perception.mock import build_synthetic_crm_state
from gui_agent.privacy import (
    LocalPrivacyProxy,
    MockOCRProvider,
    OCRSpan,
    PrivacyVault,
    RegexPIIDetector,
    bbox_containment,
    bbox_iou,
    fuse_ocr_redactions,
)
from gui_agent.schemas import PrivacyMode


def test_bbox_geometry_helpers() -> None:
    a = (0, 0, 100, 100)
    b = (50, 0, 150, 100)
    assert round(bbox_iou(a, b), 4) == round(5000 / 15000, 4)
    assert bbox_containment((10, 10, 90, 90), a) == 1.0
    assert bbox_iou((0, 0, 10, 10), (200, 200, 220, 220)) == 0.0


def test_ocr_fusion_deduplicates_uia_and_catches_pixel_only_pii() -> None:
    state = build_synthetic_crm_state()
    pixel_only_phone = "13799998888"
    pixel_only_box = (40, 500, 420, 540)

    ocr = MockOCRProvider(
        spans=[
            # Heavily overlaps UIA e1 box -> should be deduplicated
            OCRSpan(text="Email: alice.demo@example.invalid", bbox=(45, 82, 650, 120)),
            # Pixel-only watermark sharing the same email + a brand new phone number
            OCRSpan(
                text=f"Watermark alice.demo@example.invalid / {pixel_only_phone}",
                bbox=pixel_only_box,
            ),
        ]
    )
    proxy = LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER, ocr_provider=ocr)
    san = proxy.sanitize(state)

    assert san.metadata["ocr_redacted_count"] == 2
    ocr_recs = [r for r in san.redactions if r.field_name == "ocr_pixel"]
    assert {r.entity_type for r in ocr_recs} == {"EMAIL", "PHONE_CN"}

    # Same email across UIA and pixel OCR must share the exact same vault token
    uia_email = next(r for r in san.redactions if r.field_name != "ocr_pixel" and r.entity_type == "EMAIL")
    ocr_email = next(r for r in ocr_recs if r.entity_type == "EMAIL")
    assert uia_email.placeholder == ocr_email.placeholder

    # Pixel region for OCR-only PII must actually be masked in screenshot bytes
    assert san.screenshot_png is not None and state.screenshot_png is not None
    with Image.open(io.BytesIO(state.screenshot_png)) as raw_img, Image.open(
        io.BytesIO(san.screenshot_png)
    ) as san_img:
        assert raw_img.getpixel((100, 520)) != san_img.getpixel((100, 520))

    # Sanity check direct fusion helper with explicit blackout mode
    recs, masks = fuse_ocr_redactions(
        ocr_spans=[OCRSpan(text=pixel_only_phone, bbox=pixel_only_box)],
        existing_boxes=[],
        detector=RegexPIIDetector(),
        vault=PrivacyVault(),
        mode=PrivacyMode.BLACKOUT,
    )
    assert recs[0].placeholder == "[REDACTED]"
    assert masks[0][0] == pixel_only_box
