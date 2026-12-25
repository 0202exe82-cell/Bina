"""Аватар Бины на рабочем столе: прозрачное окно поверх всех, в нём 3D-модель (VRM из VRoid Studio).

Модель: avatar/bina.vrm в папке данных. Пока её нет — простая фигурка-заглушка того же облика.
Страница — avatar.html (three.js + three-vrm). Библиотеки берутся с CDN один раз и дальше лежат
в avatar_cache/ (работает и без интернета).

Этот модуль даёт странице «глаза»: размер экрана, рабочую область (над панелью задач), окна (чтобы садиться
на их край), курсор, полноэкранную программу (игра или видео — тогда она садится в угол смотреть), что
сейчас говорит или делает Бина. Только чтение через WinAPI.

Окна: pywebview на Windows прозрачным не бывает (проверено), поэтому аватар показывает оболочка Electron —
папка electron (electron.exe) рядом с Биной и avatar_shell (main.js). Она открывает по прозрачному окну на
каждый монитор во весь экран, клики проходят насквозь везде, кроме самой Бины. Нет папки electron — Бина
живёт в «окошке» pywebview в углу.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path

import paths
import storage

CDN = ("https://cdn.jsdelivr.net/npm/", "https://unpkg.com/")
ALLOWED = re.compile(r"^(three@[\d.]+|@pixiv/three-vrm(-animation)?@[\d.]+)/[\w./-]+\.(js|mjs|json)$")
# окно с таким заголовком — играет музыка: она надевает наушники и качает головой в такт
MUSIC = re.compile(r"яндекс музыка|yandex music|spotify|aimp|foobar2000|winamp|vk музыка|apple music|soundcloud|"
                   r"youtube music|deezer", re.I)
TITLE = "Бина — аватар"
DEFAULTS = {"enabled": True, "size": 1.0}
KNOWN_APPS = {"blender.exe", "kompas.exe", "code.exe", "kicad.exe", "pcbnew.exe", "eeschema.exe"}
# на весь экран в этих программах — скорее всего видео: она садится смотреть вместе; в остальных — игра:
# уходит на другой монитор и занимается своими делами
VIDEO_APPS = {"chrome.exe", "msedge.exe", "firefox.exe", "browser.exe", "opera.exe", "vivaldi.exe", "vlc.exe",
              "mpc-hc64.exe", "mpc-hc.exe", "mpc-be64.exe", "potplayermini64.exe", "potplayer64.exe", "wmplayer.exe",
              "video.ui.exe", "microsoft.media.player.exe", "mpv.exe", "kodi.exe", "plex.exe"}


# ---------- настройки ----------
def load_cfg(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {**DEFAULTS, **(data if isinstance(data, dict) else {})}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_cfg(path: Path, cfg: dict) -> None:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        storage.save_text(Path(path), json.dumps(cfg, ensure_ascii=False, indent=1))
    except OSError:
        pass


# ---------- библиотеки с CDN, с кэшем ----------
def cdn_file(rel: str, cache: Path, urlopen=urllib.request.urlopen) -> bytes | None:
    """three.js / three-vrm: из кэша или (один раз) с CDN. rel — путь вида three@0.169.0/build/three.module.js."""
    if not ALLOWED.match(rel) or ".." in rel:
        return None
    target = Path(cache) / rel
    if target.exists():
        return target.read_bytes()
    for base in CDN:
        try:
            with urlopen(base + rel, timeout=20) as r:
                data = r.read()
        except Exception:
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        except OSError:
            pass
        return data
    return None


# ---------- события для облачка с текстом ----------
class Events:
    def __init__(self, keep: int = 50):
        self.lock = threading.Lock()
        self.seq = 0
        self.items: deque = deque(maxlen=keep)

    def add(self, kind: str, **data) -> None:
        with self.lock:
            self.seq += 1
            self.items.append({"seq": self.seq, "type": kind, **data})

    def since(self, seq: int) -> list:
        with self.lock:
            return [e for e in self.items if e["seq"] > seq]


# ---------- геометрия экрана (Windows) ----------
class Geometry:
    def __init__(self, own_title: str = TITLE):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        self.dwm = ctypes.WinDLL("dwmapi")
        self.own_title = own_title
        self.u32.GetForegroundWindow.restype = wintypes.HWND
        self.u32.FindWindowW.restype = wintypes.HWND
        self.EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def monitors(self) -> list:
        """Все мониторы: [{id, l,t,r,b — весь экран, wl,wt,wr,wb — без панели задач, primary, scale, h}]."""
        ct, wt = self.ct, self.wt

        class MONITORINFOEX(ct.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD),
                        ("szDevice", wt.WCHAR * 32)]
        out = []
        Proc = ct.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ct.POINTER(wt.RECT), wt.LPARAM)
        try:
            shcore = ct.WinDLL("shcore")
        except OSError:
            shcore = None

        def cb(hmon, hdc, rect, lp):
            mi = MONITORINFOEX()
            mi.cbSize = ct.sizeof(MONITORINFOEX)
            if not self.u32.GetMonitorInfoW(hmon, ct.byref(mi)):
                return True
            scale = 1.0
            if shcore is not None:
                dx, dy = wt.UINT(), wt.UINT()
                if shcore.GetDpiForMonitor(hmon, 0, ct.byref(dx), ct.byref(dy)) == 0:
                    scale = dx.value / 96.0
            m, w = mi.rcMonitor, mi.rcWork
            out.append({"id": mi.szDevice, "l": m.left, "t": m.top, "r": m.right, "b": m.bottom,
                        "wl": w.left, "wt": w.top, "wr": w.right, "wb": w.bottom,
                        "primary": bool(mi.dwFlags & 1), "scale": scale, "h": int(hmon or 0)})
            return True
        self.u32.EnumDisplayMonitors(None, None, Proc(cb), 0)
        out.sort(key=lambda m: (not m["primary"], m["l"], m["t"]))
        return out

    def fg_monitor(self, monitors: list) -> str:
        """На каком мониторе окно переднего плана."""
        self.u32.MonitorFromWindow.restype = self.wt.HMONITOR
        h = self.u32.MonitorFromWindow(self.u32.GetForegroundWindow(), 2)
        return next((m["id"] for m in monitors if m["h"] == int(h or 0)), monitors[0]["id"] if monitors else "")

    def screen(self) -> dict:
        return {"w": self.u32.GetSystemMetrics(0), "h": self.u32.GetSystemMetrics(1)}

    def work_area(self) -> dict:
        r = self.wt.RECT()
        self.u32.SystemParametersInfoW(0x30, 0, self.ct.byref(r), 0)
        return {"l": r.left, "t": r.top, "r": r.right, "b": r.bottom}

    def cursor(self) -> dict:
        p = self.wt.POINT()
        self.u32.GetCursorPos(self.ct.byref(p))
        return {"x": p.x, "y": p.y}

    def dpi_scale(self) -> float:
        try:
            return self.u32.GetDpiForSystem() / 96.0
        except AttributeError:
            return 1.0

    def _rect(self, hwnd) -> tuple:
        r = self.wt.RECT()
        if self.dwm.DwmGetWindowAttribute(hwnd, 9, self.ct.byref(r), self.ct.sizeof(r)) != 0:  # рамка без тени
            self.u32.GetWindowRect(hwnd, self.ct.byref(r))
        return r.left, r.top, r.right, r.bottom

    def windows(self, limit: int = 12) -> list:
        """Видимые окна сверху вниз: [{l,t,r,b,title,fg}] — на их верхний край можно сесть."""
        out, fg = [], self.u32.GetForegroundWindow()
        ct, u32 = self.ct, self.u32

        def cb(hwnd, _):
            if len(out) >= limit or not u32.IsWindowVisible(hwnd) or u32.IsIconic(hwnd):
                return True
            if u32.GetWindowLongW(hwnd, -20) & 0x80:  # WS_EX_TOOLWINDOW
                return True
            cloaked = ct.c_int(0)
            self.dwm.DwmGetWindowAttribute(hwnd, 14, ct.byref(cloaked), ct.sizeof(cloaked))
            if cloaked.value:
                return True
            n = u32.GetWindowTextLengthW(hwnd)
            if not n:
                return True
            buf = ct.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if title.startswith(self.own_title) or title == "Program Manager":
                return True
            l, t, r, b = self._rect(hwnd)
            if r - l < 200 or b - t < 120:
                return True
            out.append({"l": l, "t": t, "r": r, "b": b, "title": title[:80], "fg": bool(hwnd == fg)})
            return True
        u32.EnumWindows(self.EnumProc(cb), 0)
        return out

    def own_hwnd(self, title: str | None = None):
        return self.u32.FindWindowW(None, title or self.own_title)

    def hide_from_taskbar(self, hwnd) -> None:
        """Окно аватара — без кнопки на панели задач и в Alt+Tab."""
        if hwnd:
            ex = self.u32.GetWindowLongW(hwnd, -20)
            self.u32.SetWindowLongW(hwnd, -20, (ex | 0x80) & ~0x40000)  # +TOOLWINDOW −APPWINDOW


def vrm_credit(path: Path) -> str:
    """Читает meta из glTF-заголовка VRM 0.x / 1.0, не загружая весь файл."""
    import struct
    try:
        with open(path, "rb") as f:
            head = f.read(20)
            if head[:4] != b"glTF":
                return ""
            n = struct.unpack("<I", head[12:16])[0]
            j = json.loads(f.read(n))
    except (OSError, ValueError, struct.error):
        return ""
    ext = j.get("extensions") or {}
    meta = (ext.get("VRMC_vrm") or {}).get("meta") or (ext.get("VRM") or {}).get("meta") or {}
    name = meta.get("name") or meta.get("title") or ""
    authors = meta.get("authors") or ([meta["author"]] if meta.get("author") else [])
    return " — ".join(x for x in (str(name).strip(), ", ".join(map(str, authors)).strip()) if x)


# ---------- что происходит (для страницы) ----------
class Avatar:
    def __init__(self, data_dir: Path, probe=None, geometry=None, clock=time.time):
        self.dir = Path(data_dir)
        self.cfg_path = self.dir / "avatar.json"
        self.cfg = load_cfg(self.cfg_path)
        self.cache = self.dir / "avatar_cache"
        self.events = Events()
        self.geo = geometry
        self.probe = probe          # initiative.WinProbe — полноэкранная программа на переднем плане
        self.clock = clock
        self.mode = "box"           # "box" — окошко в углу, "overlay" — прозрачные окна на весь экран каждого монитора
        self.window = None
        self.windows: list = []     # [(id монитора, окно pywebview)]
        self.where = ""             # на каком мониторе она сейчас
        self.entry = None           # как пришла на этот монитор: {"seq", "side": left|right|drop, "x", "y"}
        self.entry_seq = 0
        self.last_fg = ("", False)  # последняя чужая программа на переднем плане и полный экран ли она
        self.own_exe = os.path.basename(sys.executable).lower()
        self.hidden = False
        self.proc = None            # процесс оболочки Electron
        self.port = 0
        self.shell_seen = 0.0       # когда оболочка последний раз спрашивала (/api/avatar/shell)

    @property
    def user_model(self) -> Path:
        return self.dir / "avatar" / "bina.vrm"

    @property
    def model_path(self) -> Path:
        """Своя модель (avatar/bina.vrm), а пока её нет — встроенная Бина-заглушка (avatar_default.vrm)."""
        if self.user_model.exists():
            return self.user_model
        return self.default_model

    default_model = paths.RES / "avatar_default.vrm"   # в сборке — внутри _internal

    def model_credit(self) -> str:
        """«Название — автор» из сведений внутри VRM (многие модели требуют указывать автора)."""
        return vrm_credit(self.model_path)

    @property
    def anim_dir(self) -> Path:
        return self.dir / "avatar" / "anim"

    def _own_anims(self) -> list:
        try:
            return sorted(p.name for p in self.anim_dir.iterdir()
                          if p.suffix.lower() in (".vrma", ".fbx") and re.fullmatch(r"[\w-]+", p.stem))
        except OSError:
            return []

    def anim_names(self) -> list:
        """Готовые анимации в avatar/anim: .vrma или .fbx из Mixamo. Имя — что это за движение (walk, run, idle,
        sit, sleep, wave…), вариант через подчёркивание: walk_2.fbx. Возвращает имена файлов.
        Своей idle-анимации нет — подставляется встроенная (avatar_anim/idle.vrma из Project AIRI, MIT)."""
        own = self._own_anims()
        if not any(re.match(r"idle(_\d+)?\.", n, re.I) for n in own) and (paths.RES / "avatar_anim" / "idle.vrma").is_file():
            own = own + ["idle.vrma"]
        return sorted(own)

    def anim_file(self, fname: str) -> Path | None:
        if fname not in self.anim_names():
            return None
        own = self.anim_dir / fname
        return own if own.is_file() else paths.RES / "avatar_anim" / fname

    def prop_file(self, fname: str) -> Path | None:
        """Модель предмета (STL из Компаса): сначала своя в avatar/props, иначе встроенная из сборки."""
        if not re.fullmatch(r"[\w-]+\.stl", fname, re.I):
            return None
        for d in (self.dir / "avatar" / "props", paths.RES / "avatar_props"):
            p = d / fname
            if p.is_file():
                return p
        return None

    def on_say(self, text: str) -> None:
        text = " ".join(str(text).split())
        if text:
            self.events.add("say", text=text[:300])

    def foreground(self) -> tuple:
        """(exe, полный экран) чужой программы; своё окно (если щёлкнули по аватару) не в счёт."""
        if self.probe is None:
            return self.last_fg
        try:
            fg = self.probe.foreground()
        except Exception:
            fg = None
        if fg and fg[0] not in (self.own_exe, "electron.exe"):
            self.last_fg = (fg[0], bool(fg[3]))
        return self.last_fg

    def move(self, to: str, side: str = "drop", x: float | None = None, y: float | None = None) -> None:
        """Она перешла на другой монитор (страница сообщила): дальше её рисует окно того монитора."""
        self.entry_seq += 1
        self.where = to
        self.entry = {"seq": self.entry_seq, "side": side, "x": x, "y": y}

    def state(self, since: int, speaking: bool, thinking: bool, offended: bool, sleepy: bool) -> dict:
        exe, full = self.foreground()
        st = {"mode": "overlay" if self.shell_alive() else self.mode, "size": float(self.cfg.get("size", 1.0)), "has_model": self.model_path.exists(),
              "fg_exe": exe, "fg_known": exe in KNOWN_APPS, "fullscreen": full, "speaking": speaking,
              "thinking": thinking, "offended": offended, "sleepy": sleepy,
              "night": not 7 <= time.localtime(self.clock()).tm_hour < 23,
              "events": self.events.since(since), "seq": self.events.seq}
        st["fg_kind"] = "video" if exe in VIDEO_APPS else "game"
        if self.geo is not None:
            try:
                mons = self.geo.monitors()
                ids = [m["id"] for m in mons]
                if self.where not in ids:            # монитор отключили — она на основном
                    self.where, self.entry = (ids[0] if ids else ""), None
                wins = self.geo.windows()
                for w in wins:                       # чей монитор: по центру окна
                    cx, cy = (w["l"] + w["r"]) / 2, (w["t"] + w["b"]) / 2
                    w["mon"] = next((m["id"] for m in mons if m["l"] <= cx < m["r"] and m["t"] <= cy < m["b"]), "")
                st.update(screen=self.geo.screen(), work=self.geo.work_area(), cursor=self.geo.cursor(),
                          windows=wins, monitors=mons, fg_mon=self.geo.fg_monitor(mons),
                          music=any(MUSIC.search(w["title"]) for w in wins))
            except Exception:
                pass
        st.update(where=self.where, entry=self.entry)
        return st

    # --- окно ---
    def box_rect(self) -> tuple:
        """Маленькое окно в правом нижнем углу (логические пиксели)."""
        scale = self.geo.dpi_scale() if self.geo else 1.0
        w, h = 360, 460
        if self.geo:
            wa = self.geo.work_area()
            return int(wa["r"] / scale) - w - 20, int(wa["b"] / scale) - h, w, h
        return 100, 100, w, h

    # --- оболочка Electron ---
    @property
    def electron_exe(self) -> Path:
        """electron\\electron.exe рядом с данными Бины, а для BinaApp\\Bina.exe — и уровнем выше (рядом с исходниками)."""
        for base in (self.dir, self.dir.parent):
            exe = base / "electron" / "electron.exe"
            if exe.exists():
                return exe
        return self.dir / "electron" / "electron.exe"

    shell_dir = paths.RES / "avatar_shell"

    def shell_alive(self) -> bool:
        return bool(self.shell_seen) and self.clock() - self.shell_seen < 8

    def start_shell(self, port: int, popen=subprocess.Popen) -> bool:
        """Запустить оболочку Electron. False — её нет (тогда аватар в окошке pywebview)."""
        self.port = port
        exe = self.electron_exe
        if not exe.exists() or not (self.shell_dir / "main.js").exists():
            print(f"[аватар: нет {exe} — живёт в окошке в углу; Electron ставит _claude\\avatar_electron.bat]")
            return False
        try:
            self.proc = popen([str(exe), str(self.shell_dir), f"--bina-port={port}"], cwd=str(exe.parent),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            print(f"[аватар: Electron не запустился: {e}]")
            return False
        self.mode = "overlay"
        print("[аватар: прозрачные окна через Electron]")
        return True

    def shell_info(self) -> dict:
        """Оболочка спрашивает раз в 2 с: мониторы (в том же порядке, что и её экраны), показать ли, не выключили ли."""
        self.shell_seen = self.clock()
        mons = []
        if self.geo is not None:
            try:
                mons = [{"id": m["id"]} for m in self.geo.monitors()]
            except Exception:
                pass
        if not self.where and mons:
            self.where = mons[0]["id"]
        return {"monitors": mons, "visible": not self.hidden, "enabled": bool(self.cfg.get("enabled", True))}

    def stop_shell(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
            except Exception:
                pass
            self.proc = None

    # --- окошко pywebview (если Electron нет) ---
    def after_shown(self, windows: list) -> None:
        """Окошко в углу показано: убрать его кнопку с панели задач."""
        self.windows = windows
        self.window = windows[0][1] if windows else None
        if self.geo is None or not windows:
            return
        for i, _ in enumerate(windows):
            hwnd = None
            for _ in range(50):
                hwnd = self.geo.own_hwnd(f"{TITLE} {i + 1}")
                if hwnd:
                    break
                time.sleep(0.1)
            self.geo.hide_from_taskbar(hwnd)

    def hide(self) -> None:
        self.hidden = True
        for _, win in self.windows:
            try:
                win.hide()
            except Exception:
                pass

    def show(self) -> None:
        self.hidden = False
        for _, win in self.windows:
            try:
                win.show()
            except Exception:
                pass
