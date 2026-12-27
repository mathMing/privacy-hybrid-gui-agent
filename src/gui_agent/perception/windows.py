"""Windows native perception provider (mss + DPI awareness + uiautomation).

Requires optional extras: `pip install -e ".[windows]"`
"""

from __future__ import annotations

import ctypes
import io
import platform
import time

from gui_agent.perception.base import PerceptionProvider
from gui_agent.schemas import ScreenState, UIElement


def enable_dpi_awareness() -> None:
    """Prevent coordinate drift on Windows displays with 125% / 150% scaling."""
    if platform.system() != "Windows":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-monitor DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class WindowsPerceptionProvider(PerceptionProvider):
    """Captures active foreground window UIA tree and desktop screenshot."""

    def __init__(
        self,
        max_ui_elements: int = 250,
        include_offscreen: bool = False,
        dpi_aware: bool = True,
    ) -> None:
        self.max_ui_elements = max_ui_elements
        self.include_offscreen = include_offscreen
        if dpi_aware:
            enable_dpi_awareness()

    def _require_deps(self):
        try:
            import mss  # type: ignore
            import uiautomation as auto  # type: ignore
            from PIL import Image
        except ImportError as exc:
            raise RuntimeError(
                "Windows perception requires optional dependencies. Install with: "
                "pip install -e '.[windows]'"
            ) from exc
        return mss, auto, Image

    def get_active_window_meta(self) -> tuple[str, str]:
        _, auto, _ = self._require_deps()
        win = auto.GetForegroundControl()
        if win is None:
            return ("", "")
        title = win.Name or ""
        proc_name = ""
        try:
            import os

            pid = win.ProcessId
            if pid:
                # Best-effort lookup without requiring psutil
                proc_name = str(pid)
                h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
                if h:
                    try:
                        buf = ctypes.create_unicode_buffer(260)
                        size = ctypes.c_ulong(260)
                        if ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                            proc_name = os.path.basename(buf.value).lower()
                    finally:
                        ctypes.windll.kernel32.CloseHandle(h)
        except Exception:
            pass
        return (title, proc_name)

    def capture(self) -> ScreenState:
        mss, auto, Image = self._require_deps()
        win = auto.GetForegroundControl()
        title, proc_name = self.get_active_window_meta()

        with mss.mss() as sct:
            mon = sct.monitors[1]
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.rgb)
            width, height = img.size
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            png_bytes = buf.getvalue()

        elements: list[UIElement] = []
        if win is not None:
            self._collect_elements(win, elements, auto)

        return ScreenState(
            window_title=title,
            process_name=proc_name,
            width=width,
            height=height,
            elements=elements,
            screenshot_png=png_bytes,
            timestamp=time.time(),
            metadata={"backend": "windows"},
        )

    def _collect_elements(self, root, out: list[UIElement], auto) -> None:
        stack = [root]
        idx = 0
        while stack and len(out) < self.max_ui_elements:
            node = stack.pop(0)
            try:
                rect = node.BoundingRectangle
                is_off = bool(node.IsOffscreen)
                if rect and (self.include_offscreen or not is_off):
                    w = rect.right - rect.left
                    h = rect.bottom - rect.top
                    if w > 2 and h > 2:
                        val = ""
                        try:
                            vp = node.GetValuePattern()
                            if vp:
                                val = vp.Value or ""
                        except Exception:
                            pass
                        is_pwd = False
                        try:
                            is_pwd = bool(node.IsPassword)
                        except Exception:
                            pass
                        idx += 1
                        out.append(
                            UIElement(
                                element_id=f"u{idx}",
                                control_type=node.ControlTypeName.replace("Control", ""),
                                name=node.Name or "",
                                automation_id=node.AutomationId or "",
                                value=val,
                                bbox=(rect.left, rect.top, rect.right, rect.bottom),
                                enabled=bool(node.IsEnabled),
                                is_password=is_pwd,
                            )
                        )
                for child in node.GetChildren():
                    stack.append(child)
            except Exception:
                continue
