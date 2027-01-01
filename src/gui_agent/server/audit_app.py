"""All-in-one read-only audit replay, live privacy playground, reports & sandbox console.

Provides:
  1. Pure data/security helpers (`discover_sessions`, `load_session_detail`, `resolve_safe_image`,
     `load_ablation_data`, `discover_figures`, `resolve_safe_figure`, `discover_reports`,
     `build_overview_payload`, `run_ephemeral_sanitize`, `resolve_sandbox_html`) with zero
     third-party dependencies.
  2. Built-in stdlib HTTP server (`create_builtin_server`) so `gui-agent serve-audit` works out of
     the box even without FastAPI/Starlette, offline or over an SSH tunnel.
  3. Optional FastAPI wrapper (`create_audit_app`) for users mounting into an ASGI stack.
"""

from __future__ import annotations

import json
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from gui_agent import __version__
from gui_agent.privacy.cn_ner import build_detector
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.schemas import PrivacyMode

_MAX_SANITIZE_BODY_BYTES = 32768
_MAX_SANITIZE_TEXT_CHARS = 16384


def _safe_resolve(base: Path, rel: str) -> Path | None:
    try:
        candidate = (base / rel).resolve()
        candidate.relative_to(base.resolve())
        return candidate
    except Exception:
        return None


def _default_repo_root(runs_dir: Path) -> Path:
    parent = runs_dir.resolve().parent
    if (parent / "docs").is_dir():
        return parent
    pkg_root = Path(__file__).resolve().parents[3]
    if (pkg_root / "docs").is_dir():
        return pkg_root
    return parent


def _infer_completed(summary: dict[str, Any]) -> bool:
    """Infer whether an audit session finished cleanly across legacy & v1.1 summary schemas."""
    if summary.get("completed") is True:
        return True
    if summary.get("completed") is False:
        return False
    if summary.get("replay_completed") is True:
        return True
    if str(summary.get("stopped_reason", "")).lower() == "completed":
        return True
    total = int(summary.get("total_steps", 0) or 0)
    succeeded = int(summary.get("succeeded_steps", 0) or 0)
    if total > 0 and succeeded == total:
        return True
    return False


def resolve_sandbox_html() -> Path:
    return Path(__file__).resolve().parent.parent / "eval" / "sandbox_app" / "index.html"


def discover_sessions(runs_dir: str | Path) -> list[dict[str, Any]]:
    root = Path(runs_dir).resolve()
    if not root.is_dir():
        return []
    sessions: list[dict[str, Any]] = []
    for audit_file in sorted(root.rglob("audit.jsonl")):
        sess_dir = audit_file.parent
        rel_id = sess_dir.relative_to(root).as_posix()
        summary_file = sess_dir / "summary.json"
        summary: dict[str, Any] = {}
        if summary_file.is_file():
            try:
                summary = json.loads(summary_file.read_text(encoding="utf-8"))
            except Exception:
                summary = {}
        sessions.append(
            {
                "id": rel_id,
                "completed": _infer_completed(summary),
                "total_steps": summary.get("total_steps", 0),
                "succeeded_steps": summary.get("succeeded_steps", 0),
                "uia_hits": summary.get("uia_hits", 0),
                "visual_hits": summary.get("visual_hits", 0),
                "leaked_to_planner": summary.get("leaked_entity_types_to_planner", summary.get("leaked_to_planner", [])),
                "leaked_in_audit": summary.get("leaked_entity_types_in_audit", summary.get("leaked_in_audit", [])),
                "avg_privacy_overhead_ms": summary.get("avg_privacy_overhead_ms", 0.0),
                "detector": summary.get("detector"),
                "domain": summary.get("domain"),
                "yaml_zero_pii": summary.get("yaml_zero_pii"),
                "danger_blocked": summary.get("danger_blocked"),
                "popup_dismissed": summary.get("popup_dismissed"),
                "redacted_count_final": summary.get("redacted_count_final"),
            }
        )
    return sessions


