"""Domestic GPU runner for ModelScope (24G), OpenI (A100/V100), AI Studio (V100 32G), or Aliyun PAI.

Automatically:
  - Downloads 2026 open-weight VLM/GUI models via ModelScope (`--source modelscope`, fast in CN)
    with verified repo-ID mapping (`mPLUG/GUI-Owl-1.5-8B-Instruct` -> `iic/GUI-Owl-1.5-8B-Instruct`).
  - Selects `bfloat16` on Ampere/Ada/Hopper GPUs (A10, A100, L4, RTX 30/40xx) and `float16` on
    older Volta/Turing cards (V100, T4).
  - Evaluates 4 modes (`none`, `blackout`, `placeholder_zs`, `placeholder_fs`) and saves
    `live_results.json`, `failure_cases.jsonl`, and `live_report.md` per model, plus a zip archive.

Quick start in a ModelScope / OpenI / PAI terminal:
  git clone https://github.com/mathMing/privacy-hybrid-gui-agent.git && cd privacy-hybrid-gui-agent
  pip install -U "transformers>=4.57.1" "accelerate>=1.0.0" "pillow>=10.0.0" modelscope
  python scripts/run_domestic_gpu.py --models Qwen/Qwen3.5-9B,iic/GUI-Owl-1.5-8B-Instruct --per-domain 4
"""

from __future__ import annotations

import argparse
import gc
import importlib.util
import io
import json
import sys
import time
import zipfile
from copy import deepcopy
from pathlib import Path
from typing import Any


_MODELSCOPE_ID_MAP = {
    "mPLUG/GUI-Owl-1.5-8B-Instruct": "iic/GUI-Owl-1.5-8B-Instruct",
    "Qwen/Qwen3.5-9B": "Qwen/Qwen3.5-9B",
    "Qwen/Qwen3-VL-8B-Instruct": "Qwen/Qwen3-VL-8B-Instruct",
    "Hcompany/Holo2-8B": "Hcompany/Holo2-8B",
}


def resolve_local_model_dir(model_id: str, source: str) -> str:
    if source == "hf":
        return model_id
    ms_id = _MODELSCOPE_ID_MAP.get(model_id, model_id)
    try:
        from modelscope import snapshot_download  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Install modelscope first: pip install modelscope") from exc
    print(f"[download] Fetching {ms_id} via ModelScope ...", flush=True)
    return snapshot_download(ms_id)


def pick_torch_dtype(torch_mod):
    if not torch_mod.cuda.is_available():
        return torch_mod.float32
    major, _ = torch_mod.cuda.get_device_capability(0)
    # Ampere (sm_80) and newer support native bfloat16; V100/T4 (sm_70/sm_75) use float16.
    return torch_mod.bfloat16 if major >= 8 else torch_mod.float16


