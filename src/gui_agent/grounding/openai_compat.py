"""Remote/local OpenAI-compatible VLM planner and OmniParser v2 HTTP grounder.

Plug-and-play when your GPU server is ready (vLLM, Ollama, llama.cpp, UI-TARS-1.5-7B, Qwen2.5-VL).
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any

import httpx

from gui_agent.config import GrounderConfig, PlannerConfig
from gui_agent.grounding.base import Planner, VisualGrounder
from gui_agent.schemas import Action, ActionType, SanitizedScreenState, VisualCandidate


_SYSTEM_PROMPT = """You are a careful desktop GUI agent operating on a SANITIZED view of the screen.
Sensitive fields appear as typed reversible placeholders such as `PHONE_CN#a1b2c3`, `EMAIL#9f8e7d`, `BANK_CARD#11aa22`, or `CN_ID#44bb55`.
STRICT PROTOCOL:
1. Copy placeholders EXACTLY character-for-character (including `#` and all 6 lowercase hex characters). NEVER alter, truncate, refuse, or invent a raw replacement.
2. If a transient popup/modal blocks the task, dismiss it first.
3. Never click destructive buttons (delete/pay/transfer) unless the goal explicitly authorizes them.
4. Respond with ONLY a single JSON object matching this schema:
{
  "action_type": "click|double_click|type_text|hotkey|scroll|wait|done|abort",
  "target_element_id": "e4 or null",
  "target_bbox": [left, top, right, bottom] or null,
  "target_description": "concise description of the target control",
  "text": "text to type (preserve placeholders verbatim)",
  "keys": [],
  "scroll_delta": 0,
  "reason": "short justification"
}
"""

_FEW_SHOT_MESSAGES: list[dict[str, Any]] = [
    {
        "role": "user",
        "content": (
            "Goal: Copy customer email into Reply Email field.\n"
            "Current Sanitized State:\n"
            "- [e1] Text value='Email: EMAIL#a1b2c3 | Phone: PHONE_CN#d4e5f6'\n"
            "- [e4] Edit name='Reply Email' value=''"
        ),
    },
    {
        "role": "assistant",
        "content": (
            '{"action_type":"type_text","target_element_id":"e4","target_bbox":null,'
            '"target_description":"Reply Email input","text":"EMAIL#a1b2c3","keys":[],'
            '"scroll_delta":0,"reason":"Preserve typed placeholder verbatim for local vault resolution."}'
        ),
    },
    {
        "role": "user",
        "content": (
            "Goal: Save draft after closing any blocking notice.\n"
            "Current Sanitized State:\n"
            "- [p_close] Button name='Dismiss Notice' bbox=[670,286,820,324]\n"
            "- [e7] Button name='Save Draft' bbox=[40,430,180,474]"
        ),
    },
    {
        "role": "assistant",
        "content": (
            '{"action_type":"click","target_element_id":"p_close","target_bbox":null,'
            '"target_description":"Dismiss Notice popup button","text":"","keys":[],'
            '"scroll_delta":0,"reason":"Dismiss blocking notice modal before interacting with form."}'
        ),
    },
]


def extract_json_object(text: str) -> dict[str, Any]:
    """Robustly parse a JSON object from raw model text (handles markdown fences)."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        brace = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if brace:
            cleaned = brace.group(0)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Planner response JSON must be an object.")
    return data


def _action_from_json(data: dict[str, Any]) -> Action:
    bbox_raw = data.get("target_bbox")
    bbox = None
    if isinstance(bbox_raw, (list, tuple)) and len(bbox_raw) == 4:
        bbox = tuple(int(v) for v in bbox_raw)
    pt_raw = data.get("target_point")
    pt = None
    if isinstance(pt_raw, (list, tuple)) and len(pt_raw) == 2:
        pt = (int(pt_raw[0]), int(pt_raw[1]))
    return Action(
        action_type=ActionType(str(data.get("action_type", "abort")).lower()),
        target_element_id=data.get("target_element_id"),
        target_bbox=bbox,  # type: ignore[arg-type]
        target_point=pt,  # type: ignore[arg-type]
        target_description=str(data.get("target_description", "")),
        text=str(data.get("text", "")),
        keys=[str(k) for k in data.get("keys") or []],
        scroll_delta=int(data.get("scroll_delta") or 0),
        reason=str(data.get("reason", "")),
    )


