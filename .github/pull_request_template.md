## 变更摘要

简要说明这次 PR 解决了什么问题、改动了哪些模块。

## 关联 Issue

Closes #

## 变更类型

- [ ] `feat` 新功能 / 新检测器 / 新后端适配器
- [ ] `fix` Bug 修复
- [ ] `eval` 合成场景 / 评测指标 / 实验脚本
- [ ] `docs` 文档更新
- [ ] `chore` 工程配置 / CI / 依赖更新

## 提交前检查清单

- [ ] `python -m pytest` 全部通过
- [ ] `python -m gui_agent.cli demo --privacy-mode placeholder --mock` 正常完成且 `leaked_to_planner == []`
- [ ] **不含任何真实 PII、密钥、`.env` 或真机敏感截图**（所有样例均为合成虚构数据）
- [ ] 若改动 `privacy/` 或 `safety/`，已补充对应单测与对照指标
