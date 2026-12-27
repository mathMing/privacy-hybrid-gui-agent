# Security & Privacy Policy

本项目是一个以 **本地隐私优先（Local-First Privacy）** 为目标的 GUI / Computer-Use Agent 研究与课程工程项目。

## 隐私红线（请务必遵守）

1. **严禁提交真实敏感数据**：任何 PR、Issue、测试样例、截图和审计日志中不得包含真实姓名、手机号、邮箱、身份证号、银行卡号、API Key、病历、聊天记录或服务器密码。
2. **仅使用合成靶场评测**：请使用 [`src/gui_agent/eval/sandbox_app/index.html`](src/gui_agent/eval/sandbox_app/index.html) 或其他 100% 虚构的数据进行演示和基准测试。
3. **默认安全开关**：仓库默认保持 `dry_run: true`、`save_raw_screenshots: false`、`allow_raw_pii_in_audit: false`。未经验证请勿关闭。
4. **私有推理链路**：连接远端 GPU 服务器时，建议通过 SSH 端口转发访问 `127.0.0.1`，避免将无鉴权的推理端口暴露到公网。

## 安全漏洞反馈

如果你发现以下问题，请**不要**在公开 Issue 中附带真实凭证或可利用的敏感截图：
- `LocalPrivacyProxy` 脱敏绕过或 `PrivacyVault` 明文泄露到规划器 / 审计日志；
- `SafetyGuard` 窗口/进程黑名单或高危动作审批绕过；
- 远程 VLM / OmniParser 通信或依赖安全缺陷。

请通过 GitHub Security Advisories（私密报告）或仓库维护者联系方式提交复现步骤（仅使用虚构测试值）。
