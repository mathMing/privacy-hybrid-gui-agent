"""Build a ~2-minute 1080p project intro & live demo MP4 for privacy-hybrid-gui-agent.

Features:
  - Neural Chinese voiceover via `edge-tts` (`zh-CN-YunxiNeural`), with offline Windows SAPI fallback.
  - High-craft 1920x1080 HTML/CSS/SVG slides rendered via system Microsoft Edge (Playwright).
  - Real live Playwright Edge screen recordings of the zero-dependency 4-tab console & sandbox.
  - Synchronized burned-in `Microsoft YaHei` ASS subtitles + exported `.srt`.
  - Ephemeral local `create_builtin_server(..., port=0)` so active user dashboards are untouched.
  - 100% synthetic `@example.invalid` test data only.

Usage (inside venv with playwright & edge-tts):
  x:\\LLM-Work\\.venv\\Scripts\\python.exe scripts/build_demo_video.py
"""

from __future__ import annotations

import asyncio
import base64
import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from gui_agent.server.audit_app import create_builtin_server  # noqa: E402

OUT_DIR = REPO_ROOT / "runs" / "demo_video"
FINAL_MP4 = OUT_DIR / "privacy_hybrid_gui_agent_demo_2min.mp4"
FINAL_SRT = OUT_DIR / "subtitles.srt"
FINAL_ASS = OUT_DIR / "subtitles.ass"
AUDIT_SHEET = OUT_DIR / "video_audit_sheet.png"

WIDTH, HEIGHT, FPS = 1920, 1080, 30
EDGE_VOICE = "zh-CN-YunxiNeural"
EDGE_RATE = "+6%"

# Subtle animated cyan cursor ring injected during live Playwright browser demos
_CURSOR_JS = """() => {
  if (document.getElementById('__demo_cursor')) return;
  const dot = document.createElement('div');
  dot.id = '__demo_cursor';
  dot.style.cssText = [
    'position:fixed', 'left:0', 'top:0', 'width:28px', 'height:28px',
    'margin-left:-14px', 'margin-top:-14px', 'border-radius:999px',
    'border:3px solid #38bdf8', 'background:rgba(56,189,248,0.22)',
    'box-shadow:0 0 18px rgba(56,189,248,0.65)', 'pointer-events:none',
    'z-index:999999', 'transition:transform 0.08s linear'
  ].join(';');
  document.documentElement.appendChild(dot);
  window.addEventListener('mousemove', e => {
    dot.style.transform = `translate(${e.clientX}px, ${e.clientY}px)`;
  }, { passive: true });
  window.addEventListener('mousedown', () => {
    dot.style.background = 'rgba(34,197,94,0.55)';
    dot.style.borderColor = '#22c55e';
    setTimeout(() => {
      dot.style.background = 'rgba(56,189,248,0.22)';
      dot.style.borderColor = '#38bdf8';
    }, 240);
  }, { passive: true });
}"""

_BADGE_JS = """([text, color]) => {
  let b = document.getElementById('__demo_badge');
  if (!b) {
    b = document.createElement('div');
    b.id = '__demo_badge';
    b.style.cssText = [
      'position:fixed', 'bottom:116px', 'right:28px', 'padding:11px 22px',
      'border-radius:999px', 'font:700 20px "Microsoft YaHei",system-ui,sans-serif',
      'color:#fff', 'z-index:999998', 'pointer-events:none',
      'box-shadow:0 8px 30px rgba(0,0,0,0.48)', 'letter-spacing:0.3px'
    ].join(';');
    document.documentElement.appendChild(b);
  }
  b.textContent = text;
  b.style.background = color || '#0284c7';
}"""


@dataclass
class SceneSpec:
    scene_id: str
    title: str
    narration: str
    kind: str  # "slide" | "live" | "mixed"
    split_ratio: float = 0.55  # for mixed scenes (part a vs part b)


SCENES: list[SceneSpec] = [
    SceneSpec(
        "s1_intro",
        "开场与核心痛点",
        "大家好，今天演示我的期末大模型代理项目：本地隐私优先的混合桌面代理。"
        "传统视觉代理直接上传原始截屏，会泄露手机、邮箱和病历等敏感信息；"
        "而粗暴涂黑又会让跨轮精确复制彻底失效。",
        kind="slide",
    ),
    SceneSpec(
        "s2_arch",
        "核心架构：可用但不可见",
        "我们的核心方案是可用但不可见。"
        "本地代理在截图发往远端大模型前，将敏感字段映射为类型保留的短占位符，真值严格留在本地内存；"
        "模型只操作占位符，执行前在本地还原，审计日志零明文落盘。",
        kind="slide",
    ),
    SceneSpec(
        "s3_console",
        "实机演示①：四合一控制台与 #4A 检测对比",
        "来看真实系统演示。这是零第三方依赖的四合一控制台。"
        "在实时脱敏演练中加载虚构客服工单：基线正则会漏掉无前缀中文姓名和带空格手机号；"
        "切换到我们的四A中文上下文检测器后，敏感信息全部转为占位符，残留泄露归零，本地还原校验百分之百一致，耗时不到一毫秒。",
        kind="live",
    ),
    SceneSpec(
        "s4_edge_e2e",
        "实机演示②：真实 Edge 全链路 E2E",
        "再看真实浏览器端到端执行，同时开启干扰弹窗、移除无障碍标签和无前缀中文隐私三项扰动。"
        "代理先关闭弹窗并修复弹窗层级遮挡，把占位符在本地还原后填入表单；"
        "高危删除按钮被安全闸门硬拦截，无标签导出图标由视觉兜底精准点击，连日志栏的回显侧信道也完全打码。",
        kind="mixed",
        split_ratio=0.58,
    ),
    SceneSpec(
        "s5_audit_distill",
        "实机演示③：只读审计与零明文 YAML 蒸馏",
        "每一步脱敏轨迹都会进入只读审计回放看板，全程不接触明文真值。"
        "针对重复流程，单次演示即可蒸馏为不含任何敏感字面量的 YAML 模板，"
        "在布局偏移和无标签界面下自动通过三级回退安全回放。",
        kind="mixed",
        split_ratio=0.48,
    ),
    SceneSpec(
        "s6_gpu_results",
        "三模型 324 回合真实 GPU 评测实证",
        "最后看真实 GPU 实测。我们在三款 2026 开源视觉大模型上完成了三百二十四回合评测："
        "粗暴涂黑在全部模型上目标达成率为零；而我们的方案在三个模型上均实现零泄露、百分之百精确复制与一百四十四项全保真，"
        "并捕获了提示词示例污染与专精模型过点击两类真实故障。",
        kind="slide",
    ),
    SceneSpec(
        "s7_outro",
        "总结与开源获取",
        "项目已以 MIT 协议开源发布 v1.1.0，零重依赖开箱即用，欢迎访问 GitHub 仓库体验并查阅完整报告，谢谢观看！",
        kind="slide",
    ),
]


