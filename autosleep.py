"""Умный сон: если за ПК никого нет AFTER_MIN минут и он ничем не занят — Бина предупреждает и через WARN_S
секунд усыпляет компьютер. Движение мышью или клавиша отменяют.

«Занят» — когда:
  • процессор загружен (рендер, расчёт, установка): средняя загрузка выше CPU_BUSY %;
  • программы просят Windows не засыпать: видео, музыка в браузере, загрузки (системный запрос
    ES_SYSTEM_REQUIRED / ES_DISPLAY_REQUIRED / ES_AWAYMODE_REQUIRED);
  • Бина сама думает или говорит;
  • только что проснулись (GRACE_MIN минут не трогаем).
«Не усыпляй» / «не усыпляй до утра» — пауза до 7 утра.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta

AFTER_MIN = 30
WARN_S = 120
CPU_BUSY = 25.0
GRACE_MIN = 30
MORNING_H = 7

PAUSE = re.compile(r"(?<![а-яё])не\s+(усыпляй|выключай|усыпи|выключи)(\s+(пк|компьютер|комп))?"
                   r"(\s+(до утра|сегодня|на ночь|пока))?(?![а-яё])", re.I)
WARNING = "Похоже, ты ушёл. Через две минуты усыплю компьютер — пошевели мышкой, если ты здесь."


class AutoSleep:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.enabled = True
        self.after_min = AFTER_MIN
        self.warned_at = 0.0
        self.paused_until = 0.0
        self.grace_until = 0.0
        self.last_tick = 0.0
        self.last_reason = ""

    # --- управление ---
    def pause_until_morning(self) -> datetime:
        now = datetime.fromtimestamp(self.clock())
        until = now.replace(hour=MORNING_H, minute=0, second=0, microsecond=0)
        if until <= now:
            until += timedelta(days=1)
        self.paused_until = until.timestamp()
        self.warned_at = 0.0
        return until

    def grace(self, minutes: float = GRACE_MIN) -> None:
        """Не усыплять ближайшие minutes минут (только что проснулись)."""
        self.grace_until = max(self.grace_until, self.clock() + minutes * 60)
        self.warned_at = 0.0

    # --- шаг проверки (раз в ~15 с) ---
    def step(self, idle_s: float, busy: str = "") -> str:
        """Возвращает "" | "warn" | "cancel" | "sleep". busy — причина, по которой ПК занят ("" — свободен)."""
        now = self.clock()
        if self.last_tick and now - self.last_tick > 120:  # часы прыгнули: ПК спал — даём время поработать
            self.grace()
        self.last_tick = now
        warned = bool(self.warned_at)
        if not self.enabled or now < self.paused_until or now < self.grace_until:
            self.warned_at = 0.0
            self.last_reason = "выключено" if not self.enabled else "пауза"
            return "cancel" if warned else ""
        if idle_s < self.after_min * 60 or busy:
            self.warned_at = 0.0
            self.last_reason = busy or "вы за ПК"
            return "cancel" if warned else ""
        if not warned:
            self.warned_at = now
            self.last_reason = "предупредила"
            return "warn"
        if now - self.warned_at >= WARN_S:
            self.warned_at = 0.0
            self.grace(5)  # не повторять сразу, если сон не удался
            self.last_reason = "усыпила"
            return "sleep"
        return ""

    def status(self) -> str:
        if not self.enabled:
            return "умный сон выключен"
        now = self.clock()
        if now < self.paused_until:
            return "умный сон на паузе до " + datetime.fromtimestamp(self.paused_until).strftime("%H:%M")
        return f"умный сон: через {self.after_min} мин без вас (сейчас: {self.last_reason or '—'})"


class Signals:
    """Чем занят ПК (Windows, через ctypes): загрузка процессора и системные запросы «не засыпать»."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.k32 = ctypes.WinDLL("kernel32")
        self.pp = ctypes.WinDLL("powrprof")
        self.prev = None

    def _times(self):
        ft = self.wt.FILETIME
        idle, kern, user = ft(), ft(), ft()
        if not self.k32.GetSystemTimes(self.ct.byref(idle), self.ct.byref(kern), self.ct.byref(user)):
            return None
        v = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime  # noqa: E731
        return v(idle), v(kern), v(user)

    def cpu_percent(self) -> float:
        """Средняя загрузка процессора с прошлого вызова."""
        cur = self._times()
        if not cur:
            return 0.0
        prev, self.prev = self.prev, cur
        if not prev:
            return 0.0
        idle = cur[0] - prev[0]
        total = (cur[1] - prev[1]) + (cur[2] - prev[2])  # время ядра включает простой
        return max(0.0, min(100.0, 100.0 * (total - idle) / total)) if total > 0 else 0.0

    def keep_awake(self) -> bool:
        """Кто-то из программ просит Windows не засыпать (видео, музыка, загрузка)."""
        state = self.ct.c_ulong(0)
        try:
            # SystemExecutionState = 16: сводное состояние запросов всех программ
            res = self.pp.CallNtPowerInformation(16, None, 0, self.ct.byref(state), self.ct.sizeof(state))
        except (AttributeError, OSError):
            return False
        return res == 0 and bool(state.value & (0x1 | 0x2 | 0x40))


def busy_reason(cpu: float, keep_awake: bool, bina_busy: bool) -> str:
    if bina_busy:
        return "Бина занята"
    if cpu >= CPU_BUSY:
        return f"процессор занят ({cpu:.0f}%)"
    if keep_awake:
        return "программа просит не засыпать (видео, музыка или загрузка)"
    return ""
