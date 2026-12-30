# `privacy-hybrid-gui-agent` v1.1.0 期末大作业最终技术报告

> **项目名称**：本地隐私优先、混合控制（UIA + 视觉兜底）与单次演示蒸馏桌面代理  
> **开源仓库**：`https://github.com/mathMing/privacy-hybrid-gui-agent`（MIT License，Release `v1.1.0`）  
> **隐私声明**：本项目全程仅使用 **100% 虚构合成测试数据**（保留域名 `@example.invalid`），不含任何真实个人信息、真实桌面截图或密钥凭证。

## 摘要与核心成果速览

随着多模态大模型（VLM）驱动的 GUI / Computer-Use Agent 快速发展，直接将原始桌面截图与无障碍（UIA/DOM）树上传至云端模型会引发严重隐私泄露风险（手机号、邮箱、身份证号、银行卡号、API Key、病历备注等）；而简单粗暴的黑框涂黑（`blackout`）又会摧毁跨轮指代与复制能力。

本项目构建并交付了一套**端云协同、本地隐私优先、零重依赖可开箱运行**的混合 GUI 代理系统 `privacy-hybrid-gui-agent v1.1.0`，累计完成 **324 回合真实 2026 开源 VLM GPU 评测**（覆盖 **3 个开源模型**：`Qwen/Qwen3.5-9B`、`mPLUG/GUI-Owl-1.5-8B-Instruct`、`Hcompany/Holo2-8B`；含 `v0.3` 96 回合 + **`v1.1` 全量 30 题严格导出 180 回合 + `Holo2-8B` 48 回合**）、**3 领域真实 Microsoft Edge 全链路 E2E**、**`RapidOCR` 纯像素融合实测**与 **`#4A` 本地中文上下文 PII 检测器三层消融**，在**全部 3 个真实 GPU 模型的端到端闭环**上将规划器 PII 泄露率彻底降至 **`0.00%`**，并在 `placeholder_fs` 下达成 **`144/144`（`100.0%`）占位符保真度**。

| 核心交付维度 | `v1.1.0` 实证指标 / 产出 | 证据层级 |
| :--- | :--- | :--- |
| 真实 GPU 三模型评测总计 | **324 回合**（`Qwen3.5-9B` 138 + `GUI-Owl-1.5-8B` 138 + `Holo2-8B` 48，Kaggle 双卡 `T4` `fp16`，`\$0`） | 真实 GPU 推理 |
| 全量 30 题真实目标达成率 | **`placeholder_fs` + `composite_cn`**：`Qwen3.5-9B` **`30/30`（`100.0%`）**、`GUI-Owl-1.5-8B` **`30/30`（`100.0%`）** | 真实 GPU 推理 |
| 全量真实 GPU 泄露率 | `none` **`100.00%`** → `v0.3 regex` **`5.42%`** → **`v1.1 composite_cn` `0.00%`**（**三模型一致清零**） | 真实 GPU 推理 |
| 占位符保真度（`fs` 三模型汇总） | **`144/144`（`100.0%`）`exact_preserved`**（`60/60 + 60/60 + 24/24`）；`Holo2-8B zs` 捕获真实 `hash_corrupted` | 真实 GPU 推理 |
| `blackout` 涂黑崩塌对照 | **全部 3 个模型**真实目标达成均跌至 **`0%`**（`0/30`、`0/30`、`0/12`） | 真实 GPU 推理 |
| 专精 vs 通用终止信号差异 | `placeholder_fs` 下显式 `done`：`Qwen3.5-9B` **`30/30`（`100.0%`）** vs `GUI-Owl-1.5-8B` **`10/30`（`33.3%`）**（过点击 `e8`） | 真实 GPU 推理 |
| 推理延迟横向对比（`T4×2 fp16`） | `Qwen3.5-9B` **`4.7 s/步`** < `GUI-Owl-1.5-8B` **`5.3 s/步`** < `Holo2-8B` **`22.4 s/步`**（`4.7×` 慢） | 真实 GPU 推理 |
| `#4A` 中文上下文检测器 | 留出单测集 `F1: 0.00 → 1.00`；`benchmark30` **`8.67% → 0.00%`**（`+3.50 ms` CPU）；真实 GPU **`5.42% → 0.00%`** | 留出单测 + 基准 + 真实 GPU |
| 真实 Edge 浏览器 E2E | `crm` / `finance` / `medical` 全开 3 扰动：**3/3 通过，0 泄露**（`redacted_count_final=10`） | 真实浏览器实测 |
| `RapidOCR` 纯 `<canvas>` 补漏 | 零 DOM 节点画布 PII：DOM-only **`0/6`** vs DOM+OCR **`6/6`**（暖帧 `2884.6 ms`） | 真实 OCR 实测 |
| 演示蒸馏 → 零明文 YAML | `gui-agent distill-replay`：`yaml_zero_pii=true`，`uia_hits=3`，`visual_hits=1`，`leaked_in_audit=[]` | 端到端管道实测 |
| 一体化只读 Web 控制台 | 零第三方依赖 4 标签页（审计回放 / 实时脱敏演练 / 图表与报告 / 合成靶场），已部署 `gcp-mycloud27:18765` | 线上只读验证 |
| 开源工程质量 | GitHub Actions 4/4 CI 矩阵（Ubuntu/Windows × Python 3.11/3.12）全绿，`32` 项自动化测试 | CI 实证 |