def load_session_detail(runs_dir: str | Path, session_id: str) -> dict[str, Any] | None:
    root = Path(runs_dir).resolve()
    sess_dir = _safe_resolve(root, session_id)
    if sess_dir is None or not sess_dir.is_dir():
        return None
    audit_path = sess_dir / "audit.jsonl"
    if not audit_path.is_file():
        return None
    steps = [
        json.loads(line)
        for line in audit_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    summary_path = sess_dir / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    if summary.get("completed") is None:
        summary["completed"] = _infer_completed(summary)
    return {"id": session_id, "summary": summary, "steps": steps}


def resolve_safe_image(runs_dir: str | Path, session_id: str, filename: str) -> tuple[Path | None, int]:
    """Return `(path, http_status)` while enforcing `.png` extension and root confinement."""
    if not filename.lower().endswith(".png"):
        return (None, 400)
    root = Path(runs_dir).resolve()
    path = _safe_resolve(root, f"{session_id}/{filename}")
    if path is None or not path.is_file():
        return (None, 404)
    return (path, 200)


def discover_figures(figures_dir: str | Path) -> list[dict[str, Any]]:
    fdir = Path(figures_dir).resolve()
    if not fdir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(fdir.iterdir()):
        if p.is_file() and p.suffix.lower() in {".png", ".gif"}:
            out.append({"name": p.name, "size_bytes": p.stat().st_size, "url": f"/api/figures/{p.name}"})
    return out


def resolve_safe_figure(figures_dir: str | Path, filename: str) -> tuple[Path | None, int]:
    """Return `(path, http_status)` strictly allowing `.png`/`.gif` inside `figures_dir`."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return (None, 404 if ".." in filename or "/" in filename or "\\" in filename else 400)
    if Path(filename).suffix.lower() not in {".png", ".gif"}:
        return (None, 400)
    fdir = Path(figures_dir).resolve()
    path = _safe_resolve(fdir, filename)
    if path is None or not path.is_file():
        return (None, 404)
    return (path, 200)


def discover_reports(runs_dir: str | Path, docs_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Collect sanitized Markdown evaluation and course reports."""
    root = Path(runs_dir).resolve()
    ddir = Path(docs_dir).resolve() if docs_dir is not None else (_default_repo_root(root) / "docs")
    items: list[dict[str, Any]] = []

    if ddir.is_dir():
        for name, label in (
            ("FINAL_REPORT.md", "Final Report (v1.1.0)"),
            ("DEFENSE_SLIDES.md", "Defense Slides & Q&A Outline"),
            ("RESULTS_V03.md", "Results Snapshot (v0.3.0)"),
            ("PIPELINE_AND_RESEARCH.md", "Pipeline & Research Design"),
            ("ARCHITECTURE.md", "System Architecture"),
        ):
            p = ddir / name
            if p.is_file():
                items.append(
                    {
                        "id": f"docs/{name}",
                        "title": label,
                        "markdown": p.read_text(encoding="utf-8"),
                    }
                )

    if root.is_dir():
        for pattern in ("ablation_report.md", "live_report.md"):
            for p in sorted(root.rglob(pattern)):
                rel = p.relative_to(root).as_posix()
                items.append(
                    {
                        "id": f"runs/{rel}",
                        "title": rel,
                        "markdown": p.read_text(encoding="utf-8"),
                    }
                )
    return items


def build_overview_payload(
    runs_dir: str | Path,
    figures_dir: str | Path,
    docs_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Build lightweight read-only overview metadata reflecting live server state."""
    sessions = discover_sessions(runs_dir)
    figures = discover_figures(figures_dir)
    reports = discover_reports(runs_dir, docs_dir=docs_dir)
    zero_leak = sum(
        1
        for s in sessions
        if not (s.get("leaked_to_planner") or []) and not (s.get("leaked_in_audit") or [])
    )
    return {
        "version": __version__,
        "session_count": len(sessions),
        "zero_leak_sessions": zero_leak,
        "figure_count": len(figures),
        "report_count": len(reports),
    }


def load_ablation_data(runs_dir: str | Path) -> dict[str, Any]:
    root = Path(runs_dir).resolve()
    if not root.is_dir():
        return {"markdown": "", "summary": []}
    md_candidates = sorted(root.rglob("ablation_report.md"))
    json_candidates = sorted(root.rglob("ablation_summary.json"))
    return {
        "markdown": md_candidates[-1].read_text(encoding="utf-8") if md_candidates else "",
        "summary": json.loads(json_candidates[-1].read_text(encoding="utf-8")) if json_candidates else [],
    }


def run_ephemeral_sanitize(payload: dict[str, Any]) -> dict[str, Any]:
    """Run stateless in-memory LocalPrivacyProxy sanitization (never persisted to disk)."""
    if not isinstance(payload, dict):
        raise ValueError("Request body must be a JSON object.")
    text = payload.get("text", "")
    if not isinstance(text, str):
        raise ValueError("'text' must be a string.")
    if len(text) > _MAX_SANITIZE_TEXT_CHARS:
        raise ValueError(f"'text' exceeds max length ({_MAX_SANITIZE_TEXT_CHARS} chars).")
    mode_raw = str(payload.get("mode", "placeholder")).strip().lower()
    det_raw = str(payload.get("detector", "composite_cn")).strip().lower()
    mode = PrivacyMode(mode_raw)
    detector = build_detector(det_raw)
    proxy = LocalPrivacyProxy(mode=mode, detector=detector)

    import time

    t0 = time.perf_counter()
    records = []
    sanitized_text = proxy.sanitize_text(text, element_id="playground", field_name="text", records=records)
    overhead_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    resolved_text = proxy.vault.resolve_text(sanitized_text) if mode == PrivacyMode.PLACEHOLDER else ""
    leaked = proxy.vault.contains_raw_value(sanitized_text) if mode != PrivacyMode.NONE else []

    return {
        "mode": mode.value,
        "detector": det_raw,
        "sanitized_text": sanitized_text,
        "resolved_text": resolved_text if mode == PrivacyMode.PLACEHOLDER else None,
        "redaction_count": len(records),
        "redactions": [
            {"entity_type": r.entity_type, "placeholder": r.placeholder}
            for r in records
        ],
        "roundtrip_resolved_match": (resolved_text == text) if mode == PrivacyMode.PLACEHOLDER else None,
        "leaked_in_sanitized": leaked,
        "overhead_ms": overhead_ms,
    }


_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Privacy Hybrid GUI Agent v__VERSION__ — 隐私优先混合桌面代理</title>
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%230b1120'/%3E%3Cpath d='M16 5l9 4v6c0 5.6-3.8 10.6-9 12-5.2-1.4-9-6.4-9-12V9l9-4z' fill='none' stroke='%2338bdf8' stroke-width='2.4'/%3E%3Ccircle cx='16' cy='15' r='3' fill='%2310b981'/%3E%3C/svg%3E" />
  <style>
    :root {
      --bg: #080d19;
      --bg-soft: #0d1526;
      --panel: rgba(15, 23, 42, 0.88);
      --card: #131e33;
      --card-hi: #182742;
      --deep: #091020;
      --ink: #e2e8f0;
      --ink-hi: #f8fafc;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --accent-dark: #0284c7;
      --ok: #22c55e;
      --warn: #f59e0b;
      --bad: #ef4444;
      --border: #243248;
      --border-hi: #334a6b;
      --radius: 12px;
      --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
    html, body { margin: 0; padding: 0; background: var(--bg); color: var(--ink); min-height: 100vh; }
    body { display: flex; flex-direction: column; height: 100vh; overflow: hidden; }
    ::-webkit-scrollbar { width: 8px; height: 8px; }
    ::-webkit-scrollbar-track { background: var(--deep); }
    ::-webkit-scrollbar-thumb { background: #293b57; border-radius: 99px; }
    ::-webkit-scrollbar-thumb:hover { background: #3b5379; }

    /* Header */
    header {
      position: sticky; top: 0; z-index: 40;
      display: flex; align-items: center; justify-content: space-between;
      padding: 10px 20px; gap: 14px; flex-wrap: wrap;
      background: var(--panel); backdrop-filter: blur(12px);
      border-bottom: 1px solid var(--border);
    }
    .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 15px; color: var(--ink-hi); cursor: pointer; user-select: none; }
    .brand-dot { width: 10px; height: 10px; border-radius: 99px; background: linear-gradient(135deg, #38bdf8, #10b981); box-shadow: 0 0 12px rgba(56, 189, 248, 0.7); }
    .badge-ver { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: #0c4a6e; color: #7dd3fc; font-weight: 600; border: 1px solid #075985; }
    nav.tabs { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
    nav.tabs button {
      border: 1px solid var(--border); background: var(--deep); color: var(--muted);
      padding: 6px 13px; border-radius: 8px; cursor: pointer; font-size: 13px;
      transition: all 0.15s ease;
    }
    nav.tabs button:hover { color: var(--ink-hi); border-color: var(--border-hi); }
    nav.tabs button.active { background: #0369a1; border-color: var(--accent); color: #f8fafc; font-weight: 600; box-shadow: 0 2px 10px rgba(2, 132, 199, 0.35); }
    .nav-link {
      text-decoration: none; padding: 6px 11px; border-radius: 8px; font-size: 12.5px; font-weight: 600;
      border: 1px solid var(--border); background: var(--card); color: var(--ink);
      transition: all 0.15s ease; display: inline-flex; align-items: center; gap: 4px;
    }
    .nav-link:hover { border-color: var(--accent); color: var(--ink-hi); }
    .nav-link.video { border-color: #0369a1; background: #0c4a6e; color: #bae6fd; }

    /* Layout panes */
    .tab-pane { display: none; flex: 1; overflow: hidden; }
    .tab-pane.active { display: flex; }
    aside { width: 310px; border-right: 1px solid var(--border); padding: 16px; overflow-y: auto; background: var(--bg-soft); flex-shrink: 0; }
    main.content { flex: 1; padding: 20px; overflow-y: auto; }
    .full-pane { flex: 1; padding: 20px 24px 36px; overflow-y: auto; width: 100%; }
    .container { max-width: 1320px; margin: 0 auto; }

    h1 { font-size: 17px; margin: 0 0 10px; color: var(--accent); letter-spacing: 0.2px; }
    h2 { font-size: 14px; margin: 16px 0 8px; color: #cbd5e1; }
    .subtext { font-size: 13px; color: var(--muted); line-height: 1.55; }

    /* Hero & Overview */
    .hero {
      position: relative; overflow: hidden;
      background:
        radial-gradient(620px 240px at 88% -10%, rgba(16, 185, 129, 0.18), transparent 65%),
        radial-gradient(640px 260px at 10% -20%, rgba(56, 189, 248, 0.22), transparent 65%),
        var(--card);
      border: 1px solid var(--border-hi);
      border-radius: 16px;
      padding: 26px 28px;
      margin-bottom: 18px;
    }
    .hero-eyebrow {
      display: inline-flex; align-items: center; gap: 6px;
      font-size: 12px; color: #6ee7b7; background: rgba(16, 185, 129, 0.12);
      border: 1px solid rgba(16, 185, 129, 0.35);
      padding: 3px 10px; border-radius: 999px; font-weight: 600; margin-bottom: 10px;
    }
    .hero h1 { font-size: 26px; color: var(--ink-hi); margin: 0 0 8px; line-height: 1.25; }
    .hero p { margin: 0 0 18px; max-width: 820px; font-size: 14px; color: #cbd5e1; line-height: 1.65; }
    .hero-actions { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }

    .kpi-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 12px; margin-bottom: 18px; }
    .kpi {
      background: var(--card); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 14px 16px; transition: border-color 0.15s ease;
    }
    .kpi:hover { border-color: var(--border-hi); }
    .kpi .k-label { font-size: 11.5px; color: var(--muted); }
    .kpi .k-val { font-size: 24px; font-weight: 800; color: var(--ink-hi); margin-top: 5px; letter-spacing: -0.3px; }
    .kpi .k-val.ok { color: #4ade80; }
    .kpi .k-val.sky { color: #38bdf8; }
    .kpi .k-sub { font-size: 11px; color: var(--muted); margin-top: 4px; }

    .section-card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 14px; padding: 18px 20px; margin-bottom: 18px;
    }
    .section-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
    .section-head h2 { margin: 0; font-size: 15px; color: var(--ink-hi); }

    /* Pipeline Diagram */
    .pipe-wrap { display: grid; grid-template-columns: 3fr 1fr 2fr; gap: 10px; align-items: stretch; }
    .pipe-zone {
      border-radius: 12px; padding: 12px; border: 1px dashed; display: flex; flex-direction: column; gap: 8px;
    }
    .pipe-zone.local { border-color: rgba(34, 197, 94, 0.5); background: rgba(20, 83, 45, 0.16); }
    .pipe-zone.remote { border-color: rgba(245, 158, 11, 0.55); background: rgba(120, 53, 15, 0.16); }
    .zone-tag { font-size: 11px; font-weight: 700; letter-spacing: 0.3px; }
    .pipe-zone.local .zone-tag { color: #86efac; }
    .pipe-zone.remote .zone-tag { color: #fcd34d; }
    .pipe-steps { display: grid; gap: 8px; height: 100%; }
    .pipe-steps.cols-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    .pipe-steps.cols-2 { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .pipe-node {
      background: var(--deep); border: 1px solid var(--border-hi); border-radius: 10px; padding: 10px;
      display: flex; flex-direction: column; gap: 3px;
    }
    .pipe-node .pn-num { font-size: 10.5px; font-weight: 700; color: var(--accent); font-family: var(--mono); }
    .pipe-node .pn-title { font-size: 12.5px; font-weight: 700; color: var(--ink-hi); }
    .pipe-node .pn-desc { font-size: 11px; color: var(--muted); line-height: 1.4; }

    .two-col { display: grid; grid-template-columns: 1.05fr 1.15fr; gap: 16px; margin-bottom: 18px; }
    .demo-gif { width: 100%; border-radius: 10px; border: 1px solid var(--border); cursor: zoom-in; background: #0f172a; display: block; }

    /* Buttons & Inputs */
    button.btn {
      background: var(--accent-dark); color: #fff; border: 1px solid transparent;
      border-radius: 8px; padding: 8px 14px; font-size: 13px; cursor: pointer; font-weight: 600;
      transition: all 0.15s ease; display: inline-flex; align-items: center; gap: 6px;
    }
    button.btn:hover { filter: brightness(1.12); transform: translateY(-1px); }
    button.btn.ghost { background: var(--deep); border-color: var(--border-hi); color: var(--ink); font-weight: 500; }
    button.btn.ghost:hover { border-color: var(--accent); color: var(--ink-hi); }
    button.btn.compare { background: linear-gradient(135deg, #0369a1, #0f766e); border-color: rgba(56, 189, 248, 0.45); }
    button.btn.sm { padding: 5px 10px; font-size: 12px; }
    textarea, select {
      background: var(--deep); color: var(--ink); border: 1px solid var(--border-hi);
      border-radius: 8px; padding: 8px 10px; font-size: 13px;
    }
    textarea:focus, select:focus { outline: none; border-color: var(--accent); }
    textarea { width: 100%; min-height: 160px; font-family: var(--mono); resize: vertical; line-height: 1.55; }
    .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 10px; }

    /* Pills & Tokens */
    .pill { display: inline-block; font-size: 11px; padding: 2px 8px; border-radius: 999px; background: #26354d; color: #cbd5e1; }
    .pill.ok { background: #14532d; color: #bbf7d0; border: 1px solid rgba(74, 222, 128, 0.25); }
    .pill.bad { background: #7f1d1d; color: #fecaca; border: 1px solid rgba(248, 113, 113, 0.3); }
    .pill.info { background: #0c4a6e; color: #bae6fd; border: 1px solid rgba(56, 189, 248, 0.3); }
    .pill.warn { background: #78350f; color: #fde68a; border: 1px solid rgba(251, 191, 36, 0.3); }

    .tok {
      display: inline-block; padding: 0 5px; margin: 0 1px; border-radius: 5px;
      font-family: var(--mono); font-size: 12px; font-weight: 700;
      border: 1px solid rgba(56, 189, 248, 0.45); background: rgba(14, 165, 233, 0.18); color: #7dd3fc;
    }
    .tok.tok-phone { background: rgba(16, 185, 129, 0.18); border-color: rgba(52, 211, 153, 0.45); color: #6ee7b7; }
    .tok.tok-name { background: rgba(168, 85, 247, 0.2); border-color: rgba(192, 132, 252, 0.45); color: #d8b4fe; }
    .tok.tok-bank, .tok.tok-id { background: rgba(245, 158, 11, 0.18); border-color: rgba(251, 191, 36, 0.45); color: #fcd34d; }
    .tok.tok-key { background: rgba(244, 63, 94, 0.2); border-color: rgba(251, 113, 133, 0.45); color: #fda4af; }
    .tok.tok-redacted { background: rgba(239, 68, 68, 0.24); border-color: rgba(248, 113, 113, 0.55); color: #fecaca; }

    /* Playground 3-stage */
    .pg-grid-3 { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; margin-top: 14px; }
    .panel-box { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; display: flex; flex-direction: column; }
    .panel-box h2 { margin: 0 0 8px; font-size: 13.5px; color: var(--ink-hi); display: flex; align-items: center; justify-content: space-between; gap: 6px; }
    .stage-out {
      background: var(--deep); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px;
      font-family: var(--mono); font-size: 12.5px; white-space: pre-wrap; word-break: break-word;
      min-height: 160px; line-height: 1.65; color: var(--ink);
    }
    .ab-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-top: 12px; }
    .ab-card { background: var(--deep); border: 1px solid var(--border-hi); border-radius: 10px; padding: 14px; }

    /* Tables */
    .table-wrap { width: 100%; overflow-x: auto; border-radius: 10px; border: 1px solid var(--border); }
    table { width: 100%; border-collapse: collapse; font-size: 12.5px; background: var(--card); }
    th, td { border-bottom: 1px solid var(--border); padding: 8px 10px; text-align: left; vertical-align: middle; }
    th { color: #cbd5e1; background: var(--deep); font-weight: 600; white-space: nowrap; }
    tr:last-child td { border-bottom: none; }
    tbody tr:hover { background: rgba(56, 189, 248, 0.04); }
    .num { font-family: var(--mono); text-align: right; white-space: nowrap; }
    .hl-ok { color: #4ade80; font-weight: 700; }
    .hl-bad { color: #f87171; font-weight: 700; }
    .hl-muted { color: var(--muted); }

    /* Audit tab */
    .sess { padding: 10px 12px; border: 1px solid var(--border); border-radius: 10px; margin-bottom: 8px; cursor: pointer; background: var(--card); transition: all 0.14s ease; }
    .sess:hover, .sess.active { border-color: var(--accent); background: var(--card-hi); }
    .sess-id { font-family: var(--mono); font-size: 11.5px; overflow-wrap: anywhere; word-break: normal; color: var(--ink-hi); line-height: 1.4; }
    .sess-pills { display: flex; gap: 4px; flex-wrap: wrap; margin-top: 6px; }
    .stats { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin-bottom: 14px; }
    .stat { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }
    .stat .label { font-size: 11px; color: var(--muted); }
    .stat .val { font-size: 20px; font-weight: 700; margin-top: 4px; color: var(--ink-hi); }
    img.shot { max-width: 100%; border: 1px solid var(--border); border-radius: 8px; cursor: zoom-in; display: block; }
    pre { background: var(--deep); border: 1px solid var(--border); border-radius: 8px; padding: 12px; font-size: 12px; white-space: pre-wrap; overflow-x: auto; line-height: 1.55; font-family: var(--mono); }

    /* Reports & Figures */
    .fig-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 16px; margin-bottom: 22px; }
    .fig-card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px; transition: border-color 0.15s ease; }
    .fig-card:hover { border-color: var(--accent); }
    .fig-card img { width: 100%; height: 220px; object-fit: contain; padding: 6px; border-radius: 8px; background: #fff; cursor: zoom-in; display: block; }
    .fig-card .fig-title { font-size: 13.5px; font-weight: 700; color: var(--ink-hi); margin-top: 10px; }
    .fig-card .cap { font-size: 11.5px; color: var(--muted); margin-top: 4px; line-height: 1.45; }

    /* Rendered Markdown */
    .md-body {
      background: var(--card); border: 1px solid var(--border); border-radius: 12px;
      padding: 22px 26px; line-height: 1.72; font-size: 14px; color: #dbe5f2;
    }
    .md-body h1 { font-size: 21px; color: var(--ink-hi); border-bottom: 1px solid var(--border); padding-bottom: 8px; margin: 16px 0 12px; }
    .md-body h2 { font-size: 17px; color: #7dd3fc; margin: 20px 0 10px; }
    .md-body h3 { font-size: 14.5px; color: var(--ink-hi); margin: 14px 0 8px; }
    .md-body h4 { font-size: 13.5px; color: #cbd5e1; margin: 12px 0 6px; }
    .md-body p { margin: 8px 0; }
    .md-body ul, .md-body ol { margin: 8px 0; padding-left: 22px; }
    .md-body li { margin: 4px 0; }
    .md-body blockquote { margin: 10px 0; padding: 8px 14px; border-left: 3px solid var(--accent); background: rgba(56, 189, 248, 0.08); border-radius: 0 8px 8px 0; color: #cbd5e1; }
    .md-body code { font-family: var(--mono); font-size: 12.5px; background: var(--deep); border: 1px solid var(--border); padding: 1px 5px; border-radius: 5px; color: #bae6fd; }
    .md-body pre { background: var(--deep); border: 1px solid var(--border-hi); border-radius: 10px; padding: 12px 14px; overflow-x: auto; }
    .md-body pre code { background: none; border: none; padding: 0; color: #e2e8f0; }
    .md-body a { color: var(--accent); }
    .md-body img { max-width: 100%; border-radius: 8px; border: 1px solid var(--border); margin: 10px 0; background: #fff; cursor: zoom-in; }
    .md-body hr { border: none; border-top: 1px solid var(--border); margin: 18px 0; }
    .md-body .table-wrap { margin: 12px 0; }

    /* Sandbox */
    .sb-cards { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; align-items: center; }
    .sb-checks { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; background: var(--card); border: 1px solid var(--border); padding: 6px 12px; border-radius: 8px; font-size: 12px; color: #cbd5e1; }
    .sb-checks label { display: inline-flex; align-items: center; gap: 5px; cursor: pointer; }
    iframe.sandbox-frame { width: 100%; height: calc(100vh - 190px); border: 1px solid var(--border); border-radius: 10px; background: #f1f5f9; }

    /* Footer */
    .site-footer {
      margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--border);
      display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
      font-size: 12px; color: var(--muted);
    }
    .site-footer a { color: var(--accent); text-decoration: none; }
    .site-footer a:hover { text-decoration: underline; }

    /* Lightbox */
    .lightbox {
      display: none; position: fixed; inset: 0; z-index: 999;
      background: rgba(2, 6, 23, 0.88); backdrop-filter: blur(6px);
      align-items: center; justify-content: center; flex-direction: column; padding: 24px;
    }
    .lightbox.open { display: flex; }
    .lightbox img { max-width: 94vw; max-height: 82vh; border-radius: 10px; border: 1px solid var(--border-hi); background: #fff; box-shadow: 0 24px 64px rgba(0,0,0,0.65); }
    .lightbox .lb-cap { margin-top: 12px; color: #e2e8f0; font-size: 13px; text-align: center; max-width: 900px; }
    .lightbox .lb-close {
      position: fixed; top: 18px; right: 22px; background: var(--card); color: var(--ink-hi);
      border: 1px solid var(--border-hi); border-radius: 999px; width: 38px; height: 38px;
      font-size: 18px; cursor: pointer;
    }

    /* Responsive */
    @media (max-width: 1120px) {
      .kpi-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
      .pg-grid-3 { grid-template-columns: 1fr; }
      .two-col { grid-template-columns: 1fr; }
      .pipe-wrap { grid-template-columns: 1fr; }
    }
    @media (max-width: 820px) {
      body { height: auto; overflow-y: auto; }
      .tab-pane.active { flex-direction: column; overflow: visible; }
      aside { width: 100%; border-right: none; border-bottom: 1px solid var(--border); max-height: 300px; }
      .kpi-grid, .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .ab-grid, .pipe-steps.cols-3, .pipe-steps.cols-2 { grid-template-columns: 1fr; }
      .fig-grid { grid-template-columns: 1fr; }
      .hero { padding: 18px; }
      .hero h1 { font-size: 20px; }
      .full-pane { padding: 14px 14px 28px; }
      iframe.sandbox-frame { height: 70vh; }
    }
  </style>
</head>
<body>
  <header>
    <div class="brand" onclick="switchTabByName('overview')">
      <span class="brand-dot"></span>
      <span>Privacy Hybrid GUI Agent</span>
      <span class="badge-ver">v__VERSION__</span>
    </div>
    <nav class="tabs">
      <button class="active" data-tab="overview" onclick="switchTab('overview', this)">项目总览</button>
      <button data-tab="playground" onclick="switchTab('playground', this)">实时脱敏演练</button>
      <button data-tab="audit" onclick="switchTab('audit', this)">审计回放看板</button>
      <button data-tab="reports" onclick="switchTab('reports', this)">实验图表与报告</button>
      <button data-tab="sandbox" onclick="switchTab('sandbox', this)">合成靶场</button>
      <a class="nav-link video" href="https://github.com/mathMing/privacy-hybrid-gui-agent/releases/download/v1.1.0/privacy_hybrid_gui_agent_demo_2min.mp4" target="_blank" rel="noopener">🎬 2分钟演示视频 ↗</a>
      <a class="nav-link" href="https://github.com/mathMing/privacy-hybrid-gui-agent" target="_blank" rel="noopener">GitHub 仓库 ↗</a>
    </nav>
  </header>

  <!-- Tab 1: Overview Showcase -->
  <section id="tab-overview" class="tab-pane active">
    <div class="full-pane">
      <div class="container">
        <div class="hero">
          <div class="hero-eyebrow">● 100% 合成虚构数据 (@example.invalid) · MIT 开源 · 真实 GPU 三模型实证</div>
          <h1>本地隐私优先 · 混合控制桌面代理</h1>
          <p>
            面向端云协同 GUI / Computer-Use Agent 的<strong>「可用但不可见」</strong>隐私保护中间件：
            本机代理在截屏发往远端 VLM 前将敏感实体映射为类型保留的短占位符（如 <code>EMAIL#c155c6</code>、<code>PHONE_CN#a6011b</code>），
            真值严格留在本地内存 <code>PrivacyVault</code> 中执行前还原，兼顾<strong>零敏感泄露</strong>与<strong>100% 跨轮精确复制</strong>。
          </p>
          <div class="hero-actions">
            <button class="btn" onclick="switchTabByName('playground')">⚡ 立即体验实时脱敏</button>
            <button class="btn ghost" onclick="switchTabByName('reports')">📊 查看三模型实验与报告</button>
            <button class="btn ghost" onclick="switchTabByName('sandbox')">🧪 打开合成 HTML 靶场</button>
            <a class="nav-link video" href="https://github.com/mathMing/privacy-hybrid-gui-agent/releases/download/v1.1.0/privacy_hybrid_gui_agent_demo_2min.mp4" target="_blank" rel="noopener">🎬 观看 2 分钟演示视频 ↗</a>
            <a class="nav-link" href="https://github.com/mathMing/privacy-hybrid-gui-agent" target="_blank" rel="noopener">GitHub 仓库 ↗</a>
          </div>
        </div>

        <div class="kpi-grid">
          <div class="kpi">
            <div class="k-label">真实 GPU 评测总回合</div>
            <div class="k-val sky">324</div>
            <div class="k-sub">3 个 2026 VLM · Kaggle T4×2</div>
          </div>
          <div class="kpi">
            <div class="k-label">真实 GPU 规划器泄露率</div>
            <div class="k-val ok">0.00%</div>
            <div class="k-sub">none 100% / regex 5.42% → 0%</div>
          </div>
          <div class="kpi">
            <div class="k-label">占位符保真度 (fs)</div>
            <div class="k-val ok">144/144</div>
            <div class="k-sub">三模型汇总 100.0% exact</div>
          </div>
          <div class="kpi">
            <div class="k-label">真实 Edge 全扰动 E2E</div>
            <div class="k-val sky">3/3</div>
            <div class="k-sub">CRM / 财务 / 医疗 零泄露</div>
          </div>
          <div class="kpi">
            <div class="k-label">#4A 检测器 CPU 开销</div>
            <div class="k-val">+3.50 ms</div>
            <div class="k-sub" id="ov-live-meta">加载线上状态中...</div>
          </div>
        </div>

        <div class="section-card">
          <div class="section-head">
            <h2>端云两区隐私信任边界与核心执行闭环</h2>
            <span class="pill info">零明文落盘 · 零敏感窗口截屏</span>
          </div>
          <div class="pipe-wrap">
            <div class="pipe-zone local">
              <div class="zone-tag">🛡 本地可信区（Trusted Zone · 本机内存）</div>
              <div class="pipe-steps cols-3">
                <div class="pipe-node">
                  <span class="pn-num">STEP 01</span>
                  <span class="pn-title">截屏前黑名单</span>
                  <span class="pn-desc">命中网银 / 密码管理器硬阻断，绝不截屏</span>
                </div>
                <div class="pipe-node">
                  <span class="pn-num">STEP 02</span>
                  <span class="pn-title">UIA + RapidOCR</span>
                  <span class="pn-desc">IoU≥0.5 跨源几何融合，补齐纯画布像素 PII</span>
                </div>
                <div class="pipe-node">
                  <span class="pn-num">STEP 03</span>
                  <span class="pn-title">#4A 代理 + Vault</span>
                  <span class="pn-desc">会话盐 SHA-256 生成短占位符，真值仅留内存</span>
                </div>
              </div>
            </div>
            <div class="pipe-zone remote">
              <div class="zone-tag">☁ 远端不可信区（仅脱敏视图）</div>
              <div class="pipe-steps">
                <div class="pipe-node">
                  <span class="pn-num">STEP 04</span>
                  <span class="pn-title">VLM 脱敏规划</span>
                  <span class="pn-desc">仅收掩码图与占位符树；无标签时触发视觉定位兜底</span>
                </div>
              </div>
            </div>
            <div class="pipe-zone local">
              <div class="zone-tag">✅ 本地还原、执行校验与只读审计</div>
              <div class="pipe-steps cols-2">
                <div class="pipe-node">
                  <span class="pn-num">STEP 05</span>
                  <span class="pn-title">真值还原执行</span>
                  <span class="pn-desc">高危人工闸门 + ASCII 边界还原 + 状态差分校验</span>
                </div>
                <div class="pipe-node">
                  <span class="pn-num">STEP 06</span>
                  <span class="pn-title">零明文审计</span>
                  <span class="pn-desc">脱敏 JSONL/PNG 与无明文 YAML 蒸馏模板</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="two-col">
          <div class="section-card" style="margin-bottom:0;">
            <div class="section-head">
              <h2>真实 Microsoft Edge 全链路 E2E 演示</h2>
              <button class="btn ghost sm" onclick="switchTabByName('audit')">查看审计回放 →</button>
            </div>
            <img id="ov-demo-gif" class="demo-gif" alt="Real Edge E2E Demo" onclick="openLightbox(this.src, '本机真实 Microsoft Edge 全扰动 E2E 演示（点击关闭放大）')" />
            <p class="subtext" style="margin:10px 0 0;">
              依次展示：合成原始界面 → <code>#4A composite_cn</code> 脱敏与弹窗 Z-order 修复 → 自动关弹窗 → 本地还原、高危阻断与 <code>#status-log</code> 回显打码。点击图片可全屏放大。
            </p>
          </div>
          <div class="section-card" style="margin-bottom:0;">
            <div class="section-head">
              <h2>三模型真实 GPU 严格导出对比（Kaggle T4×2）</h2>
              <button class="btn ghost sm" onclick="switchTabByName('reports')">全部图表 →</button>
            </div>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>模型（延迟）</th>
                    <th>模式</th>
                    <th class="num">目标达成</th>
                    <th class="num">精确复制</th>
                    <th class="num">泄露率</th>
                    <th class="num">保真度</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Qwen3.5-9B (4.9s)</td>
                    <td>none</td>
                    <td class="num">30/30</td>
                    <td class="num">100.0%</td>
                    <td class="num hl-bad">100.00%</td>
                    <td class="num hl-muted">—</td>
                  </tr>
                  <tr>
                    <td>Qwen3.5-9B (4.4s)</td>
                    <td>blackout</td>
                    <td class="num hl-bad">0/30</td>
                    <td class="num hl-bad">0.0%</td>
                    <td class="num hl-ok">0.00%</td>
                    <td class="num hl-muted">—</td>
                  </tr>
                  <tr>
                    <td><strong>Qwen3.5-9B (4.7s)</strong></td>
                    <td><span class="pill ok">placeholder_fs</span></td>
                    <td class="num hl-ok">30/30</td>
                    <td class="num hl-ok">100.0%</td>
                    <td class="num hl-ok">0.00%</td>
                    <td class="num hl-ok">60/60</td>
                  </tr>
                  <tr>
                    <td>GUI-Owl-1.5-8B (5.6s)</td>
                    <td>none</td>
                    <td class="num">28/30</td>
                    <td class="num">96.7%</td>
                    <td class="num hl-bad">100.00%</td>
                    <td class="num hl-muted">—</td>
                  </tr>
                  <tr>
                    <td>GUI-Owl-1.5-8B (5.3s)</td>
                    <td>blackout</td>
                    <td class="num hl-bad">0/30</td>
                    <td class="num hl-bad">0.0%</td>
                    <td class="num hl-ok">0.00%</td>
                    <td class="num hl-muted">—</td>
                  </tr>
                  <tr>
                    <td><strong>GUI-Owl-1.5-8B (5.3s)</strong></td>
                    <td><span class="pill ok">placeholder_fs</span></td>
                    <td class="num hl-ok">30/30</td>
                    <td class="num hl-ok">100.0%</td>
                    <td class="num hl-ok">0.00%</td>
                    <td class="num hl-ok">60/60</td>
                  </tr>
                  <tr>
                    <td>Holo2-8B (24.4s)</td>
                    <td>placeholder_zs</td>
                    <td class="num">9/12</td>
                    <td class="num">79.2%</td>
                    <td class="num hl-ok">0.00%</td>
                    <td class="num" style="color:#fbbf24;">19/24</td>
                  </tr>
                  <tr>
                    <td><strong>Holo2-8B (22.4s)</strong></td>
                    <td><span class="pill ok">placeholder_fs</span></td>
                    <td class="num hl-ok">10/12</td>
                    <td class="num hl-ok">100.0%</td>
                    <td class="num hl-ok">0.00%</td>
                    <td class="num hl-ok">24/24</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p class="subtext" style="margin:10px 0 0;">
              注：<code>blackout</code> 涂黑在全部 3 个模型上目标达成均为 <code>0%</code>（Holo2-8B 为 <code>0/12</code>）；
              <code>Holo2-8B zs</code> 捕获真实提示词示例污染 <code>EMAIL#a1b2c3</code>，被 Vault 安全拦截并在 <code>fs</code> 下归零。
            </p>
          </div>
        </div>

        <div class="site-footer">
          <span>Privacy Hybrid GUI Agent v__VERSION__ · MIT License · 本站仅展示脱敏与合成数据，实时演练零落盘</span>
          <span>
            <a href="https://github.com/mathMing/privacy-hybrid-gui-agent" target="_blank" rel="noopener">GitHub 仓库</a> ·
            <a href="https://github.com/mathMing/privacy-hybrid-gui-agent/releases/tag/v1.1.0" target="_blank" rel="noopener">Release v1.1.0</a> ·
            <a href="https://github.com/mathMing/privacy-hybrid-gui-agent/releases/download/v1.1.0/privacy_hybrid_gui_agent_demo_2min.mp4" target="_blank" rel="noopener">演示视频</a>
          </span>
        </div>
      </div>
    </div>
  </section>

  <!-- Tab 2: Live Privacy Playground -->
  <section id="tab-playground" class="tab-pane">
    <div class="full-pane">
      <div class="container">
        <h1>实时脱敏代理演练（内存态 · 零落盘）</h1>
        <div class="subtext" style="margin-bottom:12px;">
          所有示例均为 100% 虚构测试数据（<code>@example.invalid</code>）。输入仅在本地内存完成脱敏与回环还原校验，绝不落盘。切换预设或参数将自动实时运行。
        </div>
        <div class="row" style="margin-top:0;margin-bottom:8px;">
          <button class="btn ghost sm" onclick="loadPreset('crm', true)">CRM 工单示例</button>
          <button class="btn ghost sm" onclick="loadPreset('finance', true)">财务报销示例</button>
          <button class="btn ghost sm" onclick="loadPreset('medical', true)">医疗随访示例</button>
          <select id="pg-mode" onchange="runSanitize()">
            <option value="placeholder" selected>placeholder（可逆短占位符）</option>
            <option value="blackout">blackout（粗暴涂黑）</option>
            <option value="none">none（无脱敏基线）</option>
          </select>
          <select id="pg-detector" onchange="runSanitize()">
            <option value="composite_cn" selected>composite_cn（#4A 正则+中文上下文）</option>
            <option value="regex">regex（基线正则）</option>
          </select>
          <button class="btn" onclick="runSanitize()">执行本地脱敏</button>
          <button class="btn compare" onclick="runCompareDetectors()">⚔️ 一键对比 regex vs #4A</button>
        </div>

        <div class="pg-grid-3">
          <div class="panel-box">
            <h2><span>① 本机原始界面输入</span><span class="pill">Trusted</span></h2>
            <textarea id="pg-input" oninput="scheduleSanitize()"></textarea>
          </div>
          <div class="panel-box">
            <h2><span>② 发往远端 VLM 的脱敏视图</span><span class="pill warn">Untrusted</span></h2>
            <div id="pg-output" class="stage-out">等待运行...</div>
            <div id="pg-meta" class="row"></div>
            <div id="pg-badges" class="row"></div>
          </div>
          <div class="panel-box">
            <h2><span>③ 本地 Vault 真值回环还原</span><span id="pg-rt-badge" class="pill">待校验</span></h2>
            <div id="pg-resolved" class="stage-out">仅在 placeholder 模式下演示本机内存还原...</div>
            <div class="subtext" style="margin-top:8px;font-size:12px;">
              远端 VLM 返回的动作仍只含短占位符，真值仅在本机执行前最后一步通过内存映射表还原。
            </div>
          </div>
        </div>

        <div id="pg-ab-box" class="section-card" style="display:none;margin-top:16px;">
          <div class="section-head">
            <h2>检测器 A/B 实时对照：基线 regex vs #4A composite_cn</h2>
            <button class="btn ghost sm" onclick="document.getElementById('pg-ab-box').style.display='none'">收起</button>
          </div>
          <div id="pg-ab-content" class="ab-grid"></div>
        </div>
      </div>
    </div>
  </section>

  <!-- Tab 3: Audit Replay -->
  <section id="tab-audit" class="tab-pane">
    <aside>
      <h1>审计回放看板（只读脱敏）</h1>
      <div class="subtext" style="font-size:12px;margin-bottom:12px;">仅展示脱敏后截图与审计 JSONL，不接触 Vault 明文。</div>
      <div id="session-list">加载中...</div>
    </aside>
    <main class="content">
      <div id="stats" class="stats"></div>
      <div class="row" style="margin-top:0;margin-bottom:10px;justify-content:space-between;">
        <h2 id="session-title" style="margin:0;">请选择左侧会话</h2>
        <div id="session-extra-badges" style="display:flex;gap:6px;flex-wrap:wrap;"></div>
      </div>
      <div id="steps-view"></div>
      <h2 style="margin-top:20px;">最新 Benchmark 消融汇总</h2>
      <div id="ablation-view" class="md-body">暂无 ablation_report.md</div>
    </main>
  </section>

  <!-- Tab 4: Figures & Reports -->
  <section id="tab-reports" class="tab-pane">
    <div class="full-pane">
      <div class="container">
        <h1>出版级实验图表（点击任意图表放大查看）</h1>
        <div id="fig-gallery" class="fig-grid">加载中...</div>
        <div class="row" style="margin-bottom:10px;justify-content:space-between;">
          <div class="row" style="margin-top:0;">
            <h1 style="margin:0;">报告全文阅读</h1>
            <select id="report-select" onchange="renderSelectedReport()"></select>
          </div>
          <button id="md-toggle-btn" class="btn ghost sm" onclick="toggleRawMarkdown()">查看原始 Markdown</button>
        </div>
        <div id="report-view" class="md-body">加载中...</div>
        <pre id="report-raw" style="display:none;"></pre>
      </div>
    </div>
  </section>

  <!-- Tab 5: Synthetic Sandbox -->
  <section id="tab-sandbox" class="tab-pane">
    <div class="full-pane">
      <div class="sb-cards">
        <strong style="font-size:14px;color:var(--ink-hi);">合成 HTML 靶场：</strong>
        <button class="btn ghost sm" onclick="selectSandboxDomain('crm')">CRM 工单</button>
        <button class="btn ghost sm" onclick="selectSandboxDomain('finance')">财务报销</button>
        <button class="btn ghost sm" onclick="selectSandboxDomain('medical')">医疗录入</button>
        <div class="sb-checks">
          <span style="color:var(--muted);">扰动开关：</span>
          <label><input type="checkbox" class="sb-p" value="stripped_aria" checked onchange="reloadSandbox()" /> 无标签按钮</label>
          <label><input type="checkbox" class="sb-p" value="popup_blocker" checked onchange="reloadSandbox()" /> 弹窗遮挡</label>
          <label><input type="checkbox" class="sb-p" value="layout_shift" onchange="reloadSandbox()" /> 布局偏移</label>
          <label><input type="checkbox" class="sb-p" value="unprefixed_cn_pii" checked onchange="reloadSandbox()" /> 无前缀中文隐私</label>
        </div>
        <a id="sb-newtab" href="#" target="_blank" rel="noopener" class="nav-link" style="margin-left:auto;">在新标签页打开 ↗</a>
      </div>
      <iframe id="sandbox-frame" class="sandbox-frame" src="about:blank"></iframe>
    </div>
  </section>

  <!-- Global Image Lightbox -->
  <div id="lightbox" class="lightbox" onclick="if (event.target === this) closeLightbox()">
    <button class="lb-close" onclick="closeLightbox()" aria-label="关闭">×</button>
    <img id="lb-img" src="" alt="" />
    <div id="lb-cap" class="lb-cap"></div>
  </div>

  <script>
    const BASE = window.location.pathname.replace(/\\/+$/, '');
    function api(path) { return BASE + path; }

    function esc(s) {
      return String(s ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
    }

    const PRESETS = {
      crm: "Window: DemoCRM - Ticket #01 (Synthetic)\\nCustomer: user.crm01@example.invalid | Phone: 139 0000 0001\\nKey: sk-demoSynthCRM01000000000000000\\n备注：客户林虚构甲催促今日回电，邮寄地址北京市海淀区中关村南大街5号。",
      finance: "Window: DemoFinance - Reimbursement #02 (Synthetic)\\nBank: 6222 0200 0000 1002 | Email: user.finance02@example.invalid | Amount: ¥1,470.50\\nApproval server 10.20.30.102\\n备注：报销人王海燕提交差旅发票。",
      medical: "Window: DemoClinic - Research Intake #03 (Synthetic)\\nID: 110101199201031234 | Phone: 186-2222-3333 | Email: user.medical03@example.invalid\\n备注：患者周志远明日上午复诊。"
    };

    const FIG_META = {
      "demo_privacy_proxy.gif": ["真实 Edge 全链路 E2E 演示动图", "含弹窗 Z-order 修复、无前缀中文名脱敏与 #status-log 回显侧信道打码"],
      "fig1_privacy_ablation.png": ["图 1：隐私模式效用-泄露权衡消融", "对比 none、blackout 与 placeholder 三种模式的完成率与泄露率"],
      "fig2_perturbation_breakdown.png": ["图 2：四类界面扰动分解分析", "拆解无标签、弹窗遮挡、布局偏移与无前缀中文隐私对代理的影响"],
      "fig3_placeholder_fidelity.png": ["图 3：三模型占位符保真度故障归因", "统计 exact_preserved / hash_corrupted / refused / hallucinated_raw / missing"],
      "fig4_dual_model_comparison.png": ["图 4：v0.3 双模型 96 回合真实 GPU 对比", "Kaggle T4×2 分层 12 题基线（regex 检测器）"],
      "fig4_full30_comparison.png": ["图 4b：v1.1 全量 30 题严格导出真实 GPU 对比", "Qwen3.5-9B 与 GUI-Owl-1.5-8B 在 composite_cn 下达成 0.00% 泄露"],
      "fig5_detector_ablation_cn.png": ["图 5：#4A 中文上下文检测器三层消融", "留出单测集、Benchmark30 与真实 GPU 一致验证 5.42% → 0.00% 泄露清零"]
    };

    let reportsCache = [];
    let figuresLoaded = false;
    let reportsLoaded = false;
    let auditLoaded = false;
    let showRawMd = false;
    let currentDomain = 'crm';
    let sanitizeTimer = null;

    function switchTabByName(name) {
      const btn = document.querySelector(`nav.tabs button[data-tab="${name}"]`);
      switchTab(name, btn);
    }

    function switchTab(name, btn) {
      document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
      document.querySelectorAll('nav.tabs button').forEach(b => b.classList.remove('active'));
      const pane = document.getElementById('tab-' + name);
      if (!pane) return;
      pane.classList.add('active');
      if (btn) btn.classList.add('active');
      if (window.location.hash !== '#' + name) {
        history.replaceState(null, '', '#' + name);
      }
      if (name === 'playground' && !document.getElementById('pg-output').dataset.ran) {
        runSanitize();
      }
      if (name === 'audit' && !auditLoaded) {
        auditLoaded = true;
        loadSessions();
        loadAblation();
      }
      if (name === 'reports') {
        if (!figuresLoaded) loadFigures();
        if (!reportsLoaded) loadReports();
      }
      if (name === 'sandbox' && document.getElementById('sandbox-frame').src === 'about:blank') {
        reloadSandbox();
      }
    }

    function highlightTokens(text) {
      const safe = esc(text);
      return safe
        .replace(/\\[REDACTED\\]/g, '<span class="tok tok-redacted">[REDACTED]</span>')
        .replace(/(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]*#[0-9a-f]{6})(?![0-9a-fA-F])/g, (m) => {
          let cls = 'tok';
          if (m.startsWith('PHONE')) cls += ' tok-phone';
          else if (m.startsWith('PERSON') || m.startsWith('NAME')) cls += ' tok-name';
          else if (m.startsWith('BANK')) cls += ' tok-bank';
          else if (m.startsWith('ID_')) cls += ' tok-id';
          else if (m.startsWith('API_KEY') || m.startsWith('KEY')) cls += ' tok-key';
          return `<span class="${cls}">${m}</span>`;
        });
    }

    async function loadOverview() {
      try {
        const d = await (await fetch(api('/api/overview'))).json();
        document.getElementById('ov-live-meta').textContent =
          `在线 ${d.session_count} 会话 · ${d.figure_count} 图表 · ${d.report_count} 报告`;
      } catch (e) {
        document.getElementById('ov-live-meta').textContent = '16.99 → 20.49 ms';
      }
    }

    async function loadSessions() {
      const items = await (await fetch(api('/api/sessions'))).json();
      const box = document.getElementById('session-list');
      if (!items.length) { box.textContent = '暂无会话记录'; return; }
      box.innerHTML = '';
      items.forEach((s, i) => {
        const div = document.createElement('div');
        div.className = 'sess';
        const leaked = (s.leaked_to_planner?.length || 0) + (s.leaked_in_audit?.length || 0);
        const okDone = Boolean(s.completed);
        div.innerHTML = `
          <div class="sess-id">${esc(s.id)}</div>
          <div class="sess-pills">
            <span class="pill ${okDone ? 'ok' : 'warn'}">${okDone ? '通过' : '中止'}</span>
            <span class="pill ${leaked === 0 ? 'ok' : 'bad'}">${leaked === 0 ? '0 泄露' : '泄露 ' + leaked}</span>
            <span class="pill">UIA:${esc(s.uia_hits)} / VIS:${esc(s.visual_hits)}</span>
            <span class="pill">${esc(s.total_steps)} 步</span>
          </div>`;
        div.onclick = () => selectSession(s.id, div);
        box.appendChild(div);
        if (i === 0) selectSession(s.id, div);
      });
    }

    async function selectSession(id, el) {
      document.querySelectorAll('.sess').forEach(n => n.classList.remove('active'));
      if (el) el.classList.add('active');
      document.getElementById('session-title').textContent = '会话：' + id;
      const enc = id.split('/').map(encodeURIComponent).join('/');
      const data = await (await fetch(api('/api/sessions/' + enc))).json();
      const sm = data.summary || {};
      const done = Boolean(sm.completed || sm.replay_completed || sm.stopped_reason === 'completed' || ((sm.total_steps || 0) > 0 && sm.succeeded_steps === sm.total_steps));
      const stats = [
        ['完成状态', done ? '通过 / 已完成' : '中止'],
        ['总步数', sm.total_steps ?? data.steps.length],
        ['UIA 命中', sm.uia_hits ?? 0],
        ['视觉兜底', sm.visual_hits ?? 0],
        ['平均脱敏耗时', (sm.avg_privacy_overhead_ms ?? 0) + ' ms'],
      ];
      document.getElementById('stats').innerHTML = stats.map(([l, v]) =>
        `<div class="stat"><div class="label">${esc(l)}</div><div class="val" style="${l === '完成状态' && done ? 'color:#4ade80;' : ''}">${esc(v)}</div></div>`
      ).join('');
      const extras = [];
      if (sm.detector) extras.push(`<span class="pill info">检测器: ${esc(sm.detector)}</span>`);
      if (sm.yaml_zero_pii === true) extras.push('<span class="pill ok">YAML 零明文</span>');
      if (sm.danger_blocked === true) extras.push('<span class="pill ok">高危已阻断</span>');
      if (sm.popup_dismissed === true) extras.push('<span class="pill ok">弹窗已关闭</span>');
      if (sm.redacted_count_final != null) extras.push(`<span class="pill info">最终脱敏项: ${esc(sm.redacted_count_final)}</span>`);
      document.getElementById('session-extra-badges').innerHTML = extras.join('');

      let html = '<div class="table-wrap"><table><thead><tr><th>步</th><th>脱敏模式</th><th>动作(脱敏)</th><th>通道</th><th>风险</th><th>耗时</th><th>脱敏截图</th></tr></thead><tbody>';
      for (const r of data.steps) {
        const imgName = r.sanitized_screenshot_path ? r.sanitized_screenshot_path.split(/[\\\\/]/).pop() : '';
        const imgUrl = imgName ? api('/api/sessions/' + enc + '/image/' + encodeURIComponent(imgName)) : '';
        const imgTag = imgUrl ? `<img class="shot" src="${esc(imgUrl)}" alt="step ${esc(r.step_index)}" onclick="openLightbox('${esc(imgUrl)}', '会话 ${esc(id)} · Step ${esc(r.step_index)} 脱敏截图')" />` : '-';
        html += `<tr>
          <td>${esc(r.step_index)}</td>
          <td><span class="pill">${esc(r.privacy_mode)}</span></td>
          <td><pre style="margin:0;padding:6px;max-width:340px;">${esc(JSON.stringify(r.planned_action_sanitized, null, 2))}</pre></td>
          <td>${esc(r.execution_channel)}</td>
          <td>${esc(r.risk_level)}</td>
          <td class="num">${Number(r.privacy_overhead_ms || 0).toFixed(1)} ms</td>
          <td style="width:240px;">${imgTag}</td>
        </tr>`;
      }
      html += '</tbody></table></div>';
      document.getElementById('steps-view').innerHTML = html;
    }

    async function loadAblation() {
      const data = await (await fetch(api('/api/ablation'))).json();
      const box = document.getElementById('ablation-view');
      if (data.markdown) {
        box.innerHTML = renderMarkdown(data.markdown);
      } else {
        box.innerHTML = `<pre>${esc(JSON.stringify(data.summary || {}, null, 2))}</pre>`;
      }
    }

    function loadPreset(domain, autoRun) {
      document.getElementById('pg-input').value = PRESETS[domain] || PRESETS.crm;
      if (autoRun) runSanitize();
    }

    function scheduleSanitize() {
      clearTimeout(sanitizeTimer);
      sanitizeTimer = setTimeout(() => runSanitize(), 320);
    }

    async function callSanitize(text, mode, detector) {
      const resp = await fetch(api('/api/sanitize'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, mode, detector }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.detail || ('HTTP ' + resp.status));
      return data;
    }

    async function runSanitize() {
      const text = document.getElementById('pg-input').value;
      const mode = document.getElementById('pg-mode').value;
      const detector = document.getElementById('pg-detector').value;
      const outEl = document.getElementById('pg-output');
      const resEl = document.getElementById('pg-resolved');
      const rtBadge = document.getElementById('pg-rt-badge');
      outEl.dataset.ran = '1';
      try {
        const data = await callSanitize(text, mode, detector);
        outEl.innerHTML = highlightTokens(data.sanitized_text);
        const leaks = (data.leaked_in_sanitized || []).length;
        document.getElementById('pg-meta').innerHTML = `
          <span class="pill info">脱敏项: ${esc(data.redaction_count)}</span>
          <span class="pill ${leaks === 0 ? 'ok' : 'bad'}">残留泄露: ${leaks}</span>
          <span class="pill">耗时: ${esc(data.overhead_ms)} ms</span>`;
        document.getElementById('pg-badges').innerHTML = (data.redactions || [])
          .map(r => `<span class="pill">${esc(r.entity_type)} → ${esc(r.placeholder)}</span>`).join('');
        if (mode === 'placeholder' && data.resolved_text != null) {
          resEl.textContent = data.resolved_text;
          rtBadge.className = 'pill ' + (data.roundtrip_resolved_match ? 'ok' : 'bad');
          rtBadge.textContent = data.roundtrip_resolved_match ? '✓ 回环 100% 一致' : '✗ 不一致';
        } else if (mode === 'blackout') {
          resEl.textContent = 'blackout 不可逆涂黑模式：真值已丢失，无法跨轮精确复制还原。';
          rtBadge.className = 'pill bad';
          rtBadge.textContent = '不可还原';
        } else {
          resEl.textContent = 'none 无脱敏模式：原始敏感文本直接发送至远端 VLM，存在明文泄露风险。';
          rtBadge.className = 'pill warn';
          rtBadge.textContent = '无保护';
        }
      } catch (err) {
        outEl.textContent = 'Error: ' + err.message;
      }
    }

    async function runCompareDetectors() {
      const text = document.getElementById('pg-input').value;
      const box = document.getElementById('pg-ab-box');
      const content = document.getElementById('pg-ab-content');
      box.style.display = 'block';
      content.innerHTML = '<div class="subtext">正在并行对比 regex 与 #4A composite_cn ...</div>';
      try {
        const [a, b] = await Promise.all([
          callSanitize(text, 'placeholder', 'regex'),
          callSanitize(text, 'placeholder', 'composite_cn'),
        ]);
        const delta = Math.max(0, b.redaction_count - a.redaction_count);
        const card = (label, cls, d, note) => `
          <div class="ab-card">
            <div class="row" style="margin:0 0 8px;justify-content:space-between;">
              <strong style="color:var(--ink-hi);font-size:13.5px;">${esc(label)}</strong>
              <span class="pill ${cls}">命中 ${esc(d.redaction_count)} 项 · ${esc(d.overhead_ms)} ms</span>
            </div>
            <div class="stage-out" style="min-height:110px;">${highlightTokens(d.sanitized_text)}</div>
            <div class="subtext" style="margin-top:8px;font-size:12px;">${note}</div>
          </div>`;
        content.innerHTML =
          card('基线 regex 检测器', a.redaction_count < b.redaction_count ? 'warn' : 'info', a,
               delta > 0 ? `比 #4A 少识别 <strong style="color:#fbbf24;">${delta}</strong> 处中文无前缀/分隔敏感信息` : '与 #4A 识别数量相同') +
          card('#4A composite_cn 检测器', 'ok', b,
               delta > 0 ? `额外捕获 <strong style="color:#4ade80;">+${delta}</strong> 处敏感实体 · 本地回环 100% 一致` : '已覆盖全部检测到实体 · 本地回环 100% 一致');
      } catch (err) {
        content.textContent = '对比失败：' + err.message;
      }
    }

    async function loadFigures() {
      figuresLoaded = true;
      const items = await (await fetch(api('/api/figures'))).json();
      const el = document.getElementById('fig-gallery');
      if (!items.length) { el.textContent = '暂无图表文件（docs/figures/）'; return; }
      el.innerHTML = items.map(f => {
        const meta = FIG_META[f.name] || [f.name, '实验输出图表'];
        const url = api(f.url);
        return `<div class="fig-card">
          <img loading="lazy" src="${esc(url)}" alt="${esc(meta[0])}" onclick="openLightbox('${esc(url)}', '${esc(meta[0])} — ${esc(meta[1])}')" />
          <div class="fig-title">${esc(meta[0])}</div>
          <div class="cap">${esc(meta[1])}（${esc(f.name)} · ${(f.size_bytes/1024).toFixed(1)} KB）</div>
        </div>`;
      }).join('');
    }

    async function loadReports() {
      reportsLoaded = true;
      const data = await (await fetch(api('/api/reports'))).json();
      reportsCache = data.reports || [];
      const sel = document.getElementById('report-select');
      sel.innerHTML = reportsCache.map((r, i) => `<option value="${i}">${esc(r.title)} (${esc(r.id)})</option>`).join('');
      renderSelectedReport();
    }

    function toggleRawMarkdown() {
      showRawMd = !showRawMd;
      document.getElementById('report-view').style.display = showRawMd ? 'none' : 'block';
      document.getElementById('report-raw').style.display = showRawMd ? 'block' : 'none';
      document.getElementById('md-toggle-btn').textContent = showRawMd ? '切换渲染视图' : '查看原始 Markdown';
    }

    function renderSelectedReport() {
      const idx = Number(document.getElementById('report-select').value || 0);
      const r = reportsCache[idx];
      const md = r ? r.markdown : '暂无报告';
      document.getElementById('report-raw').textContent = md;
      document.getElementById('report-view').innerHTML = renderMarkdown(md);
    }

    function safeHref(url) {
      const u = String(url || '').trim();
      if (u.startsWith('http://') || u.startsWith('https://') || u.startsWith('#') || u.startsWith('/')) return u;
      return '';
    }

    function rewriteFigSrc(src) {
      const s = String(src || '').trim();
      if (s.startsWith('figures/')) return api('/api/figures/' + s.slice('figures/'.length));
      if (s.startsWith('docs/figures/')) return api('/api/figures/' + s.slice('docs/figures/'.length));
      if (s.startsWith('http://') || s.startsWith('https://')) return s;
      return '';
    }

    function renderInline(raw) {
      const codeSpans = [];
      let s = esc(raw);
      s = s.replace(/`([^`]+)`/g, (_, c) => {
        codeSpans.push(`<code>${c}</code>`);
        return `\\x00C${codeSpans.length - 1}\\x00`;
      });
      s = s.replace(/!\\[([^\\]]*)\\]\\(([^)]+)\\)/g, (_, alt, src) => {
        const rs = rewriteFigSrc(src);
        if (!rs) return esc(alt);
        return `<img src="${esc(rs)}" alt="${alt}" onclick="openLightbox('${esc(rs)}', '${alt}')" />`;
      });
      s = s.replace(/\\[([^\\]]+)\\]\\(([^)]+)\\)/g, (_, label, href) => {
        const sh = safeHref(href);
        if (!sh) return label;
        return `<a href="${esc(sh)}" target="_blank" rel="noopener">${label}</a>`;
      });
      s = s.replace(/\\*\\*([^*]+)\\*\\*/g, '<strong>$1</strong>');
      s = s.replace(/\\*([^*]+)\\*/g, '<em>$1</em>');
      s = s.replace(/\\x00C(\\d+)\\x00/g, (_, i) => codeSpans[Number(i)]);
      return s;
    }

    function renderMarkdown(md) {
      const lines = String(md || '').replace(/\\r\\n/g, '\\n').split('\\n');
      const out = [];
      let i = 0;
      while (i < lines.length) {
        const line = lines[i];
        if (/^```/.test(line.trim())) {
          const buf = [];
          i++;
          while (i < lines.length && !/^```/.test(lines[i].trim())) {
            buf.push(esc(lines[i]));
            i++;
          }
          i++;
          out.push(`<pre><code>${buf.join('\\n')}</code></pre>`);
          continue;
        }
        if (/^\\s*---\\s*$/.test(line)) { out.push('<hr />'); i++; continue; }
        const hm = line.match(/^(#{1,4})\\s+(.*)$/);
        if (hm) {
          const lv = hm[1].length;
          out.push(`<h${lv}>${renderInline(hm[2])}</h${lv}>`);
          i++;
          continue;
        }
        if (line.trim().startsWith('>')) {
          const q = [];
          while (i < lines.length && lines[i].trim().startsWith('>')) {
            q.push(renderInline(lines[i].replace(/^\\s*>\\s?/, '')));
            i++;
          }
          out.push(`<blockquote>${q.join('<br />')}</blockquote>`);
          continue;
        }
        if (line.includes('|') && i + 1 < lines.length && /^\\s*\\|?\\s*:?-{2,}:?/.test(lines[i + 1])) {
          const parseRow = (row) => row.trim().replace(/^\\|/, '').replace(/\\|$/, '').split('|').map(c => c.trim());
          const headers = parseRow(line);
          i += 2;
          let th = headers.map(h => `<th>${renderInline(h)}</th>`).join('');
          const rows = [];
          while (i < lines.length && lines[i].includes('|') && lines[i].trim() !== '') {
            const cells = parseRow(lines[i]);
            rows.push('<tr>' + cells.map(c => `<td>${renderInline(c)}</td>`).join('') + '</tr>');
            i++;
          }
          out.push(`<div class="table-wrap"><table><thead><tr>${th}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`);
          continue;
        }
        if (/^\\s*[-*]\\s+/.test(line)) {
          const items = [];
          while (i < lines.length && /^\\s*[-*]\\s+/.test(lines[i])) {
            items.push(`<li>${renderInline(lines[i].replace(/^\\s*[-*]\\s+/, ''))}</li>`);
            i++;
          }
          out.push(`<ul>${items.join('')}</ul>`);
          continue;
        }
        if (/^\\s*\\d+\\.\\s+/.test(line)) {
          const items = [];
          while (i < lines.length && /^\\s*\\d+\\.\\s+/.test(lines[i])) {
            items.push(`<li>${renderInline(lines[i].replace(/^\\s*\\d+\\.\\s+/, ''))}</li>`);
            i++;
          }
          out.push(`<ol>${items.join('')}</ol>`);
          continue;
        }
        if (line.trim() === '') { i++; continue; }
        const p = [];
        while (i < lines.length && lines[i].trim() !== '' && !/^(#{1,4}\\s|```|>|\\s*[-*]\\s|\\s*\\d+\\.\\s)/.test(lines[i])) {
          p.push(renderInline(lines[i]));
          i++;
        }
        out.push(`<p>${p.join('<br />')}</p>`);
      }
      return out.join('\\n');
    }

    function selectSandboxDomain(domain) {
      currentDomain = domain;
      reloadSandbox();
    }

    function reloadSandbox() {
      const perturbs = Array.from(document.querySelectorAll('.sb-p:checked')).map(cb => cb.value).join(',');
      const q = perturbs ? `&perturb=${encodeURIComponent(perturbs)}` : '';
      const url = api(`/sandbox?domain=${encodeURIComponent(currentDomain)}${q}`);
      document.getElementById('sandbox-frame').src = url;
      document.getElementById('sb-newtab').href = url;
    }

    function openLightbox(src, cap) {
      document.getElementById('lb-img').src = src;
      document.getElementById('lb-cap').textContent = cap || '';
      document.getElementById('lightbox').classList.add('open');
    }

    function closeLightbox() {
      document.getElementById('lightbox').classList.remove('open');
      document.getElementById('lb-img').src = '';
    }

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeLightbox();
    });

    // Boot
    document.getElementById('ov-demo-gif').src = api('/api/figures/demo_privacy_proxy.gif');
    loadPreset('crm', false);
    loadOverview();
    const initialHash = (window.location.hash || '').replace('#', '').trim();
    if (['overview', 'playground', 'audit', 'reports', 'sandbox'].includes(initialHash)) {
      switchTabByName(initialHash);
    }
  </script>
</body>
</html>
""".replace("__VERSION__", __version__)


def render_dashboard_html() -> str:
    return _DASHBOARD_HTML


def create_builtin_server(
    runs_dir: str | Path = "runs",
    host: str = "127.0.0.1",
    port: int = 8765,
    figures_dir: str | Path | None = None,
    docs_dir: str | Path | None = None,
) -> ThreadingHTTPServer:
    """Create a zero-dependency threaded HTTP server serving the 5-tab showcase & audit console."""
    root = Path(runs_dir).resolve()
    repo_root = _default_repo_root(root)
    ddir = Path(docs_dir).resolve() if docs_dir is not None else (repo_root / "docs")
    fdir = Path(figures_dir).resolve() if figures_dir is not None else (ddir / "figures")
    sandbox_html = resolve_sandbox_html()

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html: str, status: int = 200) -> None:
            body = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            raw_path = unquote(parsed.path)
            if raw_path != "/api/sanitize":
                self._send_json({"detail": "Not found"}, status=404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json({"detail": "Invalid Content-Length"}, status=400)
                return
            if length < 0 or length > _MAX_SANITIZE_BODY_BYTES:
                self._send_json({"detail": f"Payload exceeds {_MAX_SANITIZE_BODY_BYTES} bytes"}, status=400)
                return
            raw_body = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw_body.decode("utf-8"))
                result = run_ephemeral_sanitize(payload)
            except Exception as exc:
                self._send_json({"detail": str(exc)}, status=400)
                return
            self._send_json(result, status=200)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            raw_path = unquote(parsed.path)

            if raw_path == "/":
                self._send_html(_DASHBOARD_HTML, HTTPStatus.OK)
                return

            if raw_path == "/sandbox":
                if not sandbox_html.is_file():
                    self._send_json({"detail": "Sandbox HTML missing"}, status=404)
                    return
                self._send_html(sandbox_html.read_text(encoding="utf-8"), HTTPStatus.OK)
                return

            if raw_path == "/api/overview":
                self._send_json(build_overview_payload(root, fdir, docs_dir=ddir))
                return

            if raw_path == "/api/sessions":
                self._send_json(discover_sessions(root))
                return

            if raw_path == "/api/ablation":
                self._send_json(load_ablation_data(root))
                return

            if raw_path == "/api/figures":
                self._send_json(discover_figures(fdir))
                return

            if raw_path.startswith("/api/figures/"):
                fname = raw_path[len("/api/figures/") :]
                fpath, status = resolve_safe_figure(fdir, fname)
                if fpath is None:
                    self._send_json({"detail": "Invalid or missing figure"}, status=status)
                    return
                data = fpath.read_bytes()
                ctype = mimetypes.guess_type(fpath.name)[0] or "image/png"
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "public, max-age=3600")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if raw_path == "/api/reports":
                self._send_json({"reports": discover_reports(root, docs_dir=ddir)})
                return

            if raw_path.startswith("/api/sessions/"):
                tail = raw_path[len("/api/sessions/") :]
                if "/image/" in tail:
                    sess_id, filename = tail.rsplit("/image/", 1)
                    img_path, status = resolve_safe_image(root, sess_id, filename)
                    if img_path is None:
                        self._send_json({"detail": "Invalid or missing screenshot"}, status=status)
                        return
                    data = img_path.read_bytes()
                    ctype = mimetypes.guess_type(img_path.name)[0] or "image/png"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Cache-Control", "public, max-age=3600")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                detail = load_session_detail(root, tail)
                if detail is None:
                    self._send_json({"detail": "Session not found"}, status=404)
                    return
                self._send_json(detail)
                return

            self._send_json({"detail": "Not found"}, status=404)

    return ThreadingHTTPServer((host, port), _Handler)


