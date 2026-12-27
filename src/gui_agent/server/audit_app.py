"""Read-only audit replay & ablation dashboard.

Provides:
  1. Pure data/security helpers (`discover_sessions`, `load_session_detail`, `resolve_safe_image`,
     `load_ablation_data`) with zero third-party dependencies.
  2. Built-in stdlib HTTP server (`create_builtin_server`) so `gui-agent serve-audit` works out of
     the box even without FastAPI/Starlette.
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


def _safe_resolve(base: Path, rel: str) -> Path | None:
    try:
        candidate = (base / rel).resolve()
        candidate.relative_to(base.resolve())
        return candidate
    except Exception:
        return None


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
                "completed": summary.get("completed"),
                "total_steps": summary.get("total_steps", 0),
                "uia_hits": summary.get("uia_hits", 0),
                "visual_hits": summary.get("visual_hits", 0),
                "leaked_to_planner": summary.get("leaked_entity_types_to_planner", []),
                "leaked_in_audit": summary.get("leaked_entity_types_in_audit", []),
                "avg_privacy_overhead_ms": summary.get("avg_privacy_overhead_ms", 0.0),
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


_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <title>Privacy Hybrid GUI Agent — 审计回放看板</title>
  <style>
    :root { --bg: #0f172a; --panel: #1e293b; --card: #0b1220; --ink: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8; --ok: #22c55e; --bad: #ef4444; --border: #334155; }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--ink); display: flex; height: 100vh; }
    aside { width: 310px; border-right: 1px solid var(--border); padding: 16px; overflow-y: auto; background: #111827; }
    main { flex: 1; padding: 20px; overflow-y: auto; }
    h1 { font-size: 16px; margin: 0 0 12px; color: var(--accent); }
    h2 { font-size: 14px; margin: 16px 0 8px; color: #cbd5e1; }
    .sess { padding: 10px; border: 1px solid var(--border); border-radius: 8px; margin-bottom: 8px; cursor: pointer; background: var(--panel); }
    .sess:hover, .sess.active { border-color: var(--accent); }
    .sess-id { font-family: ui-monospace, monospace; font-size: 12px; word-break: break-all; }
    .pill { display: inline-block; font-size: 11px; padding: 2px 7px; border-radius: 999px; margin-top: 6px; margin-right: 4px; background: #334155; }
    .pill.ok { background: #14532d; color: #bbf7d0; }
    .pill.bad { background: #7f1d1d; color: #fecaca; }
    .stats { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin-bottom: 16px; }
    .stat { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 12px; }
    .stat .label { font-size: 11px; color: var(--muted); }
    .stat .val { font-size: 20px; font-weight: 700; margin-top: 4px; }
    table { width: 100%; border-collapse: collapse; font-size: 12px; background: var(--panel); border-radius: 8px; overflow: hidden; }
    th, td { border-bottom: 1px solid var(--border); padding: 8px 10px; text-align: left; vertical-align: top; }
    th { color: var(--muted); background: var(--card); }
    img.shot { max-width: 100%; border: 1px solid var(--border); border-radius: 8px; margin-top: 8px; }
    pre { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 12px; font-size: 12px; white-space: pre-wrap; overflow-x: auto; }
  </style>
</head>
<body>
  <aside>
    <h1>审计回放看板（只读脱敏）</h1>
    <div style="font-size:12px;color:var(--muted);margin-bottom:12px;">仅展示脱敏后截图与审计 JSONL，不接触 Vault 明文。</div>
    <div id="session-list">加载中...</div>
  </aside>
  <main>
    <div id="stats" class="stats"></div>
    <h2 id="session-title">请选择左侧会话</h2>
    <div id="steps-view"></div>
    <h2>最新 Benchmark 消融汇总</h2>
    <pre id="ablation-view">暂无 ablation_report.md</pre>
  </main>
  <script>
    async function loadSessions() {
      const items = await (await fetch('/api/sessions')).json();
      const box = document.getElementById('session-list');
      if (!items.length) { box.textContent = '暂无会话记录'; return; }
      box.innerHTML = '';
      items.forEach((s, i) => {
        const div = document.createElement('div');
        div.className = 'sess';
        const leaked = (s.leaked_to_planner?.length || 0) + (s.leaked_in_audit?.length || 0);
        div.innerHTML = `
          <div class="sess-id">${s.id}</div>
          <div>
            <span class="pill ${leaked === 0 ? 'ok' : 'bad'}">${leaked === 0 ? '0 泄露' : '泄露 ' + leaked}</span>
            <span class="pill">UIA:${s.uia_hits} / VIS:${s.visual_hits}</span>
            <span class="pill">${s.total_steps} 步</span>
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
      const data = await (await fetch('/api/sessions/' + enc)).json();
      const sm = data.summary || {};
      const stats = [
        ['完成状态', sm.completed ? '已完成' : '中止'],
        ['总步数', sm.total_steps ?? data.steps.length],
        ['UIA 命中', sm.uia_hits ?? 0],
        ['视觉兜底', sm.visual_hits ?? 0],
        ['平均脱敏耗时', (sm.avg_privacy_overhead_ms ?? 0) + ' ms'],
      ];
      document.getElementById('stats').innerHTML = stats.map(([l, v]) =>
        `<div class="stat"><div class="label">${l}</div><div class="val">${v}</div></div>`
      ).join('');
      let html = '<table><tr><th>步</th><th>脱敏模式</th><th>动作(脱敏)</th><th>通道</th><th>风险</th><th>耗时</th><th>脱敏截图</th></tr>';
      for (const r of data.steps) {
        const imgName = r.sanitized_screenshot_path ? r.sanitized_screenshot_path.split(/[\\\\/]/).pop() : '';
        const imgTag = imgName ? `<img class="shot" src="/api/sessions/${enc}/image/${encodeURIComponent(imgName)}" />` : '-';
        html += `<tr>
          <td>${r.step_index}</td>
          <td>${r.privacy_mode}</td>
          <td><pre style="margin:0;padding:6px;max-width:340px;">${JSON.stringify(r.planned_action_sanitized, null, 2)}</pre></td>
          <td>${r.execution_channel}</td>
          <td>${r.risk_level}</td>
          <td>${Number(r.privacy_overhead_ms || 0).toFixed(1)} ms</td>
          <td style="width:260px;">${imgTag}</td>
        </tr>`;
      }
      html += '</table>';
      document.getElementById('steps-view').innerHTML = html;
    }
    async function loadAblation() {
      const data = await (await fetch('/api/ablation')).json();
      document.getElementById('ablation-view').textContent = data.markdown || JSON.stringify(data.summary || {}, null, 2);
    }
    loadSessions();
    loadAblation();
  </script>
</body>
</html>
"""


def render_dashboard_html() -> str:
    return _DASHBOARD_HTML


def create_builtin_server(
    runs_dir: str | Path = "runs",
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    """Create a zero-dependency threaded HTTP server serving the read-only audit dashboard."""
    root = Path(runs_dir).resolve()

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

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            raw_path = unquote(parsed.path)

            if raw_path == "/":
                body = _DASHBOARD_HTML.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if raw_path == "/api/sessions":
                self._send_json(discover_sessions(root))
                return

            if raw_path == "/api/ablation":
                self._send_json(load_ablation_data(root))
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


def create_audit_app(runs_dir: str | Path = "runs"):
    """Optional FastAPI wrapper rooted at `runs_dir`."""
    try:
        from fastapi import FastAPI, HTTPException
        from fastapi.responses import FileResponse, HTMLResponse
    except ImportError as exc:
        raise RuntimeError(
            "FastAPI wrapper requires optional server extras: pip install -e '.[server]'"
        ) from exc

    root = Path(runs_dir).resolve()
    app = FastAPI(title="Privacy Hybrid GUI Agent Audit Dashboard", version="0.2.0")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _DASHBOARD_HTML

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

    return app