---

## 1. 研究背景、问题定义与威胁模型

### 1.1 问题定义
桌面代理要在真实办公场景（客服工单 CRM、财务报销、科研/医疗脱敏录入）中落地，同时面临三重矛盾：
1. **隐私 vs 效用**：云端 VLM 需要看见屏幕上下文并把字段 A（如邮箱、银行卡）精确填入字段 B，但直接传明文等于泄露敏感数据；粗暴打码 `[REDACTED]` 则使多轮精确复制失效。
2. **速度/稳定性 vs 泛化**：纯 RPA/UIA 脚本快而稳，但遇到无障碍标签缺失（`stripped_aria`）、弹窗遮挡（`popup_blocker`）或布局偏移（`layout_shift`）即崩溃；纯视觉 VLM 泛化好但单步延迟数秒且成本高。
3. **可复用性 vs 隐私落盘**：人类录制演示轨迹常硬编码明文敏感值与绝对像素坐标，既不安全也不可跨布局分享。

### 1.2 端云隐私威胁模型
本项目采用严格的**两区信任边界**：
- **本地可信区（Trusted Zone）**：运行于用户本机（Windows + 浏览器/桌面），掌握原始截图、UIA/DOM 树、本地 OCR、内存态 `PrivacyVault` 与执行器。
- **远端不可信区（Untrusted-for-PII Zone）**：远程 VLM / `OmniParser` / 日志看板只允许接收**脱敏后的 UI 树文本与掩码截图**，绝不接触明文真值与 `PrivacyVault` 映射表。
- **核心不变量**：
  1. 命中敏感窗口/进程黑名单（密码管理器、网银等）时在**截屏前硬阻断**；
  2. 持久化审计文件（`audit.jsonl`、`summary.json`）与蒸馏模板（`*.yaml`）**零明文落盘**；
  3. 默认锁定 `dry_run: true`、`save_raw_screenshots: false`、`allow_raw_pii_in_audit: false`。

---

## 2. 系统总体架构与五条核心 Pipeline

```mermaid
flowchart LR
    S["窗口元数据探测"] --> G1{"黑名单检查\nSafetyGuard"}
    G1 -- 命中 --> STOP["硬阻断 (零截屏)"]
    G1 -- 放行 --> CAP["截屏 + UIA/DOM 树"]
    CAP --> OCR["本地 RapidOCR"]
    CAP --> FUSE["UIA+OCR 几何融合\n(IoU/包含度去重)"]
    OCR --> FUSE
    FUSE --> PROXY["LocalPrivacyProxy\n(regex + #4A composite_cn)"]
    PROXY --> VAULT[("内存 PrivacyVault\nEMAIL#a1b2c3 <-> 真值")]
    PROXY --> VLM["远端规划器 (VLM)\n仅见脱敏视图"]
    VLM --> ROUTE{"有 UIA 标签?"}
    ROUTE -- 否 --> VIS["视觉定位兜底"]
    ROUTE -- 是 --> G2{"高危/熔断闸门"}
    VIS --> G2
    G2 -- 拦截 --> STOP2["中断并脱敏审计"]
    G2 -- 放行 --> RES["内存真值还原"]
    RES --> ACT["混合执行 + ActionVerifier"]
    ACT --> AUD["只读脱敏审计\nJSONL + 脱敏PNG"]
```

