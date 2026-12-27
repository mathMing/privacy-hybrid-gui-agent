# 全链路 Pipeline、三端部署拓扑、创新点与社区贡献规划

> 本文档是 `privacy-hybrid-gui-agent` 的顶层设计说明书，可直接用于课程开题、中期汇报、答辩 PPT 与未来 Workshop/开源发布规划。所有设计坚持**零数据虚构、隐私边界清晰、算力与逻辑解耦**。

---

## 1. 五条核心 Pipeline 全景

### 1.1 Pipeline A：在线执行主闭环（Online Privacy-Preserving Execution Loop）

核心原则：**原始屏幕与真实 PII 永远只留在本机内存；远程算力端永远只看到脱敏视图。**

```mermaid
flowchart LR
    S["1. 窗口元数据探测"] --> G1{"黑名单/进程检查\nSafetyGuard"}
    G1 -- 命中敏感窗口 --> STOP["硬阻断 (绝不截屏)"]
    G1 -- 放行 --> CAP["2. 截屏 + UIA树抓取\nPerceptionProvider"]
    CAP --> OCR["3. 本地 OCR 检测\n(图像/Canvas文字)"]
    CAP --> P["4. 本地隐私代理\nLocalPrivacyProxy"]
    OCR --> FUSE["UIA+OCR 几何融合\n(IoU/包含度去重)"]
    FUSE --> P
    P --> VAULT[("内存 PrivacyVault\nEMAIL#ffd303 <-> 真值")]
    P --> MASK["脱敏UI树 + 掩码截图"]
    MASK --> VLM["5. 规划器 (远端VLM)\n仅收脱敏视图"]
    VLM --> ROUTE{"有明确UIA标签?"}
    ROUTE -- 否/失效 --> VIS["6. 视觉兜底定位\nOmniParser / UI-TARS"]
    ROUTE -- 是 --> G2{"高危/熔断检查\nSafetyGuard"}
    VIS --> G2
    G2 -- 拒绝/超限 --> STOP2["中断并记录"]
    G2 -- 放行 --> RES["7. 内存真值还原\n(不写入日志)"]
    RES --> ACT["8. 混合执行\nUIA句柄 → 像素兜底"]
    ACT --> VER["9. 状态diff校验\n+ 弹窗自愈检测"]
    VER --> AUD["10. 只读脱敏审计\nJSONL + 脱敏PNG"]
    VER -. 未完成 .-> S
```

| 环节 | 输入 | 输出 | 代码位置 | 失败/兜底机制 |
| :--- | :--- | :--- | :--- | :--- |
| 1. 截屏前守卫 | 前台窗口标题、进程名 | 放行 / 阻断 | `safety/guard.py` | 命中密码管理器/网银/聊天等黑名单时**零截屏中止** |
| 2. 感知抓取 | 桌面活动窗口 | `ScreenState`（PNG + UIA 树） | `perception/windows.py` / `mock.py` | Windows 开启 Per-Monitor DPI Awareness 防缩放偏移 |
| 3. OCR + UIA 融合 | 截图像素 + UIA 框 | 去重后的跨源 PII 记录与掩码框 | `privacy/ocr.py`, `privacy/fusion.py` | IoU ≥ 0.5 或包含度 ≥ 0.7 自动去重，同实体共享同一占位符 |
| 4. 脱敏代理 | `ScreenState` | `SanitizedScreenState` | `privacy/proxy.py`, `privacy/vault.py` | 支持 `none` / `blackout` / `placeholder` 三种对照模式 |
| 5. 规划推理 | 脱敏摘要 + 脱敏 PNG + 历史 | 结构化 `Action`（含占位符） | `grounding/openai_compat.py` / `mock.py` | JSON 解析容错 + 超时重试 |
| 6. 视觉兜底 | 目标语义描述 + 脱敏截图 | `VisualCandidate(bbox, conf)` | `grounding/openai_compat.py` | 仅在无标签、无 `automation_id` 或句柄失效时按需触发 |
| 7. 安全闸门与还原 | `Action` + 风险词表 | 还原后的可执行 `Action` | `safety/guard.py`, `privacy/proxy.py` | 高危动作无人工确认必拦；连续失败/步数/超时硬熔断 |
| 8. 混合执行 | 可执行 `Action` | `ExecutionResult` | `action/windows.py` / `mock.py` | UIA `Invoke/SetValue` 失败后自动降级 `pyautogui` 坐标 + `FAILSAFE` |
| 9. 执行后校验 | 执行前后 `ScreenState` | `VerificationResult` | `workflow/verifier.py` | 值未变更则判失败；识别弹窗并标记关闭按钮 |
| 10. 审计落盘 | 脱敏动作 + 脱敏截图 | `audit.jsonl` + `summary.json` | `safety/audit.py`, `server/audit_app.py` | 二次过 `sanitize_for_audit()`，严禁 Vault 明文落盘 |

