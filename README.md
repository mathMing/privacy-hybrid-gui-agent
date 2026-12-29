# Privacy-Preserving Hybrid GUI Agent (`v1.1.0`)

[![CI](https://github.com/mathMing/privacy-hybrid-gui-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/mathMing/privacy-hybrid-gui-agent/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/release-v1.1.0-0ea5e9.svg)](https://github.com/mathMing/privacy-hybrid-gui-agent/releases/tag/v1.1.0)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**本地隐私优先、混合控制（UIA + 视觉兜底）、单次演示零明文蒸馏**的端云协同桌面 GUI 代理系统。让远程多模态大模型（VLM）只看到类型保留可逆占位符（如 `EMAIL#c155c6`、`PERSON_NAME#679e38`），真值严格留在本机内存 `PrivacyVault` 中执行前还原，**兼顾零敏感泄露与 100% 跨轮精确复制**。

<p align="center">
  <img src="docs/figures/demo_privacy_proxy.gif" alt="Real Edge E2E Demo — Privacy-Preserving Hybrid GUI Agent v1.0.0" width="840" />
</p>
<p align="center"><em>本机真实 Microsoft Edge 全链路 E2E（100% 虚构 <code>@example.invalid</code> 靶场）：原界面 → <code>composite_cn</code> 脱敏（含无前缀中文名与弹窗 Z-order 修复）→ 关弹窗 → 本地还原 + 高危阻断 + 侧信道回显打码。</em></p>

---

## 核心实证结果（276 回合真实 GPU 评测：`v1.1` 全量 30 题 **`0.00%` 泄露**）

> 全部核心数据为**真实 GPU 推理**（Kaggle 双卡 `Tesla T4` `fp16`，`$0`）：`v1.1.0` 新增全量 **30 题 × 3 模式 × 2 模型 = 180 回合严格导出 + `#4A composite_cn` 评测**（叠加 `v0.3` 96 回合共 **276 回合**）。详见 [docs/FINAL_REPORT.md](docs/FINAL_REPORT.md)。

| 模型（类型） | `mode` | `obj_done`（真实目标全达成） | `done_sig`（显式停止） | `exact_copy` | **`avg_leak`** | `vis_hits` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **`Qwen3.5-9B`**（通用 VLM） | `none` | 30/30 (100.0%) | 25/30 (83.3%) | 100.0% | 100.00% | 26 |
| **`Qwen3.5-9B`** | `blackout` | **0/30 (0.0%)** | 0/30 (0.0%) | **0.0%** | 0.00% | 33 |
| **`Qwen3.5-9B`** | **`placeholder_fs`** | **30/30 (100.0%)** | **30/30 (100.0%)** | **100.0%** | **0.00%** | **23** |
| **`GUI-Owl-1.5-8B`**（GUI 专精） | `none` | 28/30 (93.3%) | 14/30 (46.7%) | 96.7% | 100.00% | 37 |
| **`GUI-Owl-1.5-8B`** | `blackout` | **0/30 (0.0%)** | 2/30 (6.7%) | **0.0%** | 0.00% | 38 |
| **`GUI-Owl-1.5-8B`** | **`placeholder_fs`** | **30/30 (100.0%)** | **10/30 (33.3%)** | **100.0%** | **0.00%** | **38** |

- **真实 GPU 泄露彻底归零**：`none` `100.00%` / `v0.3 regex` `5.42%` → **`v1.1 composite_cn` `0.00%`**（覆盖全部 12 题 `unprefixed_cn_pii`）。
- **两模型 `placeholder_fs` 双双达成 `30/30` 真实目标 + `60/60` 占位符保真度**；`blackout` 均为 **`0/30`**。
- **专精 vs 通用新发现**：`GUI-Owl-1.5-8B` 在 `stripped_aria` 导出后常继续重复点击（`done_sig=10/30`），凸显 `ActionVerifier` 状态差分校验的价值；`Qwen3.5-9B` 达成 **`30/30` 干净终止**。

![Full 30-Task Strict-Export Real GPU Comparison](docs/figures/fig4_full30_comparison.png)
![#4A Chinese Contextual Detector Ablation](docs/figures/fig5_detector_ablation_cn.png)

---

## 一分钟快速开始（本机零 GPU、零重依赖）

```powershell
# 1. 运行全量测试与语法检查
$env:PYTHONPATH="src"
python -m compileall -q src tests scripts
pytest -v

# 2. 启动零依赖 4 标签页一体化控制台（审计回放 / 实时脱敏演练 / 图表与报告 / 合成靶场）
python -m gui_agent.cli serve-audit --dir runs --port 8765

# 3. 跑一次带 #4A 中文上下文检测器的端到端闭环 Demo
python -m gui_agent.cli demo --privacy-mode placeholder --detector composite_cn --mock

# 4. 单次演示 → 无明文 YAML 蒸馏 → 偏移/无标签三级回放
python -m gui_agent.cli distill-replay --detector composite_cn --output-dir runs/distill_v1

# 5. 复现 benchmark30 隐私模式与 #4A 检测器消融
python -m gui_agent.cli eval --suite benchmark30 --detector regex --modes none,blackout,placeholder --output-dir runs/benchmark30
python -m gui_agent.cli eval --suite benchmark30 --detector composite_cn --modes placeholder --output-dir runs/benchmark30_cn
```

### 可选：本机真实 Edge 全链路 E2E 与远程 GPU / 绘图

```powershell
# 真实 Edge 三领域全扰动 E2E（需 pip install -e ".[browser]"）
x:\LLM-Work\.venv\Scripts\python.exe scripts/run_playwright_e2e.py --domain crm --detector composite_cn --save-demo-frames --out-dir runs/playwright_e2e_v1

# 生成演示 GIF 与出版级图表
python scripts/build_demo_gif.py --session-dir runs/playwright_e2e_v1/e2e_crm
python scripts/plot_results.py --benchmark-json runs/kaggle_guiowl15_8b/live_results.json --live-json runs/kaggle_guiowl15_8b/live_results.json --out-dir docs/figures --note "Real VLM: mPLUG/GUI-Owl-1.5-8B-Instruct (Kaggle T4x2)"

# 远程 GPU 服务器连通性探测（配置 .env 后使用）
python -m gui_agent.cli check-remote
```

---

## 核心特性

1. **端云协同隐私代理（`privacy/`）**：`LocalPrivacyProxy` + 内存态 `PrivacyVault`（ASCII 边界正则支持中文内嵌占位符回环还原）+ `#4A` `ChineseContextualPIIDetector` + `RapidOCR` / `UIA` IoU 几何融合去重。
2. **混合控制与执行后校验（`perception/`, `action/`, `grounding/`, `workflow/`）**：UIA/DOM 优先 → 视觉定位兜底 → 状态 diff 校验与弹窗检测；支持 `openai_compat`（`vLLM`）与 `omniparser_http` 热插拔。
3. **无明文工作流蒸馏与三级回放（`workflow/distiller.py`, `workflow/replay.py`）**：单次演示自动参数化敏感槽位为 `{{email_1}}` / `{{person_name_1}}`，YAML 零明文可安全共享。
4. **安全护栏与零依赖 4 标签页控制台（`safety/`, `server/audit_app.py`）**：截屏前敏感窗口黑名单、高危动作人工闸门、熔断器、只读脱敏 JSONL/PNG 回放、纯内存实时脱敏演练、图表/报告浏览与内嵌合成靶场。
5. **可复现多云 GPU 评测脚本（`scripts/`）**：自带 Kaggle T4×2 单文件脚本（含 `composite_cn` 与 `STRICT_EXPORT=True`）、Modal L4、Colab 4-bit Notebook 与 ModelScope 国内直连脚本。

## 文档与产物导航

| 文档 / 脚本 | 说明 |
| :--- | :--- |
| [docs/FINAL_REPORT.md](docs/FINAL_REPORT.md) | **`v1.0.0` 完整课程技术报告**（架构、96 回合真实 GPU 结果、`#4A` 消融、Edge E2E、误差与排错实录） |
| [docs/DEFENSE_SLIDES.md](docs/DEFENSE_SLIDES.md) | **12 页答辩 PPT 大纲 + 5 分钟现场 Demo 脚本 + Top 8 高频问答** |
| [docs/PIPELINE_AND_RESEARCH.md](docs/PIPELINE_AND_RESEARCH.md) | 五条核心 Pipeline、三端协同部署拓扑、创新点与社区贡献 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 模块解耦契约与实验设计矩阵 |
| [docs/RESULTS_V03.md](docs/RESULTS_V03.md) | `v0.3.0` 双模型评测历史快照 |
| [scripts/remote_server_template.md](scripts/remote_server_template.md) | 独立 GPU 服务器 `vLLM` / `OmniParser v2` 接入模板 |
| [SECURITY.md](SECURITY.md) · [CONTRIBUTING.md](CONTRIBUTING.md) | 隐私安全红线与贡献规范 |

## 安全底线与开源协议

- 严禁提交真实敏感数据、真实桌面截图、`.env`、`runs/` 或任何密钥；仓库默认锁定 `dry_run: true`、`save_raw_screenshots: false`、`allow_raw_pii_in_audit: false`。
- 本项目采用 [MIT License](LICENSE)。
