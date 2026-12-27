from __future__ import annotations

import threading
from pathlib import Path

import httpx

from gui_agent.eval.runner import run_privacy_ablation
from gui_agent.server.audit_app import create_builtin_server, discover_sessions


def test_builtin_audit_dashboard_routes_and_security(tmp_path: Path) -> None:
    run_privacy_ablation(["placeholder"], output_dir=tmp_path)
    sessions = discover_sessions(tmp_path)
    assert len(sessions) == 1
    sess_id = sessions[0]["id"]

    server = create_builtin_server(runs_dir=tmp_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with httpx.Client(timeout=5.0) as client:
            r_home = client.get(f"{base}/")
            assert r_home.status_code == 200
            assert "审计回放看板" in r_home.text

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

            # Non-PNG & path traversal must be rejected
            assert client.get(f"{base}/api/sessions/{sess_id}/image/audit.jsonl").status_code == 400
            assert client.get(f"{base}/api/sessions/..%2F..%2Fetc/image/x.png").status_code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