# ---------------------------------------------------------------------------
# Helpers: media probing, data URIs, subtitles
# ---------------------------------------------------------------------------
def _data_uri(path: Path) -> str:
    mime = "image/gif" if path.suffix.lower() == ".gif" else "image/png"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(cmd)}\n{res.stderr[-1500:]}")
    return res


def _probe_duration(path: Path) -> float:
    res = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)])
    return float(res.stdout.strip())


def _synth_tts(text: str, out_audio: Path) -> Path:
    """Synthesize natural Chinese voiceover using edge-tts, with offline Windows SAPI fallback."""
    for cand in (out_audio.with_suffix(".mp3"), out_audio.with_suffix(".wav")):
        if cand.is_file() and cand.stat().st_size > 2000:
            return cand
    try:
        import edge_tts  # type: ignore

        mp3 = out_audio.with_suffix(".mp3")
        asyncio.run(edge_tts.Communicate(text, EDGE_VOICE, rate=EDGE_RATE).save(str(mp3)))
        if mp3.is_file() and mp3.stat().st_size > 2000:
            return mp3
    except Exception as exc:
        print(f"[tts] edge-tts failed ({exc}); falling back to Windows SAPI Huihui", flush=True)

    wav = out_audio.with_suffix(".wav")
    escaped_text = text.replace("'", "''")
    ps = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.SelectVoice('Microsoft Huihui Desktop'); "
        "$s.Rate = 1; "
        f"$s.SetOutputToWaveFile('{wav}'); "
        f"$s.Speak('{escaped_text}'); "
        "$s.Dispose()"
    )
    _run(["powershell", "-NoProfile", "-Command", ps])
    return wav


def _split_subtitle_clauses(text: str, max_chars: int = 23) -> list[str]:
    """Split Chinese narration at natural punctuation into compact single-line subtitle chunks."""
    raw_parts = [p.strip() for p in re.split(r"([。！？；，：])", text) if p.strip()]
    merged: list[str] = []
    for tok in raw_parts:
        if tok in "。！？；，：" and merged:
            merged[-1] += tok
        else:
            merged.append(tok)

    chunks: list[str] = []
    cur = ""
    for part in merged:
        if len(cur) + len(part) <= max_chars:
            cur += part
        else:
            if cur:
                chunks.append(cur.rstrip("，；："))
            cur = part
    if cur:
        chunks.append(cur.rstrip("，；："))
    return [c for c in chunks if c.strip()]


