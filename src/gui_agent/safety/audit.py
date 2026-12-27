"""Structured JSONL audit logger with optional sanitized screenshot storage."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from gui_agent.schemas import StepRecord


class AuditLogger:
    """Writes one JSON object per step into runs/<session_id>/audit.jsonl."""

    def __init__(
        self,
        output_dir: str | Path = "runs",
        session_id: str | None = None,
        save_sanitized_screenshots: bool = True,
    ) -> None:
        self.session_id = session_id or f"session_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        self.session_dir = Path(output_dir) / self.session_id
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.session_dir / "audit.jsonl"
        self.save_sanitized_screenshots = save_sanitized_screenshots
        self.records: list[StepRecord] = []

    def save_screenshot(self, step_index: int, png_bytes: bytes | None, label: str = "sanitized") -> str | None:
        if not png_bytes or not self.save_sanitized_screenshots:
            return None
        path = self.session_dir / f"step_{step_index:03d}_{label}.png"
        path.write_bytes(png_bytes)
        return str(path)

    def log_step(self, record: StepRecord) -> None:
        self.records.append(record)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")

    def export_summary(self, extra: dict | None = None) -> Path:
        total = len(self.records)
        succeeded = sum(1 for r in self.records if r.execution_success)
        uia_hits = sum(1 for r in self.records if r.execution_channel == "uia")
        visual_hits = sum(1 for r in self.records if r.execution_channel == "visual")
        summary = {
            "session_id": self.session_id,
            "total_steps": total,
            "succeeded_steps": succeeded,
            "uia_hits": uia_hits,
            "visual_hits": visual_hits,
            "avg_privacy_overhead_ms": round(
                sum(r.privacy_overhead_ms for r in self.records) / total, 2
            )
            if total
            else 0.0,
            "avg_planner_latency_ms": round(
                sum(r.planner_latency_ms for r in self.records) / total, 2
            )
            if total
            else 0.0,
            "audit_log_path": str(self.log_path),
        }
        if extra:
            summary.update(extra)
        summary_path = self.session_dir / "summary.json"
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary_path
