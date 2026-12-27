"""Abstract interface for capturing active window title, UI tree, and screenshots."""

from __future__ import annotations

from abc import ABC, abstractmethod

from gui_agent.schemas import ScreenState


class PerceptionProvider(ABC):
    @abstractmethod
    def get_active_window_meta(self) -> tuple[str, str]:
        """Return (window_title, process_name) BEFORE taking screenshots so denylists can hard-block."""
        raise NotImplementedError

    @abstractmethod
    def capture(self) -> ScreenState:
        """Capture current screenshot PNG bytes and accessibility UI elements."""
        raise NotImplementedError