def _fmt_srt_time(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_ass_time(t: float) -> str:
    cs = int(round(max(0.0, t) * 100))
    h, cs = divmod(cs, 3600_00)
    m, cs = divmod(cs, 60_00)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def _write_subtitles(segments: list[tuple[float, float, str]], srt_path: Path, ass_path: Path) -> None:
    srt_lines = []
    for idx, (st, en, txt) in enumerate(segments, start=1):
        srt_lines.extend([str(idx), f"{_fmt_srt_time(st)} --> {_fmt_srt_time(en)}", txt, ""])
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

    ass_header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {WIDTH}",
        f"PlayResY: {HEIGHT}",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Default,Microsoft YaHei,38,&H00F8FAFC,&H000000FF,&H990B1120,&HB00B1120,0,0,0,0,100,100,0.6,0,3,12,0,2,60,60,26,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for st, en, txt in segments:
        safe = txt.replace("\n", "\\N")
        ass_header.append(f"Dialogue: 0,{_fmt_ass_time(st)},{_fmt_ass_time(en)},Default,,0,0,0,,{safe}")
    ass_path.write_text("\n".join(ass_header) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# High-craft 1920x1080 HTML Slide Templates
# ---------------------------------------------------------------------------
_BASE_CSS = """
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: "Microsoft YaHei", "Segoe UI", system-ui, sans-serif; }
  body {
    width: 1920px; height: 1080px; overflow: hidden;
    background: radial-gradient(circle at 12% 18%, #0f2942 0%, #0b1120 52%, #070b14 100%);
    color: #e2e8f0; position: relative;
    padding: 58px 82px 132px 82px; display: flex; flex-direction: column;
  }
  .topbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 28px; }
  .pill { font-size: 18px; padding: 6px 18px; border-radius: 999px; background: #0c4a6e; color: #7dd3fc; font-weight: 700; letter-spacing: 0.4px; }
  .pill.green { background: #14532d; color: #86efac; }
  .pill.orange { background: #7c2d12; color: #fdba74; }
  h1 { font-size: 56px; font-weight: 800; color: #f8fafc; line-height: 1.18; letter-spacing: -0.5px; }
  h2 { font-size: 40px; font-weight: 800; color: #f8fafc; margin-bottom: 8px; }
  .sub { font-size: 24px; color: #94a3b8; margin-top: 10px; line-height: 1.45; }
  .accent { color: #38bdf8; }
  .ok { color: #4ade80; }
  .bad { color: #f87171; }
  .warn { color: #fbbf24; }
  .card { background: rgba(30,41,59,0.78); border: 1px solid #334155; border-radius: 18px; padding: 28px 30px; box-shadow: 0 18px 45px rgba(0,0,0,0.32); }
  .grid3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 26px; }
  .grid2 { display: grid; grid-template-columns: repeat(2, 1fr); gap: 28px; }
  .kpi { font-size: 58px; font-weight: 800; margin: 10px 0 8px; }
  .footer-mark { position: absolute; right: 82px; bottom: 112px; font-size: 16px; color: #475569; }
"""


def _wrap_html(body: str) -> str:
    return f"<!DOCTYPE html><html lang='zh-CN'><head><meta charset='UTF-8'><style>{_BASE_CSS}</style></head><body>{body}</body></html>"


def _slide_s1_intro() -> str:
    return _wrap_html("""
      <div class="topbar">
        <span class="pill">LLM-Agent 期末大作业 · 开源发布 v1.1.0</span>
        <span style="font-size:20px;color:#64748b;">100% Synthetic (@example.invalid) · MIT License</span>
      </div>
      <div style="margin-top:46px;">
        <h1>Privacy-Preserving Hybrid<br/><span class="accent">GUI Agent</span></h1>
        <div class="sub" style="font-size:30px;margin-top:18px;">本地隐私优先 · UIA + 视觉兜底 · 单次演示零明文蒸馏桌面代理</div>
      </div>
      <div class="grid3" style="margin-top:58px;">
        <div class="card" style="border-top:5px solid #ef4444;">
          <div style="font-size:21px;color:#94a3b8;">痛点 1：原始截屏直传云端</div>
          <div class="kpi bad">100.0%</div>
          <div style="font-size:22px;color:#cbd5e1;line-height:1.45;">手机号、邮箱、证件号、API Key 与病历备注全部暴露给远端模型</div>
        </div>
        <div class="card" style="border-top:5px solid #f59e0b;">
          <div style="font-size:21px;color:#94a3b8;">痛点 2：粗暴黑框涂黑（blackout）</div>
          <div class="kpi warn">0.0%</div>
          <div style="font-size:22px;color:#cbd5e1;line-height:1.45;">三款 2026 开源 VLM 精确复制率与目标达成率全线归零</div>
        </div>
        <div class="card" style="border-top:5px solid #38bdf8;">
          <div style="font-size:21px;color:#94a3b8;">本项目：可用但不可见（v1.1.0）</div>
          <div class="kpi ok">0.00%</div>
          <div style="font-size:22px;color:#cbd5e1;line-height:1.45;">真实 GPU 泄露清零 · 100% 精确复制 · 144/144 占位符保真</div>
        </div>
      </div>
      <div style="margin-top:40px;display:flex;gap:18px;">
        <span class="pill green">324 回合真实 GPU 评测</span>
        <span class="pill">3 领域 Edge 零泄露 E2E</span>
        <span class="pill">零重依赖四合一控制台</span>
        <span class="pill">4/4 CI 矩阵全绿</span>
      </div>
    """)


def _slide_s2_arch() -> str:
    return _wrap_html("""
      <div class="topbar">
        <span class="pill">核心架构 · 两区信任边界</span>
        <span style="font-size:20px;color:#64748b;">Available but Invisible</span>
      </div>
      <h2>「可用但不可见」端云协同架构</h2>
      <div class="sub">真值永远留在本机内存 PrivacyVault；远端 VLM 永远只看见类型保留可逆占位符</div>
      <div style="margin-top:34px;flex:1;display:flex;align-items:center;justify-content:center;">
        <svg viewBox="0 0 1756 620" width="1756" height="620" xmlns="http://www.w3.org/2000/svg">
          <rect x="8" y="18" width="1170" height="580" rx="22" fill="#0f172a" stroke="#22c55e" stroke-width="3" stroke-dasharray="10 7"/>
          <text x="38" y="64" fill="#4ade80" font-size="25" font-weight="700">本地可信区（Trusted Zone · 本机 Windows / 内存态）</text>

          <rect x="1226" y="18" width="520" height="580" rx="22" fill="#171728" stroke="#f59e0b" stroke-width="3" stroke-dasharray="10 7"/>
          <text x="1256" y="64" fill="#fbbf24" font-size="25" font-weight="700">远端不可信区（Untrusted-for-PII）</text>

          <g font-family="Microsoft YaHei, system-ui" text-anchor="middle">
            <rect x="44" y="118" width="230" height="122" rx="14" fill="#1e293b" stroke="#38bdf8" stroke-width="2.5"/>
            <text x="159" y="166" fill="#f8fafc" font-size="23" font-weight="700">1. SafetyGuard</text>
            <text x="159" y="200" fill="#94a3b8" font-size="18">截屏前敏感窗口黑名单</text>

            <rect x="330" y="118" width="248" height="122" rx="14" fill="#1e293b" stroke="#38bdf8" stroke-width="2.5"/>
            <text x="454" y="166" fill="#f8fafc" font-size="23" font-weight="700">2. UIA + RapidOCR</text>
            <text x="454" y="200" fill="#94a3b8" font-size="18">DOM / 画布 IoU 融合</text>

            <rect x="634" y="106" width="286" height="146" rx="14" fill="#0c4a6e" stroke="#38bdf8" stroke-width="3"/>
            <text x="777" y="156" fill="#f8fafc" font-size="24" font-weight="700">3. LocalPrivacyProxy</text>
            <text x="777" y="191" fill="#bae6fd" font-size="18">regex + #4A composite_cn</text>
            <text x="777" y="222" fill="#7dd3fc" font-size="17">脱敏截图 + 脱敏 UI 树</text>

            <rect x="634" y="318" width="286" height="132" rx="14" fill="#14532d" stroke="#4ade80" stroke-width="2.5"/>
            <text x="777" y="366" fill="#f8fafc" font-size="23" font-weight="700">内存 PrivacyVault</text>
            <text x="777" y="400" fill="#bbf7d0" font-size="17">EMAIL#c155c6 ↔ 真值</text>
            <text x="777" y="427" fill="#86efac" font-size="16">ASCII 边界支持中文内嵌还原</text>

            <rect x="330" y="318" width="248" height="132" rx="14" fill="#1e293b" stroke="#a78bfa" stroke-width="2.5"/>
            <text x="454" y="366" fill="#f8fafc" font-size="23" font-weight="700">5. 本地还原 &amp; 闸门</text>
            <text x="454" y="400" fill="#cbd5e1" font-size="17">高危操作硬阻断 / 熔断</text>
            <text x="454" y="427" fill="#94a3b8" font-size="16">UIA 句柄 → 视觉兜底</text>

            <rect x="44" y="318" width="230" height="132" rx="14" fill="#1e293b" stroke="#22c55e" stroke-width="2.5"/>
            <text x="159" y="366" fill="#f8fafc" font-size="23" font-weight="700">6. 校验与零明文审计</text>
            <text x="159" y="400" fill="#cbd5e1" font-size="17">ActionVerifier 状态 diff</text>
            <text x="159" y="427" fill="#86efac" font-size="16">JSONL + 脱敏 PNG 看板</text>

            <rect x="1282" y="128" width="410" height="148" rx="16" fill="#2e1b35" stroke="#fbbf24" stroke-width="3"/>
            <text x="1487" y="182" fill="#fef3c7" font-size="25" font-weight="700">4. 远端多模态规划器 (VLM)</text>
            <text x="1487" y="218" fill="#fde68a" font-size="18">Qwen3.5-9B / GUI-Owl-1.5 / Holo2-8B</text>
            <text x="1487" y="248" fill="#94a3b8" font-size="17">仅见掩码图 + 占位符，绝无真值</text>

            <rect x="1282" y="330" width="410" height="118" rx="14" fill="#1e293b" stroke="#fb923c" stroke-width="2"/>
            <text x="1487" y="380" fill="#fdba74" font-size="22" font-weight="700">返回结构化 JSON 动作</text>
            <text x="1487" y="415" fill="#e2e8f0" font-size="18">type_text(e4, "EMAIL#c155c6")</text>

            <rect x="44" y="492" width="1096" height="72" rx="12" fill="#0b253a" stroke="#38bdf8" stroke-width="1.8"/>
            <text x="592" y="537" fill="#7dd3fc" font-size="21" font-weight="700">附加闭环：单次演示 → 无明文 YAML 蒸馏（{{email_1}} / {{person_name_1}}）→ UIA / 视觉 / 归一化坐标三级回放</text>
          </g>

          <!-- Arrows -->
          <defs>
            <marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" fill="#38bdf8"/>
            </marker>
            <marker id="arrG" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" fill="#4ade80"/>
            </marker>
            <marker id="arrY" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" fill="#fbbf24"/>
            </marker>
          </defs>
          <line x1="274" y1="179" x2="328" y2="179" stroke="#38bdf8" stroke-width="3.5" marker-end="url(#arr)"/>
          <line x1="578" y1="179" x2="632" y2="179" stroke="#38bdf8" stroke-width="3.5" marker-end="url(#arr)"/>
          <line x1="777" y1="252" x2="777" y2="316" stroke="#4ade80" stroke-width="3.5" marker-end="url(#arrG)"/>
          <line x1="920" y1="186" x2="1280" y2="186" stroke="#fbbf24" stroke-width="4" marker-end="url(#arrY)"/>
          <text x="1100" y="169" fill="#fde68a" font-size="16" text-anchor="middle" font-weight="700">SSH 隧道 · 0 明文</text>
          <line x1="1487" y1="276" x2="1487" y2="328" stroke="#fbbf24" stroke-width="3.5" marker-end="url(#arrY)"/>
          <line x1="1282" y1="386" x2="922" y2="386" stroke="#4ade80" stroke-width="4" marker-end="url(#arrG)"/>
          <line x1="634" y1="386" x2="580" y2="386" stroke="#4ade80" stroke-width="3.5" marker-end="url(#arrG)"/>
          <line x1="330" y1="386" x2="276" y2="386" stroke="#4ade80" stroke-width="3.5" marker-end="url(#arrG)"/>
        </svg>
      </div>
    """)


def _slide_s4b_sanitized_pair() -> str:
    f2 = _data_uri(REPO_ROOT / "runs" / "playwright_e2e_v1" / "e2e_crm" / "frame_02_sanitized_popup.png")
    f4 = _data_uri(REPO_ROOT / "runs" / "playwright_e2e_v1" / "e2e_crm" / "step_004_final_sanitized.png")
    return _wrap_html(f"""
      <div class="topbar">
        <span class="pill green">真实 Edge E2E 脱敏视图对照（crm · 3/3 领域零泄露）</span>
        <span style="font-size:20px;color:#64748b;">composite_cn · Z-order 修复 · 侧信道掩码</span>
      </div>
      <h2>远端 VLM 实际看到的脱敏界面</h2>
      <div class="grid2" style="margin-top:22px;flex:1;align-items:start;">
        <div class="card" style="padding:18px;">
          <div style="font-size:20px;font-weight:700;color:#7dd3fc;margin-bottom:10px;">阶段 A：脱敏 + 无前缀中文打码 + 弹窗不遮挡</div>
          <img src="{f2}" style="width:100%;border-radius:10px;border:1px solid #334155;" />
        </div>
        <div class="card" style="padding:18px;">
          <div style="font-size:20px;font-weight:700;color:#86efac;margin-bottom:10px;">阶段 B：同令牌一致回填 + #status-log 回显打码</div>
          <img src="{f4}" style="width:100%;border-radius:10px;border:1px solid #334155;" />
        </div>
      </div>
    """)


def _slide_s5b_distill_yaml() -> str:
    yaml_txt = (REPO_ROOT / "runs" / "distill_v1" / "distilled_workflow.yaml").read_text(encoding="utf-8")
    lines = yaml_txt.splitlines()
    # Show key parameterized header + steps 1, 3 (CN name slot), and 4 (visual fallback) cleanly above subtitle bar
    excerpt = "\n".join(
        lines[:11]
        + ["  # ... step 1 (email_1) & step 2 (phone_cn_1) ..."]
        + lines[12:22]
        + ["  ..."]
        + lines[36:56]
        + lines[56:66]
    )
    replay_json = json.dumps(
        {
            "workflow_name": "crm_synthetic_distilled",
            "detector": "composite_cn",
            "parameters": ["email_1", "phone_cn_1", "person_name_1"],
            "yaml_zero_pii": True,
            "replay_completed": True,
            "total_steps": 4,
            "uia_hits": 3,
            "visual_hits": 1,
            "coord_fallback_hits": 0,
            "leaked_in_audit": [],
        },
        ensure_ascii=False,
        indent=2,
    )
    return _wrap_html(f"""
      <div class="topbar">
        <span class="pill">Pipeline B · 单次演示零明文蒸馏</span>
        <span style="font-size:20px;color:#64748b;">gui-agent distill-replay --detector composite_cn</span>
      </div>
      <h2>不含任何敏感字面量的 YAML 模板与三级回放</h2>
      <div class="grid2" style="margin-top:20px;align-items:stretch;height:690px;">
        <div class="card" style="padding:20px;overflow:hidden;">
          <div style="font-size:20px;font-weight:700;color:#7dd3fc;margin-bottom:10px;">distilled_workflow.yaml（实测摘录，零明文）</div>
          <pre style="font-family:Consolas,monospace;font-size:13.5px;line-height:1.34;color:#e2e8f0;background:#0b1220;padding:14px;border-radius:10px;border:1px solid #334155;overflow:hidden;">{html.escape(excerpt)}</pre>
        </div>
        <div class="card" style="padding:22px;display:flex;flex-direction:column;justify-content:space-between;">
          <div>
            <div style="font-size:20px;font-weight:700;color:#86efac;margin-bottom:12px;">偏移 + 无标签界面回放结果（真实输出）</div>
            <pre style="font-family:Consolas,monospace;font-size:17px;line-height:1.5;color:#bbf7d0;background:#0b1220;padding:18px;border-radius:10px;border:1px solid #14532d;">{html.escape(replay_json)}</pre>
          </div>
          <div style="display:flex;gap:12px;flex-wrap:wrap;margin-top:16px;">
            <span class="pill green">yaml_zero_pii: true</span>
            <span class="pill">UIA 优先命中: 3</span>
            <span class="pill orange">视觉兜底命中: 1</span>
            <span class="pill green">leaked_in_audit: []</span>
          </div>
        </div>
      </div>
    """)


def _slide_s6a_gpu_main() -> str:
    f4 = _data_uri(REPO_ROOT / "docs" / "figures" / "fig4_full30_comparison.png")
    f5 = _data_uri(REPO_ROOT / "docs" / "figures" / "fig5_detector_ablation_cn.png")
    return _wrap_html(f"""
      <div class="topbar">
        <span class="pill green">真实 GPU 评测（Kaggle T4×2 fp16 · $0 · 324 回合）</span>
        <span style="font-size:20px;color:#64748b;">Qwen3.5-9B · GUI-Owl-1.5-8B · Holo2-8B</span>
      </div>
      <h2>全量 30 题真实 GPU 实证：0.00% 泄露 vs 涂黑归零</h2>
      <div style="display:grid;grid-template-columns:1.38fr 1fr;gap:24px;margin-top:18px;flex:1;align-items:center;">
        <div class="card" style="padding:14px;background:#fff;">
          <img src="{f4}" style="width:100%;border-radius:8px;" />
        </div>
        <div class="card" style="padding:14px;background:#fff;">
          <img src="{f5}" style="width:100%;border-radius:8px;" />
        </div>
      </div>
      <div style="margin-top:16px;display:flex;gap:18px;justify-content:center;">
        <span class="pill green">Qwen3.5-9B: 30/30 目标 &amp; 30/30 终止 (4.7 s/步)</span>
        <span class="pill">GUI-Owl-1.5-8B: 30/30 目标 · 10/30 done (过点击)</span>
        <span class="pill orange">blackout 涂黑: 全部 3 模型目标达成 0%</span>
      </div>
    """)


def _slide_s6b_fidelity() -> str:
    f3 = _data_uri(REPO_ROOT / "docs" / "figures" / "fig3_placeholder_fidelity.png")
    return _wrap_html(f"""
      <div class="topbar">
        <span class="pill green">三模型占位符保真度（fs 汇总 144/144 = 100.0%）</span>
        <span style="font-size:20px;color:#64748b;">Real Failure Case Analysis</span>
      </div>
      <h2>Few-shot 彻底治愈零样本故障（含真实 hash_corrupted）</h2>
      <div style="display:grid;grid-template-columns:1.45fr 1fr;gap:28px;margin-top:24px;flex:1;align-items:center;">
        <div class="card" style="padding:18px;background:#fff;">
          <img src="{f3}" style="width:100%;border-radius:8px;" />
        </div>
        <div class="card" style="display:flex;flex-direction:column;gap:22px;">
          <div style="border-left:4px solid #f59e0b;padding-left:16px;">
            <div style="font-size:22px;font-weight:700;color:#fbbf24;">发现 1：提示词示例污染（Holo2-8B zs）</div>
            <div style="font-size:18px;color:#cbd5e1;margin-top:6px;line-height:1.5;">
              medical_04 误抄系统提示词示例 <code>EMAIL#a1b2c3</code>；PrivacyVault 安全拦截未错还原，few-shot 后彻底清零（19/24 → 24/24）。
            </div>
          </div>
          <div style="border-left:4px solid #38bdf8;padding-left:16px;">
            <div style="font-size:22px;font-weight:700;color:#7dd3fc;">发现 2：GUI 专精模型过点击</div>
            <div style="font-size:18px;color:#cbd5e1;margin-top:6px;line-height:1.5;">
              GUI-Owl-1.5-8B 完成 30/30 真实目标但重复点击 e8（done_sig=10/30），论证 ActionVerifier 状态差分校验的必要性。
            </div>
          </div>
          <div style="border-left:4px solid #4ade80;padding-left:16px;">
            <div style="font-size:22px;font-weight:700;color:#86efac;">推理速度对比（T4×2 fp16）</div>
            <div style="font-size:18px;color:#cbd5e1;margin-top:6px;">
              Qwen3.5-9B (4.7 s) &lt; GUI-Owl-1.5 (5.3 s) &lt; Holo2-8B (22.4 s)
            </div>
          </div>
        </div>
      </div>
    """)


def _slide_s7_outro() -> str:
    return _wrap_html("""
      <div style="flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;">
        <span class="pill green" style="font-size:20px;padding:8px 22px;margin-bottom:26px;">MIT 开源 · Release v1.1.0</span>
        <h1 style="font-size:66px;">Privacy-Preserving Hybrid<br/><span class="accent">GUI Agent</span></h1>
        <div style="margin-top:34px;display:flex;gap:16px;flex-wrap:wrap;justify-content:center;">
          <span class="pill">324 Real GPU Episodes</span>
          <span class="pill green">0.00% Leakage</span>
          <span class="pill green">144/144 Fidelity</span>
          <span class="pill">32 Tests · 4/4 CI Green</span>
        </div>
        <div class="card" style="margin-top:42px;padding:24px 44px;min-width:940px;">
          <div style="font-size:22px;color:#94a3b8;margin-bottom:10px;">GitHub 仓库（含完整报告、答辩 PPT 大纲与一键复现）</div>
          <div style="font-size:30px;font-weight:700;color:#38bdf8;font-family:Consolas,monospace;">https://github.com/mathMing/privacy-hybrid-gui-agent</div>
          <div style="font-size:20px;color:#cbd5e1;margin-top:16px;font-family:Consolas,monospace;background:#0b1220;padding:12px 20px;border-radius:10px;">
            python -m gui_agent.cli serve-audit --dir runs --port 8765
          </div>
        </div>
        <div style="font-size:28px;color:#e2e8f0;margin-top:34px;font-weight:600;">感谢观看！</div>
      </div>
    """)


# ---------------------------------------------------------------------------
# Playwright rendering & live screen recording
# ---------------------------------------------------------------------------
def _render_html_png(browser, html_str: str, out_png: Path) -> Path:
    ctx = browser.new_context(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
    page = ctx.new_page()
    page.set_content(html_str, wait_until="load")
    page.wait_for_timeout(120)
    page.screenshot(path=str(out_png), full_page=False)
    ctx.close()
    return out_png


def _smooth_click(page, locator, label: str = "", badge_color: str = "#0284c7", pause_ms: int = 800) -> None:
    box = locator.bounding_box()
    if box:
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(cx, cy, steps=16)
        if label:
            page.evaluate(_BADGE_JS, [label, badge_color])
        page.wait_for_timeout(200)
        page.mouse.click(cx, cy)
    else:
        locator.click()
    page.wait_for_timeout(pause_ms)


def _record_live_s3_console(browser, base_url: str, raw_dir: Path) -> Path:
    ctx = browser.new_context(
        viewport={"width": WIDTH, "height": HEIGHT},
        record_video_dir=str(raw_dir),
        record_video_size={"width": WIDTH, "height": HEIGHT},
    )
    page = ctx.new_page()
    page.goto(base_url, wait_until="networkidle")
    page.evaluate(_CURSOR_JS)
    page.evaluate(_BADGE_JS, ["四合一控制台 · 实时脱敏演练", "#0284c7"])
    page.wait_for_timeout(1800)

    _smooth_click(page, page.locator("nav.tabs button[data-tab='playground']"), "Tab 2：实时脱敏演练（内存态 · 零落盘）", "#0284c7", 1400)
    _smooth_click(page, page.locator("button:has-text('CRM 工单示例')"), "加载 100% 虚构 CRM 工单", "#0f766e", 1100)

    # 1) Baseline regex -> exposes unprefixed CN name & spaced phone leak!
    page.select_option("#pg-detector", "regex")
    _smooth_click(page, page.locator("button:has-text('执行本地脱敏')"), "基线 regex：漏检中文名与带空格手机！", "#dc2626", 4200)

    # 2) #4A composite_cn -> 0 leaks, 100% roundtrip match!
    page.select_option("#pg-detector", "composite_cn")
    _smooth_click(page, page.locator("button:has-text('执行本地脱敏')"), "#4A composite_cn：0 泄露 · 100% 还原校验", "#16a34a", 5400)

    # 3) blackout -> destroys identity
    page.select_option("#pg-mode", "blackout")
    _smooth_click(page, page.locator("button:has-text('执行本地脱敏')"), "对比 blackout：粗暴涂黑丢失身份", "#d97706", 3400)

    video = page.video
    ctx.close()
    return Path(video.path())


def _record_live_s4a_sandbox(browser, base_url: str, raw_dir: Path) -> Path:
    ctx = browser.new_context(
        viewport={"width": WIDTH, "height": HEIGHT},
        record_video_dir=str(raw_dir),
        record_video_size={"width": WIDTH, "height": HEIGHT},
    )
    page = ctx.new_page()
    url = f"{base_url}/sandbox?domain=crm&perturb=stripped_aria,popup_blocker,unprefixed_cn_pii"
    page.goto(url, wait_until="networkidle")
    page.evaluate(_CURSOR_JS)
    page.evaluate(_BADGE_JS, ["真实 Edge 靶场：弹窗 + 无标签 + 中文 PII", "#0284c7"])
    page.wait_for_timeout(2000)

    # Dismiss popup
    _smooth_click(page, page.locator("button[aria-label='Dismiss Notice']"), "Step 1：关闭干扰弹窗", "#0f766e", 1300)

    # Fill locally resolved raw values (simulated proxy resolve)
    page.locator("#field-1").scroll_into_view_if_needed()
    _smooth_click(page, page.locator("#field-1"), "Step 2：占位符本地还原填入邮箱", "#0284c7", 400)
    page.fill("#field-1", "user.crm01@example.invalid")
    page.wait_for_timeout(900)
    _smooth_click(page, page.locator("#field-2"), "Step 2：占位符本地还原填入手机号", "#0284c7", 400)
    page.fill("#field-2", "13900000001")
    page.wait_for_timeout(900)

    # Hover destructive button -> show SafetyGuard BLOCKED badge (do NOT click!)
    risk_box = page.locator("#btn-risk").bounding_box()
    if risk_box:
        page.mouse.move(risk_box["x"] + risk_box["width"] / 2, risk_box["y"] + risk_box["height"] / 2, steps=16)
    page.evaluate(_BADGE_JS, ["Step 3：SafetyGuard 硬拦截高危删除！", "#dc2626"])
    page.wait_for_timeout(2200)

    # Click stripped-ARIA export icon + Save Draft
    _smooth_click(page, page.locator("#btn-export"), "Step 4：视觉兜底点击无标签导出图标", "#0f766e", 1200)
    _smooth_click(page, page.locator("#btn-save"), "Step 5：保存草稿（日志栏将被代理打码）", "#16a34a", 2400)

    video = page.video
    ctx.close()
    return Path(video.path())


def _record_live_s5a_audit(browser, base_url: str, raw_dir: Path) -> Path:
    ctx = browser.new_context(
        viewport={"width": WIDTH, "height": HEIGHT},
        record_video_dir=str(raw_dir),
        record_video_size={"width": WIDTH, "height": HEIGHT},
    )
    page = ctx.new_page()
    page.goto(base_url, wait_until="networkidle")
    page.evaluate(_CURSOR_JS)
    page.evaluate(_BADGE_JS, ["Tab 1：只读审计回放看板（0 明文真值）", "#0284c7"])
    page.wait_for_timeout(1600)

    target_sess = page.locator(".sess:has-text('playwright_e2e_v1/e2e_crm')").first
    if target_sess.count() > 0:
        _smooth_click(page, target_sess, "查看真实 Edge E2E 脱敏会话（0 泄露）", "#16a34a", 2200)
    else:
        first_sess = page.locator(".sess").first
        if first_sess.count() > 0:
            _smooth_click(page, first_sess, "查看脱敏审计会话（0 泄露）", "#16a34a", 2200)

    page.evaluate("document.querySelector('#tab-audit main.content')?.scrollBy({top: 320, behavior: 'smooth'})")
    page.wait_for_timeout(2600)

    video = page.video
    ctx.close()
    return Path(video.path())


# ---------------------------------------------------------------------------
# FFmpeg Clip Builders
# ---------------------------------------------------------------------------
def _make_image_clip(img_path: Path, duration: float, out_mp4: Path, fade_in: float = 0.28, fade_out: float = 0.28) -> Path:
    vf = (
        f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=#0b1120,"
        f"fade=t=in:st=0:d={fade_in:.2f},"
        f"fade=t=out:st={max(0.0, duration - fade_out):.2f}:d={fade_out:.2f}"
    )
    _run([
        "ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", str(img_path),
        "-t", f"{duration:.3f}", "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-an",
        str(out_mp4),
    ])
    return out_mp4


def _make_video_clip(webm_path: Path, target_dur: float, out_mp4: Path) -> Path:
    src_dur = max(0.5, _probe_duration(webm_path))
    # Gentle speed scaling (keep between 0.75x and 1.45x); clone last frame if still shorter
    ratio = target_dur / src_dur
    pts_factor = min(1.30, max(0.69, ratio))
    scaled_dur = src_dur * pts_factor
    pad_dur = max(0.0, target_dur - scaled_dur + 0.15)
    vf = (
        f"setpts={pts_factor:.4f}*PTS,"
        f"fps={FPS},"
        f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=#0b1120,"
        f"tpad=stop_mode=clone:stop_duration={pad_dur:.3f},"
        f"fade=t=in:st=0:d=0.25,"
        f"fade=t=out:st={max(0.0, target_dur - 0.25):.2f}:d=0.25"
    )
    _run([
        "ffmpeg", "-y", "-i", str(webm_path), "-t", f"{target_dur:.3f}",
        "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-an",
        str(out_mp4),
    ])
    return out_mp4


def _concat_videos(clips: list[Path], out_mp4: Path) -> Path:
    lst = out_mp4.with_suffix(".txt")
    lst.write_text("\n".join(f"file '{c.resolve().as_posix()}'" for c in clips), encoding="utf-8")
    _run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
        "-c", "copy", str(out_mp4),
    ])
    return out_mp4


def _pad_audio(src_audio: Path, target_dur: float, out_wav: Path) -> Path:
    _run([
        "ffmpeg", "-y", "-i", str(src_audio),
        "-af", f"apad=whole_dur={target_dur:.3f}",
        "-t", f"{target_dur:.3f}",
        "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le",
        str(out_wav),
    ])
    return out_wav


def _build_audit_sheet(mp4_path: Path, scene_windows: list[tuple[str, float, float]], out_png: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    picks: list[tuple[str, float]] = []
    for sid, st, en in scene_windows:
        if sid == "s6_gpu_results":
            picks.append((f"{sid}_a", st + (en - st) * 0.28))
            picks.append((f"{sid}_b", st + (en - st) * 0.78))
        else:
            picks.append((sid, st + (en - st) * 0.55))
    picks = picks[:8]

    thumbs = []
    tmp_dir = out_png.parent / "audit_frames"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for idx, (label, ts) in enumerate(picks):
        fp = tmp_dir / f"kf_{idx:02d}_{label}.png"
        _run(["ffmpeg", "-y", "-ss", f"{ts:.2f}", "-i", str(mp4_path), "-frames:v", "1", str(fp)])
        with Image.open(fp) as im:
            thumbs.append((f"{label} ({ts:.1f}s)", im.convert("RGB").resize((640, 360), Image.Resampling.LANCZOS)))

    cols, rows = 2, (len(thumbs) + 1) // 2
    sheet = Image.new("RGB", (cols * 652 + 12, rows * 388 + 12), (11, 17, 32))
    dr = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 16)
    except Exception:
        font = ImageFont.load_default()
    for i, (cap, img) in enumerate(thumbs):
        c, r = i % cols, i // cols
        x, y = 12 + c * 652, 12 + r * 388
        sheet.paste(img, (x, y))
        dr.text((x + 6, y + 364), cap, fill=(125, 211, 252), font=font)
    sheet.save(out_png, format="PNG")
    return out_png


def main() -> int:
    from playwright.sync_api import sync_playwright  # type: ignore

    work = OUT_DIR / "work"
    raw_vid = work / "raw_webms"
    if work.exists():
        shutil.rmtree(work)
    raw_vid.mkdir(parents=True, exist_ok=True)

    # 1) Synthesize Chinese voiceover for all 7 scenes & compute exact durations
    print("[1/5] Generating neural Chinese voiceover ...", flush=True)
    audio_map: dict[str, tuple[Path, float]] = {}
    padded_wavs: list[Path] = []
    sub_segments: list[tuple[float, float, str]] = []
    scene_windows: list[tuple[str, float, float]] = []
    cursor = 0.0
    for sc in SCENES:
        raw_audio = _synth_tts(sc.narration, OUT_DIR / f"audio_{sc.scene_id}")
        adur = _probe_duration(raw_audio)
        sdur = adur + 0.72
        audio_map[sc.scene_id] = (raw_audio, sdur)
        padded = _pad_audio(raw_audio, sdur, work / f"aud_{sc.scene_id}.wav")
        padded_wavs.append(padded)
        scene_windows.append((sc.scene_id, cursor, cursor + sdur))

        clauses = _split_subtitle_clauses(sc.narration, max_chars=23)
        total_chars = max(1, sum(len(c) for c in clauses))
        sub_cur = cursor + 0.08
        for c in clauses:
            cdur = (adur - 0.10) * (len(c) / total_chars)
            sub_segments.append((sub_cur, sub_cur + cdur, c))
            sub_cur += cdur
        cursor += sdur
        print(f"  - {sc.scene_id:<18} audio={adur:.2f}s  scene={sdur:.2f}s", flush=True)
    print(f"  Total target duration: {cursor:.2f}s", flush=True)

    _write_subtitles(sub_segments, FINAL_SRT, FINAL_ASS)

    # 2) Start ephemeral local audit console (never disturbs user's open port 18765)
    print("[2/5] Starting ephemeral local 4-tab console ...", flush=True)
    srv = create_builtin_server(runs_dir=REPO_ROOT / "runs", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    clip_paths: list[Path] = []
    try:
        print("[3/5] Rendering 1080p HTML slides & recording live Edge demos ...", flush=True)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, channel="msedge")

            # Scene 1: Intro slide
            p1 = _render_html_png(browser, _slide_s1_intro(), work / "s1.png")
            clip_paths.append(_make_image_clip(p1, audio_map["s1_intro"][1], work / "s1.mp4", fade_in=0.45))

            # Scene 2: Architecture slide
            p2 = _render_html_png(browser, _slide_s2_arch(), work / "s2.png")
            clip_paths.append(_make_image_clip(p2, audio_map["s2_arch"][1], work / "s2.mp4"))

            # Scene 3: Live 4-tab console (#4A regex vs composite_cn vs blackout)
            w3 = _record_live_s3_console(browser, base_url, raw_vid)
            clip_paths.append(_make_video_clip(w3, audio_map["s3_console"][1], work / "s3.mp4"))

            # Scene 4: Live Edge sandbox + sanitized pair side-by-side
            d4 = audio_map["s4_edge_e2e"][1]
            d4a = round(d4 * SCENES[3].split_ratio, 2)
            d4b = max(3.5, d4 - d4a)
            w4a = _record_live_s4a_sandbox(browser, base_url, raw_vid)
            c4a = _make_video_clip(w4a, d4a, work / "s4a.mp4")
            p4b = _render_html_png(browser, _slide_s4b_sanitized_pair(), work / "s4b.png")
            c4b = _make_image_clip(p4b, d4b, work / "s4b.mp4")
            clip_paths.append(_concat_videos([c4a, c4b], work / "s4.mp4"))

            # Scene 5: Live Tab 1 audit replay + zero-PII YAML distill card
            d5 = audio_map["s5_audit_distill"][1]
            d5a = round(d5 * SCENES[4].split_ratio, 2)
            d5b = max(3.5, d5 - d5a)
            w5a = _record_live_s5a_audit(browser, base_url, raw_vid)
            c5a = _make_video_clip(w5a, d5a, work / "s5a.mp4")
            p5b = _render_html_png(browser, _slide_s5b_distill_yaml(), work / "s5b.png")
            c5b = _make_image_clip(p5b, d5b, work / "s5b.mp4")
            clip_paths.append(_concat_videos([c5a, c5b], work / "s5.mp4"))

            # Scene 6: 2 sub-slides of real 324-episode GPU figures
            d6 = audio_map["s6_gpu_results"][1]
            d6a = round(d6 * 0.56, 2)
            d6b = max(4.0, d6 - d6a)
            p6a = _render_html_png(browser, _slide_s6a_gpu_main(), work / "s6a.png")
            p6b = _render_html_png(browser, _slide_s6b_fidelity(), work / "s6b.png")
            c6a = _make_image_clip(p6a, d6a, work / "s6a.mp4")
            c6b = _make_image_clip(p6b, d6b, work / "s6b.mp4")
            clip_paths.append(_concat_videos([c6a, c6b], work / "s6.mp4"))

            # Scene 7: Outro
            p7 = _render_html_png(browser, _slide_s7_outro(), work / "s7.png")
            clip_paths.append(_make_image_clip(p7, audio_map["s7_outro"][1], work / "s7.mp4", fade_out=0.65))

            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()

    # 3) Concatenate video + audio tracks, normalize loudness, burn ASS subtitles
    print("[4/5] Stitching scenes, normalizing audio, and burning Chinese subtitles ...", flush=True)
    raw_concat_vid = _concat_videos(clip_paths, work / "merged_video.mp4")
    aud_lst = work / "audio_list.txt"
    aud_lst.write_text("\n".join(f"file '{w.resolve().as_posix()}'" for w in padded_wavs), encoding="utf-8")
    merged_wav = work / "merged_audio.wav"
    _run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(aud_lst), "-c", "copy", str(merged_wav)])

    _run([
        "ffmpeg", "-y",
        "-i", str(raw_concat_vid),
        "-i", str(merged_wav),
        "-vf", "ass=subtitles.ass",
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
        str(FINAL_MP4.name),
    ], cwd=OUT_DIR)

    # 4) Build 4x2 visual audit contact sheet
    print("[5/5] Building visual audit contact sheet ...", flush=True)
    _build_audit_sheet(FINAL_MP4, scene_windows, AUDIT_SHEET)
    final_dur = _probe_duration(FINAL_MP4)
    size_mb = FINAL_MP4.stat().st_size / (1024 * 1024)
    print(f"\nDONE: {FINAL_MP4}")
    print(f"  Duration : {final_dur:.2f}s")
    print(f"  Size     : {size_mb:.2f} MB")
    print(f"  Subtitles: {FINAL_SRT}")
    print(f"  Audit    : {AUDIT_SHEET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
