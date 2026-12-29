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


def _mode_metric(rows: list[dict[str, Any]], mode: str, key: str) -> float:
    sub = [r for r in rows if r["mode"] == mode]
    if not sub:
        return 0.0
    total = sum((1.0 if r.get(key) else 0.0) if isinstance(r.get(key), bool) else float(r.get(key, 0.0)) for r in sub)
    return 100.0 * total / len(sub)


def plot_multimodel_comparison(
    model_specs: list[tuple[str, str | Path]],
    out_path: str | Path,
    modes: tuple[str, ...] = ("none", "blackout", "placeholder_fs"),
    title: str = "2026 Open-Weight VLMs on Privacy-Preserving GUI Benchmark (Kaggle T4x2, composite_cn, Strict Export)",
) -> Path:
    """Plot side-by-side Completion, Exact Copy, and Leakage across multiple real VLM evaluations."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    loaded: list[tuple[str, list[dict[str, Any]]]] = []
    for label, path in model_specs:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = raw["results"] if isinstance(raw, dict) and "results" in raw else raw
        loaded.append((label, rows))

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
    palette = [_C_BLUE, _C_GREEN, _C_ORANGE, _C_PURPLE]
    n_models = len(loaded)
    total_w = 0.78
    bar_w = total_w / max(1, n_models)
    x = list(range(len(modes)))
    mode_labels = [
        "ph_fs" if m == "placeholder_fs" else ("ph_zs" if m == "placeholder_zs" else m)
        for m in modes
    ]

    fig, axes = plt.subplots(1, 3, figsize=(13.6, 4.6))
    panels = (
        (axes[0], "completed", "Task Completion Rate (%)"),
        (axes[1], "copy_exact_rate", "Exact Copy Rate (%)"),
        (axes[2], "leakage_rate_to_planner", "Planner PII Leakage (%)"),
    )
    for ax, key, ptitle in panels:
        for idx, (label, rows) in enumerate(loaded):
            offset = -total_w / 2 + bar_w * (idx + 0.5)
            vals = [_mode_metric(rows, m, key) for m in modes]
            bars = ax.bar(
                [i + offset for i in x],
                vals,
                width=bar_w * 0.90,
                color=palette[idx % len(palette)],
                label=label,
            )
            for bar in bars:
                h = bar.get_height()
                ax.text(
                    bar.get_x() + bar.get_width() / 2,
                    h + 1.8,
                    f"{h:.1f}",
                    ha="center",
                    va="bottom",
                    fontsize=7.3,
                )
        ax.set_xticks(x)
        ax.set_xticklabels(mode_labels)
        ax.set_ylim(0, 120)
        ax.set_ylabel("Percentage (%)")
        ax.set_title(ptitle, fontsize=10.5)

    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", bbox_to_anchor=(0.5, 0.985), ncol=min(3, n_models), frameon=False)
    fig.suptitle(title, y=1.06, fontsize=11.5)
    fig.tight_layout()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=220, bbox_inches="tight")
    plt.close(fig)
    return out


def plot_detector_ablation(
    regex_bench_json: str | Path,
    cn_bench_json: str | Path,
    real_regex_json: str | Path,
    real_cn_json: str | Path,
    out_path: str | Path,
) -> Path:
    """Compare baseline `regex` vs `#4A composite_cn` planner PII leakage across mock & real GPU runs."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    def _leak_mean(rows: list[dict[str, Any]], mode: str, pert: str | None = None) -> float:
        sub = [r for r in rows if r["mode"] == mode and (pert is None or pert in r.get("perturbations", []))]
        return 100.0 * sum(r["leakage_rate_to_planner"] for r in sub) / len(sub) if sub else 0.0

    def _load(p: str | Path) -> list[dict[str, Any]]:
        d = json.loads(Path(p).read_text(encoding="utf-8"))
        return d["results"] if isinstance(d, dict) and "results" in d else d

    rb = _load(regex_bench_json)
    cb = _load(cn_bench_json)
    rr = _load(real_regex_json)
    rc = _load(real_cn_json)

    cats = [
        "benchmark30\n(overall)",
        "benchmark30\n(unprefixed CN)",
        "Real GPU VLM\n(overall)",
        "Real GPU VLM\n(unprefixed CN)",
    ]
    rx_vals = [
        _leak_mean(rb, "placeholder"),
        _leak_mean(rb, "placeholder", "unprefixed_cn_pii"),
        _leak_mean(rr, "placeholder_fs"),
        _leak_mean(rr, "placeholder_fs", "unprefixed_cn_pii"),
    ]
    cn_vals = [
        _leak_mean(cb, "placeholder"),
        _leak_mean(cb, "placeholder", "unprefixed_cn_pii"),
        _leak_mean(rc, "placeholder_fs"),
        _leak_mean(rc, "placeholder_fs", "unprefixed_cn_pii"),
    ]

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
    fig, ax = plt.subplots(figsize=(9.0, 4.4))
    x = list(range(len(cats)))
    w = 0.34
    b1 = ax.bar([i - w / 2 for i in x], rx_vals, width=w, color=_C_ORANGE, label="Baseline: regex")
    b2 = ax.bar([i + w / 2 for i in x], cn_vals, width=w, color=_C_GREEN, label="#4A: composite_cn (+3.5 ms CPU)")
    for bars in (b1, b2):
        for bar in bars:
            h = bar.get_height()
            ax.text(bar.get_x() + bar.get_width() / 2, h + 0.7, f"{h:.2f}%", ha="center", va="bottom", fontsize=8.5)
    ax.set_xticks(x)
    ax.set_xticklabels(cats)
    ax.set_ylim(0, max(28.0, max(rx_vals + cn_vals) + 6.0))
    ax.set_ylabel("Planner PII Leakage Rate (%)")
    ax.set_title("#4A Chinese Contextual Detector Ablation: Eliminating Residual PII Leakage", pad=26, fontsize=11.5)
    ax.legend(frameon=False, loc="lower center", bbox_to_anchor=(0.5, 1.005), ncol=2)
    fig.tight_layout()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=220, bbox_inches="tight")
    plt.close(fig)
    return out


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
