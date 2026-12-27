"""Pluggable on-device OCR providers for detecting pixel-only PII omitted from UIA trees."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from gui_agent.schemas import BBox


@dataclass
class OCRSpan:
    text: str
    bbox: BBox
    confidence: float = 0.95


class OCRProvider(ABC):
    """Interface for local OCR engines (RapidOCR, PaddleOCR, Tesseract, or mock)."""

    @abstractmethod
    def extract(self, screenshot_png: bytes, width: int, height: int) -> list[OCRSpan]:
        raise NotImplementedError


class MockOCRProvider(OCRProvider):
    """Deterministic OCR provider for testing pixel-only PII fusion offline."""

    def __init__(self, spans: list[OCRSpan]) -> None:
        self.spans = list(spans)

    def extract(self, screenshot_png: bytes, width: int, height: int) -> list[OCRSpan]:
        return list(self.spans)


class RapidOCRProvider(OCRProvider):
    """Optional local RapidOCR backend (lazy import: `pip install rapidocr-onnxruntime`)."""

    def __init__(self, min_confidence: float = 0.5) -> None:
        self.min_confidence = min_confidence
        self._engine = None

    def _get_engine(self):
        if self._engine is None:
            try:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore
            except ImportError as exc:
                raise RuntimeError(
                    "RapidOCRProvider requires optional package `rapidocr-onnxruntime`."
                ) from exc
            self._engine = RapidOCR()
        return self._engine

    def extract(self, screenshot_png: bytes, width: int, height: int) -> list[OCRSpan]:
        engine = self._get_engine()
        result, _ = engine(screenshot_png)
        if not result:
            return []
        spans: list[OCRSpan] = []
        for item in result:
            pts, text, conf = item[0], str(item[1]), float(item[2])
            if conf < self.min_confidence or not text.strip():
                continue
            xs = [int(p[0]) for p in pts]
            ys = [int(p[1]) for p in pts]
            bbox = (max(0, min(xs)), max(0, min(ys)), min(width, max(xs)), min(height, max(ys)))
            spans.append(OCRSpan(text=text, bbox=bbox, confidence=conf))
        return spans
