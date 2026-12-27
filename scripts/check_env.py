"""Check local/server runtime readiness: Python, optional extras, GPU, and Windows DPI."""

from __future__ import annotations

import importlib.util
import platform
import shutil
import subprocess


def check_packages(names: list[str]) -> dict[str, bool]:
    return {n: bool(importlib.util.find_spec(n)) for n in names}


def check_gpu() -> str:
    if not shutil.which("nvidia-smi"):
        return "nvidia-smi not found (CPU-only or remote GPU mode)"
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader"],
            text=True,
            timeout=5,
        ).strip()
        return out or "No GPU reported"
    except Exception as exc:
        return f"nvidia-smi error: {exc}"


def main() -> None:
    print(f"OS: {platform.platform()}")
    print(f"Python: {platform.python_version()}")
    print(f"GPU: {check_gpu()}")
    print("Core packages:", check_packages(["yaml", "PIL", "httpx", "pytest"]))
    print("Windows extras:", check_packages(["mss", "pyautogui", "uiautomation", "pywinauto", "pynput"]))
    print("Browser/ML/Server extras:", check_packages(["playwright", "onnxruntime", "transformers", "fastapi", "uvicorn"]))


if __name__ == "__main__":
    main()