完整设计包含五条解耦 Pipeline（详见 [PIPELINE_AND_RESEARCH.md](PIPELINE_AND_RESEARCH.md)）：
1. **在线脱敏执行主闭环**（`workflow/runner.py`）：截屏前黑名单 → 感知与 OCR/UIA 融合 → 脱敏 → 规划 → 视觉兜底 → 安全闸门 → 本地真值还原 → 执行与状态 diff 校验 → 脱敏审计。
2. **单次演示 → 无明文蒸馏 → 三级回放**（`workflow/distiller.py`、`workflow/replay.py`、`gui-agent distill-replay`）：提取 UIA 选择器 + 视觉语义描述 + 归一化坐标三重锚点，敏感字面量参数化为 `{{slot}}` 槽位。
3. **合成微基准与消融评测**（`eval/scenarios/`、`eval/runner.py`、`eval/live_runner.py`）：`crm` / `finance` / `medical` 三领域 × `stripped_aria` / `popup_blocker` / `layout_shift` / `unprefixed_cn_pii` 四扰动（30 题全量 `benchmark30`）。
4. **占位符保真度故障分类与 `#4A` 飞轮**（`eval/fidelity.py`、`privacy/cn_ner.py`）：5 类归因（`exact_preserved` / `hash_corrupted` / `refused` / `hallucinated_raw` / `missing`）。
5. **三端协同轻量化拓扑**：本机 Windows（隐私边界）+ 共用无卡 GCP（只读 4 标签页控制台 `127.0.0.1:18765`，`nice=19`）+ 远端/免费 GPU（无状态推理）。

---

## 3. 核心模块设计与工程创新

- **`LocalPrivacyProxy` & `PrivacyVault`**（[proxy.py](../src/gui_agent/privacy/proxy.py)、[vault.py](../src/gui_agent/privacy/vault.py)）：基于会话级随机盐 SHA-256 生成 6 位短十六进制类型化占位符（如 `EMAIL#c155c6`、`PHONE_CN#a6011b`），支持冲突递增重哈希，且 `v1.0.0` 修复了 Python `\b` 将中文字符视为 `\w` 导致占位符嵌在中文句子中无法还原的真实边界漏洞。
- **`#4A` 本地中文上下文 PII 检测器**（[cn_ner.py](../src/gui_agent/privacy/cn_ner.py)）：零新增依赖、零硬编码基准词面，结合通用中文语境特征（无冒号角色前缀+姓名边界、姓氏+高频动作动词边界、空格/连字符手机号、省市区街路地址）与 UI 常见非人名停用词表，并预留惰性 `TransformerNERDetector` 适配器供神经 NER 扩展。
- **`UIA + RapidOCR` 跨源几何融合**（[ocr.py](../src/gui_agent/privacy/ocr.py)、[fusion.py](../src/gui_agent/privacy/fusion.py)）：通过 IoU ≥ 0.5 或包含度 ≥ 0.7 自动去重，使像素水印与 DOM 节点共享同一占位符。
- **混合执行、校验与安全护栏**（[guard.py](../src/gui_agent/safety/guard.py)、[verifier.py](../src/gui_agent/workflow/verifier.py)）：敏感窗口硬阻断、高危按钮（删除/提交付款）人工闸门、步数/超时/连续失败熔断、执行后状态 diff 校验与弹窗检测。
- **零依赖一体化 4 标签页 Web 控制台**（[audit_app.py](../src/gui_agent/server/audit_app.py)）：纯 Python 标准库 `ThreadingHTTPServer` 实现（可选 FastAPI 包装），支持离线与 SSH 隧道访问：
  1. **审计回放看板**（`/api/sessions`）：查看会话指标、脱敏动作 JSONL 与脱敏截图；
  2. **实时脱敏演练**（`POST /api/sanitize`）：纯内存态无落盘测试 `placeholder` / `blackout` / `none` 与 `composite_cn` / `regex`，实时展示回环还原校验与延迟；
  3. **实验图表与报告**（`/api/figures`、`/api/reports`）：浏览 `fig1`–`fig5`、演示 GIF 及 Markdown 报告全文；
  4. **合成靶场**（`/sandbox`）：内嵌三领域全扰动可交互 HTML 测试台。

