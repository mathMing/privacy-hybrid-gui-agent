# Privacy-Preserving Hybrid GUI Agent

[![CI](https://github.com/mathMing/privacy-hybrid-gui-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/mathMing/privacy-hybrid-gui-agent/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

面向期末 LLM-Agent 大作业的**本地隐私优先、混合控制（UIA + 视觉兜底）、单次演示蒸馏**桌面代理骨架。

当前版本可在**零 GPU、零付费 API** 的本机环境完成全部离线闭环测试；后续提供算力服务器后，仅需修改 `.env` 与 `configs/default.yaml` 即可无缝接入远程 `vLLM`（如 `UI-TARS-1.5-7B`、`Qwen2.5-VL-7B`）或 `OmniParser v2` 服务。

## 核心特性

1. **端云协同隐私代理（`LocalPrivacyProxy`）**
   - 借鉴 *PrivacyGuard*（2026）与 *Available but Invisible*（2026）思路，在发送给模型之前拦截 UIA 树与截图。
   - 支持三种对照模式：`none`（基线无脱敏）/ `blackout`（黑框遮罩）/ `placeholder`（类型保留可逆占位符，如 `PHONE#a1b2c3`）。
   - 维护内存态会话级 `PrivacyVault`：规划模型只看到脱敏界面并输出占位符动作，执行端在本地还原真实值并确保审计日志不落盘明文真值。
2. **混合控制执行（`UIA` 优先 + 视觉兜底）**
   - 先用确定性控件选择器（AutomationId / Name / ControlType）命中；若标签缺失或 UI 改版，自动回退到可插拔视觉定位后端（`openai_compat` / `omniparser_http`）。
3. **演示录制 → 混合工作流蒸馏（`workflow/`）**
   - 把人类演示事件序列蒸馏为参数化 YAML/JSON 工作流，同时保留 UIA 选择器锚点与视觉语义兜底描述。
4. **安全护栏与审计回放（`safety/`）**
   - 敏感窗口/进程黑名单（截屏前硬阻断）、高危动作人工审批闸门、步数/超时/连续失败熔断、JSONL 结构化审计日志。
5. **内置合成靶场与对照评测（`eval/`）**
   - 提供纯合成假业务后台 [`src/gui_agent/eval/sandbox_app/index.html`](src/gui_agent/eval/sandbox_app/index.html)，支持切换假 PII、干扰弹窗和“移除 ARIA 标签（强行触发视觉兜底）”。
   - 一键对比 `none` / `blackout` / `placeholder` 三种脱敏模式的 PII 泄露率、任务成功率、跨轮指代正确率与延迟开销。

## 目录结构

```text
├── configs/
│   ├── default.yaml               # 主配置（mock / hybrid、脱敏模式、远程端点）
│   └── denylist.yaml              # 敏感窗口黑名单与高危动作规则
├── docs/
│   ├── ARCHITECTURE.md            # 架构设计、实验矩阵与开题说明
│   └── PIPELINE_AND_RESEARCH.md   # 全链路 Pipeline、三端部署拓扑、创新点与社区贡献
├── scripts/
│   ├── check_env.py               # 本机/服务器依赖、DPI 与 GPU 探测
│   └── remote_server_template.md  # 后续接入 GPU 服务器的 vLLM / OmniParser 启动清单
├── src/gui_agent/
│   ├── config.py                  # 配置加载与环境变量覆盖
│   ├── schemas.py                 # 统一数据契约
│   ├── privacy/                   # 检测器、Vault 映射表、隐私脱敏代理
│   ├── safety/                    # 窗口黑名单、审批闸门、熔断器、审计日志
│   ├── perception/                # Mock / Windows(mss + UIA) 感知层
│   ├── action/                    # Mock / Windows(UIA + pyautogui) 执行层
│   ├── grounding/                 # Mock / OpenAI-compatible 远程 VLM & OmniParser 客户端
│   ├── workflow/                  # 录制、蒸馏、Agent 主闭环
│   ├── eval/                      # 指标、微基准评测器、合成 HTML 靶场
│   └── cli.py                     # 命令行入口
└── tests/                         # 全链路单元测试
```

## 文档导航

- [真实 2026 双模型实测报告与 #4A 消融（v0.3.0）](docs/RESULTS_V03.md)
- [全链路 Pipeline、三端拓扑、创新点与社区贡献](docs/PIPELINE_AND_RESEARCH.md)
- [系统架构与实验设计](docs/ARCHITECTURE.md)
- [GPU 服务器接入模板](scripts/remote_server_template.md)

## 快速开始（本机零 GPU 跑通骨架）

```powershell
# 1. 环境自检
python scripts/check_env.py

# 2. 运行全部单元测试（无需 pip install 额外重依赖）
pytest

# 3. 跑一次离线端到端闭环 Demo（含脱敏截图输出与审计日志）
$env:PYTHONPATH="src"
python -m gui_agent.cli demo --privacy-mode placeholder

# 4. 跑三种脱敏策略（none / blackout / placeholder）的微基准对照实验
python -m gui_agent.cli eval --modes none,blackout,placeholder
python -m gui_agent.cli eval --suite benchmark30 --output-dir runs/benchmark30
python -m gui_agent.cli eval --suite benchmark30 --detector composite_cn --modes placeholder --output-dir runs/benchmark30_cn

# 5. 启动只读审计回放与消融对比看板（内置零依赖 HTTP 服务，无需额外装包）
python -m gui_agent.cli serve-audit --dir runs --port 8765

# 6. 跑带占位符保真度（placeholder fidelity）与 failure_cases.jsonl 导出的评测（服务器连上后去掉 --mock）
python -m gui_agent.cli eval-live --mock --limit 6 --output-dir runs/live_eval_mock

# 7. 检查后续远程 GPU 服务器的连通性（配置 .env 后使用）
python -m gui_agent.cli check-remote
```

> 也可以直接用浏览器打开 `src/gui_agent/eval/sandbox_app/index.html` 体验合成靶场（所有姓名、手机、邮箱、身份证号、API Key 均为明显虚构的测试数据）。

## 后续接入 Windows 原生控制与 GPU 服务器

1. **开启本机 Windows 真实操控（按需安装）**：
   ```powershell
   pip install -e ".[windows,browser,dev]"
   ```
2. **接入远程 GPU 服务器**：
   按照 [`scripts/remote_server_template.md`](scripts/remote_server_template.md) 在服务器上启动 `vLLM`（OpenAI-compatible）或 `OmniParser v2`，然后复制 `.env.example` 为 `.env`，填入 `VLM_BASE_URL` 和 `VLM_MODEL`，并执行 `python -m gui_agent.cli check-remote` 验证连通性。
3. **默认保持 `dry_run: true` 联调**：确认审计日志里的脱敏截图、占位符映射和拟执行动作完全正确后，再切到 `dry_run: false` 做真实鼠标键盘演示。

## 安全、贡献与开源协议

- 隐私与安全准则见 [SECURITY.md](SECURITY.md)（严禁提交真实敏感信息或真实截图）
- 开发与提交规范见 [CONTRIBUTING.md](CONTRIBUTING.md)
- 本项目采用 [MIT License](LICENSE)
