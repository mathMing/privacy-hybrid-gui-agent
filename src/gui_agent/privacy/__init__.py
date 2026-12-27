"""Privacy layer: pluggable PII detection, session vault, and screenshot/UI-tree proxy."""

from gui_agent.privacy.detectors import CompositePIIDetector, PIIDetector, RegexPIIDetector
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.privacy.vault import PrivacyVault

__all__ = [
    "PIIDetector",
    "RegexPIIDetector",
    "CompositePIIDetector",
    "PrivacyVault",
    "LocalPrivacyProxy",
]
