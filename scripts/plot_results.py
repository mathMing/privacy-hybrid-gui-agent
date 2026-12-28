"""Generate publication-ready ablation and fidelity figures from benchmark JSON outputs.

Uses matplotlib (headless Agg backend). Requires `matplotlib` (optional outside core CI).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


# Colorblind-safe Okabe-Ito inspired palette
_C_BLUE = "#0072B2"
_C_ORANGE = "#D55E00"
_C_GREEN = "#009E73"
_C_SKY = "#56B4E9"
_C_PURPLE = "#CC79A7"
_C_GRAY = "#64748B"


def _aggregate_mode(rows: list[dict[str, Any]], mode: str) -> dict[str, float]:
    sub = [r for r in rows if r["mode"] == mode]
    n = len(sub)
    if not n:
        return {"exact_copy": 0.0, "leak": 0.0, "priv_ms": 0.0}
    return {
        "exact_copy": 100.0 * sum(r["copy_exact_rate"] for r in sub) / n,
        "leak": 100.0 * sum(r["leakage_rate_to_planner"] for r in sub) / n,
        "priv_ms": sum(r.get("avg_privacy_overhead_ms", r.get("avg_privacy_ms", 0.0)) for r in sub) / n,
    }


def plot_benchmark_figures(
    benchmark_json: str | Path,
    out_dir: str | Path,
    label_note: str = "Mock Planner Pipeline Baseline (Not Real VLM)",
) -> list[Path]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    raw_data = json.loads(Path(benchmark_json).read_text(encoding="utf-8"))
    rows = raw_data["results"] if isinstance(raw_data, dict) and "results" in raw_data else raw_data
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []

    plt.rcParams.update(
        {
            "font.size": 10,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "grid.alpha": 0.25,
            "grid.linestyle": "--",
        }
    )

    # Figure 1: Privacy mode trade-off (Exact Copy Utility vs PII Leakage)
    preferred = ("none", "blackout", "placeholder", "placeholder_zs", "placeholder_fs")
    modes = [m for m in preferred if any(r["mode"] == m for r in rows)]
    exact_vals = [_aggregate_mode(rows, m)["exact_copy"] for m in modes]
    leak_vals = [_aggregate_mode(rows, m)["leak"] for m in modes]

    fig, ax = plt.subplots(figsize=(8.2, 4.4))
    x = list(range(len(modes)))
    w = 0.34
    b1 = ax.bar([i - w / 2 for i in x], exact_vals, width=w, color=_C_GREEN, label="Exact Copy Rate (%)")
    b2 = ax.bar([i + w / 2 for i in x], leak_vals, width=w, color=_C_ORANGE, label="PII Leakage Rate (%)")
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 1.8, f"{h:.1f}%", ha="center", va="bottom", fontsize=9)
    ax.set_xticks(x)
    ax.set_xticklabels(modes)
    ax.set_ylim(0, 122)
    ax.set_ylabel("Percentage (%)")
    ax.set_title(
        f"Privacy Mode Trade-off (n={sum(1 for r in rows if r['mode'] == modes[0])} tasks)\n{label_note}",
        fontsize=11,
        pad=26,
    )
    ax.legend(frameon=False, loc="lower center", bbox_to_anchor=(0.5, 1.005), ncol=2)
    fig.tight_layout()
    f1 = out / "fig1_privacy_ablation.png"
    fig.savefig(f1, dpi=220)
    plt.close(fig)
    generated.append(f1)

    # Figure 2: Perturbation breakdown in placeholder mode
    target_mode = (
        "placeholder_fs" if "placeholder_fs" in modes
        else ("placeholder" if "placeholder" in modes else modes[0])
    )
    p_rows = [r for r in rows if r["mode"] == target_mode]
    perts = sorted({p for r in p_rows for p in r.get("perturbations", [])})
    if perts:
        p_leak = []
        p_vis = []
        for p in perts:
            sub = [r for r in p_rows if p in r.get("perturbations", [])]
            p_leak.append(100.0 * sum(r["leakage_rate_to_planner"] for r in sub) / len(sub))
            p_vis.append(sum(r["visual_hits"] for r in sub))

        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.4, 3.9))
        bars_l = ax1.barh(perts, p_leak, color=_C_ORANGE)
        for bar in bars_l:
            val = bar.get_width()
            ax1.text(val + 0.6, bar.get_y() + bar.get_height() / 2, f"{val:.1f}%", va="center", fontsize=8.5)
        ax1.set_xlim(0, max(30.0, max(p_leak) + 8.0))
        ax1.set_xlabel("Avg PII Leakage (%)")
        ax1.set_title(f"Leakage by Perturbation ({target_mode})")

        bars_v = ax2.barh(perts, p_vis, color=_C_BLUE)
        for bar in bars_v:
            val = bar.get_width()
            ax2.text(val + 0.2, bar.get_y() + bar.get_height() / 2, f"{int(val)}", va="center", fontsize=8.5)
        ax2.set_xlim(0, max(15.0, max(p_vis) + 3.0))
        ax2.set_xlabel("Visual Fallback Hits (count)")
        ax2.set_title(f"Visual Fallback Triggers ({target_mode})")

        fig.suptitle(label_note, fontsize=9.5, color=_C_GRAY, y=1.01)
        fig.tight_layout()
        f2 = out / "fig2_perturbation_breakdown.png"
        fig.savefig(f2, dpi=220, bbox_inches="tight")
        plt.close(fig)
        generated.append(f2)

    return generated


def plot_fidelity_figure(live_json: str | Path, out_dir: str | Path) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    data = json.loads(Path(live_json).read_text(encoding="utf-8"))
    summary = data.get("fidelity_summary", {})
    counts = summary.get("counts", {})
    rates = summary.get("rates", {})
    cats = list(counts.keys())
    vals = [100.0 * float(rates.get(c, 0.0)) for c in cats]
    palette = [_C_GREEN, _C_ORANGE, _C_PURPLE, "#DC2626", _C_GRAY]

    fig, ax = plt.subplots(figsize=(7.2, 3.8))
    bars = ax.barh(cats, vals, color=palette[: len(cats)])
    for bar, cat in zip(bars, cats):
        v = bar.get_width()
        ax.text(v + 1.0, bar.get_y() + bar.get_height() / 2, f"{v:.1f}% ({counts[cat]})", va="center", fontsize=9)
    ax.set_xlim(0, 128)
    ax.set_xlabel("Share of Expected Placeholder References (%)")
    ax.set_title(f"Placeholder Fidelity & Failure Modes (n={summary.get('total_references', 0)})")
    fig.tight_layout()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    f3 = out / "fig3_placeholder_fidelity.png"
    fig.savefig(f3, dpi=220)
    plt.close(fig)
    return f3


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate benchmark & fidelity charts")
    parser.add_argument("--benchmark-json", default="runs/benchmark30/benchmark_results.json")
    parser.add_argument("--live-json", default="")
    parser.add_argument("--out-dir", default="runs/figures")
    parser.add_argument("--note", default="Mock Planner Pipeline Baseline (Not Real VLM)")
    args = parser.parse_args()

    out_files: list[Path] = []
    if Path(args.benchmark_json).is_file():
        out_files.extend(plot_benchmark_figures(args.benchmark_json, args.out_dir, label_note=args.note))
    if args.live_json and Path(args.live_json).is_file():
        out_files.append(plot_fidelity_figure(args.live_json, args.out_dir))
    for p in out_files:
        print(f"Saved: {p}")


if __name__ == "__main__":
    main()