---

## 4. 综合实验与定量分析（严格区分 4 层证据）

> **科学诚实声明**：本报告明确区分（A）真实 GPU VLM 推理、（B）离线基准/确定性代理复算、（C）真实 Microsoft Edge 浏览器 E2E 与 `RapidOCR` 实测、（D）离线 Mock 管道验证，绝不混淆。

### 4.1 真实 GPU 双模型对比（96 回合，Kaggle 双卡 `Tesla T4` `fp16`，`\$0`）

评测范围：分层 12 题（`crm`/`finance`/`medical` 各 4 题，覆盖全部 4 类扰动）× 4 模式 = `48` 回合/模型（`regex` 检测基线，`STRICT_EXPORT=False`）。

#### A. `mPLUG/GUI-Owl-1.5-8B-Instruct`（2026-02，GUI 专精，耗时 `1260.1s`）

| mode | tasks | completion | exact_copy | avg_leak | uia_hits | vis_hits | avg_plan_ms | avg_priv_ms |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `none` | 12 | 91.7% | 91.7% | 100.00% | 39 | 0 | 5674.8 | 0.32 |
| `blackout` | 12 | 91.7% | 0.0% | 5.42% | 46 | 2 | 5335.3 | 21.71 |
| `placeholder_zs` | 12 | **100.0%** | **100.0%** | **5.42%** | 29 | 1 | 5507.6 | 24.94 |
| `placeholder_fs` | 12 | **100.0%** | **100.0%** | **5.42%** | 36 | 0 | 5501.7 | 24.78 |

- 占位符保真度：`placeholder_zs` 与 `placeholder_fs` 均为 **`24/24`（`100.0%`）`exact_preserved`**。

#### B. `Qwen/Qwen3.5-9B`（2026-03，通用 VLM，耗时 `1277.7s`）

| mode | tasks | completion | exact_copy | avg_leak | uia_hits | vis_hits | avg_plan_ms | avg_priv_ms |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `none` | 12 | 91.7% | 95.8% | 100.00% | 43 | 2 | 5032.0 | 0.34 |
| `blackout` | 12 | **16.7%** | **0.0%** | 5.42% | 49 | 1 | 4413.1 | 21.42 |
| `placeholder_zs` | 12 | 75.0% | 91.7% | 5.42% | 51 | 2 | 4543.8 | 25.03 |
| `placeholder_fs` | 12 | **91.7%** | **100.0%** | **5.42%** | 40 | 3 | 4707.3 | 24.87 |

- 占位符保真度：`placeholder_zs` 为 `22/24`（`91.7%`）`exact_preserved` + `2/24`（`8.3%`）`missing`；`placeholder_fs` 升至 **`24/24`（`100.0%`）`exact_preserved`**。

#### 四项关键实证发现
1. **短占位符反而超越原始明文复制率**：`Qwen3.5-9B` 的 `exact_copy` 从 `95.8%` 升至 **`100.0%`**，`GUI-Owl-1.5-8B` 从 `91.7%` 升至 **`100.0%`**，同时模型侧泄露率从 `100.00%` 骤降至 `5.42%`。
2. **Few-shot 脱敏协议提示词显著救场通用 VLM（`+16.7 pp`）**：`Qwen3.5-9B` 加入 `few_shot_sanitized` 后完成率 `75.0% → 91.7%`，保真率 `91.7% → 100.0%`；GUI 专精模型零样本已达 `100.0%`。
3. **粗暴涂黑（`blackout`）灾难性破坏效用**：两模型 `exact_copy` 均为 **`0.0%`**，通用 VLM 完成率断崖跌至 **`16.7%`**。
4. **残余 `5.42%` 泄露 100% 来自 `unprefixed_cn_pii`**：`crm_04` / `finance_04` / `medical_04` 子集泄露率 `21.7%`，其余 9 题为 `0.0%`。这一实证直接指导我们优先研发 **`#4A` 本地中文上下文 PII 检测器**，而非盲目进行 `4B` 占位符复制 LoRA 微调。

