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
from gui_agent.privacy.cn_ner import build_detector
from gui_agent.privacy.proxy import LocalPrivacyProxy
from gui_agent.safety.audit import AuditLogger
from gui_agent.safety.guard import SafetyGuard
from gui_agent.schemas import ActionType, DemoEvent, PrivacyMode, ScreenState, UIElement
from gui_agent.workflow.distiller import WorkflowDistiller, load_workflow_yaml, save_workflow_yaml
from gui_agent.workflow.replay import WorkflowReplayer
from gui_agent.workflow.runner import HybridAgentLoop
from gui_agent.workflow.verifier import ActionVerifier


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

    det_name = args.detector or cfg.privacy.detector
    privacy = LocalPrivacyProxy(
        mode=privacy_mode,
        detector=build_detector(det_name),
        redact_screenshots=cfg.privacy.redact_screenshots,
        redact_ui_tree=cfg.privacy.redact_ui_tree,
    )
    safety = SafetyGuard(cfg.safety, denylist)
    audit = AuditLogger(
        output_dir=cfg.audit.output_dir,
        save_sanitized_screenshots=cfg.audit.save_sanitized_screenshots,
    )
    loop = HybridAgentLoop(
        perception, privacy, planner, grounder, safety, executor, audit, verifier=ActionVerifier()
    )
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
        detector_name=args.detector,
    )
    print(Path(paths["markdown"]).read_text(encoding="utf-8"))
    print(f"Saved: {paths['json']}, {paths['failures']}, {paths['markdown']}")
    return 0


def _cmd_distill_replay(args: argparse.Namespace) -> int:
    """Distill a single synthetic demo into a zero-PII YAML workflow and replay with fresh params."""
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    det = build_detector(args.detector)

    demo_secrets = ["user.demo01@example.invalid", "13900008888", "林虚构甲"]
    if args.workflow:
        yaml_path = Path(args.workflow)
        spec = load_workflow_yaml(yaml_path)
        runtime_params = json.loads(args.params) if args.params else {}
        yaml_zero_pii = True
    else:
        events = [
            DemoEvent(
                timestamp=1.0,
                event_type="type_text",
                window_title="DemoCRM - Ticket #01 (Synthetic)",
                point=(240, 272),
                element_snapshot=UIElement(
                    "e4", "Edit", "Reply Recipient", (40, 252, 500, 294), "input_recipient"
                ),
                text="user.demo01@example.invalid",
            ),
            DemoEvent(
                timestamp=2.0,
                event_type="type_text",
                window_title="DemoCRM - Ticket #01 (Synthetic)",
                point=(240, 328),
                element_snapshot=UIElement(
                    "e5", "Edit", "Callback Phone", (40, 308, 500, 350), "input_phone"
                ),
                text="13900008888",
            ),
            DemoEvent(
                timestamp=3.0,
                event_type="type_text",
                window_title="DemoCRM - Ticket #01 (Synthetic)",
                point=(240, 384),
                element_snapshot=UIElement(
                    "e6", "Edit", "Ticket Summary", (40, 364, 640, 406), "input_summary"
                ),
                text="客户林虚构甲催促回电",
            ),
            DemoEvent(
                timestamp=4.0,
                event_type="click",
                window_title="DemoCRM - Ticket #01 (Synthetic)",
                point=(290, 452),
                element_snapshot=UIElement(
                    "e8",
                    "Button",
                    "",
                    (210, 430, 370, 474),
                    "",
                    extra={"visual_hint": "export paperclip icon"},
                ),
            ),
        ]
        spec = WorkflowDistiller(detector=det).distill(
            name="crm_synthetic_distilled",
            goal="Fill customer email, phone, sanitized summary, and click unlabeled export icon.",
            events=events,
            screen_size=(960, 580),
        )
        yaml_path = save_workflow_yaml(spec, out_dir / "distilled_workflow.yaml")
        yaml_text = yaml_path.read_text(encoding="utf-8")
        yaml_zero_pii = not any(s in yaml_text for s in demo_secrets)
        runtime_params = (
            json.loads(args.params)
            if args.params
            else {
                "email_1": "user.replay99@example.invalid",
                "phone_cn_1": "13800009999",
                "person_name_1": "张明远",
            }
        )

    # Replay against layout-shifted + stripped-ARIA screen to verify hybrid fallback
    shifted_state = ScreenState(
        window_title="DemoCRM - Ticket #99 (Shifted Layout, Synthetic)",
        process_name="democrm.exe",
        width=960,
        height=580,
        elements=[
            UIElement("e4", "Edit", "Reply Recipient", (74, 268, 534, 310), "input_recipient"),
            UIElement("e5", "Edit", "Callback Phone", (74, 324, 534, 366), "input_phone"),
            UIElement("e6", "Edit", "Ticket Summary", (74, 380, 674, 422), "input_summary"),
            UIElement(
                "e8",
                "Button",
                "",
                (244, 446, 404, 490),
                "",
                extra={"visual_hint": "export paperclip icon"},
            ),
        ],
    )
    cfg = load_config(args.config)
    denylist = load_denylist(cfg.safety.denylist_path)
    perception = MockPerceptionProvider(shifted_state)
    executor = MockActionExecutor(perception=perception)
    privacy = LocalPrivacyProxy(mode=PrivacyMode.PLACEHOLDER, detector=det)
    safety = SafetyGuard(cfg.safety, denylist)
    audit = AuditLogger(
        output_dir=out_dir / "audit",
        session_id="distill_replay_session",
        save_sanitized_screenshots=False,
    )
    replayer = WorkflowReplayer(
        perception=perception,
        privacy=privacy,
        grounder=MockVisualGrounder(),
        safety=safety,
        executor=executor,
        audit=audit,
    )
    summary = replayer.replay(spec, params=runtime_params)
    payload = {
        "workflow_name": summary.workflow_name,
        "detector": args.detector,
        "yaml_path": str(yaml_path),
        "parameters": spec.parameters,
        "yaml_zero_pii": yaml_zero_pii,
        "replay_completed": summary.completed,
        "stopped_reason": summary.stopped_reason,
        "total_steps": summary.total_steps,
        "uia_hits": summary.uia_hits,
        "visual_hits": summary.visual_hits,
        "coord_fallback_hits": summary.coord_fallback_hits,
        "leaked_in_audit": summary.leaked_in_audit,
        "audit_log": str(audit.log_path),
    }
    audit.export_summary(payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    ok = summary.completed and yaml_zero_pii and summary.leaked_in_audit == []
    return 0 if ok else 1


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
    p_demo.add_argument("--detector", choices=["regex", "composite_cn"], default=None)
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
    p_live.add_argument("--detector", choices=["regex", "composite_cn"], default="composite_cn")
    p_live.add_argument("--mock", action="store_true", help="Use offline scenario-aware mock planner")
    p_live.add_argument("--output-dir", default="runs/live_eval")
    p_live.set_defaults(func=_cmd_eval_live)

    p_dr = sub.add_parser(
        "distill-replay",
        help="Distill a single synthetic demo into zero-PII YAML and replay with hybrid fallback",
    )
    p_dr.add_argument("--detector", choices=["regex", "composite_cn"], default="composite_cn")
    p_dr.add_argument("--workflow", default="", help="Optional existing YAML workflow path to replay")
    p_dr.add_argument("--params", default="", help="Optional JSON object of runtime parameter values")
    p_dr.add_argument("--output-dir", default="runs/distill_replay")
    p_dr.set_defaults(func=_cmd_distill_replay)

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
