"""Пересборка Bina.exe по просьбе самой Бины: чтобы правки её кода заработали, не нужно ничего запускать руками.

Работающую программу Windows заменить не даёт, поэтому делает это отдельное окно: _claude/update_all.py --self.
Бина закрывается, скрипт прогоняет тесты, собирает и ставит новую версию и запускает её. Если что-то не вышло,
снова запускается прежняя. Итог он пишет в _claude/update_result.json, и Бина рассказывает о нём при запуске.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import paths
import selfcode

SCRIPT = Path("_claude") / "update_all.py"
RESULT = Path("_claude") / "update_result.json"
AFTER_UPDATE = "BINA_AFTER_UPDATE"  # так скрипт помечает первый запуск новой версии


def problem(root: Optional[Path]) -> str:
    """'' — пересобрать можно; иначе причина."""
    if not paths.FROZEN:
        return "я запущена из исходников: правки заработают, когда перезапустишь меня"
    if sys.platform != "win32":
        return "Bina.exe собирается только в Windows"
    if root is None or not (root / SCRIPT).is_file():
        return "не нашла скрипт сборки _claude\\update_all.py рядом с исходниками"
    if Path(sys.executable).resolve().parent != (root / "BinaApp").resolve():
        return f"сборка обновляет {root / 'BinaApp'}, а я запущена из другой папки"
    if not selfcode.python_cmd():
        return "для сборки нужен Python 3.12, а я его не нашла"
    return ""


def launch(root: Path) -> None:
    """Открывает окно сборки. После этого Бина должна закрыться: скрипт ждёт её выхода."""
    (root / RESULT).unlink(missing_ok=True)
    # внутренние переменные PyInstaller сбили бы и сборку, и новый запуск
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_PYI", "_MEI"))}
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)  # иначе Python взял бы библиотеки из нашей папки _internal
    subprocess.Popen([*selfcode.python_cmd(), "-X", "utf8", str(root / SCRIPT), "--self", str(os.getpid()),
                      sys.executable], cwd=root, env=env, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def take_result(root: Optional[Path]) -> str:
    """Чем закончилась пересборка; один раз. Удалённый файл — ещё и знак скрипту, что новая версия работает."""
    if root is None:
        return ""
    path = root / RESULT
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
        return str(data.get("text", "")) if isinstance(data, dict) else ""
    except (OSError, ValueError):
        return ""


def applied(stamp: str, exe: Optional[Path] = None) -> Optional[bool]:
    """Вошла ли в Bina.exe правка, сделанная в stamp (ГГГГММДД-ЧЧММСС). None — запуск из исходников."""
    import time
    if exe is None:
        if not paths.FROZEN:
            return None
        exe = Path(sys.executable)
    try:
        return time.mktime(time.strptime(stamp[:15], "%Y%m%d-%H%M%S")) < exe.stat().st_mtime
    except (OSError, ValueError):
        return None
