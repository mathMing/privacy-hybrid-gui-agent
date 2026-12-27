"""Action execution layer: Mock (dry-run) and Windows native (UIA-first + pyautogui fallback)."""

from gui_agent.action.base import ActionExecutor
from gui_agent.action.mock import MockActionExecutor

__all__ = ["ActionExecutor", "MockActionExecutor"]
