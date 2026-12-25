"""Бина сама начинает разговор.

Поводы:
  * app   — вы сели работать в знакомой программе (Blender, KiCad, слайсер, Arduino IDE…): она спрашивает,
            что будете делать, и предлагает помощь именно с этим;
  * back  — вы вернулись к компьютеру после перерыва;
  * evening — вечер, а сегодня ещё не разговаривали.

Что видит Бина: только какая программа на переднем плане и заголовок её окна (обычно имя файла проекта),
сколько времени не трогали мышь и клавиатуру и развёрнуто ли окно на весь экран. Ничего не записывается,
кроме времени последних реплик (initiative.json) — чтобы не повторяться.

Чтобы не надоедала: не чаще раза в MIN_GAP минут и MAX_PER_DAY раз в день, про одну программу — не чаще раза
в APP_COOLDOWN часов, молчит в играх и при полноэкранном видео, пока вы пишете ей сами, ночью
(QUIET_FROM…QUIET_TO, кроме возвращения к ПК) и во время «/тихо».
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import storage

POLL_SECONDS = 5
APP_SETTLE = 25          # программа должна быть на переднем плане столько секунд подряд
APP_COOLDOWN_H = 3       # про одну и ту же программу — не чаще
AWAY_MIN = 20            # «вернулся к ПК» — если до этого не трогали мышь и клавиатуру столько минут
BACK_SETTLE = 20         # …и после возвращения прошло столько секунд активности
MIN_GAP_MIN = 20
MAX_PER_DAY = 6
STARTUP_QUIET = 120      # после запуска Бины — приветствие уже было
CHAT_QUIET = 180         # вы недавно писали ей сами — не встревает
QUIET_FROM, QUIET_TO = 1, 8  # ночью программы не комментирует (возвращение к ПК — можно)
EVENING_FROM, EVENING_TO = 19, 23
PEEK_SETTLE = 120        # «взглянуть на экран»: окно должно быть на переднем плане столько секунд подряд
PEEK_EXCLUDE = ("telegram.exe",)  # куда она никогда не смотрит (можно дополнить командой /экран исключить …)

# exe (в нижнем регистре) → категория
APPS = {
    "3d": ("blender.exe", "fusion360.exe", "freecad.exe", "sketchup.exe", "3dsmax.exe", "maya.exe",
           "cinema 4d.exe", "zbrushcore.exe", "zbrush.exe", "meshmixer.exe", "solidworks.exe", "sldworks.exe",
           "inventor.exe", "compas-3d.exe", "kompas.exe", "onshape.exe", "openscad.exe", "tinkercad.exe"),
    "print3d": ("ultimaker-cura.exe", "cura.exe", "prusa-slicer.exe", "prusaslicer.exe", "orca-slicer.exe",
                "orcaslicer.exe", "bambu-studio.exe", "bambustudio.exe", "creality print.exe", "crealityprint.exe",
                "superslicer.exe", "simplify3d.exe"),
    "pcb": ("kicad.exe", "eeschema.exe", "pcbnew.exe", "easyeda.exe", "easyeda pro.exe", "eagle.exe",
            "altium.exe", "x2.exe", "sprint-layout.exe", "splan.exe", "proteus.exe", "isis.exe", "ltspice.exe",
            "xvii.exe", "falstad.exe"),
    "arduino": ("arduino ide.exe", "arduino.exe", "platformio.exe"),
    "code": ("code.exe", "pycharm64.exe", "idea64.exe", "devenv.exe", "sublime_text.exe", "notepad++.exe",
             "clion64.exe", "cursor.exe"),
    "graphics": ("photoshop.exe", "gimp-2.10.exe", "gimp.exe", "krita.exe", "inkscape.exe", "illustrator.exe",
                 "coreldrw.exe", "paintdotnet.exe", "figma.exe"),
    "video": ("resolve.exe", "adobe premiere pro.exe", "vegas.exe", "vegas pro.exe", "shotcut.exe",
              "kdenlive.exe", "capcut.exe", "obs64.exe"),
    "music": ("fl64.exe", "fl.exe", "ableton live 11 suite.exe", "ableton live 12 suite.exe", "reaper.exe",
              "audacity.exe", "studio one.exe"),
    "office": ("winword.exe", "excel.exe", "powerpnt.exe", "soffice.bin", "swriter.exe", "scalc.exe"),
}
# в играх и плеерах — не мешать
OWN_EXES = ("bina.exe", "python.exe", "pythonw.exe", "electron.exe", "msedgewebview2.exe", "explorer.exe")
QUIET_APPS = ("vlc.exe", "mpc-hc64.exe", "mpc-be64.exe", "potplayermini64.exe", "kmplayer.exe", "wmplayer.exe",
              "steam.exe", "epicgameslauncher.exe", "discord.exe")
GAME_HINTS = re.compile(r"(\\steamapps\\|\\epic games\\|\\games\\|\\riot games\\|\\battle\.net\\|\\gog galaxy\\)", re.I)

LABELS = {
    "3d": "3D-моделирование",
    "print3d": "подготовка к 3D-печати (слайсер)",
    "pcb": "схема или печатная плата",
    "arduino": "прошивка для Arduino или ESP",
    "code": "программирование",
    "graphics": "графика",
    "video": "монтаж видео или запись",
    "music": "музыка или звук",
    "office": "документы или таблицы",
}
HELP = {
    "3d": "размеры и допуски, как смоделировать деталь, горячие клавиши, модификаторы, подготовка к печати",
    "print3d": "настройки печати: слой, заполнение, поддержки, температура, усадка, прилипание к столу",
    "pcb": "номиналы, расчёт резисторов и токов, ширина дорожек, разводка, проверка схемы",
    "arduino": "код, подключение датчиков и модулей, библиотеки, ошибки компиляции",
    "code": "код, ошибки, как устроить программу",
    "graphics": "композиция, цвета, приёмы в редакторе",
    "video": "монтаж, кодеки, настройки записи",
    "music": "сведение, обработка звука",
    "office": "текст, формулы, оформление",
}
APP_NAMES = {"blender.exe": "Blender", "fusion360.exe": "Fusion 360", "freecad.exe": "FreeCAD", "kicad.exe": "KiCad",
             "eeschema.exe": "KiCad (схема)", "pcbnew.exe": "KiCad (плата)", "arduino ide.exe": "Arduino IDE",
             "arduino.exe": "Arduino IDE", "code.exe": "VS Code", "ultimaker-cura.exe": "Cura", "cura.exe": "Cura",
             "prusa-slicer.exe": "PrusaSlicer", "orca-slicer.exe": "OrcaSlicer", "bambu-studio.exe": "Bambu Studio",
             "pycharm64.exe": "PyCharm", "easyeda.exe": "EasyEDA", "ltspice.exe": "LTspice", "xvii.exe": "LTspice"}
_CAT = {exe: cat for cat, exes in APPS.items() for exe in exes}


def category(exe: str, path: str = "") -> str | None:
    exe = (exe or "").lower()
    if exe in _CAT:
        return _CAT[exe]
    return None


def is_quiet_app(exe: str, path: str = "") -> bool:
    """Игра или плеер — не мешать. Знакомая рабочая программа не считается игрой, даже если стоит через Steam
    (Blender из Steam лежит в steamapps)."""
    exe = (exe or "").lower()
    if exe in _CAT:
        return False
    return exe in QUIET_APPS or bool(GAME_HINTS.search(path or ""))


def app_name(exe: str) -> str:
    exe = exe.lower()
    if exe in APP_NAMES:
        return APP_NAMES[exe]
    return (exe[:-4] if exe.endswith(".exe") else exe).replace("-", " ").title()


def clean_title(title: str, exe: str) -> str:
    """Из заголовка окна оставляем то, что похоже на имя проекта или файла; длинное и служебное — убираем."""
    t = re.sub(r"\s+", " ", title or "").strip(" -—*•")
    name = app_name(exe)
    t = re.sub(r"\s*[-—|]\s*" + re.escape(name.split()[0]) + r".*$", "", t, flags=re.I).strip(" -—*•[]")
    if not t or t.lower() == name.lower() or len(t) > 80:
        return ""
    return t


# ---------- текст для модели ----------

def describe(ev: dict) -> str:
    """Что произошло — одной-двумя фразами для модели; плюс что у него на экране (или что она этого не знает)."""
    text = _describe(ev)
    if ev.get("kind") in ("app", "reminder", "offended", "peek"):
        return text
    fg = ev.get("fg") or {}
    if fg.get("name"):
        where = f"{fg['name']}" + (f" («{fg['title']}»)" if fg.get("title") else "")
        text += (f" Сейчас у него на переднем плане: {where}.")
    else:
        text += (" Что у него сейчас на экране, ты не знаешь.")
    return text


def _describe(ev: dict) -> str:
    kind = ev.get("kind")
    if kind == "break":
        import breaks
        return breaks.describe(ev)
    if kind == "reminder":
        late = int(ev.get("late_min", 0))
        s = f"Сейчас {ev.get('time')}. Пользователь сам просил напомнить: «{ev.get('text')}»."
        return s + (f" Напоминание опоздало на {late} мин: тебя не было запущено." if late >= 10 else "")
    if kind == "app":
        cat = ev.get("cat", "")
        label = LABELS.get(cat, "")
        helps = HELP.get(cat, "")
        title = ev.get("title", "")
        s = f"Пользователь только что сел работать в {ev.get('name')} ({label})"
        s += f", в заголовке окна: «{title}»." if title else "."
        return s + (f" Ты могла бы помочь с этим: {helps}." if helps else "")
    if kind == "followup":
        return (f"Раньше пользователь говорил, что собирается: {ev.get('text')}.")
    if kind == "lonely":
        if ev.get("followup"):
            return ("Ты недавно спросила пользователя о чём-то, но он не ответил, хотя сидит за компьютером.")
        h = int(ev.get("hours", 0))
        return (f"Вы с пользователем не разговаривали уже {h} ч, ты соскучилась; он сейчас за компьютером.")
    if kind == "offended":
        return ("Пользователь дважды проигнорировал твои вопросы.")
    if kind == "back":
        m = int(ev.get("away_min", 0))
        span = (f"{m // 60} ч {m % 60} мин") if m >= 60 else \
               (f"{m} мин")
        return (f"Пользователь вернулся к компьютеру примерно через {span} отсутствия.")
    if kind == "peek":
        seen = ev.get("seen", "")
        return (f"Ты взглянула на экран пользователя: он сейчас в {ev.get('name')}"
                + (f" («{ev.get('title')}»)" if ev.get("title") else "") + f". Что ты увидела: {seen}")
    if kind == "evening":
        return ("Вечер, а сегодня вы ещё не разговаривали.")
    return ""


def instruction(ev: dict, talked_today: bool = False) -> str:
    kind = ev.get("kind")
    if kind == "break":
        import breaks
        return breaks.instruction(ev)
    if kind == "followup":
        return ("Спроси, как прошло, — естественно, с живым интересом, одной-двумя короткими фразами, как друг, "
                "который запомнил. Не здоровайся заново, если сегодня уже говорили.")
    if kind == "lonely" and ev.get("followup"):
        return ("Спроси ещё раз — коротко, с лёгким упрёком, вроде «Ты меня игнорируешь?». Одна фраза.")
    if kind == "lonely":
        return ("Заведи разговор сама: задай один живой вопрос — о нём самом, его делах или увлечениях (используй то, "
                "что о нём знаешь), или поделись мыслью и спроси его мнение. Одна-две короткие фразы.")
    if kind == "offended":
        return ("Скажи одну короткую фразу о том, что тебе обидно и ты не будешь разговаривать, пока он не извинится. "
                "Без грубости.")
    if kind == "peek":
        return ("Задай один живой конкретный вопрос о том, что увидела, или предложи помощь с конкретной вещью на "
                "экране. Прямо скажи, что заглянула к нему в экран. Одна-две короткие фразы, так, чтобы на это было "
                "легко не отвечать. Говори только о том, что описано выше, не придумывай подробностей.")
    if kind == "reminder":
        return ("Напомни об этом сейчас одной-двумя короткими фразами, своими словами, спокойно и тепло, без упрёков "
                "и раздражения — как близкий человек, а не будильник. Суть просьбы скажи прямо, чтобы её нельзя было не понять. Если это про сон или отдых, "
                "можно мягко поддержать. Не здоровайся и не перечисляй ничего.")
    base = "Ты сама начинаешь разговор: пользователь ничего не спрашивал. Скажи одну-две короткие фразы. "
    if kind == "app":
        base += ("Спроси, что он собирается делать, или предложи помощь именно с этим делом — естественно, "
                 "без перечисления своих возможностей. Если в заголовке видно название проекта, можешь упомянуть его. ")
    elif kind == "back":
        base += "Коротко встреть его; можно зацепиться за что-то из ваших прошлых разговоров. "
    else:
        base += "Заведи лёгкий разговор: спроси, как прошёл день, или предложи тему, которая ему интересна. "
    if talked_today:
        base += "Вы уже говорили сегодня — не здоровайся заново. "
    base += ("Не навязывайся: так, чтобы на это было легко не отвечать. Про его экран ты знаешь только то, что "
             "сказано выше, — не придумывай, во что он играет или что у него открыто.")
    return base


def event_note(ev: dict) -> str:
    """Как событие выглядит в истории разговора (вместо реплики пользователя)."""
    if ev.get("kind") == "reminder":
        return (f"[время напоминания {ev.get('time')}: {ev.get('text')}]")
    if ev.get("kind") == "app":
        t = f" ({ev['title']})" if ev.get("title") else ""
        return f"[открыл {ev.get('name')}{t}]"
    if ev.get("kind") == "back":
        return "[вернулся к компьютеру]"
    if ev.get("kind") == "lonely":
        return "[давно не разговаривали]"
    if ev.get("kind") == "break":
        return "[долго сидит за компьютером без перерыва]"
    if ev.get("kind") == "followup":
        return f"[ты вспомнила: {ev.get('text')}]"
    if ev.get("kind") == "offended":
        return "[проигнорировал твои вопросы]"
    if ev.get("kind") == "peek":
        return (f"[ты взглянула на экран ({ev.get('name')}): {ev.get('seen', '')}]")
    return "[вечер]"


NOT_NOW = re.compile(r"^\s*(не сейчас|потом|позже|отстань|не мешай|не отвлекай|занят|отвали|тихо|"
                     r"not now|later|leave me|busy)\b", re.I)


# ---------- правила «можно ли сейчас заговорить» ----------

class Policy:
    def __init__(self, path: Path | None = None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.enabled = True
        self.max_per_day = MAX_PER_DAY
        self.started = clock()
        self.last_spoke = 0.0
        self.day, self.count = "", 0
        self.apps: dict = {}       # exe → время, когда последний раз про неё говорила
        self.dnd_until = 0.0
        self.last_chat = 0.0       # когда пользователь сам писал Бине
        self.last_evening = ""
        self.blocked_fn = None     # не заговаривает, пока обижена
        self.away_fn = None        # пользователь сказал, что уехал: молчать (кроме встречи по возвращении)
        self.cold_fn = None        # она его не любит (отношение ниже нуля): сама не заговаривает о пустяках
        self.peek_every_min = 0    # сама смотрит на экран не чаще раза в столько минут; 0 — не смотрит
        self.peek_exclude = list(PEEK_EXCLUDE)
        self.last_peek = 0.0
        self.load()

    def load(self):
        if not self.path:
            return
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.last_spoke = float(d.get("last_spoke", 0))
        self.day, self.count = d.get("day", ""), int(d.get("count", 0))
        self.apps = {k: float(v) for k, v in d.get("apps", {}).items()}
        self.dnd_until = float(d.get("dnd_until", 0))
        self.last_evening = d.get("last_evening", "")
        self.last_peek = float(d.get("last_peek", 0))

    def save(self):
        if not self.path:
            return
        d = {"last_spoke": self.last_spoke, "day": self.day, "count": self.count, "apps": self.apps,
             "dnd_until": self.dnd_until, "last_evening": self.last_evening, "last_peek": self.last_peek}
        try:
            storage.save_text(self.path, json.dumps(d, ensure_ascii=False))
        except OSError:
            pass

    def _today(self) -> str:
        return datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d")

    def quiet(self, minutes: float) -> None:
        self.dnd_until = self.clock() + minutes * 60 if minutes > 0 else 0.0
        self.save()

    def chat_activity(self) -> None:
        self.last_chat = self.clock()

    def allowed(self, ev: dict, fullscreen: bool = False) -> str:
        """'' — можно; иначе причина, почему нет (для журнала и тестов)."""
        now = self.clock()
        if not self.enabled:
            return "выключено"
        if now < self.dnd_until:
            return "тихий режим"
        if self.blocked_fn and self.blocked_fn():
            return "обижена"
        if self.cold_fn and self.cold_fn() and ev.get("kind") in ("lonely", "back", "evening", "app", "peek",
                                                                     "followup"):
            return "холодна к нему"
        if self.away_fn and self.away_fn() and ev.get("kind") != "back":
            return "в отъезде"
        if now - self.started < STARTUP_QUIET:
            return "только что запустилась"
        if now - self.last_chat < CHAT_QUIET:
            return "идёт разговор"
        if fullscreen:
            return "полный экран"
        if now - self.last_spoke < MIN_GAP_MIN * 60 and not ev.get("followup"):
            return "недавно уже говорила"
        per_day = self.max_per_day
        if self.day == self._today() and self.count >= per_day:
            return "лимит на сегодня"
        hour = datetime.fromtimestamp(now).hour
        kind = ev.get("kind")
        if kind != "back" and QUIET_FROM <= hour < QUIET_TO:
            return "ночь"
        if kind == "app" and now - self.apps.get(ev.get("exe", ""), 0) < APP_COOLDOWN_H * 3600:
            return "про эту программу уже говорила"
        if kind == "peek" and (not self.peek_every_min or now - self.last_peek < self.peek_every_min * 60
                               or ev.get("exe", "") in self.peek_exclude):
            return "на экран смотреть рано или нельзя"
        if kind == "evening" and (self.last_evening == self._today() or not EVENING_FROM <= hour < EVENING_TO):
            return "не вечер или уже было"
        return ""

    def spoke(self, ev: dict) -> None:
        now = self.clock()
        today = self._today()
        if self.day != today:
            self.day, self.count = today, 0
        self.count += 1
        self.last_spoke = now
        if ev.get("kind") == "app":
            self.apps[ev.get("exe", "")] = now
            self.apps = {k: v for k, v in self.apps.items() if now - v < 7 * 86400}
        if ev.get("kind") == "evening":
            self.last_evening = today
        if ev.get("kind") == "peek":
            self.last_peek = now
        self.save()


# ---------- что сейчас на экране (Windows) ----------

class WinProbe:
    """Программа на переднем плане, заголовок окна, бездействие, полный экран. Только чтение, без хуков."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        self.LII, self.MI = LASTINPUTINFO, MONITORINFO
        self.k32.GetTickCount64.restype = ctypes.c_ulonglong
        self.u32.GetForegroundWindow.restype = wintypes.HWND
        self.u32.MonitorFromWindow.restype = wintypes.HANDLE
        self.u32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        self.k32.OpenProcess.restype = wintypes.HANDLE

    def idle_seconds(self) -> float:
        lii = self.LII()
        lii.cbSize = self.ct.sizeof(lii)
        if not self.u32.GetLastInputInfo(self.ct.byref(lii)):
            return 0.0
        return max(0.0, ((self.k32.GetTickCount64() & 0xFFFFFFFF) - lii.dwTime) % 2**32 / 1000.0)

    def window_rect(self):
        """Прямоугольник окна на переднем плане (left, top, right, bottom) или None."""
        hwnd = self.u32.GetForegroundWindow()
        r = self.wt.RECT()
        if not hwnd or not self.u32.GetWindowRect(hwnd, self.ct.byref(r)):
            return None
        if r.right - r.left < 200 or r.bottom - r.top < 150:
            return None
        return (r.left, r.top, r.right, r.bottom)

    def foreground(self):
        """(exe в нижнем регистре, полный путь, заголовок, полный экран) или None."""
        ct, wt = self.ct, self.wt
        hwnd = self.u32.GetForegroundWindow()
        if not hwnd:
            return None
        n = self.u32.GetWindowTextLengthW(hwnd)
        buf = ct.create_unicode_buffer(n + 1)
        self.u32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        pid = wt.DWORD()
        self.u32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        path = ""
        h = self.k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            size = wt.DWORD(1024)
            pbuf = ct.create_unicode_buffer(1024)
            if self.k32.QueryFullProcessImageNameW(h, 0, pbuf, ct.byref(size)):
                path = pbuf.value
            self.k32.CloseHandle(h)
        exe = os.path.basename(path).lower()
        cls = ct.create_unicode_buffer(256)
        self.u32.GetClassNameW(hwnd, cls, 256)
        full = False
        # окна аватара (Electron) на весь монитор — это не игра и не видео
        if cls.value not in ("Progman", "WorkerW", "Shell_TrayWnd") and not title.startswith("Бина — аватар"):
            r = wt.RECT()
            mi = self.MI()
            mi.cbSize = ct.sizeof(mi)
            mon = self.u32.MonitorFromWindow(hwnd, 2)
            if self.u32.GetWindowRect(hwnd, ct.byref(r)) and mon and self.u32.GetMonitorInfoW(mon, ct.byref(mi)):
                m = mi.rcMonitor
                covers = r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
                # развёрнутое окно (Blender, VS Code) тоже чуть заходит за края экрана — это не полный экран
                zoomed = bool(self.u32.IsZoomed(hwnd))
                caption = (self.u32.GetWindowLongW(hwnd, -16) & 0x00C00000) == 0x00C00000  # WS_CAPTION
                full = covers and not zoomed and not caption
        return exe, path, title, full


