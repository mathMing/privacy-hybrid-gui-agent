"""Human demonstration recorder (supports programmatic recording and optional pynput live capture)."""

from __future__ import annotations

import time
from typing import Callable

from gui_agent.schemas import DemoEvent, UIElement


class DemoRecorder:
    """Collects raw demonstration events to be distilled into a hybrid WorkflowSpec."""

    def __init__(self) -> None:
        self.events: list[DemoEvent] = []

    def add_event(self, event: DemoEvent) -> None:
        self.events.append(event)

    def clear(self) -> None:
        self.events.clear()

    def record_live_clicks(
        self,
        snapshot_fn: Callable[[tuple[int, int]], tuple[str, str, UIElement | None]],
        stop_key: str = "esc",
    ) -> list[DemoEvent]:
        """Optional Windows live listener using pynput (requires `pip install -e ".[windows]"`)."""
        try:
            from pynput import keyboard, mouse  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "Live demonstration recording requires pynput. Install with: "
                "pip install -e '.[windows]'"
            ) from exc

        stop_flag = {"done": False}

        def on_click(x: int, y: int, button, pressed: bool) -> None:
            if not pressed:
                return
            win_title, proc_name, el = snapshot_fn((int(x), int(y)))
            self.events.append(
                DemoEvent(
                    timestamp=time.time(),
                    event_type="click",
                    window_title=win_title,
                    process_name=proc_name,
                    point=(int(x), int(y)),
                    element_snapshot=el,
                )
            )

        def on_press(key) -> bool | None:
            if getattr(key, "name", "").lower() == stop_key.lower():
                stop_flag["done"] = True
                return False
            return None

        mouse_listener = mouse.Listener(on_click=on_click)
        kb_listener = keyboard.Listener(on_press=on_press)
        mouse_listener.start()
        kb_listener.start()
        try:
            while not stop_flag["done"]:
                time.sleep(0.1)
        finally:
            mouse_listener.stop()
            kb_listener.stop()
        return list(self.events)
