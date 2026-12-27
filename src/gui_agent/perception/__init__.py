"""Perception layer: screen capture and OS accessibility tree providers."""

from gui_agent.perception.base import PerceptionProvider
from gui_agent.perception.mock import MockPerceptionProvider, build_synthetic_crm_state

__all__ = ["PerceptionProvider", "MockPerceptionProvider", "build_synthetic_crm_state"]
