"""Cost-optimized Modal L4 runner for benchmarking 2026 open-weight VLM/GUI models.

Why this is the cheapest safe setup:
  - Uses single `L4` (24 GB VRAM, native bf16, ~$0.80/h) instead of A10G/A100.
  - Zero persistent `modal.Volume` (avoids lingering monthly storage billing).
  - Hard `timeout=1500` (25 min ceiling) and `scaledown_window=2` (stops billing immediately).
  - Runs both models sequentially in ONE container image with shared dependencies and returns
    `live_results.json`, `failure_cases.jsonl`, and `live_report.md` directly to local disk.
  - Strictly synthetic `@example.invalid` test data.

Usage on Windows (requires socks5 proxy workaround for Modal gRPC):
  $env:HTTPS_PROXY="socks5://127.0.0.1:7897"
  $env:HTTP_PROXY="socks5://127.0.0.1:7897"
  modal run scripts/modal_eval_vlm.py --models Qwen/Qwen3.5-9B,mPLUG/GUI-Owl-1.5-8B-Instruct --per-domain 4
"""

from __future__ import annotations

import json
from pathlib import Path

import modal

app = modal.App("privacy-gui-agent-eval")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(
        "torch>=2.4.0",
        "transformers>=4.57.1",
        "accelerate>=1.0.0",
        "pillow>=10.0.0",
        "huggingface_hub>=0.30.0",
    )
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "0", "TOKENIZERS_PARALLELISM": "false"})
    .add_local_file("scripts/kaggle_eval_vlm.py", remote_path="/root/kaggle_eval_vlm.py")
)


