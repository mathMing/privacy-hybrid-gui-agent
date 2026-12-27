"""Pluggable PII detectors tailored for UI strings, OCR snippets, and Accessibility trees."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Iterable

from gui_agent.schemas import PIIMatch


class PIIDetector(ABC):
    """Interface for on-device PII detectors (regex, ONNX NER, screenpipe/pii-redactor, etc.)."""

    @abstractmethod
    def detect(self, text: str) -> list[PIIMatch]:
        raise NotImplementedError


# Ordered by specificity so longer/structured tokens win overlap resolution.
# Tuple format: (entity_type, regex_pattern, confidence, capture_group_index)
_DEFAULT_PATTERNS: list[tuple[str, str, float, int]] = [
    ("API_KEY", r"\b(?:sk|pk|ghp|hf|AIza)[-_A-Za-z0-9]{16,}\b", 0.98, 0),
    ("EMAIL", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", 0.97, 0),
    ("CN_ID", r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)", 0.95, 0),
    ("PHONE_CN", r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)", 0.94, 0),
    ("PHONE_INTL", r"(?<!\d)\+?\d{1,3}[-.\s]\(?\d{2,4}\)?[-.\s]\d{3,4}[-.\s]\d{4}(?!\d)", 0.85, 0),
    ("BANK_CARD", r"(?<!\d)(?:\d{4}[-\s]?){3}\d{4}(?!\d)", 0.88, 0),
    ("IPV4", r"(?<!\d)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\d)", 0.82, 0),
    ("PASSWORD_HINT", r"(?:password|密码)\s*[:=：]\s*(\S+)", 0.92, 1),
    ("AMOUNT_CNY", r"(?:¥|￥|RMB\s?)\d{1,3}(?:,\d{3})*(?:\.\d{1,2})?|(?:¥|￥)\d+(?:\.\d{1,2})?", 0.80, 0),
    # Heuristic labeled name pattern for Chinese/English UI fields ("姓名: 张三", "Name: Alice Wang")
    ("PERSON_NAME", r"(?:姓名|联系人|收件人)\s*[:：]\s*([\u4e00-\u9fa5]{2,4})", 0.78, 1),
    ("PERSON_NAME", r"(?:Name|Recipient|Customer)\s*[:=]\s*([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})", 0.76, 1),
]


class RegexPIIDetector(PIIDetector):
    """Fast deterministic baseline detector covering common Chinese & English UI PII."""

    def __init__(
        self,
        patterns: list[tuple[str, str, float, int]] | None = None,
        min_confidence: float = 0.6,
    ) -> None:
        self.min_confidence = min_confidence
        raw = patterns if patterns is not None else _DEFAULT_PATTERNS
        self._compiled = [
            (entity_type, re.compile(pattern), conf, group_idx)
            for entity_type, pattern, conf, group_idx in raw
            if conf >= min_confidence
        ]

    def detect(self, text: str) -> list[PIIMatch]:
        if not text:
            return []
        matches: list[PIIMatch] = []
        for entity_type, regex, conf, group_idx in self._compiled:
            for m in regex.finditer(text):
                span = m.group(group_idx)
                if not span:
                    continue
                start, end = m.span(group_idx)
                matches.append(
                    PIIMatch(
                        entity_type=entity_type,
                        text=span,
                        start=start,
                        end=end,
                        confidence=conf,
                        source="regex",
                    )
                )
        return resolve_overlaps(matches)


class CompositePIIDetector(PIIDetector):
    """Combines multiple detectors (e.g., Regex + future local ONNX / screenpipe-pii-redactor)."""

    def __init__(self, detectors: Iterable[PIIDetector]) -> None:
        self.detectors = list(detectors)

    def detect(self, text: str) -> list[PIIMatch]:
        if not text:
            return []
        all_matches: list[PIIMatch] = []
        for det in self.detectors:
            all_matches.extend(det.detect(text))
        return resolve_overlaps(all_matches)


def resolve_overlaps(matches: list[PIIMatch]) -> list[PIIMatch]:
    """Keep non-overlapping spans, preferring higher confidence then longer span."""
    ordered = sorted(
        matches,
        key=lambda m: (-m.confidence, -(m.end - m.start), m.start),
    )
    selected: list[PIIMatch] = []
    for cand in ordered:
        if any(not (cand.end <= s.start or cand.start >= s.end) for s in selected):
            continue
        selected.append(cand)
    return sorted(selected, key=lambda m: m.start)
