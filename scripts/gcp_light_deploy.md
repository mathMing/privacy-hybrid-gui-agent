# 共用无卡 GCP CPU 服务器轻量部署指南（零侵入）

由于当前 GCP 服务器 **无 GPU 且有其他业务正在运行**，请严格遵守以下约束：
- **绝不**在其上安装 PyTorch、vLLM、Transformers、OmniParser 或拉取大模型权重；
- **绝不**上传本机 `PrivacyVault` 映射表、`.env` 或任何未脱敏真实截图；
- **仅**可选地用极低开销（`< 100 MB` 内存）托管**只读脱敏审计看板**或**纯静态合成靶场 HTML**。

## 1. 先检查空闲资源与端口（不修改任何服务）

```bash
free -h
nproc
df -h ~
ss -tlnp | head -n 30
```

## 2. 独立目录轻量安装（不污染系统 Python 与现有业务）

```bash
mkdir -p ~/privacy-gui-audit && cd ~/privacy-gui-audit
git clone https://github.com/mathMing/privacy-hybrid-gui-agent.git repo
cd repo
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
# 仅装核心轻量包（PyYAML + Pillow + httpx，不装 PyTorch / FastAPI）
.venv/bin/pip install -e .
```

## 3. 生成离线脱敏演示数据并仅监听回环地址 `127.0.0.1`

```bash
.venv/bin/python -m gui_agent.cli eval --suite benchmark30 --output-dir runs/benchmark30 --save-screenshots
# 绑定 127.0.0.1，不暴露公网无鉴权端口
nice -n 10 .venv/bin/python -m gui_agent.cli serve-audit --dir runs --host 127.0.0.1 --port 18765
```

（若要长期运行且限制资源，可用 `systemd-run --user -p MemoryMax=256M -p CPUQuota=25% ...` 启动，避免影响服务器上其他服务。）

## 4. 从本机 Windows 通过 SSH 隧道安全浏览看板

```powershell
ssh -N -L 18765:127.0.0.1:18765 <user>@<gcp_host>
```
然后在本机浏览器打开：`http://127.0.0.1:18765`。

## 5. 仅同步脱敏实验产物（可选）

后续在 GPU 服务器跑完实验后，如只想在 GCP 看板归档展示，**只同步脱敏 JSON/CSV/MD 与脱敏 PNG**：
```bash
rsync -avz --include='*/' --include='audit.jsonl' --include='summary.json' \
  --include='*_sanitized.png' --include='ablation_*' --include='live_*' \
  --exclude='*' runs/ <user>@<gcp_host>:~/privacy-gui-audit/repo/runs/
```
