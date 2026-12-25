"""Руки агента: где можно смотреть и менять, корзина Windows, журнал с отменой, состояние ПК. Без модели."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import knowledge
import sandbox


class AgentError(Exception):
    """Шаг не выполнен; текст понятен и человеку, и модели."""


class Stopped(Exception):
    pass


# ---------- папки ----------

_KNOWN = {"рабочий стол": ("desktop", "рабочий стол"), "документы": ("documents", "документы", "мои документы"),
          "загрузки": ("downloads", "загрузки"), "изображения": ("pictures", "изображения", "картинки"),
          "видео": ("videos", "видео"), "музыка": ("music", "музыка")}
SECRET = re.compile(r"парол|passw|secret|credential|(?:^|[\\/])\.env|\.kdbx?$|id_rsa|id_ed25519|\.pem$|\.key$|\.pfx$|wallet", re.I)
UNFINISHED = (".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload", ".!ut", ".lnk", ".url")
_SYSTEM = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "APPDATA", "LOCALAPPDATA")
KINDS = {
    "Документы": "pdf doc docx odt rtf txt md html htm djvu epub fb2 ppt pptx odp",
    "Таблицы": "xls xlsx xlsm csv ods",
    "Картинки": "jpg jpeg png gif webp bmp svg heic tif tiff ico psd",
    "Видео": "mp4 mkv avi mov webm wmv m4v",
    "Музыка": "mp3 wav flac ogg m4a aac opus",
    "Архивы": "zip rar 7z tar gz bz2 xz",
    "Программы": "exe msi msix apk appinstaller",
    "3D-модели": "stl step stp obj 3mf blend fbx vrm glb gltf m3d frw cdw gcode iges igs",
    "Код": "py ino js ts css json xml yaml yml c cpp h hpp bin hex ipynb bat ps1 sql",
}
KIND_OF = {"." + e: k for k, exts in KINDS.items() for e in exts.split()}


def human(size: float) -> str:
    for unit in ("Б", "КБ", "МБ"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} ГБ"


def hidden(p: Path) -> bool:
    if p.name.startswith((".", "~$")) or p.name.lower() in ("desktop.ini", "thumbs.db"):
        return True
    try:
        return bool(getattr(p.lstat(), "st_file_attributes", 0) & 0x6)  # скрытый или системный
    except OSError:
        return True


def is_link(p: Path) -> bool:
    """Ссылка на другое место: символьная или соединение Windows (junction), которое is_symlink не замечает."""
    return p.is_symlink() or getattr(os.path, "isjunction", lambda _: False)(p)


class Places:
    """Где можно смотреть и что можно трогать. Модель видит короткие пути: «Загрузки/файл.pdf»."""

    def __init__(self, roots, own=(), out: Path | None = None):
        self.own_dirs = [sandbox._real(p) for p in own]
        self.out = sandbox._real(out) if out else None
        self.names: dict = {}
        for r in list(roots) + ([out] if out else []):
            r = sandbox._real(r)
            if self.own(r) or r in self.names.values():
                continue
            name = "Папка Бины" if r == self.out else next(
                (k.capitalize() for k, v in _KNOWN.items() if r.name.lower() in v), r.name or str(r))
            base, i = name, 2
            while name in self.names:
                name, i = f"{base} {i}", i + 1
            self.names[name] = r

    def own(self, p: Path) -> bool:
        """Файлы самой программы и её память."""
        if self.out and sandbox._inside(p, self.out):
            return False
        return any(sandbox._inside(p, o) for o in self.own_dirs)

    def show(self, p) -> str:
        p, best = Path(p), None
        for name, root in self.names.items():
            if sandbox._inside(p, root) and (best is None or len(str(root)) > len(str(best[1]))):
                best = (name, root)
        if not best:
            return str(p)
        rel = os.path.relpath(p, best[1]).replace("\\", "/")
        return best[0] if rel == "." else f"{best[0]}/{rel}"

    def find(self, raw: str) -> Path:
        """Короткий или полный путь → настоящий, строго внутри разрешённых папок."""
        s = str(raw or "").strip().strip("«»\"'").strip()
        if not s:
            raise AgentError("не указан путь")
        if os.path.isabs(s) or re.match(r"^[A-Za-z]:[\\/]", s):
            p = Path(s)
        else:
            head, *rest = [x for x in re.split(r"[\\/]+", s) if x not in ("", ".")] or [""]
            low = head.lower()
            root = next((r for n, r in self.names.items() if low in (n.lower(), r.name.lower())), None)
            if root is None:
                root = self.names.get(next((k for k, v in _KNOWN.items() if low in v), "").capitalize())
            if root is None:
                raise AgentError(f"нет такой папки: {head}. Доступны: {', '.join(self.names)}")
            p = root.joinpath(*rest)
        real = sandbox._real(p)
        if self.own(real):
            raise AgentError("это мои собственные файлы, их я не трогаю")
        for var in _SYSTEM:
            if os.environ.get(var) and sandbox._inside(real, sandbox._real(os.environ[var])):
                raise AgentError("системные папки и папки программ я не трогаю")
        if not any(sandbox._inside(real, r) for r in self.names.values()):
            raise AgentError(f"сюда мне нельзя. Доступны: {', '.join(self.names)}")
        return real

    def file(self, raw: str, change: bool = False) -> Path:
        p = self.find(raw)
        if p.is_dir():
            raise AgentError(f"{self.show(p)} — это папка, а нужен файл")
        if not p.is_file():
            raise AgentError(f"нет такого файла: {self.show(p)}{self.same_name(p)}")
        if SECRET.search(p.name):
            raise AgentError(f"{p.name} похож на файл с паролями или ключами, его не открываю и не трогаю")
        if change and hidden(p):
            raise AgentError(f"{p.name} — служебный файл, его не трогаю")
        return p

    def same_name(self, p: Path) -> str:
        """Подсказка модели: файл с таким именем есть рядом, она лишь ошиблась папкой."""
        near = next((d for d in p.parents if d.is_dir()), None)
        if near is None or not any(sandbox._inside(near, r) for r in self.names.values()):
            return ""
        same = []
        for q, _ in self.walk(near, time.time() + 2):
            if q.name.lower() == p.name.lower():
                same.append(self.show(q))
                if len(same) == 3:
                    break
        return ". Файл с таким именем: " + ", ".join(same) if same else ""

    def walk(self, folder: Path | None = None, deadline: float = 0.0, stop=None):
        """(файл, stat). Свои папки, скрытое и служебное пропускаем."""
        seen = set()
        for root in ([folder] if folder else list(self.names.values())):
            for base, dirs, files in os.walk(root):
                if stop is not None and stop.is_set():
                    raise Stopped()
                if deadline and time.time() > deadline:
                    return
                here = Path(base)
                if str(here) in seen:   # одна разрешённая папка лежит внутри другой
                    dirs[:] = []
                    continue
                seen.add(str(here))
                dirs[:] = [d for d in dirs if d.lower() not in knowledge.SKIP_DIRS and not hidden(here / d)
                           and not self.own(here / d) and not is_link(here / d)]
                for f in files:
                    p = here / f
                    if hidden(p) or p.is_symlink() or SECRET.search(f):
                        continue
                    try:
                        yield p, p.stat()
                    except OSError:
                        continue


def free_name(p: Path, taken=()) -> Path:
    """Имя, которого ещё нет: «отчёт (2).pdf». Существующий файл никогда не перезаписываем."""
    low = {str(t).lower() for t in taken}
    q, i = p, 2
    while os.path.lexists(q) or str(q).lower() in low:
        q, i = p.with_name(f"{p.stem} ({i}){p.suffix}"), i + 1
    return q


# ---------- корзина Windows ----------

def to_trash(p: Path) -> None:
    """В корзину Windows. Мимо корзины не удаляет: на съёмных и сетевых дисках отказывается."""
    if os.name != "nt":
        raise AgentError("корзина есть только в Windows")
    import ctypes
    from ctypes import wintypes
    drive = os.path.splitdrive(str(p))[0] + "\\"
    if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(drive)) != 3:
        raise AgentError("на этом диске нет корзины, а насовсем я не удаляю")

    class OP(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                    ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]
    buf = ctypes.create_unicode_buffer(str(p) + "\0")   # список путей кончается двумя нулями
    # ALLOWUNDO | NOCONFIRMATION | SILENT | NOERRORUI | WANTNUKEWARNING (спросить, если мимо корзины)
    op = OP(None, 3, ctypes.cast(buf, ctypes.c_void_p), None, 0x40 | 0x10 | 0x4 | 0x400 | 0x4000, False, None, None)
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if code or op.fAnyOperationsAborted or p.exists():
        raise AgentError(f"Windows не убрала файл в корзину (код {code})")


def _recycle_dirs(p: Path) -> list:
    base = Path(os.path.splitdrive(str(p))[0] + os.sep) / "$Recycle.Bin"
    try:
        return [d for d in base.iterdir() if d.is_dir()]
    except OSError:
        return []


def from_trash(orig: Path, dirs=None) -> None:
    """Возвращает файл из корзины. Рядом с содержимым ($R…) Windows хранит, откуда оно ($I…)."""
    best = None
    for d in _recycle_dirs(orig) if dirs is None else dirs:
        try:
            infos = [f for f in d.iterdir() if f.name.upper().startswith("$I")]
        except OSError:   # чужая корзина
            continue
        for info in infos:
            try:
                raw = info.read_bytes()
            except OSError:
                continue
            if len(raw) < 28:
                continue
            start = 28 if int.from_bytes(raw[:8], "little") == 2 else 24
            was = raw[start:].decode("utf-16-le", "ignore").split("\0")[0]
            when = int.from_bytes(raw[16:24], "little")
            if was.lower() == str(orig).lower() and (best is None or when > best[0]):
                best = (when, info)
    if not best:
        raise AgentError("в корзине его уже нет")
    if os.path.lexists(orig):
        raise AgentError("на прежнем месте уже лежит другой файл")
    info = best[1]
    orig.parent.mkdir(parents=True, exist_ok=True)
    os.rename(info.with_name("$R" + info.name[2:]), orig)
    info.unlink(missing_ok=True)


# ---------- журнал ----------

class Journal:
    """agent.jsonl: строка на каждое изменение, пишется сразу. Отмена — отдельной строкой, старое не правим."""

    def __init__(self, path: Path | None, trash=to_trash, untrash=from_trash):
        self.path, self.trash, self.untrash = Path(path) if path else None, trash, untrash
        self.lock = threading.Lock()

    def add(self, **row) -> None:
        if not self.path:
            return
        with self.lock, self.path.open("a+b") as f:
            if f.seek(0, os.SEEK_END):
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":   # прошлую запись оборвало
                    f.write(b"\n")
            f.write((json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), **row}, ensure_ascii=False)
                     + "\n").encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())

    def rows(self) -> list:
        out = []
        if self.path and self.path.exists():
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
        return out

    def tasks(self) -> list:
        """[{id, ts, task, items}] от старых к новым; у отменённых строк стоит undone."""
        undone, by, rows = set(), {}, self.rows()
        for r in rows:
            if r.get("kind") == "undo":
                undone.update((r.get("id"), k) for k in r.get("keys", []))
        for r in rows:
            if r.get("kind") in ("move", "trash", "create", "close"):
                t = by.setdefault(r.get("id"), {"id": r.get("id"), "ts": r.get("ts", ""), "task": r.get("task", ""),
                                                "items": []})
                t["items"].append({**r, "undone": (r.get("id"), r.get("key")) in undone})
        return list(by.values())

    def listing(self, show, n: int = 8) -> str:
        tasks = self.tasks()
        if not tasks:
            return "[в журнале пусто: файлов я ещё не создавала и не перемещала]"
        words = {"move": "переместила", "trash": "в корзину", "create": "создала", "close": "закрыла"}
        out = ["Что я делала с файлами и программами:"]
        for i, t in enumerate(reversed(tasks[-n:]), 1):
            kinds: dict = {}
            for it in t["items"]:
                kinds.setdefault(it["kind"], []).append(it)
            what = "; ".join(f"{words[k]}: {len(v) if len(v) > 3 else ', '.join(self._name(x, show) for x in v)}"
                             for k, v in kinds.items())
            back = [x for x in t["items"] if x["kind"] != "close"]
            state = " (отменено)" if back and all(x["undone"] for x in back) else ""
            out.append(f"{i}. {t['ts'][:16].replace('T', ' ')} «{t['task'][:80]}»\n   {what}{state}")
        return "\n".join(out) + "\n\nВернуть как было: /отмени (последнее) или /отмени номер"

    @staticmethod
    def _name(it: dict, show) -> str:
        return show(it["to"]) if it.get("to") else os.path.basename(it.get("from", "")) or it.get("name", "?")

    def undo(self, number: int = 0) -> str:
        """number — как в /журнал; 0 — последнее из того, что ещё можно вернуть."""
        tasks = self.tasks()
        if not tasks:
            return "[отменять нечего]"
        if not number:
            can = [t for t in tasks if any(x["kind"] != "close" and not x["undone"] for x in t["items"])]
            tasks, number = can or tasks, 1
        if not 1 <= number <= len(tasks):
            return "[нет такого номера, посмотри /журнал]"
        t = tasks[-number]
        items = [x for x in t["items"] if not x["undone"] and x["kind"] != "close"]
        if not items:
            return "[это уже отменено или вернуть нельзя: закрытую программу можно только открыть снова]"
        done, bad, dirs, binned = 0, [], set(), False
        for it in reversed(items):
            try:
                self._undo_one(it)
                dirs.update(it.get("made", []))
                self.add(kind="undo", id=t["id"], keys=[it["key"]])
                done += 1
                binned |= it["kind"] == "create"
            except (AgentError, OSError) as exc:
                name = os.path.basename(it.get("from") or it.get("to") or "?")
                bad.append(f"{name}: {exc if isinstance(exc, AgentError) else exc.strerror or exc}")
        for d in sorted(dirs, key=len, reverse=True):   # папки, которые создала сама, если они опустели
            try:
                os.rmdir(d)
            except OSError:
                pass
        text = f"[вернула как было: «{t['task'][:80]}», файлов: {done}" if done else f"[не вернула: «{t['task'][:80]}»"
        if binned:
            text += "; созданное мной ушло в корзину"
        if bad:
            text += f". Не вышло: {len(bad)}\n" + "\n".join(bad[:10])
        return text + "]"

    def _undo_one(self, it: dict) -> None:
        if it["kind"] == "trash":
            self.untrash(Path(it["from"]))
            return
        to = Path(it["to"])
        if not to.is_file():
            raise AgentError("его уже нет там, куда я его положила")
        if it["kind"] == "create":
            if it.get("size") is not None and to.stat().st_size != it["size"]:
                raise AgentError("файл с тех пор изменили, поэтому не трогаю")
            self.trash(to)
            return
        back = Path(it["from"])
        if os.path.lexists(back):
            raise AgentError("на прежнем месте уже лежит другой файл")
        back.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(to), str(back))


# ---------- состояние ПК ----------

_PS = r"""
$ErrorActionPreference='SilentlyContinue'
[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false
$c=[Environment]::ProcessorCount
$a=@{};Get-Process|ForEach-Object{if($_.TotalProcessorTime){$a[$_.Id]=$_.TotalProcessorTime.TotalMilliseconds}}
$w=[Diagnostics.Stopwatch]::StartNew();Start-Sleep -Milliseconds 2000
$p=Get-Process;$ms=$w.Elapsed.TotalMilliseconds*$c
$r=$p|ForEach-Object{$u=0;if($_.TotalProcessorTime -and $a.ContainsKey($_.Id)){$u=100*($_.TotalProcessorTime.TotalMilliseconds-$a[$_.Id])/$ms}
[pscustomobject]@{pid=$_.Id;name=$_.ProcessName;mem=$_.WorkingSet64;cpu=[math]::Round($u,1);win=[string]$_.MainWindowTitle}}
$o=Get-CimInstance Win32_OperatingSystem
$d=Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'"
[pscustomobject]@{procs=@($r);total=$o.TotalVisibleMemorySize*1024;free=$o.FreePhysicalMemory*1024;
busy=$d.PercentDiskTime;up=((Get-Date)-$o.LastBootUpTime).TotalHours}|ConvertTo-Json -Depth 4 -Compress
"""
KEEP_RUNNING = {"explorer", "dwm", "csrss", "wininit", "winlogon", "services", "lsass", "svchost", "system", "idle", "smss",
                "registry", "memory compression", "bina", "ollama", "ollama app", "python", "pythonw", "py", "taskmgr",
                "msmpeng", "securityhealthservice", "securityhealthsystray", "sihost", "fontdrvhost", "ctfmon", "conhost",
                "audiodg", "shellexperiencehost", "startmenuexperiencehost", "textinputhost", "applicationframehost",
                "msedgewebview2", "electron", "powershell", "cmd", "windowsterminal"}


def pc_snapshot() -> dict:
    if os.name != "nt":
        raise AgentError("нагрузку я умею смотреть только в Windows")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS], capture_output=True, timeout=40,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(r.stdout.decode("utf-8", "replace").lstrip("\ufeff"))
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise AgentError(f"Windows не отдала сведения о нагрузке ({type(exc).__name__})") from exc
    data["disks"] = []
    for letter in "CDEFGHIJ":
        try:
            u = shutil.disk_usage(letter + ":\\")
            data["disks"].append((letter + ":", u.free, u.total))
        except OSError:
            continue
    return data


def group_procs(snap: dict) -> list:
    """Процессы одной программы вместе: у браузера их десятки."""
    by: dict = {}
    for p in snap.get("procs") or []:
        name = str(p.get("name") or "")
        if not name or name.lower() == "idle":
            continue
        g = by.setdefault(name.lower(), {"name": name, "mem": 0, "cpu": 0.0, "windows": []})
        g["mem"] += p.get("mem") or 0
        g["cpu"] += p.get("cpu") or 0
        if p.get("win"):
            g["windows"].append((int(p["pid"]), str(p["win"])))
    return list(by.values())


def pc_report(snap: dict) -> str:
    groups = group_procs(snap)
    total, free = snap.get("total") or 0, snap.get("free") or 0
    out = [f"Процессор занят на {min(100, sum(g['cpu'] for g in groups)):.0f} %."]
    if total:
        out.append(f"Память: занято {human(total - free)} из {human(total)} ({100 * (total - free) / total:.0f} %).")
    if snap.get("busy") is not None:
        out.append(f"Диск занят работой на {min(100, float(snap['busy'])):.0f} %.")
    for name, fr, tot in snap.get("disks", []):
        low = " — мало" if tot and fr < tot * 0.08 else ""
        out.append(f"На диске {name} свободно {human(fr)} из {human(tot)}{low}.")
    if snap.get("up"):
        out.append(f"Не перезагружался {float(snap['up']):.0f} ч.")

    def line(g):
        if g["name"].lower() in OWN_MODEL:
            return (f"{g['name']}: процессор {g['cpu']:.0f} %, память {human(g['mem'])} (это я сама и моя языковая модель: "
                    "закрывать не советуй, память освободится, когда я усну или меня закроют)")
        can = "можно закрыть" if g["windows"] and g["name"].lower() not in KEEP_RUNNING else "не закрывать"
        return f"{g['name']}: процессор {g['cpu']:.0f} %, память {human(g['mem'])} ({can})"
    out.append("Больше всего памяти:\n" + "\n".join(line(g) for g in sorted(groups, key=lambda g: -g["mem"])[:8]))
    hot = [g for g in sorted(groups, key=lambda g: -g["cpu"])[:5] if g["cpu"] >= 1]
    out.append("Больше всего грузят процессор:\n" + ("\n".join(map(line, hot)) or "никто заметно не грузит"))
    return "\n".join(out)


OWN_MODEL = {"llama-server", "ollama", "ollama app", "ollama_llama_server", "bina"}


def ask_close(pid: int) -> None:
    """Вежливо, как крестиком: программа сама спросит о несохранённом. Силой не закрываем."""
    subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, timeout=15,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
