"""Открытие программ, сайтов, папок и файлов по просьбе пользователя («открой хром», «запусти стим»).

Откуда берутся цели, по порядку:
  1. open_commands.json — свои команды (фразы -> программа, сайт, папка или файл);
  2. встроенные команды (браузер, Ютуб, проводник, калькулятор…);
  3. ярлыки программ в меню «Пуск» и на рабочем столе — так открывается почти любая установленная программа;
  4. адрес сайта («github.com», «https://…»);
  5. файл или папка по имени в разрешённых папках (bina_tools_roots.txt).

Безопасность: открывается только то, что пользователь прямо попросил своими словами (ответы модели сюда
не попадают). Найденные поиском исполняемые файлы (.exe, .bat, .ps1 …) не запускаются — программы
открываются только через ярлыки и собственные команды. Произвольные команды оболочки не поддерживаются.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import sys
import webbrowser
from pathlib import Path

import paths

MATCH = 0.78  # насколько похожим должно быть название, чтобы считать его совпадением

OPEN_VERBS = re.compile(
    r"^\s*(?:пожалуйста\s+|бина\s*,?\s*)?(открой|открыть|откройте|запусти|запустить|запустите|включи|"
    r"покажи|зайди на|зайди в|перейди на|перейди в|open|launch|start)\s+(.+?)\s*[.!?]*\s*$", re.I)
FILLER = {"мне", "пожалуйста", "сайт", "приложение", "программу", "программа", "папку", "папка", "файл",
          "плиз", "please", "the", "app", "у", "на", "в", "по", "с"}
EXECUTABLE = {".exe", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi",
              ".scr", ".reg", ".hta", ".cpl", ".jar", ".pif", ".msc", ".py", ".pyw", ".lnk", ".url"}
DOMAIN = re.compile(r"^(https?://)?([\w-]+\.)+[a-zа-я]{2,}(/\S*)?$", re.I)

DEFAULT_COMMANDS = [
    {"phrases": ["браузер", "интернет"], "action": "url", "target": "https://ya.ru", "say": "Открываю браузер"},
    {"phrases": ["хром", "гугл хром", "chrome"], "action": "app", "target": "chrome", "say": "Открываю Хром"},
    {"phrases": ["ютуб", "youtube", "ютюб"], "action": "url", "target": "https://www.youtube.com", "say": "Открываю Ютуб"},
    {"phrases": ["яндекс"], "action": "url", "target": "https://ya.ru", "say": "Открываю Яндекс"},
    {"phrases": ["яндекс музыку", "яндекс музыка", "музыку", "музыка"], "action": "url",
     "target": "https://music.yandex.ru", "say": "Открываю Яндекс Музыку", "prefer_shortcut": "Яндекс Музыка"},
    {"phrases": ["почту", "почта", "яндекс почту"], "action": "url", "target": "https://mail.yandex.ru", "say": "Открываю почту"},
    {"phrases": ["гитхаб", "github"], "action": "url", "target": "https://github.com", "say": "Открываю Гитхаб"},
    {"phrases": ["проводник", "мой компьютер", "этот компьютер"], "action": "app", "target": "explorer", "say": "Открываю проводник"},
    {"phrases": ["загрузки"], "action": "folder", "target": "%USERPROFILE%\\Downloads", "say": "Открываю загрузки"},
    {"phrases": ["документы"], "action": "folder", "target": "%USERPROFILE%\\Documents", "say": "Открываю документы"},
    {"phrases": ["рабочий стол"], "action": "folder", "target": "%USERPROFILE%\\Desktop", "say": "Открываю рабочий стол"},
    {"phrases": ["калькулятор"], "action": "app", "target": "calc", "say": "Открываю калькулятор"},
    {"phrases": ["блокнот"], "action": "app", "target": "notepad", "say": "Открываю блокнот"},
    {"phrases": ["диспетчер задач"], "action": "app", "target": "taskmgr", "say": "Открываю диспетчер задач"},
    {"phrases": ["параметры", "настройки windows"], "action": "app", "target": "ms-settings:", "say": "Открываю параметры"},
    {"phrases": ["папку бины", "папку программы"], "action": "folder", "target": "{DATA}", "say": "Открываю папку Бины"},
]


class OpenError(Exception):
    pass


def norm(text: str) -> str:
    text = (text or "").lower().replace("ё", "е")
    return " ".join(w for w in re.findall(r"[\w.+#-]+", text) if w not in FILLER)


def parse_request(text: str):
    """«Открой, пожалуйста, хром» -> «хром». None, если это не просьба что-то открыть."""
    m = OPEN_VERBS.match(text or "")
    if not m:
        return None
    target = m.group(2).strip(" «»\"'")
    return target or None


def load_commands() -> list:
    """Свои команды из open_commands.json (рядом с данными Бины) плюс встроенные."""
    own = []
    path = paths.DATA / "open_commands.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            items = data.get("commands", []) if isinstance(data, dict) else data
            own = [c for c in items if isinstance(c, dict) and c.get("phrases") and c.get("target")]
        except (OSError, ValueError) as e:
            print(f"[open_commands.json не прочитан: {e}]")
    return own + DEFAULT_COMMANDS


def _score(query: str, phrase: str) -> float:
    q, p = norm(query), norm(phrase)
    if not q or not p:
        return 0.0
    if q == p:
        return 1.0
    if f" {p} " in f" {q} " and len(p) >= 4:
        return 0.95
    return difflib.SequenceMatcher(None, q, p).ratio()


def _best_score(query: str, cmd: dict) -> float:
    return max((_score(query, p) for p in cmd.get("phrases", [])), default=0.0)


def split_targets(text: str) -> list:
    """«blender и яндекс музыку» → ["blender", "яндекс музыку"]."""
    parts = re.split(r"\s*(?:,|;|\bи\b|\band\b|\bа также\b|\bа потом\b|\bпотом\b)\s*", text or "", flags=re.I)
    return [p.strip(" .!?«»\"'") for p in parts if p.strip(" .!?«»\"'")]


def find_command(query: str, commands: list):
    best, best_score = None, 0.0
    for cmd in commands:
        for phrase in cmd.get("phrases", []):
            s = _score(query, phrase)
            if s > best_score:
                best, best_score = cmd, s
    return best if best_score >= MATCH else None


def shortcut_dirs() -> list:
    env = os.environ
    dirs = [Path(env.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
            Path(env.get("PROGRAMDATA", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
            Path.home() / "Desktop", Path(env.get("PUBLIC", "C:/Users/Public")) / "Desktop"]
    return [d for d in dirs if str(d) not in ("", ".") and d.is_dir()]


def find_shortcut(query: str, dirs=None):
    """Ярлык программы (.lnk/.url) по названию: «стим» -> Steam.lnk, «кикад» -> KiCad 8.0.lnk."""
    q = norm(query)
    candidates = []
    for d in (shortcut_dirs() if dirs is None else dirs):
        for p in d.rglob("*"):
            if p.suffix.lower() in (".lnk", ".url") and "uninstall" not in p.stem.lower() and "удал" not in p.stem.lower():
                candidates.append(p)
    best, best_score = None, 0.0
    for p in candidates:
        name = norm(p.stem)
        names = {name, translit(name)}
        s = max(max(_score(q, n) for n in names), max(_score(translit(q), n) for n in names))
        qk = sound_key(q)
        if any(w == q or translit(q) == w or (len(w) >= 4 and len(qk) >= 2 and sound_key(w) == qk)
               for w in name.split()) or (len(qk) >= 3 and sound_key(name) == qk):
            s = max(s, 0.9)  # «стим» ~ «Steam», «кикад» ~ «KiCad», «дискорд» ~ «Discord»
        if s > best_score or (s == best_score and best and len(p.stem) < len(best.stem)):
            best, best_score = p, s
    return best if best_score >= MATCH else None


_TR = str.maketrans({"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z", "и": "i",
                     "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s",
                     "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "",
                     "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya"})


def translit(text: str) -> str:
    """Грубая транслитерация, чтобы «стим» находил Steam, «дискорд» — Discord, «кикад» — KiCad."""
    t = text.lower().translate(_TR)
    return t.replace("ee", "i").replace("kk", "k")


def sound_key(text: str) -> str:
    """Скелет слова из согласных: русское и английское написание одного названия совпадают (стим/steam -> stm)."""
    t = translit(text.replace(" ", ""))
    for a_, b_ in (("ph", "f"), ("ck", "k"), ("c", "k"), ("q", "k"), ("w", "v"), ("x", "ks"), ("zh", "j")):
        t = t.replace(a_, b_)
    t = re.sub(r"[aeiouy\W\d]", "", t)
    return re.sub(r"(.)\1+", r"\1", t)


def looks_like_site(target: str) -> bool:
    return bool(DOMAIN.match(target.strip())) and not Path(target).exists()


def site_url(target: str) -> str:
    t = target.strip()
    return t if re.match(r"https?://", t, re.I) else "https://" + t


def find_file(query: str, roots=None, limit: int = 8000) -> list:
    """Файлы и папки в разрешённых папках, в имени которых есть все слова запроса (без исполняемых)."""
    import bina_tools
    words = [w for w in norm(query).split() if len(w) >= 2]
    if not words:
        return []
    found, seen = [], 0
    for root in (bina_tools.allowed_roots() if roots is None else roots):
        for cur, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in
                       ("node_modules", "__pycache__", "$recycle.bin", ".build-venv", "build")]
            for name in dirs + files:
                seen += 1
                low = name.lower().replace("ё", "е")
                if all(w in low for w in words):
                    p = Path(cur) / name
                    if p.is_dir() or p.suffix.lower() not in EXECUTABLE:
                        found.append(p)
                if seen > limit or len(found) >= 10:
                    return found
    return found


def _launch(target: str) -> None:
    """Открыть через оболочку системы: программа по имени, файл, папка или адрес."""
    if sys.platform == "win32":
        if Path(target).exists():
            os.startfile(target)  # noqa: S606 — путь проверен вызывающим кодом
        else:
            # Имя из App Paths/PATH (chrome, code, calc) или протокол (ms-settings:). Без shell=True.
            subprocess.Popen(["cmd", "/c", "start", "", target], creationflags=0x08000000)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


def resolve(query: str, commands=None):
    """Что открыть по запросу. Возвращает (вид, цель, фраза для ответа) или список найденных файлов."""
    cmd = find_command(query, load_commands() if commands is None else commands)
    if cmd and cmd.get("prefer_shortcut"):  # есть установленная программа — она лучше сайта
        lnk = find_shortcut(cmd["prefer_shortcut"])
        if lnk:
            return "app", str(lnk), cmd.get("say") or f"Запускаю {lnk.stem}"
    if cmd and _best_score(query, cmd) < 1.0:
        # «яндекс музыку» лишь частично совпадает с командой «яндекс»: сначала поищем программу с таким названием
        lnk = find_shortcut(query)
        if lnk and _score(norm(query), norm(lnk.stem)) > _best_score(query, cmd):
            return "app", str(lnk), f"Запускаю {lnk.stem}"
    if cmd:
        target = os.path.expandvars(cmd["target"]).replace("{DATA}", str(paths.DATA))
        return cmd.get("action", "app"), target, cmd.get("say") or f"Открываю: {query}"
    if looks_like_site(query):
        return "url", site_url(query), f"Открываю {query}"
    p = Path(os.path.expandvars(query.strip('"'))).expanduser()
    if p.is_absolute() and p.exists():
        if p.is_file() and p.suffix.lower() in EXECUTABLE:
            raise OpenError("исполняемые файлы по пути я не запускаю: добавьте программу в open_commands.json")
        return ("folder" if p.is_dir() else "file"), str(p), f"Открываю {p.name}"
    lnk = find_shortcut(query)
    if lnk:
        return "app", str(lnk), f"Запускаю {lnk.stem}"
    files = find_file(query)
    if len(files) == 1:
        f = files[0]
        return ("folder" if f.is_dir() else "file"), str(f), f"Открываю {f.name}"
    return files  # [] — ничего не нашлось, несколько — пусть пользователь уточнит


def open_target(kind: str, target: str) -> None:
    if kind == "url":
        if not re.match(r"https?://", target, re.I):
            raise OpenError("открываю только адреса http и https")
        webbrowser.open(target)
        return
    if kind in ("file", "folder") and not Path(target).exists():
        raise OpenError(f"не нашла: {target}")
    if kind == "file" and Path(target).suffix.lower() in EXECUTABLE - {".lnk", ".url"}:
        raise OpenError("исполняемые файлы я не запускаю")
    _launch(target)


EXAMPLE_FILE = """{
  "commands": [
    { "phrases": ["телеграм", "телегу"], "action": "app", "target": "%APPDATA%\\\\Telegram Desktop\\\\Telegram.exe", "say": "Открываю Телеграм" },
    { "phrases": ["мой сайт"], "action": "url", "target": "https://example.com", "say": "Открываю сайт" },
    { "phrases": ["проекты"], "action": "folder", "target": "%USERPROFILE%\\\\Documents\\\\Projects", "say": "Открываю проекты" }
  ]
}
"""