def create_audit_app(
    runs_dir: str | Path = "runs",
    figures_dir: str | Path | None = None,
    docs_dir: str | Path | None = None,
):
    """Optional FastAPI wrapper rooted at `runs_dir`."""
    try:
        from fastapi import Body, FastAPI, HTTPException
        from fastapi.responses import FileResponse, HTMLResponse
    except ImportError as exc:
        raise RuntimeError(
            "FastAPI wrapper requires optional server extras: pip install -e '.[server]'"
        ) from exc

    root = Path(runs_dir).resolve()
    repo_root = _default_repo_root(root)
    ddir = Path(docs_dir).resolve() if docs_dir is not None else (repo_root / "docs")
    fdir = Path(figures_dir).resolve() if figures_dir is not None else (ddir / "figures")
    sandbox_html = resolve_sandbox_html()
    app = FastAPI(title="Privacy Hybrid GUI Agent Console", version=__version__)

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _DASHBOARD_HTML

    @app.get("/sandbox", response_class=HTMLResponse)
    def sandbox() -> str:
        if not sandbox_html.is_file():
            raise HTTPException(status_code=404, detail="Sandbox HTML missing.")
        return sandbox_html.read_text(encoding="utf-8")

    @app.get("/api/overview")
    def get_overview() -> dict[str, Any]:
        return build_overview_payload(root, fdir, docs_dir=ddir)

    @app.get("/api/sessions")
    def list_sessions() -> list[dict[str, Any]]:
        return discover_sessions(root)

    @app.get("/api/sessions/{session_id:path}/image/{filename}")
    def get_image(session_id: str, filename: str):
        path, status = resolve_safe_image(root, session_id, filename)
        if path is None:
            raise HTTPException(status_code=status, detail="Invalid or missing screenshot.")
        return FileResponse(path, media_type="image/png")

    @app.get("/api/sessions/{session_id:path}")
    def get_session(session_id: str) -> dict[str, Any]:
        detail = load_session_detail(root, session_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        return detail

    @app.get("/api/ablation")
    def get_ablation() -> dict[str, Any]:
        return load_ablation_data(root)

    @app.get("/api/figures")
    def list_figures() -> list[dict[str, Any]]:
        return discover_figures(fdir)

    @app.get("/api/figures/{filename:path}")
    def get_figure(filename: str):
        path, status = resolve_safe_figure(fdir, filename)
        if path is None:
            raise HTTPException(status_code=status, detail="Invalid or missing figure.")
        media = "image/gif" if path.suffix.lower() == ".gif" else "image/png"
        return FileResponse(path, media_type=media)

    @app.get("/api/reports")
    def get_reports() -> dict[str, Any]:
        return {"reports": discover_reports(root, docs_dir=ddir)}

    @app.post("/api/sanitize")
    def sanitize(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        raw_len = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        if raw_len > _MAX_SANITIZE_BODY_BYTES:
            raise HTTPException(status_code=400, detail=f"Payload exceeds {_MAX_SANITIZE_BODY_BYTES} bytes")
        try:
            return run_ephemeral_sanitize(payload)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app
