#!/usr/bin/env python3
"""Lumen entry point. `python run.py`"""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _report_startup_failure(message: str) -> None:
    """Leave a log and surface a native dialog even under pythonw / windowed exe."""
    try:
        log_dir = Path(os.environ.get("APPDATA", str(Path.home()))) / "Lumen"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "startup_error.log").write_text(message, encoding="utf-8")
    except Exception:
        pass
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None,
            "Lumen could not start.\n\n" + message[-1200:],
            "Lumen",
            0x10,
        )
    except Exception:
        pass


def main() -> int:
    if "--apply-update" in sys.argv:  # a freshly downloaded copy replacing the installed one
        from lumen.update_apply import main as apply_update

        return apply_update(sys.argv)
    try:
        from lumen.app import main as app_main

        return app_main()
    except SystemExit:
        raise
    except BaseException:
        tb = traceback.format_exc()
        _report_startup_failure(tb)
        sys.stderr.write(tb)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
