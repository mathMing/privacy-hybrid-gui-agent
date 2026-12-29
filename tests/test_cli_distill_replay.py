from __future__ import annotations

import json
from pathlib import Path

from gui_agent.cli import main as cli_main


def test_cli_distill_replay_zero_pii_yaml_and_audit(tmp_path: Path, capsys) -> None:
    rc = cli_main(
        [
            "distill-replay",
            "--detector",
            "composite_cn",
            "--output-dir",
            str(tmp_path / "distill"),
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["yaml_zero_pii"] is True
    assert out["replay_completed"] is True
    assert out["uia_hits"] >= 3
    assert out["visual_hits"] >= 1
    assert out["leaked_in_audit"] == []
    yaml_text = Path(out["yaml_path"]).read_text(encoding="utf-8")
    assert "user.demo01@example.invalid" not in yaml_text
    assert "13900008888" not in yaml_text
    assert "林虚构甲" not in yaml_text


def test_cli_demo_and_eval_live_with_composite_cn(tmp_path: Path, capsys) -> None:
    rc_demo = cli_main(["demo", "--privacy-mode", "placeholder", "--detector", "composite_cn", "--mock"])
    assert rc_demo == 0
    demo_out = json.loads(capsys.readouterr().out)
    assert demo_out["completed"] is True
    assert demo_out["leaked_to_planner"] == []
    assert demo_out["leaked_in_audit"] == []

    rc_live = cli_main(
        [
            "eval-live",
            "--mock",
            "--detector",
            "composite_cn",
            "--limit",
            "2",
            "--output-dir",
            str(tmp_path / "live"),
        ]
    )
    assert rc_live == 0
    assert (tmp_path / "live" / "live_results.json").is_file()