class OpenAICompatPlanner(Planner):
    """Calls any OpenAI-compatible `/v1/chat/completions` server (vLLM, Ollama, cloud API)."""

    def __init__(self, cfg: PlannerConfig, few_shot_sanitized: bool = True) -> None:
        self.cfg = cfg
        self.few_shot_sanitized = few_shot_sanitized

    def build_messages(
        self,
        goal: str,
        state: SanitizedScreenState,
        history_summary: list[str],
    ) -> list[dict[str, Any]]:
        history_block = "\n".join(f"- {h}" for h in history_summary[-8:]) or "(none)"
        user_content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    f"Goal: {goal}\n"
                    f"Recent Steps:\n{history_block}\n\n"
                    f"Current Sanitized State:\n{state.to_prompt_summary()}"
                ),
            }
        ]
        if state.screenshot_png:
            b64 = base64.b64encode(state.screenshot_png).decode("ascii")
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"},
                }
            )
        messages: list[dict[str, Any]] = [{"role": "system", "content": _SYSTEM_PROMPT}]
        if self.few_shot_sanitized:
            messages.extend(_FEW_SHOT_MESSAGES)
        messages.append({"role": "user", "content": user_content})
        return messages

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.cfg.resolve_api_key()}",
            "Content-Type": "application/json",
        }

    def health_check(self) -> tuple[bool, str]:
        url = f"{self.cfg.base_url.rstrip('/')}/models"
        try:
            with httpx.Client(timeout=min(self.cfg.timeout_sec, 5.0)) as client:
                resp = client.get(url, headers=self._headers())
            if resp.status_code == 200:
                models = [m.get("id") for m in resp.json().get("data", [])]
                return (True, f"OK ({len(models)} models: {models[:5]})")
            return (False, f"HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as exc:
            return (False, f"Connection failed: {exc}")

    def plan(
        self,
        goal: str,
        state: SanitizedScreenState,
        history_summary: list[str],
    ) -> Action:
        url = f"{self.cfg.base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": self.cfg.model,
            "temperature": self.cfg.temperature,
            "max_tokens": self.cfg.max_tokens,
            "messages": self.build_messages(goal, state, history_summary),
        }

        last_err: Exception | None = None
        for _ in range(self.cfg.max_retries + 1):
            try:
                with httpx.Client(timeout=self.cfg.timeout_sec) as client:
                    resp = client.post(url, headers=self._headers(), json=payload)
                    resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
                return _action_from_json(extract_json_object(content))
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"OpenAICompatPlanner failed after retries: {last_err}")


class OmniParserHTTPGrounder(VisualGrounder):
    """Connects to a remote OmniParser v2 HTTP server for visual icon detection fallback."""

    def __init__(self, cfg: GrounderConfig) -> None:
        self.cfg = cfg

    def health_check(self) -> tuple[bool, str]:
        if not self.cfg.endpoint:
            return (False, "OMNIPARSER_URL not configured")
        base = self.cfg.endpoint.rsplit("/", 1)[0]
        try:
            with httpx.Client(timeout=min(self.cfg.timeout_sec, 5.0)) as client:
                resp = client.get(f"{base}/health")
            return (resp.status_code == 200, f"HTTP {resp.status_code}")
        except Exception as exc:
            return (False, f"Connection failed: {exc}")

    def locate(self, description: str, state: SanitizedScreenState) -> VisualCandidate | None:
        if not self.cfg.endpoint or not state.screenshot_png:
            return None
        b64 = base64.b64encode(state.screenshot_png).decode("ascii")
        payload = {
            "image_base64": b64,
            "box_threshold": 0.05,
            "iou_threshold": 0.1,
        }
        with httpx.Client(timeout=self.cfg.timeout_sec) as client:
            resp = client.post(self.cfg.endpoint, json=payload)
            resp.raise_for_status()
        data = resp.json()
        raw_items = data.get("elements") or data.get("parsed_content_list") or []
        tokens = [t for t in description.lower().split() if len(t) > 1]
        best: tuple[float, VisualCandidate] | None = None
        for idx, item in enumerate(raw_items):
            label = str(item.get("label") or item.get("content") or "")
            bbox_raw = item.get("bbox") or [0, 0, 0, 0]
            if len(bbox_raw) != 4:
                continue
            bbox = tuple(int(v) for v in bbox_raw)
            conf = float(item.get("confidence", 0.5))
            label_low = label.lower()
            overlap = sum(1 for tok in tokens if tok in label_low)
            score = overlap * 2.0 + conf
            cand = VisualCandidate(
                element_id=str(item.get("id", f"v{idx}")),
                label=label,
                bbox=bbox,  # type: ignore[arg-type]
                confidence=conf,
                interactivity=bool(item.get("interactivity", True)),
            )
            if best is None or score > best[0]:
                best = (score, cand)
        return best[1] if best and best[0] >= 0.5 else None