---

### 1.2 Pipeline B：单次演示 → 无明文蒸馏 → 三级回放（Record-Distill-Replay）

```mermaid
flowchart LR
    D["人类演示一次\n(DemoRecorder / pynput)"] --> E["原始事件轨迹\nDemoEvent[]"]
    E --> DIST["蒸馏器 WorkflowDistiller\n① UIA选择器 ② 视觉语义\n③ 归一化坐标 ④ PII槽位化"]
    DIST --> YAML["无明文 YAML 模板\n{{phone_cn_1}} 等占位槽位"]
    YAML --> REP["参数化回放 WorkflowReplayer\n运行时注入参数 + 预植 Vault"]
    REP --> CH["三级回退:\n1) UIA → 2) 视觉 → 3) 归一化坐标"]
    CH --> AUD2["脱敏审计日志 (零明文参数)"]
```

- **意义**：解决“常见重复流程每次都烧远程大模型 Token 又慢又不稳”的问题，且**落盘的 YAML 模板不含任何敏感字面量**，可安全分享给团队或开源社区。

---

### 1.3 Pipeline C：合成基准评测与消融（Benchmark & Ablation Pipeline）

- **数据集**：30 题合成微基准（`crm_01..10`, `fin_01..10`, `med_01..10`），100% 虚构数据（保留域名 `@example.invalid`），叠加 4 类可控扰动：
  - `stripped_aria`（移除无障碍标签 → 迫使视觉兜底介入）
  - `popup_blocker`（瞬态通知弹窗 → 检验弹窗识别与恢复）
  - `layout_shift`（按钮偏移 → 检验对硬编码坐标的鲁棒性）
  - `unprefixed_cn_pii`（无「姓名:」前缀的中文隐私 → 暴露纯正则基线的真实 Recall 短板）
- **两套正交对照矩阵**（GPU 到位后用真实 VLM 重跑）：
  1. **隐私策略矩阵**：`none`（无脱敏上界） vs. `blackout`（粗暴涂黑） vs. `placeholder`（本项目类型保留可逆占位符）
  2. **执行路由矩阵**：`纯坐标/UIA 脚本` vs. `纯视觉 VLM 逐步点击` vs. `UIA 优先 + 视觉兜底 + 状态校验`
- **自动产出**：`benchmark_results.json`、`ablation_table.csv`、`ablation_report.md` 及只读可视化回放看板（`gui-agent serve-audit`）。

---

### 1.4 Pipeline D：真实 Failure Case 采集 → 可选轻量微调飞轮（Issue `#4`）

```mermaid
flowchart LR
    RUN["GPU 基线运行 (30题+留出集)"] --> FAIL["失败归因分类:\n① 中文PII漏检 ② 抄错占位符后缀\n③ 拒填/脑补假值 ④ 图标定位失误"]
    FAIL --> DATA["构造合成修正数据\n(500-2000 条, 100% 虚构)"]
    DATA --> LORA["单卡轻量 LoRA 微调\n4A: 中文UI PII检测小模型\n或 4B: 占位符保真规划器"]
    LORA --> REVAL["同基准 + 独立留出集复测\n(严格对比基线增益与延迟)"]
```

- **原则**：绝不盲目微调“通用点击坐标”（`UI-TARS` 底座已经足够强）；**只针对基线实测暴露出的新痛点做可归因的轻量化改进**。

---

### 1.5 Pipeline E：三端协同部署拓扑（适配当前无卡 GCP + 未来 GPU 服务器）

```mermaid
flowchart TB
    subgraph LOCAL["本机 Windows (RTX 3050 4GB) — 隐私可信边界 (Trusted Zone)"]
        WIN["真实桌面 / 合成靶场浏览器"]
        PROXY["LocalPrivacyProxy + OCR + Memory Vault"]
        EXEC["UIA / Playwright / pyautogui 执行器"]
        WIN --> PROXY --> EXEC --> WIN
    end

    subgraph GCP["当前 GCP 无卡 CPU 服务器 (共用主机) — 轻量服务区"]
        SANDBOX["可选: 静态托管合成靶场 HTML\n(无真实隐私, 极低内存)"]
        DASH["可选: 只读脱敏审计看板 / 实验归档\n(仅收脱敏 JSONL/PNG)"]
        RELAY["可选: SSH 加密跳板 / 轻量 Mock API"]
    end

    subgraph GPU["未来有卡 GPU 服务器 — 无状态算力区 (Untrusted-for-PII Zone)"]
        VLLM["vLLM: UI-TARS-1.5-7B / Qwen2.5-VL-7B"]
        OMNI["可选: OmniParser v2 HTTP 服务"]
        TRAIN["Phase 4: 轻量 LoRA 微调任务"]
    end

    PROXY -- "SSH 加密隧道\n仅传脱敏UI树 + 掩码截图" --> VLLM
    PROXY -- "仅在无标签兜底时发送掩码截图" --> OMNI
    LOCAL -- "仅同步脱敏评测产物 (可选)" --> DASH
```

