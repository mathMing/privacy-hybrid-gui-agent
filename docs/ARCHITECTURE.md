# 系统架构与实验设计（期末大作业骨架）

## 1. 研究与工程定位

本项目融合两个前沿方向：
- **A. 单次演示蒸馏的混合控制（Hybrid UIA + Visual Fallback）**：参考 *Instruction Agent*（`arXiv:2509.07098`），优先利用 Windows UI Automation / DOM 确定性句柄提速降耗；在控件无标签、自绘界面或 UI 微调时回退至视觉定位模型（如 `UI-TARS-1.5-7B` 或 `OmniParser v2`）。
- **B. 「可用但不可见」本地隐私脱敏代理**：参考 *PrivacyGuard*（2026）与 *Available but Invisible*（2026），通过本地代理拦截截图和 UI 树，把敏感字段替换为类型保留占位符（如 `PHONE#3f9a1c`），规划模型仅处理脱敏视图，由本地安全执行器在动作落地前还原真实值。

## 2. 数据流（主闭环）

```text
  [Raw Screen + UI Tree]
            │
            ▼
   SafetyGuard.pre_capture()     ← 敏感窗口/进程黑名单，命中直接硬阻断
            │
            ▼
   LocalPrivacyProxy.sanitize()  ← 检测 PII → 写入内存 PrivacyVault → 生成脱敏截图 & 脱敏 UI 树
            │
            ▼
   Planner (Workflow / Remote VLM) ← 仅接收脱敏视图与任务目标（绝不接触明文 PII）
            │
            ▼
   SafetyGuard.check_action()    ← 步数/超时/连续失败熔断 + 高危动作人工审批
            │
            ▼
   LocalPrivacyProxy.resolve()   ← 将动作参数里的占位符在本地还原为真值（仅在内存中）
            │
            ▼
   ActionExecutor (UIA → Visual) ← 先走控件句柄，失败自动触发视觉定位兜底
            │
            ▼
   AuditLogger (JSONL)           ← 仅写脱敏文本、动作类型、命中通道、耗时与错误码
```

## 3. 模块解耦契约（便于算力到位后热插拔）

| 接口 | 当前默认（本机骨架） | 算力/服务器到位后替换目标 |
| :--- | :--- | :--- |
| `ScreenCapturer` / `UITreeProvider` | `MockPerception` | `WindowsPerception`（`mss` + `uiautomation` + DPI Awareness） |
| `PIIDetector` | `RegexPIIDetector`（中英常见 PII） | `CompositePIIDetector`（叠加 `screenpipe/pii-redactor` / ONNX / 本地 OCR） |
| `Planner` | `MockPlanner` | `OpenAICompatPlanner`（远程 `vLLM` / `UI-TARS-1.5-7B` / `Qwen2.5-VL-7B`） |
| `VisualGrounder` | `MockGrounder` | `OmniParserHTTPGrounder` 或专用 `UI-TARS` grounding endpoint |
| `ActionExecutor` | `MockExecutor`（Dry-run） | `WindowsExecutor`（`uiautomation` + `pyautogui` + `FAILSAFE`） |

## 4. 期末报告推荐对照实验矩阵

### 实验 1：隐私保护效能（核心卖点）
对比三种模式：`none`（明文直传） / `blackout`（粗暴黑框打码） / `placeholder`（类型保留可逆占位符）：
- **PII Leakage Rate**（越低越好）：发往规划器的文本/UI 树中残留真值占比。
- **Task Success Rate**（越高越好）：端到端完成表单填报、跨轮指代复制的比例。
- **Placeholder Resolution Accuracy**：模型是否保持占位符完整并正确引用。
- **Privacy Overhead (ms/step)**：本地检测 + 打码 + 映射耗时。

### 实验 2：混合控制 vs. 纯视觉 vs. 纯脚本
在合成靶场及 25–35 个桌面扰动任务（弹窗插入、坐标偏移、移除 ARIA 标签）上对比：
- `纯确定性脚本回放` vs. `纯视觉逐步定位` vs. `UIA 优先 + 视觉兜底`
- 指标：**任务成功率、扰动恢复率、UIA 命中率、单步平均延迟、Token/显存消耗**。

### 实验 3（可选加分）：量化与端侧延迟权衡
服务器到位后，对比 `UI-TARS-1.5-7B` 在 `BF16` vs. `FP8` vs. `INT4/GGUF` 下的定位准确率、显存峰值与推理延迟。

## 5. 安全底线
1. 所有测试与演示一律使用合成靶场或虚构数据，**禁止**对真实聊天、网银、密码管理器截屏。
2. `audit.save_raw_screenshots` 和 `safety.allow_raw_pii_in_audit` 默认强锁为 `false`。
3. 所有涉及真实键鼠控制前先用 `dry_run: true` 验证轨迹；实机运行时保留 `pyautogui.FAILSAFE`（鼠标甩左上角急停）。
