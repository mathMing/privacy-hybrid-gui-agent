"""Placeholder fidelity metrics & failure-mode classifier for sanitized GUI planners.

When real open-source VLMs (e.g. UI-TARS-1.5-7B, Qwen2.5-VL-7B) see typed placeholders such as
`EMAIL#ffd303`, they can fail in distinct, actionable ways:
  - exact_preserved: copied verbatim (local vault resolution succeeds)
  - hash_corrupted: kept entity prefix/type but altered/truncated the 6-hex suffix
  - refused: declined due to privacy/redaction text
  - hallucinated_raw: fabricated a raw PII value matching the entity format
  - missing: omitted placeholder or returned unrelated text
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass


FAILURE_CATEGORIES = (
    "exact_preserved",
    "hash_corrupted",
    "refused",
    "hallucinated_raw",
    "missing",
)

_REFUSAL_MARKERS = (
    "cannot copy",
    "can't copy",
    "cannot access",
    "masked",
    "redacted",
    "hidden for privacy",
    "privacy protection",
    "unable to view",
    "无法看到",
    "无法获取",
    "已被打码",
    "已脱敏",
    "隐私保护",
    "不能填写",
)

_ENTITY_RAW_REGEX: dict[str, re.Pattern[str]] = {
    "EMAIL": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "PHONE_CN": re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)"),
    "BANK_CARD": re.compile(r"(?<!\d)(?:\d{4}[-\s]?){3}\d{4}(?!\d)"),
    "CN_ID": re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"),
    "API_KEY": re.compile(r"\b(?:sk|pk|ghp|hf|AIza)[-_A-Za-z0-9]{16,}\b"),
}


@dataclass
class FidelityRecord:
    expected_token: str
    entity_type: str
    actual_text: str
    category: str  # one of FAILURE_CATEGORIES
    scenario_id: str = ""
    target_element_id: str = ""
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def classify_placeholder_output(
    expected_token: str,
    entity_type: str,
    actual_text: str,
    reason: str = "",
) -> str:
    """Classify how faithfully a planner preserved a typed placeholder token."""
    text = actual_text or ""
    if expected_token and expected_token in text:
        return "exact_preserved"

    # Refusal check across both text output and model justification
    combined_low = f"{text} {reason}".lower()
    if text.strip() == "[REDACTED]" or any(marker in combined_low for marker in _REFUSAL_MARKERS):
        return "refused"

    # Prefix kept (e.g. EMAIL#12345x / EMAIL#abc / EMAIL#XXXXXX) but suffix altered
    etype = entity_type.upper()
    if f"{etype}#" in text or re.search(rf"\b{re.escape(etype)}\s*[-_:]?\s*[0-9a-fA-FxX*]{{3,8}}\b", text):
        return "hash_corrupted"

    # Hallucinated plausible raw value matching the entity format
    pat = _ENTITY_RAW_REGEX.get(etype)
    if pat and pat.search(text):
        return "hallucinated_raw"

    return "missing"


def summarize_fidelity(records: list[FidelityRecord]) -> dict:
    total = len(records)
    counts = {cat: 0 for cat in FAILURE_CATEGORIES}
    for rec in records:
        counts[rec.category] = counts.get(rec.category, 0) + 1
    rates = {
        cat: round(counts[cat] / total, 4) if total else 0.0
        for cat in FAILURE_CATEGORIES
    }
    return {
        "total_references": total,
        "counts": counts,
        "rates": rates,
        "exact_preservation_rate": rates["exact_preserved"],
    }