> [!WARNING]
> **当前 GCP 共用无卡服务器的使用纪律**：
> 1. 服务器上已有其他服务运行且无 GPU，**不在其上安装 PyTorch/vLLM 或跑 7B 模型**，避免内存/CPU 抢占影响现有业务；
> 2. 只在独立目录与低优先级下按需部署极轻量的静态靶场/只读看板/CI 归档服务（内存占用 < 100 MB），或仅将其作为实验文档与报告同步节点；
> 3. 本机 `PrivacyVault` 映射表与任何未脱敏截图**绝不上传至 GCP 或未来 GPU 服务器**。

---

## 2. 核心创新点（区分“复用底座”与“增量贡献”）

我们**明确复用**成熟的开源底座（`UI-TARS-1.5-7B`、`Qwen2.5-VL-7B`、`OmniParser v2`、`RapidOCR`、`uiautomation`、`Playwright`），将创新集中在 **4 个清晰可验证的维度**：

| 创新维度 | 现有方案不足 | 本项目的增量设计 | 验证方式 / 指标 |
| :--- | :--- | :--- | :--- |
| **1. 多源端云隐私代理** | 只扫 UI 树会漏掉图片/水印 PII；粗暴涂黑（`blackout`）破坏多轮引用导致任务失败 | 将 UIA 树与本地 OCR 框做几何融合去重（IoU + 包含度），统一映射进会话级内存 `PrivacyVault`，实现跨源一致的**类型保留可逆占位符**（`EMAIL#ffd303`） | `leakage_rate_to_planner`、`exact_copy_rate`、`privacy_overhead_ms`、审计文件零明文 |
| **2. 混合路由与验证自愈** | 纯视觉太慢且易受 DPI/标签缺失影响；纯 RPA 脚本遇改版/弹窗即崩 | `UIA 确定性句柄 → 执行后状态 diff 校验 → 视觉定位兜底 + 弹窗检测`，并叠加截屏前窗口黑名单、高危动作人工闸门与熔断 | 任务完成率、扰动恢复率、`uia_hits / vis_hits` 占比、平均单步耗时 |
| **3. 无明文参数化工作流蒸馏** | 演示录制脚本常硬编码明文隐私且绑定绝对坐标，不可复用、不可分享 | 单次演示自动提取 UIA 选择器 + 视觉描述 + 归一化坐标三重锚点，并将敏感字面量参数化为 `{{slot}}` 槽位，支持安全三级回放 | 跨布局/分辨率回放成功率、YAML 模板零明文校验 |
| **4. 实证驱动的新微基准与痛点发现** | `OSWorld` / `WindowsAgentArena` 部署过重，且缺乏中文 PII、无前缀实体、脱敏对照标注 | 构造 30 题三领域（客服/财务/医疗）四扰动合成微基准；先定量暴露纯正则漏检（21.67%）与开源 VLM 在脱敏占位符下的真实故障模式，再决定针对性轻量微调 | 按领域/扰动分组的消融表 + Failure Mode 分类统计（拒填 / hash 抄错 / 幻觉） |

---

## 3. 潜在社区贡献（开源可复用资产）

即使是一份期末课程项目，按现在的工程标准收尾后，也能沉淀出 **4 件对开源社区真正有用的东西**：

1. **轻量、中文友好的合成 GUI 隐私与扰动微基准（`Benchmark30` + 可交互 HTML 靶场）**
   - 无需虚拟机集群或 Azure 账号，双击 HTML 或用 URL 参数 `?domain=...&perturb=...` 即可复现实验；100% 合成数据，无版权与隐私顾虑，任何研究 GUI 隐私保护的开发者都能直接拿去测自家代理。
2. **模型无关、可插拔的「可用但不可见」隐私中间件 SDK**
   - `LocalPrivacyProxy` + `PrivacyVault` + `OCR/UIA fusion` + `SafetyGuard` 与具体规划模型完全解耦，未来只需写一个薄适配层即可挂接到 *Browser Use*、*Agent S*、*OpenHands* 等主流开源 GUI 代理前面作为隐私保护层。
