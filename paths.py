"""Где лежат файлы Бины — и при запуске из исходников (py bina.py), и в собранном Bina.exe.

RES  — файлы самой программы (index.html, настройки по умолчанию). В сборке они внутри папки _internal.
DATA — данные пользователя (история, память, настройки, журнал). Лежат рядом с bina.py или Bina.exe,
       поэтому переживают пересборку и легко переносятся. Если рядом с Bina.exe писать нельзя
       (например, программа в Program Files), данные хранятся в %LOCALAPPDATA%\\Bina.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))  # True внутри Bina.exe (PyInstaller)
_HERE = Path(__file__).resolve().parent
RES = Path(getattr(sys, "_MEIPASS", _HERE)).resolve()


def _writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".bina_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _data_dir() -> Path:
    if not FROZEN:
        return _HERE
    beside_exe = Path(sys.executable).resolve().parent
    if _writable(beside_exe):
        return beside_exe
    fallback = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Bina"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


DATA = _data_dir()


def config(name: str) -> Path:
    """Настройка, которую пользователь может переопределить: сначала рядом с данными, иначе встроенная."""
    user = DATA / name
    return user if user.exists() else RES / name
