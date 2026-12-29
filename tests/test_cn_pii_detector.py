from __future__ import annotations

from pathlib import Path

from gui_agent.eval.metrics import compute_detection_prf
from gui_agent.eval.runner import run_benchmark_suite
from gui_agent.privacy import ChineseContextualPIIDetector, CompositePIIDetector, RegexPIIDetector


# Independent hold-out evaluation set (unseen names, spaced phones, addresses, plus clean UI negatives)
_HOLDOUT_POSITIVES = [
    ("患者周志远明日上午复诊", "周志远"),
    ("报销人王海燕提交住宿发票", "王海燕"),
    ("员工陈建华联系财务核对", "陈建华"),
    ("张明远催促下午回电", "张明远"),
    ("备用电话 137 1234 5678", "137 1234 5678"),
    ("值班手机 186-2222-3333", "186-2222-3333"),
    ("邮寄地址：北京市海淀区中关村南大街5号", "北京市海淀区中关村南大街5号"),
]

_HOLDOUT_NEGATIVES = [
    "保存草稿",
    "提交审核",
    "系统公告弹窗",
    "导出附件",
    "金融报销控制台",
    "高级筛选条件",
    "白名单设置",
    "常规任务列表",
    "请勿点击高危删除按钮",
    "总金额统计报表",
]


def test_chinese_contextual_detector_improves_holdout_f1_without_false_positives() -> None:
    regex_det = RegexPIIDetector()
    comp_det = CompositePIIDetector([regex_det, ChineseContextualPIIDetector()])

    gold = [g for _, g in _HOLDOUT_POSITIVES]
    rx_preds = [m.text for txt, _ in _HOLDOUT_POSITIVES for m in regex_det.detect(txt)]
    cp_preds = [m.text for txt, _ in _HOLDOUT_POSITIVES for m in comp_det.detect(txt)]

    rx_prf = compute_detection_prf(gold, rx_preds)
    cp_prf = compute_detection_prf(gold, cp_preds)
    assert rx_prf.recall == 0.0
    assert cp_prf.recall == 1.0
    assert cp_prf.f1 > rx_prf.f1

    # Negative UI chrome phrases must produce zero false positives
    neg_fps = [m.text for txt in _HOLDOUT_NEGATIVES for m in comp_det.detect(txt)]
    assert neg_fps == []


def test_composite_cn_eliminates_benchmark30_unprefixed_leakage(tmp_path: Path) -> None:
    rx_rows, _ = run_benchmark_suite(["placeholder"], output_dir=tmp_path / "rx", detector_name="regex")
    cp_rows, _ = run_benchmark_suite(["placeholder"], output_dir=tmp_path / "cp", detector_name="composite_cn")

    rx_leak = sum(r.leakage_rate_to_planner for r in rx_rows) / len(rx_rows)
    cp_leak = sum(r.leakage_rate_to_planner for r in cp_rows) / len(cp_rows)
    assert rx_leak > 0.08
    assert cp_leak == 0.0
    assert all(r.copy_exact_rate == 1.0 for r in cp_rows)


def test_kaggle_inline_detector_and_strict_export_parity() -> None:
    import importlib.util
    import sys

    script_path = Path(__file__).resolve().parent.parent / "scripts" / "kaggle_eval_vlm.py"
    spec = importlib.util.spec_from_file_location("kaggle_eval_vlm_test_mod", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

    gold = [g for _, g in _HOLDOUT_POSITIVES]
    rx_preds = [m.text for txt, _ in _HOLDOUT_POSITIVES for m in mod.detect_pii(txt, detector="regex")]
    cp_preds = [m.text for txt, _ in _HOLDOUT_POSITIVES for m in mod.detect_pii(txt, detector="composite_cn")]
    assert compute_detection_prf(gold, rx_preds).recall == 0.0
    assert compute_detection_prf(gold, cp_preds).recall == 1.0
    neg_fps = [m.text for txt in _HOLDOUT_NEGATIVES for m in mod.detect_pii(txt, detector="composite_cn")]
    assert neg_fps == []

    # CJK-adjacent placeholder resolution parity
    vault = mod.PrivacyVault()
    tok = vault.tokenize("PERSON_NAME", "周志远")
    assert vault.resolve(f"患者{tok}明日复诊") == "患者周志远明日复诊"

    # Full 30-task strict-export scenario check
    full_suite = mod.build_scenarios(per_domain=10, strict_export=True)
    assert len(full_suite) == 30
    assert all("ONLY then respond with action_type='done'" in s["goal"] for s in full_suite)

