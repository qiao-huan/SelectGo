"""环境自检报告：`SelectGo.exe --diagnose report.json`（便于排查打包/系统问题）。"""

from __future__ import annotations

import json
import os
import platform
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import ConfigStore
from .win import uia


def build_report() -> dict[str, Any]:
    report: dict[str, Any] = {
        "app": "SelectGo",
        "version": __version__,
        "frozen": bool(getattr(sys, "frozen", False)),
        "executable": sys.executable,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "config_dir": str(ConfigStore().directory),
        "config_exists": ConfigStore().exists,
        "env": {
            "config_dir_override": bool(os.environ.get("SELECTGO_CONFIG_DIR")),
        },
    }
    try:
        import PySide6

        report["pyside6"] = PySide6.__version__
    except Exception as exc:  # pragma: no cover
        report["pyside6"] = f"unavailable: {exc}"
    try:
        import requests

        report["requests"] = requests.__version__
    except Exception as exc:  # pragma: no cover
        report["requests"] = f"unavailable: {exc}"
    uia_ok, uia_detail = uia.probe()
    report["uia"] = {"ok": uia_ok, "detail": uia_detail}
    return report


def write_report(output: str | os.PathLike[str]) -> int:
    path = Path(output)
    try:
        if path.parent and not path.parent.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(build_report(), ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    except OSError:
        return 1
