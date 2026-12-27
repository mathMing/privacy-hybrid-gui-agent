# 后续 GPU 服务器接入与启动清单

本机骨架通过标准的 **OpenAI-compatible HTTP API** 与远端推理服务解耦。服务器到位后，无需改动核心逻辑，只需完成以下步骤。

## 1. 推荐模型与显存参考

| 模型 | 精度 | 估算显存 | 适用定位 |
| :--- | :--- | :--- | :--- |
| `ByteDance-Seed/UI-TARS-1.5-7B` | BF16 | ~24 GB | RTX 3090 / 4090 / A10G / L4 |
| `ByteDance-Seed/UI-TARS-1.5-7B` | FP8 | ~14 GB | RTX 4070 Ti S / 4080 / 4080 S (16GB) |
| `ByteDance-Seed/UI-TARS-1.5-7B` | INT4 / GGUF | ~9–12 GB | 12GB 消费级显卡 / 笔记本 |
| `Qwen/Qwen2.5-VL-7B-Instruct` | BF16 / FP8 | ~16–24 GB | 通用规划器（可搭配 OmniParser v2 做定位） |
| `OmniParser v2` (YOLOv9 + Florence-2) | FP16 | ~4–6 GB | 轻量图标检测 + 语义说明（约 0.6–0.8s/帧） |

> 隐私提示：如果是**自建校内/个人私有 GPU 服务器**，建议走 SSH 端口转发（不要裸露无鉴权 8000 端口到公网），保证截图流量只在加密隧道内传输。

## 2. 服务器端启动 vLLM 示例

```bash
# 示例 A：UI-TARS-1.5-7B（原生 GUI 规划与坐标定位）
vllm serve ByteDance-Seed/UI-TARS-1.5-7B \
  --host 127.0.0.1 \
  --port 8000 \
  --dtype bfloat16 \
  --max-model-len 8192 \
  --limit-mm-per-prompt image=2

# 示例 B：Qwen2.5-VL-7B-Instruct（通用多模态规划）
vllm serve Qwen/Qwen2.5-VL-7B-Instruct \
  --host 127.0.0.1 \
  --port 8000 \
  --dtype bfloat16 \
  --max-model-len 8192
```

## 3. 本机建立 SSH 加密隧道（推荐）

```powershell
ssh -N -L 8000:127.0.0.1:8000 <user>@<server_host>
```

（若同时在服务器部署 OmniParser HTTP 服务于 8001 端口，再加 `-L 8001:127.0.0.1:8001`。）

## 4. 本机切换配置并自检

1. 复制 `.env.example` 为 `.env`，修改：
   ```env
   GUI_AGENT_MODE=hybrid
   GUI_AGENT_DRY_RUN=true
   VLM_BASE_URL=http://127.0.0.1:8000/v1
   VLM_MODEL=ByteDance-Seed/UI-TARS-1.5-7B
   # 可选：
   # OMNIPARSER_URL=http://127.0.0.1:8001/parse
   ```
2. 测试连通性：
   ```powershell
   $env:PYTHONPATH="src"
   python -m gui_agent.cli check-remote
   ```
3. 先在 `GUI_AGENT_DRY_RUN=true` 下跑通合成靶场与日志检查，确认无明文 PII 泄露和坐标偏移，再关闭 `dry_run` 做真实演示。

## 5. 可选：OmniParser v2 预期 HTTP 契约

本骨架中的 `OmniParserHTTPGrounder` 期望 POST 到 `OMNIPARSER_URL` 的 JSON 请求体为：
```json
{
  "image_base64": "<PNG base64>",
  "box_threshold": 0.05,
  "iou_threshold": 0.1
}
```
期望返回体兼容两种格式：
```json
{
  "elements": [
    {
      "id": "v0",
      "label": "Submit Order",
      "bbox": [412, 530, 560, 572],
      "confidence": 0.94,
      "interactivity": true
    }
  ]
}
```
（或 `parsed_content_list` 字段，客户端已做规范化适配。）
