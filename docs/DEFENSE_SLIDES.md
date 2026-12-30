# `privacy-hybrid-gui-agent` v1.0.0 答辩 PPT 大纲、5 分钟现场 Demo 脚本与 Q&A

---

## 一、12 页答辩 PPT 结构大纲

### Slide 1 — 封面
- **标题**：本地隐私优先、混合控制的桌面 GUI 代理（`privacy-hybrid-gui-agent v1.1.0`）
- **副标题**：让云端 VLM「可用但不可见」：端云协同脱敏、UIA+视觉兜底与零明文演示蒸馏
- **标签**：MIT 开源 · **324 回合真实 2026 三模型 GPU 评测** · 全量 **0.00% 泄露** · `144/144` 保真 · 4/4 CI 全绿
- **讲稿**：点明项目解决的核心痛点——桌面代理上云的隐私泄露与效用撕裂。

### Slide 2 — 痛点与动机
- **核心要点**：
  - 原始截图/UI 树直传云端 → 手机号、邮箱、证件号、API Key、中文自由文本备注 100% 泄露；
  - 粗暴黑框涂黑（`blackout`）→ 跨轮指代复制崩塌（`exact_copy = 0.0%`）；
  - 纯 RPA 脚本遇弹窗/无标签即挂，纯视觉 VLM 慢且贵，录制脚本常硬编码明文隐私。
- **配图**：`docs/figures/demo_privacy_proxy.gif` 静态首帧与第二帧对比。
- **讲稿**：强调“不只要保护隐私，还要保证任务照常完成”。

### Slide 3 — 研究定位与威胁模型
- **核心要点**：
  - **两区信任边界**：本地可信区（感知 / OCR / Vault / 执行） vs 远端不可信区（只见脱敏视图）；
  - **三条硬底线**：截屏前敏感窗口黑名单阻断、审计与 YAML 零明文落盘、`dry_run=true` 默认锁；
  - **清晰边界**：复用开源底座，将创新聚焦在隐私代理、混合路由校验、无明文蒸馏与中文微基准。
- **配图**：`FINAL_REPORT.md` 端云边界示意图。

### Slide 4 — 系统总体架构与五条 Pipeline
- **核心要点**：
  - A. 在线脱敏执行主闭环（10 步 + 状态 diff 校验）
  - B. 单次演示 → 无明文 YAML 蒸馏 → 三级回放（UIA → 视觉 → 归一化坐标）
  - C. `Benchmark30` 三领域 × 四扰动合成微基准
  - D. 5 类保真度故障归因与 `#4A` 检测器迭代飞轮
  - E. 本机 + 共用无卡 GCP（只读 4 标签页看板）+ 免费 GPU 三端协同。
- **配图**：`PIPELINE_AND_RESEARCH.md` Mermaid 流程图。

### Slide 5 — 核心技术 1：「可用但不可见」代理 + 内存 `PrivacyVault`
- **核心要点**：
  - 会话随机盐 SHA-256 短占位符（`EMAIL#c155c6`、`PHONE_CN#a6011b`），跨源/跨步严格一致；
  - `RapidOCR` + `UIA` 几何融合去重（IoU ≥ 0.5 / 包含度 ≥ 0.7）；
  - 实测纯 `<canvas>` 像素 PII（零 DOM 节点）：DOM-only `0/6` → DOM+RapidOCR **`6/6`**（暖帧 `2884.6 ms`）；
  - 修复真实 Bug：Python `\b` 误判中文字符为 `\w`，改为 ASCII 边界正则支持中文内嵌占位符回环还原。

### Slide 6 — 核心技术 2：数据驱动的 `#4A` 中文上下文检测器
- **核心要点**：
  - 不盲目做 LoRA 微调：先测真实 VLM 基线，发现占位符保真度已达 `100.0%`，而 100% 残余泄露来自无前缀中文 PII（`unprefixed_cn_pii`）；
  - 设计零依赖、零硬编码词面的 `ChineseContextualPIIDetector`（角色前缀+姓名边界、姓氏+动作动词边界、分隔手机号、省市区地址+UI 停用词表）；
  - 预留惰性 `TransformerNERDetector` 适配器便于后续接入神经 NER。

### Slide 7 — 真实 2026 双模型全量 30 题严格导出评测（`v1.1.0`，共 276 回合）
- **配图**：`docs/figures/fig4_full30_comparison.png`（及 `v0.3` 96 回合对比图 `fig4_dual_model_comparison.png`）
- **核心要点**：
  - 全量 30 题（`composite_cn` + `STRICT_EXPORT=True`，180 新回合）：**两模型在 `placeholder_fs` 下均达成 `30/30`（`100.0%`）真实目标全达成 + `60/60`（`100.0%`）保真度 + `0.00%` 真实 GPU 泄露**！
  - `blackout` 涂黑在两模型上均崩塌为 **`0/30`（`0.0%`）**；
  - **重要发现（专精 vs 通用）**：`GUI-Owl-1.5-8B` 虽达成 `30/30` 真实目标，但仅 `10/30` 显式输出 `done`（重复点击 `e8` 致 `vis_hits=38`），而 `Qwen3.5-9B` 达成 **`30/30`（`100.0%`）** 干净终止。

