from __future__ import annotations

import json
import threading
from pathlib import Path

import httpx
from PIL import Image

from gui_agent.eval.runner import run_privacy_ablation
from gui_agent.server.audit_app import create_builtin_server, discover_sessions


def test_discover_sessions_infers_completed_from_legacy_summary(tmp_path: Path) -> None:
    sess_dir = tmp_path / "distill_replay_session"
    sess_dir.mkdir(parents=True)
    (sess_dir / "audit.jsonl").write_text('{"step_index": 0}\n', encoding="utf-8")
    (sess_dir / "summary.json").write_text(
        json.dumps(
            {
                "total_steps": 4,
                "succeeded_steps": 4,
                "replay_completed": True,
                "stopped_reason": "completed",
                "yaml_zero_pii": True,
                "leaked_in_audit": [],
            }
        ),
        encoding="utf-8",
    )
    items = discover_sessions(tmp_path)
    assert len(items) == 1
    assert items[0]["completed"] is True
    assert items[0]["yaml_zero_pii"] is True


def test_builtin_audit_dashboard_routes_and_security(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    docs_dir = tmp_path / "docs"
    fig_dir = docs_dir / "figures"
    fig_dir.mkdir(parents=True)
    docs_dir.mkdir(exist_ok=True)
    (docs_dir / "FINAL_REPORT.md").write_text("# Synthetic Test Report\n", encoding="utf-8")
    (docs_dir / "DEFENSE_SLIDES.md").write_text("# Defense Slides\n", encoding="utf-8")
    Image.new("RGB", (16, 16), (0, 114, 178)).save(fig_dir / "test_chart.png", format="PNG")

    run_privacy_ablation(["placeholder"], output_dir=runs_dir)
    sessions = discover_sessions(runs_dir)
    assert len(sessions) == 1
    sess_id = sessions[0]["id"]

    server = create_builtin_server(
        runs_dir=runs_dir,
        host="127.0.0.1",
        port=0,
        figures_dir=fig_dir,
        docs_dir=docs_dir,
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with httpx.Client(timeout=5.0) as client:
            r_home = client.get(f"{base}/")
            assert r_home.status_code == 200
            assert "项目总览" in r_home.text
            assert "审计回放看板" in r_home.text
            assert "实时脱敏演练" in r_home.text
            assert "runCompareDetectors" in r_home.text
            assert "renderMarkdown" in r_home.text
            assert "openLightbox" in r_home.text
            # Verify subpath-safe URL construction for reverse-proxy hosting (e.g. /gui-agent/)
            assert "fetch(api('/api/sessions'))" in r_home.text
            assert "fetch('/api/" not in r_home.text
            assert "https://github.com/mathMing/privacy-hybrid-gui-agent" in r_home.text

            r_ov = client.get(f"{base}/api/overview")
            assert r_ov.status_code == 200
            ov = r_ov.json()
            assert ov["session_count"] == 1
            assert ov["zero_leak_sessions"] == 1
            assert ov["figure_count"] == 1
            assert ov["report_count"] >= 2

            r_sb = client.get(f"{base}/sandbox?domain=crm")
            assert r_sb.status_code == 200
            assert "Synthetic" in r_sb.text

            r_list = client.get(f"{base}/api/sessions")
            assert r_list.status_code == 200
            assert r_list.json()[0]["id"] == sess_id

            r_detail = client.get(f"{base}/api/sessions/{sess_id}")
            assert r_detail.status_code == 200
            assert len(r_detail.json()["steps"]) >= 3

            r_img = client.get(f"{base}/api/sessions/{sess_id}/image/step_000_sanitized.png")
            assert r_img.status_code == 200
            assert r_img.headers["content-type"] == "image/png"

            r_ab = client.get(f"{base}/api/ablation")
            assert r_ab.status_code == 200

            r_figs = client.get(f"{base}/api/figures")
            assert r_figs.status_code == 200
            assert r_figs.json()[0]["name"] == "test_chart.png"

            r_fig_png = client.get(f"{base}/api/figures/test_chart.png")
            assert r_fig_png.status_code == 200
            assert r_fig_png.headers["content-type"] == "image/png"
            assert "max-age=3600" in r_fig_png.headers.get("cache-control", "")

            r_reports = client.get(f"{base}/api/reports")
            assert r_reports.status_code == 200
            assert any(r["id"] == "docs/FINAL_REPORT.md" for r in r_reports.json()["reports"])
            assert any(r["id"] == "docs/DEFENSE_SLIDES.md" for r in r_reports.json()["reports"])

            # Live ephemeral privacy proxy playground (zero disk persistence)
            sample = "患者周志远明日复诊，手机 137 1234 5678，邮箱 zhou@example.invalid"
            r_san = client.post(
                f"{base}/api/sanitize",
                json={"text": sample, "mode": "placeholder", "detector": "composite_cn"},
            )
            assert r_san.status_code == 200
            payload = r_san.json()
            assert payload["leaked_in_sanitized"] == []
            assert payload["roundtrip_resolved_match"] is True
            assert payload["resolved_text"] == sample
            assert "周志远" not in payload["sanitized_text"]
            assert "137 1234 5678" not in payload["sanitized_text"]
            assert "zhou@example.invalid" not in payload["sanitized_text"]

            # Oversized payload rejected with 400
            r_big = client.post(
                f"{base}/api/sanitize",
                json={"text": "a" * 40000, "mode": "placeholder", "detector": "composite_cn"},
            )
            assert r_big.status_code == 400

            # Non-image & path traversal must be rejected
            assert client.get(f"{base}/api/sessions/{sess_id}/image/audit.jsonl").status_code == 400
            assert client.get(f"{base}/api/sessions/..%2F..%2Fetc/image/x.png").status_code == 404
            assert client.get(f"{base}/api/figures/..%2F..%2Fetc%2Fpasswd").status_code == 404
            assert client.get(f"{base}/api/figures/script.py").status_code == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
