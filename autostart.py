"""Автозапуск Бины вместе с Windows.

Пишет команду запуска в реестр текущего пользователя (HKCU\\...\\Run): права администратора не нужны,
запись видна и отключается в «Диспетчер задач -> Автозагрузка». Запускается pythonw.exe,
то есть без чёрного окна консоли; сообщения программы пишутся в bina.log.

Можно и из командной строки:  py -3.12 autostart.py on | off | status
В собранном Bina.exe записывается сам Bina.exe.
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "Bina"
FLAG = "--autostart"


class AutostartError(RuntimeError):
    pass


def _winreg():
    if sys.platform != "win32":
        raise AutostartError("работает только в Windows")
    import winreg
    return winreg


def interpreter() -> Path:
    """pythonw.exe рядом с текущим Python (без окна консоли); если его нет, сам текущий Python."""
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        windowed = exe.with_name("pythonw.exe")
        if windowed.exists():
            return windowed
    return exe


def command() -> str:
    if getattr(sys, "frozen", False):  # собранный Bina.exe запускается сам, без Python
        return f'"{Path(sys.executable).resolve()}" {FLAG}'
    return f'"{interpreter()}" "{BASE / "bina.py"}" {FLAG}'


def current() -> str | None:
    """Команда, записанная в автозагрузку, или None."""
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE)
            return str(value)
    except FileNotFoundError:
        return None


def is_enabled() -> bool:
    try:
        return current() is not None
    except (AutostartError, OSError):
        return False


def is_supported() -> bool:
    return sys.platform == "win32"


def enable() -> None:
    winreg = _winreg()
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, command())
    except OSError as exc:
        raise AutostartError(f"не удалось записать в реестр ({exc})") from exc


def disable() -> None:
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, VALUE)
    except FileNotFoundError:
        pass  # и так выключен
    except OSError as exc:
        raise AutostartError(f"не удалось изменить реестр ({exc})") from exc


def set_enabled(flag: bool) -> None:
    enable() if flag else disable()


def status_text() -> str:
    if not is_supported():
        return "недоступен (только Windows)"
    try:
        cmd = current()
    except OSError:
        return "неизвестно"
    if cmd is None:
        return "выкл"
    if cmd != command():
        return "вкл, но путь устарел: включите заново (/автозапуск вкл)"
    return "вкл"


if __name__ == "__main__":
    arg = sys.argv[1].lower() if len(sys.argv) > 1 else "status"
    try:
        if arg in ("on", "вкл"):
            enable()
        elif arg in ("off", "выкл"):
            disable()
        print(f"Автозапуск Бины: {status_text()}")
    except AutostartError as e:
        print(f"Автозапуск: {e}")
        sys.exit(1)
