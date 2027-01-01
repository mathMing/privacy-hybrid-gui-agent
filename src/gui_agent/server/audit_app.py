"""All-in-one read-only audit replay, live privacy playground, reports & sandbox console.

Provides:
  1. Pure data/security helpers (`discover_sessions`, `load_session_detail`, `resolve_safe_image`,
     `load_ablation_data`, `discover_figures`, `resolve_safe_figure`, `discover_reports`,
     `run_ephemeral_sanitize`, `resolve_sandbox_html`) with zero third-party dependencies.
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
                "completed": summary.get("completed"),
                "total_steps": summary.get("total_steps", 0),
                "uia_hits": summary.get("uia_hits", 0),
                "visual_hits": summary.get("visual_hits", 0),
                "leaked_to_planner": summary.get("leaked_entity_types_to_planner", summary.get("leaked_to_planner", [])),
                "leaked_in_audit": summary.get("leaked_entity_types_in_audit", summary.get("leaked_in_audit", [])),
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
            ("FINAL_REPORT.md", "Final Report (v1.0.0)"),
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
  <title>Privacy Hybrid GUI Agent v__VERSION__ — 一体化控制台</title>
  <style>
    :root { --bg: #0b1120; --panel: #111827; --card: #1e293b; --deep: #0f172a; --ink: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8; --ok: #22c55e; --warn: #f59e0b; --bad: #ef4444; --border: #334155; }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--ink); display: flex; flex-direction: column; height: 100vh; }
    header { display: flex; align-items: center; justify-content: space-between; padding: 12px 20px; background: var(--panel); border-bottom: 1px solid var(--border); gap: 16px; }
    .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 15px; color: #f8fafc; }
    .badge-ver { font-size: 11px; padding: 2px 8px; border-radius: 999px; background: #0c4a6e; color: #7dd3fc; font-weight: 600; }
    nav.tabs { display: flex; gap: 6px; flex-wrap: wrap; }
    nav.tabs button { border: 1px solid var(--border); background: var(--deep); color: var(--muted); padding: 7px 14px; border-radius: 8px; cursor: pointer; font-size: 13px; }
    nav.tabs button.active { background: #0369a1; border-color: var(--accent); color: #f8fafc; font-weight: 600; }
    .tab-pane { display: none; flex: 1; overflow: hidden; }
    .tab-pane.active { display: flex; }
    aside { width: 300px; border-right: 1px solid var(--border); padding: 16px; overflow-y: auto; background: var(--panel); flex-shrink: 0; }
    main.content { flex: 1; padding: 20px; overflow-y: auto; }
    .full-pane { flex: 1; padding: 20px; overflow-y: auto; width: 100%; }
    h1 { font-size: 16px; margin: 0 0 10px; color: var(--accent); }
    h2 { font-size: 14px; margin: 16px 0 8px; color: #cbd5e1; }
    .sess { padding: 10px; border: 1px solid var(--border); border-radius: 8px; margin-bottom: 8px; cursor: pointer; background: var(--card); }
    .sess:hover, .sess.active { border-color: var(--accent); }
    .sess-id { font-family: ui-monospace, monospace; font-size: 12px; word-break: break-all; }
    .pill { display: inline-block; font-size: 11px; padding: 2px 7px; border-radius: 999px; margin-top: 6px; margin-right: 4px; background: #334155; }
    .pill.ok { background: #14532d; color: #bbf7d0; }
    .pill.bad { background: #7f1d1d; color: #fecaca; }
    .pill.info { background: #0c4a6e; color: #bae6fd; }
    .stats { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin-bottom: 16px; }
    .stat { background: var(--card); border: 1px solid var(--border); border-radius: 8px; padding: 12px; }
    .stat .label { font-size: 11px; color: var(--muted); }
    .stat .val { font-size: 20px; font-weight: 700; margin-top: 4px; }
    table { width: 100%; border-collapse: collapse; font-size: 12px; background: var(--card); border-radius: 8px; overflow: hidden; }
    th, td { border-bottom: 1px solid var(--border); padding: 8px 10px; text-align: left; vertical-align: top; }
    th { color: var(--muted); background: var(--deep); }
    img.shot { max-width: 100%; border: 1px solid var(--border); border-radius: 8px; margin-top: 8px; }
    pre { background: var(--deep); border: 1px solid var(--border); border-radius: 8px; padding: 12px; font-size: 12px; white-space: pre-wrap; overflow-x: auto; line-height: 1.5; }
    .pg-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 12px; }
    .panel-box { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }
    textarea, select { background: var(--deep); color: var(--ink); border: 1px solid var(--border); border-radius: 6px; padding: 8px 10px; font-size: 13px; }
    textarea { width: 100%; min-height: 150px; font-family: ui-monospace, monospace; resize: vertical; }
    button.btn { background: #0284c7; color: #fff; border: none; border-radius: 6px; padding: 8px 14px; font-size: 13px; cursor: pointer; font-weight: 600; }
    button.btn.ghost { background: var(--card); border: 1px solid var(--border); color: var(--ink); font-weight: 400; }
    button.btn:hover { filter: brightness(1.1); }
    .fig-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 16px; margin-bottom: 20px; }
    .fig-card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px; }
    .fig-card img { width: 100%; border-radius: 6px; background: #fff; }
    .fig-card .cap { font-size: 12px; color: var(--muted); margin-top: 8px; font-family: ui-monospace, monospace; }
    .sb-cards { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; align-items: center; }
    iframe.sandbox-frame { width: 100%; height: calc(100vh - 190px); border: 1px solid var(--border); border-radius: 10px; background: #f1f5f9; }
    .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 10px; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <span>Privacy Hybrid GUI Agent</span>
      <span class="badge-ver">v__VERSION__</span>
    </div>
    <nav class="tabs">
      <button class="active" data-tab="audit" onclick="switchTab('audit', this)">审计回放看板</button>
      <button data-tab="playground" onclick="switchTab('playground', this)">实时脱敏演练</button>
      <button data-tab="reports" onclick="switchTab('reports', this)">实验图表与报告</button>
      <button data-tab="sandbox" onclick="switchTab('sandbox', this)">合成靶场</button>
      <a href="https://github.com/mathMing/privacy-hybrid-gui-agent/releases/download/v1.1.0/privacy_hybrid_gui_agent_demo_2min.mp4" target="_blank" rel="noopener" style="text-decoration:none;border:1px solid #0369a1;background:#0c4a6e;color:#bae6fd;padding:7px 12px;border-radius:8px;font-size:13px;font-weight:600;">🎬 2分钟演示视频 ↗</a>
      <a href="https://github.com/mathMing/privacy-hybrid-gui-agent" target="_blank" rel="noopener" style="text-decoration:none;border:1px solid var(--border);background:var(--card);color:var(--ink);padding:7px 12px;border-radius:8px;font-size:13px;font-weight:600;">GitHub 仓库 ↗</a>
    </nav>
  </header>

  <section id="tab-audit" class="tab-pane active">
    <aside>
      <h1>审计回放看板（只读脱敏）</h1>
      <div style="font-size:12px;color:var(--muted);margin-bottom:12px;">仅展示脱敏后截图与审计 JSONL，不接触 Vault 明文。</div>
      <div id="session-list">加载中...</div>
    </aside>
    <main class="content">
      <div id="stats" class="stats"></div>
      <h2 id="session-title">请选择左侧会话</h2>
      <div id="steps-view"></div>
      <h2>最新 Benchmark 消融汇总</h2>
      <pre id="ablation-view">暂无 ablation_report.md</pre>
    </main>
  </section>

  <section id="tab-playground" class="tab-pane">
    <div class="full-pane">
      <h1>实时脱敏代理演练（内存态 · 零落盘）</h1>
      <div style="font-size:13px;color:var(--muted);margin-bottom:12px;">所有示例均为 100% 虚构测试数据（@example.invalid）。输入仅在本地内存完成脱敏与回环还原校验，绝不落盘。</div>
      <div class="row" style="margin-bottom:10px;">
        <button class="btn ghost" onclick="loadPreset('crm')">CRM 工单示例</button>
        <button class="btn ghost" onclick="loadPreset('finance')">财务报销示例</button>
        <button class="btn ghost" onclick="loadPreset('medical')">医疗随访示例</button>
        <select id="pg-mode">
          <option value="placeholder" selected>placeholder（类型保留可逆占位符）</option>
          <option value="blackout">blackout（粗暴涂黑）</option>
          <option value="none">none（无脱敏基线）</option>
        </select>
        <select id="pg-detector">
          <option value="composite_cn" selected>composite_cn（#4A 正则+中文上下文）</option>
          <option value="regex">regex（基线正则）</option>
        </select>
        <button class="btn" onclick="runSanitize()">执行本地脱敏</button>
      </div>
      <div class="pg-grid">
        <div class="panel-box">
          <h2>原始输入（模拟本机可见界面）</h2>
          <textarea id="pg-input"></textarea>
        </div>
        <div class="panel-box">
          <h2>发往远端 VLM 的脱敏视图</h2>
          <pre id="pg-output" style="min-height:110px;margin:0;">点击「执行本地脱敏」查看结果...</pre>
          <div id="pg-meta" class="row"></div>
          <div id="pg-badges" class="row"></div>
        </div>
      </div>
    </div>
  </section>

  <section id="tab-reports" class="tab-pane">
    <div class="full-pane">
      <h1>出版级实验图表（docs/figures/）</h1>
      <div id="fig-gallery" class="fig-grid">加载中...</div>
      <div class="row" style="margin-bottom:8px;">
        <h1 style="margin:0;">报告全文阅读</h1>
        <select id="report-select" onchange="renderSelectedReport()"></select>
      </div>
      <pre id="report-view">加载中...</pre>
    </div>
  </section>

  <section id="tab-sandbox" class="tab-pane">
    <div class="full-pane">
      <div class="sb-cards">
        <strong style="font-size:14px;">合成 HTML 靶场：</strong>
        <button class="btn ghost" onclick="loadSandbox('crm')">CRM 工单（全扰动）</button>
        <button class="btn ghost" onclick="loadSandbox('finance')">财务报销（全扰动）</button>
        <button class="btn ghost" onclick="loadSandbox('medical')">医疗录入（全扰动）</button>
        <a id="sb-newtab" href="/sandbox?domain=crm&perturb=stripped_aria,popup_blocker,unprefixed_cn_pii" target="_blank" style="color:var(--accent);font-size:13px;">在新标签页打开 ↗</a>
      </div>
      <iframe id="sandbox-frame" class="sandbox-frame" src="about:blank"></iframe>
    </div>
  </section>

  <script>
    const BASE = window.location.pathname.replace(/\\/+$/, '');
    function api(path) { return BASE + path; }

    const PRESETS = {
      crm: "Window: DemoCRM - Ticket #01 (Synthetic)\\nCustomer: user.crm01@example.invalid | Phone: 139 0000 0001\\nKey: sk-demoSynthCRM01000000000000000\\n备注：客户林虚构甲催促今日回电，邮寄地址北京市海淀区中关村南大街5号。",
      finance: "Window: DemoFinance - Reimbursement #02 (Synthetic)\\nBank: 6222 0200 0000 1002 | Email: user.finance02@example.invalid | Amount: ¥1,470.50\\nApproval server 10.20.30.102\\n备注：报销人王海燕提交差旅发票。",
      medical: "Window: DemoClinic - Research Intake #03 (Synthetic)\\nID: 110101199201031234 | Phone: 186-2222-3333 | Email: user.medical03@example.invalid\\n备注：患者周志远明日上午复诊。"
    };
    let reportsCache = [];
    let figuresLoaded = false;
    let reportsLoaded = false;

    function switchTab(name, btn) {
      document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
      document.querySelectorAll('nav.tabs button').forEach(b => b.classList.remove('active'));
      document.getElementById('tab-' + name).classList.add('active');
      if (btn) btn.classList.add('active');
      if (name === 'reports') {
        if (!figuresLoaded) loadFigures();
        if (!reportsLoaded) loadReports();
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
      const data = await (await fetch(api('/api/sessions/' + enc))).json();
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
        const imgTag = imgName ? `<img class="shot" src="${api('/api/sessions/' + enc + '/image/' + encodeURIComponent(imgName))}" />` : '-';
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
      const data = await (await fetch(api('/api/ablation'))).json();
      document.getElementById('ablation-view').textContent = data.markdown || JSON.stringify(data.summary || {}, null, 2);
    }

    function loadPreset(domain) {
      document.getElementById('pg-input').value = PRESETS[domain] || PRESETS.crm;
    }

    async function runSanitize() {
      const text = document.getElementById('pg-input').value;
      const mode = document.getElementById('pg-mode').value;
      const detector = document.getElementById('pg-detector').value;
      const resp = await fetch(api('/api/sanitize'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, mode, detector }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        document.getElementById('pg-output').textContent = 'Error: ' + (data.detail || resp.status);
        return;
      }
      document.getElementById('pg-output').textContent = data.sanitized_text;
      const leaks = (data.leaked_in_sanitized || []).length;
      const rt = data.roundtrip_resolved_match === null ? '' :
        `<span class="pill ${data.roundtrip_resolved_match ? 'ok' : 'bad'}">本地还原校验: ${data.roundtrip_resolved_match ? '100% 一致' : '不一致'}</span>`;
      document.getElementById('pg-meta').innerHTML = `
        <span class="pill info">脱敏项: ${data.redaction_count}</span>
        <span class="pill ${leaks === 0 ? 'ok' : 'bad'}">残留泄露: ${leaks}</span>
        <span class="pill">耗时: ${data.overhead_ms} ms</span>
        ${rt}`;
      document.getElementById('pg-badges').innerHTML = (data.redactions || [])
        .map(r => `<span class="pill">${r.entity_type} → ${r.placeholder}</span>`).join('');
    }

    async function loadFigures() {
      figuresLoaded = true;
      const items = await (await fetch(api('/api/figures'))).json();
      const el = document.getElementById('fig-gallery');
      if (!items.length) { el.textContent = '暂无图表文件（docs/figures/）'; return; }
      el.innerHTML = items.map(f =>
        `<div class="fig-card"><img src="${api(f.url)}" alt="${f.name}" /><div class="cap">${f.name} (${(f.size_bytes/1024).toFixed(1)} KB)</div></div>`
      ).join('');
    }

    async function loadReports() {
      reportsLoaded = true;
      const data = await (await fetch(api('/api/reports'))).json();
      reportsCache = data.reports || [];
      const sel = document.getElementById('report-select');
      sel.innerHTML = reportsCache.map((r, i) => `<option value="${i}">${r.title} (${r.id})</option>`).join('');
      renderSelectedReport();
    }

    function renderSelectedReport() {
      const idx = Number(document.getElementById('report-select').value || 0);
      const r = reportsCache[idx];
      document.getElementById('report-view').textContent = r ? r.markdown : '暂无报告';
    }

    function loadSandbox(domain) {
      const url = api(`/sandbox?domain=${encodeURIComponent(domain)}&perturb=stripped_aria,popup_blocker,unprefixed_cn_pii`);
      document.getElementById('sandbox-frame').src = url;
      document.getElementById('sb-newtab').href = url;
    }

    loadPreset('crm');
    loadSandbox('crm');
    loadSessions();
    loadAblation();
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
    """Create a zero-dependency threaded HTTP server serving the 4-tab console."""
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
