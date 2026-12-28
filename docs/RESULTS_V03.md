# 真实 2026 开源 VLM 实测报告（v0.3 进行中）

> 本报告只记录**真实 GPU 推理结果**（无 Mock）。测试数据为 100% 虚构合成场景（`@example.invalid`），覆盖 `crm` / `finance` / `medical` 三领域 × 4 类扰动（`12` 题/模式 × `4` 模式 = `48` 回合/模型）。

## 1. `mPLUG/GUI-Owl-1.5-8B-Instruct`（2026-02，Kaggle 双卡 `Tesla T4` `fp16`）

- 推理耗时：`1260.1s`（约 21 分钟，单步平均 ~5.5 s）
- 免费配额消耗：`0.36 h`（`$0` 费用）

| mode | tasks | completion | exact_copy | avg_leak | uia_hits | vis_hits | avg_plan_ms | avg_priv_ms |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `none` | 12 | 91.7% | 91.7% | 100.00% | 39 | 0 | 5674.8 | 0.32 |
| `blackout` | 12 | 91.7% | 0.0% | 5.42% | 46 | 2 | 5335.3 | 21.71 |
| `placeholder_zs` | 12 | **100.0%** | **100.0%** | **5.42%** | 29 | 1 | 5507.6 | 24.94 |
| `placeholder_fs` | 12 | **100.0%** | **100.0%** | **5.42%** | 36 | 0 | 5501.7 | 24.78 |

### 关键实证发现
1. **短占位符反而提升了真实复制准确率（`91.7% → 100.0%`）**：`none` 模式下 `finance_01` 与 `finance_03` 均只达成 `0.5` 复制率（且 `finance_03` 未关弹窗超时）；改为 `placeholder` 后不仅把泄露率从 `100.00%` 骤降至 **`5.42%`**，还实现 **12/12（100.0%）** 完整精确复制。
2. **粗暴涂黑破坏任务效用**：`blackout` 同样只留 `5.42%` 泄露，但 `exact_copy` 直接跌为 **`0.0%`**。
3. **2026 GUI 专精模型的占位符保真率已达 `100.0%`**：在 `placeholder_zs` 与 `placeholder_fs` 下，`n=24` 个引用全部 `exact_preserved`（`0` 抄错、`0` 拒填、`0` 脑补、`0` 漏填）。**这直接把后续 `#4` 优化优先级指向了 `4A`（本地轻量中文 UI PII 检测器），而不是 `4B` 占位符保真微调。**
4. **诚实定位当前唯一泄露来源**：全部 `5.42%` 平均泄露均来自 `crm_04` / `finance_04` / `medical_04`（含 **`unprefixed_cn_pii` 无前缀中文 PII**），该子集泄露率为 **`21.7%`**；其余 9 题为 **`0.0%`**。

![Privacy Mode Trade-off](figures/fig1_privacy_ablation.png)
![Perturbation Breakdown](figures/fig2_perturbation_breakdown.png)
![Placeholder Fidelity](figures/fig3_placeholder_fidelity.png)

## 2. `Qwen/Qwen3.5-9B`（2026-03，进行中）

已推送至 `dmdht4/privacy-gui-qwen35-9b-eval`（Kaggle 双卡 `Tesla T4` `fp16`），完成后补充双模型正面对比表。
