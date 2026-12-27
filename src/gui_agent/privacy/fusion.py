"""Geometry-aware fusion aligning UIA accessibility-tree redactions with local OCR spans."""

from __future__ import annotations

from gui_agent.privacy.detectors import PIIDetector
from gui_agent.privacy.ocr import OCRSpan
from gui_agent.privacy.vault import PrivacyVault
from gui_agent.schemas import BBox, PrivacyMode, RedactionRecord


def bbox_area(b: BBox) -> int:
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def bbox_intersection(a: BBox, b: BBox) -> int:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    return max(0, ix2 - ix1) * max(0, iy2 - iy1)


def bbox_iou(a: BBox, b: BBox) -> float:
    inter = bbox_intersection(a, b)
    if inter == 0:
        return 0.0
    union = bbox_area(a) + bbox_area(b) - inter
    return inter / union if union > 0 else 0.0


def bbox_containment(inner: BBox, outer: BBox) -> float:
    area_in = bbox_area(inner)
    if area_in == 0:
        return 0.0
    return bbox_intersection(inner, outer) / area_in


def is_already_covered(
    ocr_box: BBox,
    covered_boxes: list[BBox],
    iou_threshold: float = 0.5,
    containment_threshold: float = 0.7,
) -> bool:
    """Return True if ocr_box largely overlaps an already masked UIA box."""
    for existing in covered_boxes:
        if bbox_iou(ocr_box, existing) >= iou_threshold:
            return True
        if bbox_containment(ocr_box, existing) >= containment_threshold:
            return True
    return False


def fuse_ocr_redactions(
    ocr_spans: list[OCRSpan],
    existing_boxes: list[BBox],
    detector: PIIDetector,
    vault: PrivacyVault,
    mode: PrivacyMode,
    iou_threshold: float = 0.5,
    containment_threshold: float = 0.7,
) -> tuple[list[RedactionRecord], list[tuple[BBox, str]]]:
    """Detect PII in OCR spans not covered by UIA boxes and produce unified vault records & masks."""
    if mode == PrivacyMode.NONE or not ocr_spans:
        return ([], [])

    new_records: list[RedactionRecord] = []
    new_masks: list[tuple[BBox, str]] = []
    covered = list(existing_boxes)

    for idx, span in enumerate(ocr_spans, start=1):
        if is_already_covered(span.bbox, covered, iou_threshold, containment_threshold):
            continue
        matches = detector.detect(span.text)
        if not matches:
            continue
        placeholders: list[str] = []
        for m in matches:
            token = "[REDACTED]" if mode == PrivacyMode.BLACKOUT else vault.tokenize(m.entity_type, m.text)
            placeholders.append(token)
            new_records.append(
                RedactionRecord(
                    placeholder=token,
                    entity_type=m.entity_type,
                    element_id=f"ocr_{idx}",
                    field_name="ocr_pixel",
                    bbox=span.bbox,
                )
            )
        new_masks.append((span.bbox, " | ".join(placeholders)))
        covered.append(span.bbox)

    return (new_records, new_masks)
