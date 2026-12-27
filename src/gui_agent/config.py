"""Configuration loader supporting YAML configs and .env / env var overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


def _parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def load_dotenv(path: str | Path = ".env") -> None:
    """Minimal .env loader without extra dependencies (does not overwrite existing env vars)."""
    env_path = Path(path)
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


@dataclass
class PrivacyConfig:
    mode: str = "placeholder"  # none | blackout | placeholder
    detector: str = "regex"  # regex | composite
    redact_screenshots: bool = True
    redact_ui_tree: bool = True
    placeholder_style: str = "typed_hash"
    min_confidence: float = 0.6


@dataclass
class PerceptionConfig:
    backend: str = "mock"  # mock | windows
    include_offscreen: bool = False
    max_ui_elements: int = 250
    enable_dpi_awareness: bool = True


@dataclass
class ActionConfig:
    backend: str = "mock"  # mock | windows
    uia_first: bool = True
    fallback_to_visual: bool = True
    post_action_wait_sec: float = 0.35
    enable_failsafe: bool = True


@dataclass
class PlannerConfig:
    backend: str = "mock"  # mock | openai_compat
    base_url: str = "http://127.0.0.1:8000/v1"
    api_key_env: str = "VLM_API_KEY"
    model: str = "mock-planner"
    temperature: float = 0.0
    max_tokens: int = 512
    timeout_sec: float = 30.0
    max_retries: int = 2

    def resolve_api_key(self) -> str:
        return os.environ.get(self.api_key_env, "EMPTY")


@dataclass
class GrounderConfig:
    backend: str = "mock"  # mock | openai_compat | omniparser_http
    endpoint: str = ""
    api_key_env: str = "GROUNDER_API_KEY"
    model: str = ""
    timeout_sec: float = 15.0

    def resolve_api_key(self) -> str:
        return os.environ.get(self.api_key_env, "EMPTY")


@dataclass
class SafetyConfig:
    max_steps: int = 20
    max_runtime_sec: float = 120.0
    max_consecutive_failures: int = 3
    require_human_approval_for_risk: str = "high"  # never | high | medium
    allow_raw_pii_in_audit: bool = False
    denylist_path: str = "configs/denylist.yaml"


@dataclass
class AuditConfig:
    output_dir: str = "runs"
    save_sanitized_screenshots: bool = True
    save_raw_screenshots: bool = False


@dataclass
class AgentConfig:
    mode: str = "mock"  # mock | hybrid
    dry_run: bool = True
    privacy: PrivacyConfig = field(default_factory=PrivacyConfig)
    perception: PerceptionConfig = field(default_factory=PerceptionConfig)
    action: ActionConfig = field(default_factory=ActionConfig)
    planner: PlannerConfig = field(default_factory=PlannerConfig)
    grounder: GrounderConfig = field(default_factory=GrounderConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    audit: AuditConfig = field(default_factory=AuditConfig)


@dataclass
class DenylistConfig:
    blocked_window_keywords: list[str] = field(default_factory=list)
    blocked_processes: list[str] = field(default_factory=list)
    high_risk_keywords: list[str] = field(default_factory=list)
    medium_risk_keywords: list[str] = field(default_factory=list)


def load_denylist(path: str | Path) -> DenylistConfig:
    p = Path(path)
    if not p.is_file():
        return DenylistConfig()
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return DenylistConfig(
        blocked_window_keywords=[str(x) for x in data.get("blocked_window_keywords", [])],
        blocked_processes=[str(x).lower() for x in data.get("blocked_processes", [])],
        high_risk_keywords=[str(x) for x in data.get("high_risk_keywords", [])],
        medium_risk_keywords=[str(x) for x in data.get("medium_risk_keywords", [])],
    )


def _merge_dc(cls: type[Any], raw: dict[str, Any] | None) -> Any:
    if not raw:
        return cls()
    allowed = {f for f in cls.__dataclass_fields__}
    return cls(**{k: v for k, v in raw.items() if k in allowed})


def load_config(path: str | Path = "configs/default.yaml", load_env: bool = True) -> AgentConfig:
    """Load YAML configuration and apply environment variable overrides."""
    if load_env:
        load_dotenv()

    cfg_path = Path(path)
    raw: dict[str, Any] = {}
    if cfg_path.is_file():
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}

    cfg = AgentConfig(
        mode=str(raw.get("mode", "mock")),
        dry_run=_parse_bool(raw.get("dry_run", True), True),
        privacy=_merge_dc(PrivacyConfig, raw.get("privacy")),
        perception=_merge_dc(PerceptionConfig, raw.get("perception")),
        action=_merge_dc(ActionConfig, raw.get("action")),
        planner=_merge_dc(PlannerConfig, raw.get("planner")),
        grounder=_merge_dc(GrounderConfig, raw.get("grounder")),
        safety=_merge_dc(SafetyConfig, raw.get("safety")),
        audit=_merge_dc(AuditConfig, raw.get("audit")),
    )

    # Environment variable overrides for seamless local <-> remote server switching
    if os.environ.get("GUI_AGENT_MODE"):
        cfg.mode = os.environ["GUI_AGENT_MODE"].strip().lower()
    if "GUI_AGENT_DRY_RUN" in os.environ:
        cfg.dry_run = _parse_bool(os.environ["GUI_AGENT_DRY_RUN"], cfg.dry_run)
    if os.environ.get("PRIVACY_MODE"):
        cfg.privacy.mode = os.environ["PRIVACY_MODE"].strip().lower()
    if "AUDIT_ALLOW_RAW_PII" in os.environ:
        cfg.safety.allow_raw_pii_in_audit = _parse_bool(
            os.environ["AUDIT_ALLOW_RAW_PII"], cfg.safety.allow_raw_pii_in_audit
        )
    if os.environ.get("VLM_BASE_URL"):
        cfg.planner.base_url = os.environ["VLM_BASE_URL"].strip()
    if os.environ.get("VLM_MODEL"):
        cfg.planner.model = os.environ["VLM_MODEL"].strip()
    if os.environ.get("OMNIPARSER_URL"):
        cfg.grounder.endpoint = os.environ["OMNIPARSER_URL"].strip()
        if cfg.grounder.backend == "mock":
            cfg.grounder.backend = "omniparser_http"
    if os.environ.get("OMNIPARSER_TIMEOUT_SEC"):
        cfg.grounder.timeout_sec = float(os.environ["OMNIPARSER_TIMEOUT_SEC"])
    if os.environ.get("GROUNDER_BASE_URL") and not cfg.grounder.endpoint:
        cfg.grounder.endpoint = os.environ["GROUNDER_BASE_URL"].strip()
        cfg.grounder.backend = "openai_compat"
    if os.environ.get("GROUNDER_MODEL"):
        cfg.grounder.model = os.environ["GROUNDER_MODEL"].strip()

    # Convenience preset when user sets GUI_AGENT_MODE=hybrid without editing every backend line
    if cfg.mode == "hybrid":
        if cfg.perception.backend == "mock":
            cfg.perception.backend = "windows"
        if cfg.action.backend == "mock":
            cfg.action.backend = "windows"
        if cfg.planner.backend == "mock":
            cfg.planner.backend = "openai_compat"

    return cfg
