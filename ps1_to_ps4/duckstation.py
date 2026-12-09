"""Test a (patched) game on the PC in DuckStation before sending it to the PS4."""
from __future__ import annotations

import glob
import os
import subprocess

SEARCH = [
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "DuckStation", "duckstation-qt*.exe"),
    os.path.join(os.environ.get("ProgramFiles", ""), "DuckStation", "duckstation-qt*.exe"),
    os.path.join(os.path.expanduser("~"), "Desktop", "*", "duckstation-qt*.exe"),
]


def find_exe() -> str | None:
    for pat in SEARCH:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[0]
    return None


def launch(game_path: str, exe: str | None = None) -> subprocess.Popen:
    exe = exe or find_exe()
    if not exe:
        raise FileNotFoundError("DuckStation not found. Set its path in the app.")
    return subprocess.Popen([exe, game_path], cwd=os.path.dirname(exe))