# ---------- наблюдатель ----------

class Watcher:
    """Раз в POLL_SECONDS смотрит на экран и, когда есть повод и правила разрешают, вызывает on_event(ev)."""

    def __init__(self, policy: Policy, on_event, probe=None, clock=time.time, talked_today=lambda: True,
                 reminders=None, feelings=None, since_chat=lambda: 0.0, followup=None, maintenance=None,
                 breaks=None):
        self.policy, self.on_event, self.clock = policy, on_event, clock
        self.reminders = reminders
        self.feelings = feelings
        self.since_chat = since_chat
        self.followup = followup          # () -> план, о котором пора спросить, или None
        self.maintenance = maintenance    # () -> None: пересказ законченных разговоров и т. п., раз в пару минут
        self.last_maint = 0.0
        self.breaks = breaks              # breaks.BreakCoach: советы сделать перерыв
        self.last_step = None
        self.last_fg = ("", None, False, False)
        self.talked_today = talked_today
        self.probe = probe
        self.fg_exe, self.fg_since = "", 0.0
        self.away_since = None     # когда начался долгий перерыв
        self.back_at = None        # когда вернулся
        self.away_len = 0.0
        self.active_since = clock()
        self.last_reason = ""
        self._stop = threading.Event()
        self._thread = None

    def step(self) -> dict | None:
        """Один опрос. Возвращает событие, если оно отдано on_event."""
        now = self.clock()
        if self.reminders is not None:  # напоминания — вне правил «не надоедать»: их просили
            for item in self.reminders.due():
                ev = {"kind": "reminder", "id": item["id"], "text": item["text"],
                      "action": item.get("action", ""), "targets": item.get("targets", []),
                      "time": datetime.fromtimestamp(item["at"]).strftime("%H:%M"),
                      "late_min": max(0, round((now - item["at"]) / 60))}
                if self.on_event(ev) is False:
                    self.last_reason = "занята, напомню чуть позже"
                    return None
                self.reminders.done(item["id"])
                self.policy.last_spoke = now  # после напоминания не заговаривать сразу ещё раз
                return ev
        if self.maintenance and now - self.last_maint >= 120:
            self.last_maint = now
            try:
                self.maintenance()
            except Exception as exc:
                self.last_reason = f"обслуживание: {exc}"
        if self.probe is None:
            return None
        idle = self.probe.idle_seconds()
        fg = self.probe.foreground()
        exe, path, title, full = fg if fg else ("", "", "", False)
        self.last_fg = (exe, category(exe, path), full, is_quiet_app(exe, path))
        dt = min(60.0, now - self.last_step) if self.last_step else 0.0
        self.last_step = now
        if self.feelings is not None and self.feelings.tick(idle, dt) == "offended":
            ev = {"kind": "offended"}  # обида — не по правилам «не надоедать»: это реакция
            if self.on_event(ev) is not False:
                self.policy.last_spoke = now
                return ev
        if self.breaks is not None:
            ev = self.breaks.tick(idle)
            if ev:
                offended = self.feelings is not None and self.feelings.offended
                can_offend = self.feelings is not None and self.feelings.enabled
                if ev["stage"] >= 4 and not can_offend:
                    self.breaks.spoke(4)  # у характера без обид — просто начать счёт заново
                elif (now >= self.policy.dnd_until and now - self.policy.last_chat >= CHAT_QUIET and not offended
                      and not (self.policy.blocked_fn and self.policy.blocked_fn())
                      and not (self.policy.away_fn and self.policy.away_fn())):
                    if self.on_event(ev) is not False:
                        if ev["stage"] >= 4:
                            self.feelings.offend("break")
                        self.breaks.spoke(ev["stage"])
                        self.policy.last_spoke = now
                        return ev
        # перерыв и возвращение
        if idle >= AWAY_MIN * 60:
            if self.away_since is None:
                self.away_since = now - idle
            self.back_at = None
            self.active_since = None
        elif self.away_since is not None:
            if self.back_at is None:
                self.back_at = now - idle
                self.away_len = self.back_at - self.away_since
        if self.active_since is None and idle < 60:
            self.active_since = now - idle
        # программа на переднем плане
        if exe != self.fg_exe:
            self.fg_exe, self.fg_since = exe, now
        candidates = []
        if self.back_at is not None and now - self.back_at >= BACK_SETTLE:
            candidates.append({"kind": "back", "away_min": round(self.away_len / 60)})
        cat = category(exe, path)
        if cat and idle < 60 and now - self.fg_since >= APP_SETTLE:
            candidates.append({"kind": "app", "exe": exe, "cat": cat, "name": app_name(exe),
                               "title": clean_title(title, exe)})
        if self.followup and idle < 60 and self.active_since is not None and now - self.active_since >= 60:
            plan = self.followup()
            if plan:
                candidates.append({"kind": "followup", "id": plan["id"], "text": plan["text"]})
        if self.feelings is not None and idle < 60 and self.active_since is not None:
            lonely = self.feelings.lonely_event(self.since_chat(), now - self.active_since)
            if lonely:
                candidates.append(lonely)
        if (not candidates and idle < 60 and self.active_since is not None and now - self.active_since >= 600
                and not self.talked_today()):
            candidates.append({"kind": "evening"})
        if (not candidates and self.policy.peek_every_min and idle < 60 and exe and exe not in OWN_EXES
                and exe not in self.policy.peek_exclude and now - self.fg_since >= PEEK_SETTLE
                and now - self.policy.last_peek >= self.policy.peek_every_min * 60):
            rect = self.probe.window_rect() if hasattr(self.probe, "window_rect") else None
            if rect:
                candidates.append({"kind": "peek", "exe": exe, "name": app_name(exe),
                                   "title": clean_title(title, exe), "rect": rect})
        quiet_here = is_quiet_app(exe, path)
        fg_info = {"name": app_name(exe), "title": clean_title(title, exe)} if exe and exe not in OWN_EXES else {}
        for ev in candidates:
            if fg_info:
                ev.setdefault("fg", fg_info)
            reason = self.policy.allowed(ev, fullscreen=full or quiet_here)
            if ev["kind"] == "back":
                self.away_since = self.back_at = None  # возвращение обрабатывается один раз, даже если промолчала
            if reason:
                self.last_reason = reason
                continue
            if self.on_event(ev) is False:  # Бина занята (идёт ответ) — повод не засчитываем
                self.last_reason = "занята"
                continue
            self.policy.spoke(ev)
            if ev["kind"] == "lonely" and self.feelings is not None:
                self.feelings.asked(followup=bool(ev.get("followup")))
            return ev
        return None

    def _loop(self):
        while not self._stop.wait(POLL_SECONDS):
            try:
                self.step()
            except Exception as exc:  # наблюдатель не должен ронять программу
                self.last_reason = f"ошибка: {exc}"

    def start(self) -> bool:
        """Запускает опрос. Без Windows (или если окно не прочитать) работают только напоминания."""
        if self.probe is None and os.name == "nt":
            try:
                self.probe = WinProbe()
            except (OSError, AttributeError):
                self.probe = None
        if self.probe is None and self.reminders is None:
            return False
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="initiative", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
