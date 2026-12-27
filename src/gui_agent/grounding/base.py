"""Abstract interfaces for step planning (VLM) and visual grounding fallback (UI-TARS / OmniParser)."""

from __future__ import annotations

from abc import ABC, abstractmethod

from gui_agent.schemas import Action, SanitizedScreenState, VisualCandidate


class Planner(ABC):
    @abstractmethod
    def plan(
        self,
        goal: str,
        state: SanitizedScreenState,
        history_summary: list[str],
    ) -> Action:
        raise NotImplementedError


class VisualGrounder(ABC):
    @abstractmethod
    def locate(
        self,
        description: str,
        state: SanitizedScreenState,
    ) -> VisualCandidate | None:
        raise NotImplementedError