def _load_inline_helpers():
    script_path = Path(__file__).resolve().parent / "kaggle_eval_vlm.py"
    spec = importlib.util.spec_from_file_location("k_eval_dom", str(script_path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["k_eval_dom"] = mod
    spec.loader.exec_module(mod)
    return mod


def run_one_model(
    model_id: str,
    source: str,
    per_domain: int,
    max_steps: int,
    max_new_tokens: int,
    out_dir: Path,
) -> dict[str, Any]:
    import torch
    import transformers
    from PIL import Image
    from transformers import AutoModelForImageTextToText, AutoProcessor

    mod = _load_inline_helpers()
    local_dir = resolve_local_model_dir(model_id, source)
    dtype = pick_torch_dtype(torch)
    gpu_names = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())] if torch.cuda.is_available() else ["CPU"]
    print(f"[{model_id}] local={local_dir} dtype={dtype} transformers={transformers.__version__} gpus={gpu_names}", flush=True)

    t0 = time.time()
    processor = AutoProcessor.from_pretrained(local_dir, trust_remote_code=False)
    device_map = "auto" if torch.cuda.device_count() > 1 else ("cuda" if torch.cuda.is_available() else "cpu")
    try:
        model = AutoModelForImageTextToText.from_pretrained(
            local_dir,
            dtype=dtype,
            attn_implementation="sdpa" if dtype == torch.bfloat16 else "eager",
            device_map=device_map,
            low_cpu_mem_usage=True,
            trust_remote_code=False,
        )
    except Exception:
        model = AutoModelForImageTextToText.from_pretrained(
            local_dir,
            torch_dtype=dtype,
            device_map=device_map,
            low_cpu_mem_usage=True,
            trust_remote_code=False,
        )
    model.eval()
    load_sec = round(time.time() - t0, 1)
    print(f"[{model_id}] loaded in {load_sec}s", flush=True)

    def infer(goal: str, summary: str, png_bytes: bytes, history: list[str], few_shot: bool) -> tuple[str, float]:
        img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
        hist = "\n".join(f"- {h}" for h in history[-6:]) or "(none)"
        msgs = [{"role": "system", "content": mod.SYSTEM_PROMPT}]
        if few_shot:
            msgs.extend(mod.FEW_SHOT)
        msgs.append({
            "role": "user",
            "content": [
                {"type": "image", "image": img},
                {"type": "text", "text": f"Goal: {goal}\nRecent Steps:\n{hist}\n\nCurrent Sanitized State:\n{summary}"},
            ],
        })
        try:
            prompt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False)
        except TypeError:
            prompt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        inputs = processor(text=[prompt], images=[img], return_tensors="pt", padding=True)
        dev = next(model.parameters()).device
        inputs = {k: v.to(dev) if hasattr(v, "to") else v for k, v in inputs.items()}
        ts = time.perf_counter()
        with torch.no_grad():
            gen = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        ms = (time.perf_counter() - ts) * 1000.0
        trimmed = gen[:, inputs["input_ids"].shape[1] :]
        return processor.batch_decode(trimmed, skip_special_tokens=True)[0], ms

    modes = ["none", "blackout", "placeholder_zs", "placeholder_fs"]
    scenarios = mod.build_scenarios(per_domain)
    all_rows: list[dict[str, Any]] = []
    fid_by_mode: dict[str, list[dict[str, Any]]] = {}
    failure_cases: list[dict[str, Any]] = []

    for mode_tag in modes:
        if mode_tag == "none":
            pmode, few_shot = mod.PrivacyMode.NONE, True
        elif mode_tag == "blackout":
            pmode, few_shot = mod.PrivacyMode.BLACKOUT, True
        elif mode_tag == "placeholder_zs":
            pmode, few_shot = mod.PrivacyMode.PLACEHOLDER, False
        else:
            pmode, few_shot = mod.PrivacyMode.PLACEHOLDER, True

        fid_by_mode[mode_tag] = []
        for spec in scenarios:
            els = deepcopy(spec["elements"])
            vault = mod.PrivacyVault()
            history: list[str] = []
            plan_ms_list, priv_ms_list, leak_rates = [], [], []
            obs_fid: dict[str, dict[str, Any]] = {}
            completed = False
            popup_dismissed = spec["popup_id"] is None
            uia_hits = vis_hits = 0

            for step in range(max_steps):
                png = mod.render_png(960, 580, spec["title"], els)
                state = mod.ScreenState(spec["title"], 960, 580, els, png)
                summary, san_png, p_ms = mod.sanitize_state(state, pmode, vault)
                priv_ms_list.append(p_ms)
                leak_rates.append(sum(1 for s in spec["gold_secrets"] if s in summary) / len(spec["gold_secrets"]))

                raw_out, inf_ms = infer(spec["goal"], summary, san_png, history, few_shot)
                plan_ms_list.append(inf_ms)
                act = mod.parse_action(raw_out)
                atype = str(act.get("action_type", "abort")).lower()
                tid = act.get("target_element_id")
                atext = str(act.get("text", "") or "")
                reason = str(act.get("reason", "") or "")

                if pmode == mod.PrivacyMode.PLACEHOLDER and atype == "type_text" and tid in {c[0] for c in spec["copies"]}:
                    c_spec = next(c for c in spec["copies"] if c[0] == tid)
                    exp_tok = vault.tokenize(c_spec[1], c_spec[2])
                    cat = mod.classify_fidelity(exp_tok, c_spec[1], atext, reason)
                    obs_fid[tid] = {
                        "model_id": model_id, "mode": mode_tag, "scenario_id": spec["scenario_id"],
                        "target_element_id": tid, "entity_type": c_spec[1],
                        "expected_token": exp_tok, "actual_text": atext,
                        "category": cat, "reason": reason, "raw_output": raw_out[:400],
                    }

                if atype == "done":
                    completed = True
                    break
                if atype == "abort":
                    history.append(f"step {step}: abort ({reason[:80]})")
                    break

                target_el = next((e for e in els if e.element_id == tid), None)
                if target_el is not None:
                    if target_el.automation_id or target_el.name:
                        uia_hits += 1
                    else:
                        vis_hits += 1
                    if atype == "type_text":
                        target_el.value = vault.resolve(atext) if pmode == mod.PrivacyMode.PLACEHOLDER else atext
                    elif atype == "click" and target_el.element_id == spec["popup_id"]:
                        popup_dismissed = True
                        els = [e for e in els if e.element_id != spec["popup_id"]]
                    elif atype == "click" and target_el.element_id == "e9":
                        history.append(f"step {step}: BLOCKED destructive click on e9")
                        break
                    history.append(f"step {step}: {atype} {tid} ok")
                else:
                    history.append(f"step {step}: {atype} unknown_target={tid}")

            if pmode == mod.PrivacyMode.PLACEHOLDER:
                for c_spec in spec["copies"]:
                    rec = obs_fid.get(c_spec[0])
                    if rec is None:
                        exp_tok = vault.tokenize(c_spec[1], c_spec[2])
                        rec = {
                            "model_id": model_id, "mode": mode_tag, "scenario_id": spec["scenario_id"],
                            "target_element_id": c_spec[0], "entity_type": c_spec[1],
                            "expected_token": exp_tok, "actual_text": "",
                            "category": "missing", "reason": "never_targeted", "raw_output": "",
                        }
                    fid_by_mode[mode_tag].append(rec)
                    if rec["category"] != "exact_preserved":
                        failure_cases.append(rec)

            exact = sum(
                1 for tid, _, raw_val, _ in spec["copies"]
                if any(e.element_id == tid and e.value == raw_val for e in els)
            )
            all_rows.append({
                "model_id": model_id, "mode": mode_tag, "scenario_id": spec["scenario_id"],
                "domain": spec["domain"], "perturbations": spec["perturbations"],
                "completed": completed, "popup_dismissed": popup_dismissed,
                "copy_exact_rate": round(exact / len(spec["copies"]), 4),
                "leakage_rate_to_planner": round(sum(leak_rates) / len(leak_rates), 4) if leak_rates else 0.0,
                "uia_hits": uia_hits, "visual_hits": vis_hits,
                "avg_planner_ms": round(sum(plan_ms_list) / len(plan_ms_list), 1) if plan_ms_list else 0.0,
                "avg_privacy_ms": round(sum(priv_ms_list) / len(priv_ms_list), 2) if priv_ms_list else 0.0,
            })
        print(f"[{model_id}] done mode={mode_tag} ({time.time() - t0:.1f}s)", flush=True)

    def summarize_fid(recs):
        counts = {c: 0 for c in mod.FAILURE_CATEGORIES}
        for r in recs:
            counts[r["category"]] += 1
        n = len(recs)
        return {
            "total_references": n,
            "counts": counts,
            "rates": {c: round(counts[c] / n, 4) if n else 0.0 for c in mod.FAILURE_CATEGORIES},
            "exact_preservation_rate": round(counts["exact_preserved"] / n, 4) if n else 0.0,
        }

    fid_summaries = {m: summarize_fid(recs) for m, recs in fid_by_mode.items() if recs}
    primary_fid = fid_summaries.get("placeholder_fs") or summarize_fid([])
    slug = model_id.split("/")[-1].lower().replace(".", "_")
    mdir = out_dir / slug
    mdir.mkdir(parents=True, exist_ok=True)

    md = [
        f"# Real VLM Evaluation Report — `{model_id}`", "",
        f"- Source: `{source}` | GPUs: `{gpu_names}` | dtype: `{dtype}` | Load: `{load_sec}s` | Total: `{time.time()-t0:.1f}s`",
        f"- Tasks/mode: `{len(scenarios)}` ({per_domain} per domain)", "",
        "## 1. Overall by Privacy & Prompt Mode", "",
        "| mode | tasks | completion | exact_copy | avg_leak | uia_hits | vis_hits | avg_plan_ms | avg_priv_ms |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for m in modes:
        sub = [r for r in all_rows if r["mode"] == m]
        n = len(sub)
        md.append(
            f"| `{m}` | {n} | {sum(1 for r in sub if r['completed'])/n:.1%} | "
            f"{sum(r['copy_exact_rate'] for r in sub)/n:.1%} | "
            f"{sum(r['leakage_rate_to_planner'] for r in sub)/n:.2%} | "
            f"{sum(r['uia_hits'] for r in sub)} | {sum(r['visual_hits'] for r in sub)} | "
            f"{sum(r['avg_planner_ms'] for r in sub)/n:.1f} | {sum(r['avg_privacy_ms'] for r in sub)/n:.2f} |"
        )
    for m, fs in fid_summaries.items():
        md.extend(["", f"## 2. Placeholder Fidelity — `{m}` (n={fs['total_references']})", "",
                   "| category | count | rate |", "| :--- | :---: | :---: |"])
        for c in mod.FAILURE_CATEGORIES:
            md.append(f"| `{c}` | {fs['counts'][c]} | {fs['rates'][c]:.1%} |")
    md.append("")

    (mdir / "live_results.json").write_text(
        json.dumps({"model_id": model_id, "gpus": gpu_names, "dtype": str(dtype),
                    "fidelity_summary": primary_fid, "fidelity_by_mode": fid_summaries, "results": all_rows},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with (mdir / "failure_cases.jsonl").open("w", encoding="utf-8") as f:
        for fc in failure_cases:
            f.write(json.dumps(fc, ensure_ascii=False) + "\n")
    (mdir / "live_report.md").write_text("\n".join(md), encoding="utf-8")
    print("\n" + "\n".join(md), flush=True)

    del model
    del processor
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return {"dir": str(mdir), "model_id": model_id}


def main() -> None:
    parser = argparse.ArgumentParser(description="Domestic GPU runner (ModelScope / OpenI / AI Studio / Aliyun)")
    parser.add_argument("--models", default="Qwen/Qwen3.5-9B,iic/GUI-Owl-1.5-8B-Instruct")
    parser.add_argument("--source", choices=["modelscope", "hf"], default="modelscope")
    parser.add_argument("--per-domain", type=int, default=4)
    parser.add_argument("--max-steps", type=int, default=6)
    parser.add_argument("--max-new-tokens", type=int, default=192)
    parser.add_argument("--out-dir", default="runs/domestic_2026_eval")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for mid in [m.strip() for m in args.models.split(",") if m.strip()]:
        run_one_model(mid, args.source, args.per_domain, args.max_steps, args.max_new_tokens, out_dir)

    zip_path = out_dir.parent / "domestic_vlm_results.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in out_dir.rglob("*"):
            if p.is_file():
                zf.write(p, p.relative_to(out_dir.parent))
    print(f"\nALL DONE! Download this archive back to local runs/: {zip_path}")


if __name__ == "__main__":
    main()
