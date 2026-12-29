"""In-memory session vault mapping typed placeholders to raw PII values."""

from __future__ import annotations

import hashlib
import re
import secrets


# Use ASCII-aware boundaries so placeholders embedded inside CJK text (e.g. "患者PERSON_NAME#a1b2c3明日")
# resolve cleanly, since Python's `\b` treats CJK characters as `\w`.
PLACEHOLDER_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*#[0-9a-f]{6}(?![0-9a-fA-F])")


class PrivacyVault:
    """Maintains consistent bidirectional mapping within a single session without persisting raw values.

    Example:
        "13800138000" -> "PHONE_CN#a1b2c3"
    """

    def __init__(self, session_salt: str | None = None) -> None:
        self._salt = session_salt or secrets.token_hex(16)
        self._raw_to_token: dict[tuple[str, str], str] = {}
        self._token_to_raw: dict[str, str] = {}

    def tokenize(self, entity_type: str, raw_value: str) -> str:
        key = (entity_type, raw_value)
        if key in self._raw_to_token:
            return self._raw_to_token[key]

        digest = hashlib.sha256(f"{self._salt}:{entity_type}:{raw_value}".encode("utf-8")).hexdigest()
        short = digest[:6]
        token = f"{entity_type}#{short}"

        # Guard against rare 24-bit prefix collision
        suffix = 0
        while token in self._token_to_raw and self._token_to_raw[token] != raw_value:
            suffix += 1
            digest = hashlib.sha256(
                f"{self._salt}:{entity_type}:{raw_value}:{suffix}".encode("utf-8")
            ).hexdigest()
            token = f"{entity_type}#{digest[:6]}"

        self._raw_to_token[key] = token
        self._token_to_raw[token] = raw_value
        return token

    def resolve_text(self, text: str) -> str:
        """Replace known placeholders back into raw values strictly in local memory."""
        if not text:
            return text
        return PLACEHOLDER_RE.sub(lambda m: self._token_to_raw.get(m.group(0), m.group(0)), text)

    def contains_raw_value(self, text: str) -> list[str]:
        """Audit helper returning entity types (never raw values) leaked in text."""
        leaked_types: list[str] = []
        for (entity_type, raw_value), _ in self._raw_to_token.items():
            if raw_value and raw_value in text:
                leaked_types.append(entity_type)
        return leaked_types

    def stats(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entity_type, _ in self._raw_to_token:
            counts[entity_type] = counts.get(entity_type, 0) + 1
        return counts

    def clear(self) -> None:
        self._raw_to_token.clear()
        self._token_to_raw.clear()