![2026 Dual-Model Real GPU Comparison](figures/fig4_dual_model_comparison.png)
![Privacy Mode Trade-off](figures/fig1_privacy_ablation.png)
![Perturbation Breakdown](figures/fig2_perturbation_breakdown.png)
![Placeholder Fidelity](figures/fig3_placeholder_fidelity.png)

### 4.2 全量 30 题严格导出 + `#4A composite_cn` 真实 GPU 双模型正面实测（180 回合，`v1.1.0` 新增）

评测范围：`crm` / `finance` / `medical` 各 **10 题（共 30 题全量）** × 3 模式（`none` / `blackout` / `placeholder_fs`）× 2 模型 = **180 真实 GPU 回合**（Kaggle 双卡 `T4` `fp16`，`\$0`），启用 **`DETECTOR="composite_cn"`** 与 **`STRICT_EXPORT=True`**（必须先关弹窗、精确填入目标字段并点击无标签导出按钮 `e8`，再显式输出 `action_type='done'`）。

| 模型（类型 / 耗时） | `mode` | `exact100` | `pop_dismissed` | `export_clicked` | **`obj_done`（真实目标全达成）** | `done_sig`（显式停止） | **`avg_leak`** | `vis_hits` | `avg_plan_ms` | `avg_priv_ms` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`Qwen3.5-9B`**（通用，`2523.0s`） | `none` | 30/30 | 30/30 | 30/30 | 30/30 (100.0%) | 25/30 (83.3%) | **100.00%** | 26 | 4913.3 | 0.30 |
| **`Qwen3.5-9B`** | `blackout` | 0/30 | 30/30 | 13/30 | **0/30 (0.0%)** | 0/30 (0.0%) | 0.00% | 33 | 4392.1 | 21.47 |
| **`Qwen3.5-9B`** | **`placeholder_fs`** | **30/30 (100%)** | **30/30** | **30/30** | **30/30 (100.0%)** | **30/30 (100.0%)** | **0.00%** | **23** | **4732.4** | **24.81** |
| **`GUI-Owl-1.5-8B`**（GUI 专精，`2931.9s`） | `none` | 28/30 | 30/30 | 30/30 | 28/30 (93.3%) | 14/30 (46.7%) | **100.00%** | 37 | 5579.3 | 0.34 |
| **`GUI-Owl-1.5-8B`** | `blackout` | 0/30 | 30/30 | 30/30 | **0/30 (0.0%)** | 2/30 (6.7%) | 0.00% | 38 | 5259.5 | 24.18 |
| **`GUI-Owl-1.5-8B`** | **`placeholder_fs`** | **30/30 (100%)** | **30/30** | **30/30** | **30/30 (100.0%)** | **10/30 (33.3%)** | **0.00%** | **38** | **5280.3** | **28.14** |

- **真实 GPU 泄露彻底清零**：两模型在全量 30 题（含全部 12 题 `unprefixed_cn_pii`）上均实现 **`0.00%` 泄露**，且 **`placeholder_fs` 保真度双双达到 `60/60`（`100.0%`）`exact_preserved`**！
- **严格视觉兜底验证**：`Qwen3.5-9B` 在 `stripped_aria` 12 题上达成 **100.0% 导出点击 / 100.0% 完成 / `vis_hits=23`**；`GUI-Owl-1.5-8B` 为 **`vis_hits=38`**（见第 5 节过点击分析）。

![Full 30-Task Strict-Export Real GPU Comparison](figures/fig4_full30_comparison.png)

### 4.3 `#4A` 中文上下文 PII 检测器三层消融（零 GPU、零额外依赖）

