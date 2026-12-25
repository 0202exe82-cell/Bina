"""Спящий режим ПК: «усыпи пк», «переведи компьютер в спящий режим», «в 23:30 усыпи пк».

Сон, а не выключение: программы остаются открытыми, ПК просыпается от клавиатуры, мыши или по сети
(Wake-on-LAN). Если в Windows включена гибернация, SetSuspendState(FALSE) всё равно
выбирает обычный сон (в отличие от популярного rundll32 powrprof.dll,SetSuspendState).
"""
from __future__ import annotations

import re
import sys
from datetime import datetime

SLEEP_WORDS = re.compile(r"спящ\w*\s+режим|режим\w*\s+сна|гибернац|sleep mode|(?<![а-яё])усып(и|ить|ляй)(?![а-яё])",
                         re.I)
PC = re.compile(r"(?<![а-яё])(пк|комп\w*|ноут\w*|pc|computer)(?![а-яё])", re.I)
SLEEP_VERB = re.compile(r"(?<![а-яё])(в\s+сон|спать|усни|засыпай|засни|sleep)(?![а-яё])", re.I)
NOT_A_REQUEST = re.compile(r"(?<![а-яё])(не|как|почему|зачем|что такое|можно ли|нельзя|how|why|don'?t)(?![а-яё])",
                           re.I)
WHEN = re.compile(r"(?<![а-яё])(в|к|на)\s+\d{1,2}([:.]\d{2})?|через\s+\S+|каждый день|ежедневно|по будням|"
                  r"по выходным|завтра|полноч", re.I)
CANCEL = re.compile(r"^\s*(отмена|отмени|стоп|не надо|не усыпляй|подожди|cancel|stop)\s*[.!]*\s*$", re.I)
OFF_VERB = re.compile(r"(?<![а-яё])(выключи|выключить|выключай|отключи|вырубай|выруби|заверши работу|shut\s*down|"
                      r"turn off|power off)(?![а-яё])", re.I)
RESTART_VERB = re.compile(r"(?<![а-яё])(перезагрузи|перезагрузить|перезапусти компьютер|перезапусти пк|ребутни|"
                          r"restart|reboot)(?![а-яё])", re.I)
CANCEL_OFF = re.compile(r"^\s*(отмена|отмени|стоп|не надо|не выключай|не перезагружай|отмени выключение|"
                        r"отмени перезагрузку|cancel|stop)\b", re.I)
SHUTDOWN_DELAY_NOW = 60   # «выключи пк» без времени: минута, чтобы сохранить работу или сказать «отмена»
LATE_LIMIT_MIN = 10  # запланированный сон, опоздавший больше чем на 10 минут (ПК был выключен), не выполняется


def is_sleep_request(text: str) -> bool:
    """«Усыпи пк», «переведи компьютер в спящий режим», «пк, спать». Не «иду спать», не «как включить сон?»."""
    t = (text or "").strip().lower()
    if not t or len(t.split()) > 10 or t.endswith("?") or NOT_A_REQUEST.search(t):
        return False
    if re.search(r"(?<![а-яё])(напомни|напоминай|remind)", t):
        return False
    return bool(SLEEP_WORDS.search(t) or (PC.search(t) and SLEEP_VERB.search(t)))


def parse_sleep_at(text: str, now: datetime | None = None) -> dict | None:
    """«в 23:30 усыпи пк», «каждый день в 1:00 переводи компьютер в сон» → запись для напоминаний
    {"action": "sleep", ...}; None — если это не просьба усыпить ко времени."""
    if not is_sleep_request(text) or not WHEN.search(text):
        return None
    import reminders
    daily = re.search(r"каждый день|ежедневно|по будням|по выходным", text, re.I)
    try:
        item = reminders.parse(("напоминай " if daily else "напомни ") + text, now or datetime.now())
    except reminders.ParseError:
        return None
    item.update({"action": "sleep", "text": "перевести ПК в спящий режим", "targets": []})
    return item


def sleep_now() -> str:
    """Переводит ПК в сон. Возвращает "ok" или текст ошибки."""
    if sys.platform != "win32":
        return "спящий режим доступен только в Windows"
    import ctypes
    from ctypes import wintypes
    try:
        _enable_shutdown_privilege(ctypes, wintypes)
        ok = ctypes.WinDLL("powrprof").SetSuspendState(False, False, False)
    except Exception as exc:
        return f"не получилось: {exc}"
    return "ok" if ok else "Windows не разрешила перейти в сон"


def _enable_shutdown_privilege(ctypes, wintypes) -> None:
    """SetSuspendState требует привилегию SeShutdownPrivilege; у обычного пользователя она есть, но выключена."""
    advapi, kernel = ctypes.WinDLL("advapi32"), ctypes.WinDLL("kernel32")

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Luid", LUID), ("Attributes", wintypes.DWORD)]

    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)):
        return
    try:
        tp = TOKEN_PRIVILEGES(1, LUID(), 0x00000002)
        if advapi.LookupPrivilegeValueW(None, "SeShutdownPrivilege", ctypes.byref(tp.Luid)):
            advapi.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
    finally:
        kernel.CloseHandle(token)


# ---------- выключение и перезагрузка ----------

def power_off_request(text: str) -> str:
    """'shutdown' / 'restart' для «выключи пк через 5 минут», «перезагрузи компьютер»; '' — не просьба."""
    t = (text or "").strip().lower()
    if not t or len(t.split()) > 14 or t.endswith("?") or NOT_A_REQUEST.search(t):
        return ""
    if re.search(r"(?<![а-яё])(напомни|напоминай|remind)", t):
        return ""
    if not PC.search(t) and not re.search(r"заверши работу|shut\s*down|power off", t):
        return ""
    if RESTART_VERB.search(t):
        return "restart"
    if OFF_VERB.search(t):
        return "shutdown"
    return ""


def delay_seconds(text: str, now: datetime | None = None) -> int | None:
    """Через сколько секунд: «через 5 минут», «в 23:30», «через полчаса». None — время не указано."""
    if not WHEN.search(text):
        return None
    import reminders
    now = now or datetime.now()
    try:
        item = reminders.parse("напомни " + text, now)
    except reminders.ParseError:
        return None
    return max(0, int(round(item["at"] - now.timestamp())))


def _run(args: list) -> str:
    if sys.platform != "win32":
        return "выключение доступно только в Windows"
    import subprocess
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=15,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:
        return f"не получилось: {exc}"
    if r.returncode != 0:
        return (r.stderr or r.stdout or f"код {r.returncode}").strip()
    return "ok"


def schedule_power_off(seconds: int, restart: bool = False) -> str:
    """Выключение (перезагрузка) средствами Windows: shutdown /s /t N. Таймер живёт в самой Windows —
    сработает, даже если Бину закрыть; Windows сама предупредит, а отменить можно «shutdown /a» (или «отмена»)."""
    seconds = max(10, min(int(seconds), 315360000))
    _run(["shutdown", "/a"])  # прежний таймер, если был, заменяем новым
    msg = "Бина: компьютер будет перезагружен" if restart else "Бина: компьютер будет выключен"
    return _run(["shutdown", "/r" if restart else "/s", "/t", str(seconds), "/c", msg])


def cancel_power_off() -> bool:
    return _run(["shutdown", "/a"]) == "ok"
