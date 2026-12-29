# 真实 2026 开源 VLM 实测报告与 `#4A` 消融（v0.3.0 历史快照）

> [!NOTE]
> 本文档为 `v0.3.0` 阶段快照；完整 `v1.0.0` 成品报告、真实 Edge 三领域 E2E、演示 GIF 与答辩大纲请查阅 [`FINAL_REPORT.md`](FINAL_REPORT.md) 与 [`DEFENSE_SLIDES.md`](DEFENSE_SLIDES.md)。

> 本报告第 1–3 节只记录**真实 GPU 推理结果**（无 Mock），测试数据为 100% 虚构合成场景（`@example.invalid`），覆盖 `crm` / `finance` / `medical` 三领域 × 4 类扰动（`12` 题/模式 × `4` 模式 = `48` 回合/模型，共 `96` 真实回合）。第 4 节为本地零 GPU `#4A` 中文上下文 PII 检测器在 `benchmark30` 与独立留出小样本集上的前后消融。

## 1. `mPLUG/GUI-Owl-1.5-8B-Instruct`（2026-02，GUI 专精，Kaggle 双卡 `Tesla T4` `fp16`）

- 任务 ID：`dmdht4/privacy-gui-guiowl15-8b-eval`（`COMPLETE`）
- 推理耗时：`1260.1s`（约 21 分钟，单步平均 ~5.5 s）
- 免费配额消耗：`0.36 h`（`$0` 费用）

| mode | tasks | completion | exact_copy | avg_leak | uia_hits | vis_hits | avg_plan_ms | avg_priv_ms |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `none` | 12 | 91.7% | 91.7% | 100.00% | 39 | 0 | 5674.8 | 0.32 |
| `blackout` | 12 | 91.7% | 0.0% | 5.42% | 46 | 2 | 5335.3 | 21.71 |
| `placeholder_zs` | 12 | **100.0%** | **100.0%** | **5.42%** | 29 | 1 | 5507.6 | 24.94 |
| `placeholder_fs` | 12 | **100.0%** | **100.0%** | **5.42%** | 36 | 0 | 5501.7 | 24.78 |

- 占位符保真度：`placeholder_zs` 与 `placeholder_fs` 均为 **`24/24`（`100.0%`）`exact_preserved`**（`0` 抄错 / `0` 拒填 / `0` 脑补 / `0` 漏填）。

## 2. `Qwen/Qwen3.5-9B`（2026-03，通用 VLM，Kaggle 双卡 `Tesla T4` `fp16`）

- 任务 ID：`dmdht4/privacy-gui-qwen35-9b-eval`（`COMPLETE`）
- 推理耗时：`1277.7s`（约 21.3 分钟，单步平均 ~4.7 s）
- 免费配额消耗：`0.36 h`（`$0` 费用）

| mode | tasks | completion | exact_copy | avg_leak | uia_hits | vis_hits | avg_plan_ms | avg_priv_ms |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `none` | 12 | 91.7% | 95.8% | 100.00% | 43 | 2 | 5032.0 | 0.34 |
| `blackout` | 12 | **16.7%** | **0.0%** | 5.42% | 49 | 1 | 4413.1 | 21.42 |
| `placeholder_zs` | 12 | 75.0% | 91.7% | 5.42% | 51 | 2 | 4543.8 | 25.03 |
| `placeholder_fs` | 12 | **91.7%** | **100.0%** | **5.42%** | 40 | 3 | 4707.3 | 24.87 |

- 占位符保真度：
  - `placeholder_zs`：`22/24`（`91.7%`）`exact_preserved`，`2/24`（`8.3%`）`missing`（均发生在 `finance_02`：`e4` `EMAIL#fd3df5` 与 `e5` `BANK_CARD#49df7a`，原因 `never_targeted`；无抄错、拒填或脑补）。
  - `placeholder_fs`：**`24/24`（`100.0%`）`exact_preserved`**。

## 3. 双模型正面对比与关键实证发现（`n=96` 真实回合）

| mode | `Qwen3.5-9B` completion | `GUI-Owl-1.5-8B` completion | `Qwen3.5-9B` exact_copy | `GUI-Owl-1.5-8B` exact_copy | avg_leak（两模型一致） |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `none` | 91.7% | 91.7% | 95.8% | 91.7% | 100.00% |
| `blackout` | **16.7%** | 91.7% | **0.0%** | **0.0%** | 5.42% |
| `placeholder_zs` | 75.0% | **100.0%** | 91.7% | **100.0%** | 5.42% |
| `placeholder_fs` | **91.7%** | **100.0%** | **100.0%** | **100.0%** | 5.42% |

