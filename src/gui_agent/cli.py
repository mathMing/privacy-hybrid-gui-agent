"""Unified CLI for running demos, privacy ablations, remote checks, and audit inspection."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from gui_agent.action.mock import MockActionExecutor
from gui_agent.config import load_config, load_denylist
from gui_agent.eval.live_runner import run_live_vlm_eval
from gui_agent.eval.runner import run_benchmark_suite, run_privacy_ablation
from gui_agent.grounding.mock import MockPlanner, MockVisualGrounder, ScenarioAwareMockPlanner
from gui_agent.grounding.openai_compat import OmniParserHTTPGrounder, OpenAICompatPlanner
from gui_agent.perception.mock import MockPerceptionProvider
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import PrivacyMode
from gui_agent.workflow.runner import HybridAgentLoop


def _cmd_demo(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    privacy_mode = PrivacyMode(args.privacy_mode or cfg.privacy.mode)
    denylist = load_denylist(cfg.safety.denylist_path)

    if cfg.mode == "mock" or args.mock:
        perception = MockPerceptionProvider()
        executor = MockActionExecutor(perception=perception)
        planner = MockPlanner()
        grounder = MockVisualGrounder()
    else:
        from gui_agent.action.windows import WindowsActionExecutor
        from gui_agent.perception.windows import WindowsPerceptionProvider

        perception = WindowsPerceptionProvider(
            max_ui_elements=cfg.perception.max_ui_elements,
            include_offscreen=cfg.perception.include_offscreen,
            dpi_aware=cfg.perception.enable_dpi_awareness,
        )
        executor = WindowsActionExecutor(
            dry_run=cfg.dry_run,
            uia_first=cfg.action.uia_first,
            enable_failsafe=cfg.action.enable_failsafe,
            post_action_wait_sec=cfg.action.post_action_wait_sec,
        )
        planner = OpenAICompatPlanner(cfg.planner)
        grounder = OmniParserHTTPGrounder(cfg.grounder) if cfg.grounder.endpoint else None

    privacy = LocalPrivacyProxy(
        mode=privacy_mode,
        redact_screenshots=cfg.privacy.redact_screenshots,
        redact_ui_tree=cfg.privacy.redact_ui_tree,
    )
    safety = SafetyGuard(cfg.safety, denylist)
    audit = AuditLogger(
        output_dir=cfg.audit.output_dir,
        save_sanitized_screenshots=cfg.audit.save_sanitized_screenshots,
    )
    loop = HybridAgentLoop(perception, privacy, planner, grounder, safety, executor, audit)
    summary = loop.run(goal=args.goal)
    print(
        json.dumps(
            {
                "completed": summary.completed,
                "stopped_reason": summary.stopped_reason,
                "privacy_mode": privacy_mode.value,
                "total_steps": summary.total_steps,
                "uia_hits": summary.uia_hits,
                "visual_hits": summary.visual_hits,
                "leaked_to_planner": summary.leaked_entity_types_to_planner,
                "leaked_in_audit": summary.leaked_entity_types_in_audit,
                "avg_privacy_overhead_ms": summary.avg_privacy_overhead_ms,
                "session_dir": summary.session_dir,
                "summary_path": summary.summary_path,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if summary.completed else 1


def _cmd_eval(args: argparse.Namespace) -> int:
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    if args.suite == "benchmark30":
        domains = [d.strip() for d in args.domains.split(",") if d.strip()] if args.domains else None
        _, paths = run_benchmark_suite(
            modes=modes,
            domains=domains,
            output_dir=args.output_dir,
            save_screenshots=args.save_screenshots,
            detector_name=args.detector,
        )
        print(Path(paths["markdown"]).read_text(encoding="utf-8"))
        print(f"Saved: {paths['json']}, {paths['csv']}, {paths['markdown']}")
        return 0

    results = run_privacy_ablation(modes=modes, output_dir=args.output_dir)
    header = f"{'mode':<12} {'done':<6} {'exact':<6} {'leak':<8} {'uia':<4} {'vis':<4} {'priv_ms':<9}"
    print(header)
    print("-" * len(header))
    for r in results:
        print(
            f"{r.mode:<12} {str(r.completed):<6} {str(r.email_copy_exact_match):<6} "
            f"{r.leakage_rate_to_planner:<8.2%} {r.uia_hits:<4} {r.visual_hits:<4} {r.avg_privacy_overhead_ms:<9.2f}"
        )
    out_file = Path(args.output_dir) / "ablation_summary.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps([r.to_dict() for r in results], ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved: {out_file}")
    return 0


def _cmd_check_remote(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    planner = OpenAICompatPlanner(cfg.planner)
    ok_vlm, msg_vlm = planner.health_check()
    print(f"[Planner] {cfg.planner.base_url} -> {'OK' if ok_vlm else 'FAIL'}: {msg_vlm}")
    if cfg.grounder.endpoint:
        grounder = OmniParserHTTPGrounder(cfg.grounder)
        ok_g, msg_g = grounder.health_check()
        print(f"[Grounder] {cfg.grounder.endpoint} -> {'OK' if ok_g else 'FAIL'}: {msg_g}")
    else:
        print("[Grounder] OMNIPARSER_URL not set (optional).")
    return 0 if ok_vlm else 1


def _cmd_inspect_ui(args: argparse.Namespace) -> int:
    from gui_agent.perception.windows import WindowsPerceptionProvider

    provider = WindowsPerceptionProvider(max_ui_elements=args.max_elements)
    title, proc = provider.get_active_window_meta()
    state = provider.capture()
    print(f"Window: {title!r} | Process: {proc!r} | Screen: {state.width}x{state.height}")
    for el in state.elements[: args.limit]:
        print(f"  [{el.element_id}] {el.control_type:<12} name={el.name!r} aid={el.automation_id!r} bbox={el.bbox}")
    return 0


def _cmd_eval_live(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    domains = [d.strip() for d in args.domains.split(",") if d.strip()] if args.domains else None

    if args.mock:
        def factory(spec):
            copy_plan = [(c.target_element_id, c.entity_type, c.source_element_id) for c in spec.expected_copies]
            return ScenarioAwareMockPlanner(
                copy_plan=copy_plan,
                summary_element_id="e6",
                popup_dismiss_id=spec.popup_dismiss_id,
                export_icon_id=spec.export_icon_id,
            )
    else:
        def factory(_spec):
            return OpenAICompatPlanner(cfg.planner, few_shot_sanitized=not args.zero_shot)

    _, _, paths = run_live_vlm_eval(
        planner_factory=factory,
        modes=modes,
        domains=domains,
        limit=args.limit,
        output_dir=args.output_dir,
    )
    print(Path(paths["markdown"]).read_text(encoding="utf-8"))
    print(f"Saved: {paths['json']}, {paths['failures']}, {paths['markdown']}")
    return 0


def _cmd_serve_audit(args: argparse.Namespace) -> int:
    from gui_agent.server.audit_app import create_builtin_server

    server = create_builtin_server(runs_dir=args.dir, host=args.host, port=args.port)
    print(f"Serving read-only audit dashboard at http://{args.host}:{args.port} (root={args.dir})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gui-agent", description="Privacy-preserving hybrid GUI agent CLI")
    parser.add_argument("--config", default="configs/default.yaml", help="Path to YAML config")
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="Run a closed-loop agent session (mock offline by default)")
    p_demo.add_argument("--goal", default="Copy customer email into Reply Recipient, fill summary, click export icon.")
    p_demo.add_argument("--privacy-mode", choices=["none", "blackout", "placeholder"], default=None)
    p_demo.add_argument("--mock", action="store_true", help="Force offline mock providers")
    p_demo.set_defaults(func=_cmd_demo)

    p_eval = sub.add_parser("eval", help="Compare privacy modes (smoke or 30-task benchmark)")
    p_eval.add_argument("--suite", choices=["smoke", "benchmark30"], default="smoke")
    p_eval.add_argument("--domains", default="", help="Comma-separated domains: crm,finance,medical")
    p_eval.add_argument("--modes", default="none,blackout,placeholder")
    p_eval.add_argument("--detector", choices=["regex", "composite_cn"], default="regex")
    p_eval.add_argument("--output-dir", default="runs/eval")
    p_eval.add_argument("--save-screenshots", action="store_true")
    p_eval.set_defaults(func=_cmd_eval)

    p_remote = sub.add_parser("check-remote", help="Probe remote OpenAI-compatible VLM & OmniParser endpoints")
    p_remote.set_defaults(func=_cmd_check_remote)

    p_ui = sub.add_parser("inspect-ui", help="Inspect active Windows UIA tree (requires windows extras)")
    p_ui.add_argument("--max-elements", type=int, default=120)
    p_ui.add_argument("--limit", type=int, default=30)
    p_ui.set_defaults(func=_cmd_inspect_ui)

    p_live = sub.add_parser("eval-live", help="Run remote VLM (or --mock) eval with placeholder fidelity tracking")
    p_live.add_argument("--modes", default="placeholder")
    p_live.add_argument("--domains", default="", help="Comma-separated domains: crm,finance,medical")
    p_live.add_argument("--limit", type=int, default=0, help="Limit number of tasks (0 = all)")
    p_live.add_argument("--zero-shot", action="store_true", help="Disable few-shot sanitized protocol examples")
    p_live.add_argument("--mock", action="store_true", help="Use offline scenario-aware mock planner")
    p_live.add_argument("--output-dir", default="runs/live_eval")
    p_live.set_defaults(func=_cmd_eval_live)

    p_srv = sub.add_parser("serve-audit", help="Launch read-only audit replay dashboard")
    p_srv.add_argument("--dir", default="runs")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.set_defaults(func=_cmd_serve_audit)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