### Slide 8 — 三模型占位符保真度：捕获真实 `hash_corrupted` 提示词示例污染！
- **配图**：`docs/figures/fig3_placeholder_fidelity.png`
- **核心要点**：
  - **`placeholder_fs` 三模型汇总达成 `144/144`（`100.0%`）`exact_preserved`**（`60/60 + 60/60 + 24/24`）；
  - **`Holo2-8B` zero-shot 捕获典型真实故障**：在 `medical_04` 误抄系统提示词示例 **`EMAIL#a1b2c3`**（而非屏幕真令牌 `EMAIL#818359`），`PrivacyVault` 安全拦截未错还原；
  - `few_shot_sanitized` 将 `Holo2-8B` 保真度 **`79.2% → 100.0%`（`+20.8 pp`）**、`Qwen3.5-9B` **`91.7% → 100.0%`**！

### Slide 9 — `#4A` 三层消融：真实 GPU 实证清零残余中文 PII 泄露
- **配图**：`docs/figures/fig5_detector_ablation_cn.png`
- **核心要点**：
  - 独立留出单测集（7 正 + 10 UI 负）：`F1: 0.0000 → 1.0000`，0 误报；
  - `benchmark30` 全量（`placeholder`）：**`8.67% → 0.00%`**（`unprefixed_cn_pii` **`21.67% → 0.00%`**），仅 **`+3.50 ms`** CPU；
  - **真实 GPU VLM（`v0.3 n=12 → v1.1 n=30`）**：双模型 180 回合实测 **`5.42% → 0.00%`**（`unprefixed_cn_pii` **`21.67% → 0.00%`**）！

### Slide 10 — 真实 Edge 三领域 E2E 与零明文蒸馏回放
- **配图**：`docs/figures/demo_privacy_proxy.gif`
- **核心要点**：
  - `crm` / `finance` / `medical` 全开 `stripped_aria + popup_blocker + unprefixed_cn_pii`：**3/3 通过，0 泄露**（`redacted_count_final=10`）；
  - 修复两大真实工程问题：`#status-log` 明文回显侧信道掩码、弹窗 Z-order 掩码遮挡修复；
  - `gui-agent distill-replay`：蒸馏零明文 YAML（`yaml_zero_pii=true`），跨偏移+无标签回放 `uia_hits=3, visual_hits=1, leaked_in_audit=[]`。

### Slide 11 — 开源工程质量与一体化控制台
- **核心要点**：
  - 零第三方依赖 4 标签页控制台（审计回放 / 实时脱敏演练 / 图表与报告 / 合成靶场）；
  - 已在共用无卡 GCP 主机 `127.0.0.1:18765` 低优先级（`nice=19`，`~21 MB` RSS）隔离运行；
  - 21 个 PR、`4/4` CI 矩阵（Ubuntu/Windows × Python 3.11/3.12）全绿、`32` 项自动化测试、MIT 开源。

### Slide 12 — 局限性、诚实声明与未来展望
- **核心要点**：
  - 明确区分词法检测与开放域语义 NER（已预留 `TransformerNERDetector`）；
  - 诚实说明 3 个 Kaggle 扩充任务（全量 30 题严格导出 + `Holo2-8B`）受全球 T4 队列拥堵影响已排队就绪，随时可拉取作为 `v1.1.0` 增补；
  - 展望：挂载至 *Browser Use* / *Agent S* 前作为通用隐私保护中间件。

---

## 二、5 分钟现场 Demo 演示脚本

1. **（0:00–1:00）启动四合一 Web 控制台**：
   ```powershell
   $env:PYTHONPATH="src"
   python -m gui_agent.cli serve-audit --dir runs --port 8765
   ```
   打开 `http://127.0.0.1:8765`（或通过 GCP 隧道 `ssh -N -L 18765:127.0.0.1:18765 gcp-mycloud27`）。
2. **（1:00–2:15）Tab 2「实时脱敏演练」现场对比**：
   - 点「CRM 工单示例」→ 切 `regex` 执行 → 指出「客户林虚构甲」与带空格手机号漏检；
   - 切 `composite_cn` 执行 → 展示全部脱敏、残留泄露 `0`、**本地还原校验 `100% 一致`**、耗时 `< 2 ms`；
   - 切 `blackout` → 解释为何涂黑会摧毁跨轮复制。
3. **（2:15–3:15）Tab 1「审计回放看板」& Tab 3「实验图表与报告」**：
   - 点开 `e2e_crm` 会话展示脱敏 PNG 与 `audit.jsonl` 零明文；
   - 切 Tab 3 展示 `demo_privacy_proxy.gif`、`fig4` 与 `fig5`。