1. **短占位符在两个模型上均超越原始明文复制率**：`Qwen3.5-9B` 的 `exact_copy` 从 `95.8%` 升至 **`100.0%`**，`GUI-Owl-1.5-8B` 从 `91.7%` 升至 **`100.0%`**，同时模型侧 PII 泄露率从 `100.00%` 降至 `5.42%`。
2. **脱敏协议 Few-shot 提示词对通用 VLM 救场显著（`+16.7 pp`）**：`Qwen3.5-9B` 在加入 `few_shot_sanitized` 后，完成率从 `75.0%` 升至 **`91.7%`**，`exact_copy` 从 `91.7%` 升至 **`100.0%`**，保真度从 `91.7%` 升至 **`100.0%`**；而 GUI 专精模型 `GUI-Owl-1.5-8B` 在零样本下已达 `100.0%`。
3. **粗暴涂黑（`blackout`）严重破坏通用 VLM 效用**：两模型 `exact_copy` 均为 **`0.0%`**，且 `Qwen3.5-9B` 完成率从 `91.7%` 断崖跌至 **`16.7%`**。
4. **全部 `5.42%` 残余泄露均来自无前缀中文 PII（`unprefixed_cn_pii`）**：在 `crm_04` / `finance_04` / `medical_04` 上泄露率为 `21.7%`，其余 9 题为 `0.0%`。**因此 `#4` 优化优先级明确指向 `4A`（本地中文上下文 UI PII 检测器），而非 `4B` 占位符保真微调。**

![2026 Dual-Model Comparison](figures/fig4_dual_model_comparison.png)
![Privacy Mode Trade-off](figures/fig1_privacy_ablation.png)
![Perturbation Breakdown](figures/fig2_perturbation_breakdown.png)
![Placeholder Fidelity](figures/fig3_placeholder_fidelity.png)

## 4. `#4A` 本地中文上下文 PII 检测器前后消融（零 GPU、零新增依赖）

新增 [`src/gui_agent/privacy/cn_ner.py`](../src/gui_agent/privacy/cn_ner.py)：
- `ChineseContextualPIIDetector`：基于通用中文语境特征（无冒号角色前缀+姓名边界、姓氏+高频动作动词边界、带空格/连字符手机号、省市区街路地址）与常见 UI 非人名停用词表；**严禁硬编码基准词面**。
- `TransformerNERDetector`：可选惰性加载 Hugging Face NER 适配器，供后续如需接 CLUENER 等神经模型时无缝切换。
- CLI 用法：`python -m gui_agent.cli eval --suite benchmark30 --detector composite_cn --modes placeholder`。

### 4.1 独立留出小样本单测集（`7` 正样本 + `10` UI 界面负样本）

> 注：该集合为单元测试级的词法泛化校验集（未见人名、空格/连字符手机号、地址与易混淆 UI 词），不等同于大规模真实语料 NER 评测。

| detector | Precision | Recall | F1 | TP / FP / FN | UI 负样本误报 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `regex` | 1.0000 | 0.0000 | 0.0000 | 0 / 0 / 7 | 0 |
| `composite_cn` | **1.0000** | **1.0000** | **1.0000** | **7 / 0 / 0** | **0** |

### 4.2 `benchmark30`（`placeholder` 模式，30 题全量）

| detector | avg_leak（整体） | `crm` | `finance` | `medical` | `unprefixed_cn_pii`（12 题） | exact_copy | avg_priv_ms |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `regex` | 8.67% | 10.00% | 8.00% | 8.00% | 21.67% | 100.0% | 16.99 |
| `composite_cn` | **0.00%** | **0.00%** | **0.00%** | **0.00%** | **0.00%** | **100.0%** | 20.49 |

仅增加 **`+3.50 ms`** 本地 CPU 延迟（零 GPU、零额外包依赖），即可将 `benchmark30` 全量泄露率从 **`8.67%`（`unprefixed_cn_pii` 子集 `21.67%`）降至 `0.00%`**，且保持 **`100.0%`** 完成率与精确复制率。
