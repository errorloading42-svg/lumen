"""Windows login autostart for Lumen (HKCU Run, launched hidden to tray)."""
from __future__ import annotations

import sys
from pathlib import Path

from lumen.update_apply import program_file

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Lumen"


def run_command() -> str:
    """Command Windows should run at login: packaged exe or pythonw + run.py."""
    if getattr(sys, "frozen", False):
        return f'"{program_file()}" --hidden'
    root = Path(__file__).resolve().parents[1]
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    return f'"{exe}" "{root / "run.py"}" --hidden'


def apply_run_at_login(enabled: bool) -> bool:
    """Create or remove the per-user Run entry. Returns True on success."""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, run_command())
            else:
                try:
                    winreg.DeleteValue(key, RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False
