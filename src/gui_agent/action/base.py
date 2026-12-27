"""Abstract interface for executing GUI actions."""

from __future__ import annotations

from abc import ABC, abstractmethod

from gui_agent.schemas import Action, ExecutionResult, UIElement


class ActionExecutor(ABC):
    @abstractmethod
    def execute(self, action: Action, target_element: UIElement | None = None) -> ExecutionResult:
        raise NotImplementedError