def _eval_single_model(model_id: str, per_domain: int, max_steps: int, max_new_tokens: int) -> dict:
    import gc
    import importlib.util
    import io
    import re
    import sys
    import time
    from copy import deepcopy
    from pathlib import Path as _Path

    import torch
    import transformers
    from PIL import Image
    from transformers import AutoModelForImageTextToText, AutoProcessor

    spec_loader = importlib.util.spec_from_file_location("k_eval", "/root/kaggle_eval_vlm.py")
    mod = importlib.util.module_from_spec(spec_loader)
    sys.modules["k_eval"] = mod
    spec_loader.loader.exec_module(mod)

    t_start = time.time()
    gpu_info = [torch.cuda.get_device_name(i) for i in range(torch.cuda.device_count())]
    print(f"[{model_id}] transformers={transformers.__version__} torch={torch.__version__} gpus={gpu_info}", flush=True)

    processor = AutoProcessor.from_pretrained(model_id, trust_remote_code=False)
    # L4 is Ada (sm_89): native bfloat16 + SDPA fits 8B-9B cleanly on a single 24GB GPU
    try:
        model = AutoModelForImageTextToText.from_pretrained(
            model_id,
            dtype=torch.bfloat16,
            attn_implementation="sdpa",
            device_map="cuda",
            low_cpu_mem_usage=True,
            trust_remote_code=False,
        )
    except Exception:
        model = AutoModelForImageTextToText.from_pretrained(
            model_id,
            dtype=torch.bfloat16,
            device_map="cuda",
            low_cpu_mem_usage=True,
            trust_remote_code=False,
        )
    model.eval()
    load_sec = round(time.time() - t_start, 1)
    print(f"[{model_id}] loaded in {load_sec}s, peak_alloc={torch.cuda.max_memory_allocated()/1e9:.2f}GB", flush=True)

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
            prompt = processor.apply_chat_template(
                msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False
            )
        except TypeError:
            prompt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        inputs = processor(text=[prompt], images=[img], return_tensors="pt", padding=True)
        inputs = {k: v.to("cuda") if hasattr(v, "to") else v for k, v in inputs.items()}
        t0 = time.perf_counter()
        with torch.no_grad():
            gen = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        ms = (time.perf_counter() - t0) * 1000.0
        trimmed = gen[:, inputs["input_ids"].shape[1] :]
        txt = processor.batch_decode(trimmed, skip_special_tokens=True)[0]
        return txt, ms

    modes = ["none", "blackout", "placeholder_zs", "placeholder_fs"]
    scenarios = mod.build_scenarios(per_domain)
    all_rows = []
    fid_by_mode = {}
    failure_cases = []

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
            history = []
            plan_ms_list, priv_ms_list, leak_rates = [], [], []
            obs_fid = {}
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
            row = {
                "model_id": model_id, "mode": mode_tag, "scenario_id": spec["scenario_id"],
                "domain": spec["domain"], "perturbations": spec["perturbations"],
                "completed": completed, "popup_dismissed": popup_dismissed,
                "copy_exact_rate": round(exact / len(spec["copies"]), 4),
                "leakage_rate_to_planner": round(sum(leak_rates) / len(leak_rates), 4) if leak_rates else 0.0,
                "uia_hits": uia_hits, "visual_hits": vis_hits,
                "avg_planner_ms": round(sum(plan_ms_list) / len(plan_ms_list), 1) if plan_ms_list else 0.0,
                "avg_privacy_ms": round(sum(priv_ms_list) / len(priv_ms_list), 2) if priv_ms_list else 0.0,
            }
            all_rows.append(row)
        print(f"[{model_id}] finished mode={mode_tag} ({time.time() - t_start:.1f}s elapsed)", flush=True)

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
    total_sec = round(time.time() - t_start, 1)

    md = [
        f"# Real VLM Evaluation Report — `{model_id}`", "",
        f"- GPUs: `{gpu_info}` | Load: `{load_sec}s` | Total: `{total_sec}s`",
        f"- Peak VRAM: `{torch.cuda.max_memory_allocated()/1e9:.2f} GB` | Tasks/mode: `{len(scenarios)}`", "",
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

    # Free VRAM cleanly before next model runs in the same container
    del model
    del processor
    gc.collect()
    torch.cuda.empty_cache()

    return {
        "model_id": model_id,
        "gpus": gpu_info,
        "load_sec": load_sec,
        "total_sec": total_sec,
        "fidelity_summary": primary_fid,
        "fidelity_by_mode": fid_summaries,
        "results": all_rows,
        "failure_cases": failure_cases,
        "markdown": "\n".join(md),
    }


@app.function(image=image, gpu="L4", timeout=1500, scaledown_window=2)
def run_suite_on_l4(models: list[str], per_domain: int = 4, max_steps: int = 6, max_new_tokens: int = 256) -> dict:
    outputs: dict[str, dict] = {}
    for mid in models:
        try:
            outputs[mid] = _eval_single_model(mid, per_domain, max_steps, max_new_tokens)
        except Exception as exc:
            import traceback

            outputs[mid] = {"model_id": mid, "error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()}
            print(f"[{mid}] ERROR: {exc}", flush=True)
    return outputs


@app.local_entrypoint()
def main(
    models: str = "Qwen/Qwen3.5-9B,mPLUG/GUI-Owl-1.5-8B-Instruct",
    per_domain: int = 4,
    max_steps: int = 6,
    max_new_tokens: int = 256,
    out_dir: str = "runs/modal_2026_eval",
) -> None:
    model_list = [m.strip() for m in models.split(",") if m.strip()]
    print(f"Launching Modal L4 (zero Volume, ~$0.80/h) for: {model_list} (per_domain={per_domain})")
    outputs = run_suite_on_l4.remote(
        models=model_list,
        per_domain=per_domain,
        max_steps=max_steps,
        max_new_tokens=max_new_tokens,
    )
    base = Path(out_dir)
    base.mkdir(parents=True, exist_ok=True)
    for mid, data in outputs.items():
        slug = mid.split("/")[-1].lower().replace(".", "_")
        mdir = base / slug
        mdir.mkdir(parents=True, exist_ok=True)
        if "error" in data:
            (mdir / "error.txt").write_text(data["error"] + "\n\n" + data.get("traceback", ""), encoding="utf-8")
            print(f"ERROR for {mid}: {data['error']}")
            continue
        (mdir / "live_results.json").write_text(
            json.dumps(
                {k: v for k, v in data.items() if k not in {"failure_cases", "markdown"}},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        with (mdir / "failure_cases.jsonl").open("w", encoding="utf-8") as f:
            for fc in data["failure_cases"]:
                f.write(json.dumps(fc, ensure_ascii=False) + "\n")
        (mdir / "live_report.md").write_text(data["markdown"], encoding="utf-8")
        print("\n" + data["markdown"])
        print(f"Saved -> {mdir}")