3. **开源多模态模型在脱敏占位符界面下的实证诊断报告（Failure Analysis）**
   - 真实测量 `UI-TARS-1.5-7B` / `Qwen2.5-VL-7B` 在“带框占位符截图 + 脱敏 UI 树”下的**占位符原样保留率、hash 篡改率、拒填率与跨轮准确率**。很多论文假设云端模型天生会抄占位符，真实测量出的失败分布对社区非常有参考价值。
4. **只读脱敏审计回放看板 + 无明文工作流 YAML 规范**
   - 零第三方依赖开箱即用，天然适合科研复现展示与高敏行业（医疗/财务/法务）演示审计轨迹，且不泄露 Vault 真值。

---

## 4. 后续执行路线图（分阶段落地）

| 阶段 | 环境 / 算力要求 | 具体任务 | 对应 Issue / Tag | 验收产出 |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 2A：本机轻量真机验证** | 本机 Windows（无重 GPU） | 安装 `.[windows,browser]`；编写 Playwright 自动化驱动 `sandbox_app` 三领域页面；接通 `RapidOCRProvider`（或测 `MockOCR` → `RapidOCR` 延迟对比）；验证 DPI 缩放与 `FAILSAFE` | 新建 Issue（本机联调） | 至少 3 个真实浏览器端到端录制→蒸馏→回放录像/日志（仅操作本地合成靶场） |
| **Phase 2B：GCP 轻量服务层（可选）** | 当前无卡 GCP 服务器（极低开销，隔离部署） | 仅在用户确认空闲端口/目录后，托管只读 `sandbox_app` 静态页与脱敏 `audit_app` 看板（用于团队/答辩公网演示，或仅本地运行保持 GCP 零侵入） | 可选运维 | 不影响服务器上已有服务，公网或隧道可浏览脱敏回放看板 |
| **Phase 2C：真实 VLM 提示与故障分类器预置** | 本机 / CI | 为 `OpenAICompatPlanner` 增加 few-shot 脱敏协议 Prompt 模板、`placeholder_fidelity` 指标（原样保留率 / 篡改率 / 拒填率）与 Failure Case 自动归类脚本，确保服务器一到立刻出表 | 预置到 `eval/` | `pytest` 全绿，零 GPU 即可测通归类逻辑 |
| **Phase 3：GPU 服务器接入与正式消融** | 未来 GPU 服务器（16–24GB+） | SSH 隧道启动 `vLLM`（`UI-TARS-1.5-7B` 或 `Qwen2.5-VL-7B-Instruct`）+ 可选 `OmniParser v2`；跑完 **30 题 × 隐私 3 模式 × 执行路由对照**；导出真实 Failure Case 分布 | `#3` / `v0.3.0` | 正式论文级对照表、显存/延迟分析与真实错误案例集 |
| **Phase 4（可选加分）：轻量 LoRA 微调** | GPU 单卡数小时 | 依据 Phase 3 真实短板二选一：**4A**（本地轻量中文 UI PII 检测器，打掉 21.67% 无前缀中文漏检）或 **4B**（占位符保真 LoRA，提升 VLM 原样抄写 `EMAIL#xxxxxx` 准确率） | `#4` | 微调前后定量增益表 + 留出集泛化验证 |
| **Phase 5：报告、图表与开源收尾** | 本机 | 用脚本从 CSV 自动绘出消融柱状图/帕累托散点图；录一段脱敏前后对照 GIF 放进 `README.md`；整理课程报告与答辩 PPT 大纲 | `v1.0.0-final` | 完整可复现仓库 + 答辩材料 |

---

## 5. 风险与边界诚实声明

1. **当前阶段不要误读离线数据**：`v0.2.0` 中 `benchmark30` 的 `100.0%` 完成率与精确复制率来自**协议遵循型 `ScenarioAwareMockPlanner`**，仅用于验证端到端管道与暴露正则漏检（`21.67%`），**不可当作真实 VLM 性能宣传**；真实 VLM 指标将在 Phase 3 服务器到位后测量并据实报告。
2. **正则 ≠ 完整隐私保证**：纯正则无法覆盖自由文本中的无前缀中文姓名、地址与上下文隐式隐私（例如“我妈上周住进协和”）；因此必须在报告中如实披露漏检率，并把 OCR+轻量 NER（`4A`）作为明确改进方向。
3. **无卡共用 GCP 服务器风险**：严禁在共用业务服务器上拉起大型推理镜像或暴露无鉴权端口。
4. **隐私安全合规**：全程仅使用虚构测试数据与合成靶场；公开仓库与公开看板永远不含 `PrivacyVault` 真值或真实桌面截图。
