# Contributing Guide

欢迎贡献代码、隐私脱敏检测器、合成评测场景或实验结果！

## 开发环境

```bash
# 基础开发与离线测试（无需 GPU）
python -m pip install -e ".[dev]"

# 可选：Windows 原生 UIA 与真机操控
python -m pip install -e ".[windows,dev]"
```

## 提交前检查

1. 运行语法检查与全部测试：
   ```bash
   python -m compileall -q src tests scripts
   pytest
   ```
2. 跑通闭环 Smoke Test 与脱敏消融对照：
   ```bash
   python -m gui_agent.cli demo --privacy-mode placeholder
   python -m gui_agent.cli eval --modes none,blackout,placeholder
   ```
3. 检查 `git diff` / `git status`：
   - 确认没有提交 `.env`、`runs/`、真实截图、API Key 或真实 PII；
   - 新增评测场景必须 100% 使用明显虚构的数据（如 `@example.invalid`、`13800138000`）。

## 分支与提交规范

- 分支命名：`feat/<topic>`、`fix/<topic>`、`eval/<topic>`、`docs/<topic>`。
- Commit 风格：`feat:`、`fix:`、`docs:`、`test:`、`eval:`、`chore:`。
- 涉及 `privacy/` 或 `safety/` 的改动请在 PR 中补充对应单元测试与泄漏率结果。
