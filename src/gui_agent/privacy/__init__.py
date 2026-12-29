"""Privacy layer: pluggable PII detection, session vault, and screenshot/UI-tree proxy."""

from gui_agent.privacy.cn_ner import ChineseContextualPIIDetector, TransformerNERDetector, build_detector
from gui_agent.privacy.detectors import CompositePIIDetector, PIIDetector, RegexPIIDetector
from gui_agent.privacy.fusion import bbox_containment, bbox_iou, fuse_ocr_redactions
from gui_agent.privacy.ocr import MockOCRProvider, OCRProvider, OCRSpan, RapidOCRProvider
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.privacy.vault import PrivacyVault

__all__ = [
    "PIIDetector",
    "RegexPIIDetector",
    "CompositePIIDetector",
    "ChineseContextualPIIDetector",
    "TransformerNERDetector",
    "build_detector",
    "OCRProvider",
    "OCRSpan",
    "MockOCRProvider",
    "RapidOCRProvider",
    "bbox_iou",
    "bbox_containment",
    "fuse_ocr_redactions",
    "PrivacyVault",
    "LocalPrivacyProxy",
]