| 验证层 | `regex` 基线 | `#4A composite_cn` | 额外 CPU 开销 | 说明 |
| :--- | :---: | :---: | :---: | :--- |
| 独立留出单测集（7 正 + 10 UI 负） | `P=1.00, R=0.00, F1=0.00` | **`P=1.00, R=1.00, F1=1.00`**（0 FP） | `< 1 ms` | 词法泛化校验，非大规模真实语料 NER |
| `benchmark30` 全量（`placeholder`, 30 题） | `8.67%`（`unprefixed`: `21.67%`） | **`0.00%`**（`unprefixed`: **`0.00%`**） | **`+3.50 ms`** | `16.99 → 20.49 ms`，保持 `100.0%` 精确复制 |
| **真实 GPU VLM（`v0.3 n=12 → v1.1 n=30`）** | `5.42%`（`unprefixed`: `21.67%`） | **`0.00%`**（`unprefixed`: **`0.00%`**） | **`+0.03 ms`–`+3.36 ms`** | **双模型 180 回合真实 GPU 实证** |

![#4A Detector Ablation](figures/fig5_detector_ablation_cn.png)

> **第 3 模型 `Hcompany/Holo2-8B` 严格导出实测（48 回合，`tyuanrank1/privacy-gui-v1-holo2-8b-eval`，`5318.5s`，`T4×2 fp16`，`\$0`）**：

| mode | tasks | `exact100` | `pop_dismissed` | `export_clicked` | `obj_done` | `strict_comp` | `exact_copy` | **`avg_leak`** | `vis_hits` | `avg_plan_ms` | `avg_priv_ms` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `none` | 12 | 11/12 | 10/12 | 11/12 | 10/12 (83.3%) | 41.7% | 91.7% | 100.00% | 6 | 22835.7 | 0.34 |
| `blackout` | 12 | 0/12 | 12/12 | 2/12 | **0/12 (0.0%)** | 0.0% | **0.0%** | 0.00% | 4 | 33524.3 | 22.86 |
| `placeholder_zs` | 12 | 9/12 | 12/12 | 10/12 | 9/12 (75.0%) | 25.0% | 79.2% | 0.00% | 3 | 24372.9 | 26.07 |
| **`placeholder_fs`** | **12** | **12/12 (100%)** | 10/12 | **12/12 (100%)** | **10/12 (83.3%)** | **50.0%** | **100.0%** | **0.00%** | **5** | **22432.2** | **26.37** |

- **`Holo2-8B` 保真度跃升**：`placeholder_zs` 为 `19/24`（`79.2%`）`exact_preserved` + **`1/24`（`4.2%`）`hash_corrupted`** + `4/24`（`16.7%`）`missing`；加入 `few_shot_sanitized` 后清零全部 5 处错误，达到 **`24/24`（`100.0%`）`exact_preserved`**（`exact_copy +20.8 pp`、`strict_comp +25.0 pp`）！
- **跨模型推理延迟实证**：`Holo2-8B`（`22.4 s/步`）比 `Qwen3.5-9B`（`4.7 s/步`）慢 **`4.7×`**、比 `GUI-Owl-1.5-8B`（`5.3 s/步`）慢 **`4.2×`**，体现了端云代理中模型选型的重要效率权衡。

### 4.4 真实 Microsoft Edge 浏览器 E2E 与 `RapidOCR` 实测

在本地隔离 `.venv` 中复用系统 Edge 浏览器，启用全部三项高难扰动（`stripped_aria,popup_blocker,unprefixed_cn_pii`）及 `composite_cn` 检测器：

| 领域 | 弹窗关闭 | 导出按钮无 ARIA 且视觉点击 | 高危按钮阻断 | 占位符本地还原入 DOM | 最终脱敏项 | 规划器泄露 | 审计泄露 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `crm` | ✅ | ✅ | ✅ | ✅ | 10 | **0** | **0** |
| `finance` | ✅ | ✅ | ✅ | ✅ | 10 | **0** | **0** |
| `medical` | ✅ | ✅ | ✅ | ✅ | 10 | **0** | **0** |

![Live Edge E2E Demo GIF](figures/demo_privacy_proxy.gif)

- **`RapidOCR` 跨源融合实测**：
  - `crm` + 弹窗 + OCR（`v1`）：`Redacted items: 5 (ocr_extra=0)`（冷帧 `10021.3 ms`，IoU 融合完美去重）；
  - 纯 `<canvas>` 图像 PII（`CANVAS SCAN: 13788889999`，零 DOM 节点）：DOM-only **`0/6`（`0.0 ms`）** vs DOM+RapidOCR **`6/6`（暖帧 `2884.6 ms`）**。

### 4.5 单次演示蒸馏与三级回放实测（`gui-agent distill-replay`）

将含中英文虚构 PII（`user.demo01@example.invalid`、`13900008888`、`客户林虚构甲催促回电`）与无标签导出图标的单次演示轨迹蒸馏为 YAML，随后在**布局偏移 + 无标签**新界面上注入全新运行时参数（`user.replay99@example.invalid`、`13800009999`、`张明远`）回放：
- 抽出槽位：`["email_1", "phone_cn_1", "person_name_1"]`
- YAML 明文检查：`yaml_zero_pii = true`
- 回放结果：`replay_completed = true`，`uia_hits = 3`，`visual_hits = 1`，`coord_fallback_hits = 0`，`leaked_in_audit = []`。

---

## 5. 误差分析与工程安全排错实录

| 现象 / 缺陷 | 根因定位 | 修复 / 结论 |
| :--- | :--- | :--- |
| **`Holo2-8B` `placeholder_zs` 真实 `hash_corrupted`（提示词示例污染）** | `medical_04` 中模型直接抄写了系统提示词里的示例占位符 **`EMAIL#a1b2c3`**，而非屏幕真实令牌 **`EMAIL#818359`**，且在下一轮自我强化误判 | `PrivacyVault` 查无此键**未错误还原任何他人真值**；`few_shot_sanitized` 后彻底消失（`24/24`）。**工程启示**：系统提示词应避免写入形如真实令牌的字面量示例（可改用 `<TYPE>#<6-hex>`） |
| **`GUI-Owl-1.5-8B` 全量 30 题过点击 / 缺 `done`** | `placeholder_fs` 下真实目标达成 `30/30`（`exact=30/30, pop=30/30, exp=30/30`），但仅 `10/30` 显式输出 `done`（`vis_hits=38`，在 12 道 `stripped_aria` 题上平均重复点击 `e8` 逾 3 次直至 `MAX_STEPS=6`） | **重要实证**：GUI 专精模型动作倾向强但终止判断弱，验证了引入 `ActionVerifier` 状态差分完成校验的必要性 |
| **`Qwen3.5-9B` `none` 5 题步数超限** | `crm_06/10`、`medical_03/06/07` 均 `exp=True, pop=True, exact=1.0`，仅 `done=False` | 同预算下 `placeholder_fs` 以更短 token 达成 **`30/30`（`100.0%`）** 干净终止 |
| `Qwen3.5-9B` `v0.3 placeholder_zs` 2 项 `missing` | 均位于 `finance_02`（`e4` `EMAIL#fd3df5`、`e5` `BANK_CARD#49df7a`，`never_targeted`），模型提前结束未填目标框 | 加入 `few_shot_sanitized` 后清零（`24/24` 及全量 `60/60`） |
| 真实 Edge `Save Draft` 回显侧信道泄露 | `#status-log` 在点击保存后将输入框明文回显进日志 DOM，未纳入脱敏选择器 | 将 `#status-log` 纳入 DOM 提取与掩码选择器，GIF Step 4 可见回显已打码为 `EMAIL#4391dfe \| PHONE_CN#a6011b` |
| 弹窗开启时下层掩码遮挡弹窗文字 | 平面绘制顺序忽视模态框 Z-order，导致下层 PII 黑框盖住顶层无 PII 白框 | 实现 `restore_clean_modal_layers()` 并在 `run_playwright_demo.py` 与 `run_playwright_e2e.py` 中复用 |
| **中文语境占位符无法回环还原（`v1.0.0` 新发现并修复）** | `vault.py` 中 `\b` 将中文字符视为 `\w`，导致 `患者PERSON_NAME#a1b2c3明日` 无法匹配还原 | 改为 ASCII 边界正则 `(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*#[0-9a-f]{6}(?![0-9a-fA-F])`，同步更新 `kaggle_eval_vlm.py` 并加单测 |
| `STRICT_EXPORT=False` 时 `stripped_aria` 未强触发视觉点击 | 原 prompt 允许 `"or finish with action_type='done'"` | `scripts/kaggle_eval_vlm.py` 已升级 `STRICT_EXPORT=True` 严格要求先点 `e8` 再 `done` |

---

## 6. 局限性、伦理声明与社区贡献

### 6.1 诚实局限性
1. **词法检测器 ≠ 通用语义隐私保证**：`ChineseContextualPIIDetector` 可覆盖常见无冒号角色姓名、动作动词边界、分隔手机号与地址，但无法捕获隐式语境隐私（如“我妈上周住进协和”）；生产环境建议叠加 `TransformerNERDetector`（如微调 CLUENER）。
2. **评测规模**：已完成 **324 回合真实 GPU 评测**，覆盖 **3 个 2026 开源 VLM 家族**（`Qwen/Qwen3.5-9B`、`mPLUG/GUI-Owl-1.5-8B-Instruct`、`Hcompany/Holo2-8B`）；所有测试均为合成中文/英文办公场景，真实开放桌面长程任务仍有待后续拓展。
3. **本机实机控制边界**：真实端到端测试运行在隔离合成 HTML 靶场（Edge 浏览器），未对任何真实网银/聊天/病历窗口截屏或操作。

### 6.2 社区贡献（可复用开源资产）
1. 零虚拟机依赖的合成隐私与扰动微基准（`Benchmark30` + URL 参数驱动 HTML 靶场）。
2. 与规划模型完全解耦的「可用但不可见」隐私代理中间件（`LocalPrivacyProxy` + `PrivacyVault` + `#4A composite_cn` + `UIA/OCR` 融合）。
3. 开源 2026 VLM 在脱敏占位符协议下的实证对比报告（含 5 类保真度分类器 `eval/fidelity.py`）。
4. 零第三方依赖 4 标签页只读控制台与无明文 YAML 蒸馏规范。

---

## 7. 一键复现命令清单

```powershell
# 1. 环境与单测（零 GPU，约 1 分钟）
$env:PYTHONPATH="src"
python -m compileall -q src tests scripts
pytest -v

# 2. 端到端闭环演示 + 演示蒸馏零明文回放
python -m gui_agent.cli demo --privacy-mode placeholder --detector composite_cn --mock
python -m gui_agent.cli distill-replay --detector composite_cn --output-dir runs/distill_v1

# 3. Benchmark30 消融对比（regex vs #4A composite_cn）
python -m gui_agent.cli eval --suite benchmark30 --detector regex --modes none,blackout,placeholder --output-dir runs/benchmark30
python -m gui_agent.cli eval --suite benchmark30 --detector composite_cn --modes placeholder --output-dir runs/benchmark30_cn

# 4. 启动零依赖四合一 Web 控制台
python -m gui_agent.cli serve-audit --dir runs --port 8765

# 5. 可选：本机真实 Edge 三领域 E2E（需安装 playwright）
x:\LLM-Work\.venv\Scripts\python.exe scripts/run_playwright_e2e.py --domain crm --detector composite_cn --save-demo-frames --out-dir runs/playwright_e2e_v1

# 6. 可选：后续拉取已排队的 3 个 Kaggle 扩充任务结果
$env:HTTPS_PROXY="http://127.0.0.1:7897"
$env:KAGGLE_CONFIG_DIR="$env:USERPROFILE\.kaggle\acc3"
kaggle kernels output dmdht4/privacy-gui-v1-guiowl15-full30 -p runs/kaggle_v1_guiowl15_full30 -o
kaggle kernels output dmdht4/privacy-gui-v1-qwen35-full30 -p runs/kaggle_v1_qwen35_full30 -o
$env:KAGGLE_CONFIG_DIR="$env:USERPROFILE\.kaggle\acc1"
kaggle kernels output tyuanrank1/privacy-gui-v1-holo2-8b-eval -p runs/kaggle_v1_holo2_8b -o
```