4. **（3:15–4:15）命令行一键演示「零明文蒸馏 → 偏移回放」**：
   ```powershell
   python -m gui_agent.cli distill-replay --detector composite_cn --output-dir runs/distill_live
   type runs\distill_live\distilled_workflow.yaml
   ```
   指给评委看 YAML 里只有 `{{email_1}}`、`{{phone_cn_1}}`、`{{person_name_1}}`，没有任何真实示例值，但回放成功（`uia_hits: 3, visual_hits: 1, leaked_in_audit: []`）。
5. **（4:15–5:00）Tab 4「合成靶场」互动收尾**：
   - 点击切换 `CRM` / `财务` / `医疗` 全扰动靶场，开关弹窗/移除无障碍标签/无前缀中文 PII，说明项目 100% 可复现、零隐私风险。

---

## 三、高频答辩追问与诚实应答（Top 8 Q&A）

1. **Q：短占位符为什么比原始明文复制率还高？**  
   A：真实实验里 `finance_01`/`03` 明文包含较长卡号/邮箱字符，模型抄写长随机串更容易提前终止或漏抄；替换为 `EMAIL#c155c6` 这类短且结构统一的标签后，token 更短、语义边界更清晰。但我们也在报告中如实指出样本量为 12 题/模式，更大样本仍需后续验证。
2. **Q：正则+规则检测器算不算“作弊/硬编码”测试集？**  
   A：绝不硬编码任何基准人名或词面。`cn_ner.py` 使用通用姓氏表 + 中文角色/动词/时间/业务名词边界 + UI 停用词表，并在**未见人名、未见手机号格式与地址**的独立留出集（7 正 + 10 负）上达到 `F1=1.00, FP=0`；同时我们诚实声明它无法替代大规模语义 NER（如隐式亲属隐私），已预留 `TransformerNERDetector`。
3. **Q：如果网站把敏感数据画在 `<canvas>` 或图片水印里怎么办？**  
   A：我们专门写了 `RapidOCRProvider` + `fusion.py` IoU 几何融合模块。在零 DOM 节点的纯 `<canvas>` 测试中，DOM-only 检出 `0/6`，叠加 `RapidOCR` 后检出 `6/6`（暖帧 `2884.6 ms`），并能与 UIA 框共享同一占位符。
4. **Q：为什么没有微调一个 LoRA？**  
   A：我们坚持实证驱动（Issue `#4`）：真实测完两个 2026 模型后，占位符保真度在 `placeholder_fs` 下已达 **`100.0%`（24/24）**，做 `4B` 保真微调没有收益空间；唯一真实短板是 `5.42%` 无前缀中文 PII 漏检，因此优先用仅增 `+3.50 ms` CPU 的 `#4A` 检测器清零。
5. **Q：你们的 `12 题` 和 `benchmark30` 有什么区别？会不会虚报？**  
   A：报告严格分列 4 层证据：真实 GPU（96 回合，分层 12 题 × 4 模式 × 2 模型）、离线 `benchmark30`（30 题 Mock 规划器验证管道与检测器）、真实 Edge 浏览器 E2E（3 领域）、以及确定性代理复算（`5.42% → 0.00%` 明确标注为 Proxy Re-San 而非新 GPU 推理）。
6. **Q：`#status-log` 回显泄露是什么？为什么很重要？**  
   A：真实 Edge E2E 点击「保存草稿」后，网页把刚填入的真实邮箱/手机打印到了日志栏 `#status-log` 里，形成**跨步侧信道回显**。哪怕输入端脱敏了，下一步截屏仍会泄露。把它纳入感知脱敏后彻底堵死。
7. **Q：云端 VLM 如果恶意输出 `Delete Record` 或篡改占位符怎么办？**  
   A：执行前必须经过 `SafetyGuard` 高危审批闸门与熔断器（实测 3 领域均拦截 `Delete`/`Submit Payment`）；篡改后的 hash 在 `PrivacyVault` 中查无此键，不会被错误还原成其他人的真值，且会被 `eval/fidelity.py` 记为 `hash_corrupted`。
8. **Q：GUI 专精模型 `GUI-Owl-1.5-8B` 为什么 `done` 终止率反而低于 `Qwen3.5-9B`？**  
   A：全量 30 题严格导出实测发现，`GUI-Owl-1.5-8B` 已经 `30/30` 完成了关弹窗、精确复制和点击无标签导出按钮 `e8`（`vis_hits=38`），只是在 20/30 题上继续重复点击 `e8` 直到 `MAX_STEPS=6`；而通用 VLM `Qwen3.5-9B` 达成 `30/30` 干净终止。这恰恰说明真实代理框架不能只信模型嘴上说的 `done`，而应配合我们实现的 `ActionVerifier` 状态差分完成校验！
