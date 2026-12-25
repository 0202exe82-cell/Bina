"""Руководства по программам: какие программы знаем, где лежат их справки и как их прочитать.

Папка «Руководства» в папке данных Бины, по подпапке на программу (Компас, Blender, KiCad, VS Code). Внутри —
txt, md, html, pdf, docx, chm (справка Windows; распаковывается встроенной в Windows hh.exe), zip с html. Справку
Компаса Бина находит сама в папке установки ASCON.

Указатель и поиск — общие с базой знаний (knowledge.py). Здесь же грубый русский стемминг для обоих: «скругление»,
«скруглить» и «скруглять» совпадут. Если ответа в руководствах нет, вопрос записывается в
Руководства/_не_найдено.txt, чтобы можно было дописать руководство.
"""
from __future__ import annotations

import html as html_mod
import re
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

PROGRAMS = {
    "Компас": {"words": r"компас\w*|kompas|аскон|ascon", "exe": ("kompas.exe", "kompas3d.exe")},
    "Blender": {"words": r"blender|блендер\w*", "exe": ("blender.exe",)},
    "KiCad": {"words": r"kicad|кикад\w*|pcbnew|eeschema", "exe": ("kicad.exe", "pcbnew.exe", "eeschema.exe")},
    "VS Code": {"words": r"vs ?code|vscode|visual studio|вс ?код\w*|вскод\w*", "exe": ("code.exe",)},
}
MISSES = "_не_найдено.txt"
STOP = set("""а без бы был была были было в во вот все всё вы где да для до его ее её если есть еще ещё же за и из
или им их к как ко когда кто ли либо мне мной могу можно мой моя на над нам не нет ни но ну о об однако он она
они оно от по под при про с со так также там то того тоже только том ты у уже хочу чем что чтобы эта эти это я
бина подскажи подскажите помоги помогите пожалуйста скажи расскажи объясни сделать делать нужно надо мне
программе программа программы the a an to of in on for and or is how what""".split())
ENDINGS = sorted("""ировании ированием ирование ировать ированный ованием ование овать
ениями ениях ением ениям ение ения ении ению ений аниями аниях анием ание ания ании анию аний
ость ости остью остей ами ями ого его ому ему ыми ими ией ией иям иях ия ие ии ию ий ой ей ый ая яя ое ее ые
ов ев ам ям ах ях ом ем ую юю ить ять еть ать уть ется ится ает яет ует еет ают яют уют еют ит ет ут ют ат ят
ешь ишь ем им ть ся сь а я о е ы и у ю ь""".split(),
                 key=len, reverse=True)


def stem(word: str) -> str:
    w = word.lower().replace("ё", "е")
    if not re.match(r"[а-я]", w):
        return w
    for end in ENDINGS:
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[:-len(end)]
    return w


def tokens(text: str) -> list:
    return [stem(w) for w in re.findall(r"[a-zа-яё0-9]+", text.lower()) if w not in STOP and len(w) > 1]


def program_in(text: str) -> str:
    low = (text or "").lower()
    for name, p in PROGRAMS.items():
        if re.search(p["words"], low):
            return name
    return ""


QUESTION = re.compile(r"\?|(?<![а-яё])(где|как|какой|какая|какие|каким|зачем|что значит|почему|можно ли)(?![а-яё])",
                      re.I)


def wants_manual(text: str) -> bool:
    """Вопрос о программе, даже без «помоги»: «где в блендере модификаторы?»."""
    return bool(program_in(text) and QUESTION.search(text))


def program_of_exe(exe: str) -> str:
    exe = (exe or "").lower()
    for name, p in PROGRAMS.items():
        if exe in p["exe"]:
            return name
    return ""


# ---------- чтение файлов ----------
class _Html(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.title, self._skip, self._in_title = [], "", 0, False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in ("p", "br", "li", "tr", "div", "h1", "h2", "h3", "h4"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.out.append(data)


def decode(raw: bytes) -> str:
    m = re.search(rb"charset=[\"']?([a-z0-9_-]+)", raw[:2000], re.I)
    for enc in ([m.group(1).decode()] if m else []) + ["utf-8", "cp1251"]:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", "replace")


def html_text(raw: bytes) -> tuple:
    p = _Html()
    try:
        p.feed(decode(raw))
    except Exception:
        pass
    return html_mod.unescape(p.title).strip(), html_mod.unescape("".join(p.out))


def decompile_chm(chm: Path, out: Path) -> bool:
    """hh.exe -decompile — есть в любой Windows. Пути с пробелами hh.exe не понимает, поэтому файл сначала
    копируется во временную папку без пробелов; если не вышло — пробуем WinRAR или 7-Zip, если стоят."""
    if sys.platform != "win32":
        return False
    import os
    import shutil
    out.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    tmp = Path(tempfile.mkdtemp(prefix="binachm"))
    try:
        src = tmp / "help.chm"
        shutil.copyfile(chm, src)
        dst = tmp / "out"
        dst.mkdir()
        windir = Path(os.environ.get("WINDIR", "C:/Windows"))
        tools = [[str(windir / "hh.exe"), "-decompile", str(dst), str(src)]]
        for exe in ("C:/Program Files/WinRAR/WinRAR.exe", "C:/Program Files/7-Zip/7z.exe"):
            if Path(exe).exists():
                tools.append([exe, "x", "-y", "-ibck", str(src), str(dst) + "\\"] if "WinRAR" in exe
                             else [exe, "x", "-y", f"-o{dst}", str(src)])
        for cmd in tools:
            try:
                subprocess.run(cmd, timeout=300, creationflags=flags)
            except (OSError, subprocess.SubprocessError):
                continue
            if any(dst.rglob("*.htm*")):
                for h in dst.rglob("*.htm*"):
                    target = out / h.relative_to(dst)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(h, target)
                return True
        return False
    except OSError:
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def kompas_help() -> list:
    """Справка Компаса из папки установки (ASCON): основная — Help/*.zip (HTML в архиве), справки библиотек —
    *.chm. Справка для программистов (SDK) и английские версии пропускаются."""
    found = []
    for base in (Path("C:/Program Files/ASCON"), Path("C:/Program Files (x86)/ASCON")):
        if not base.exists():
            continue
        try:
            for ver in base.iterdir():
                found += sorted((ver / "Help").glob("*.zip"))
                found += [p for p in sorted((ver / "Libs").glob("*/*.chm"))
                          if p.stat().st_size > 50_000 and not re.search(r"_enu|sdk|api", p.name, re.I)]
        except OSError:
            pass
    return found


def html_pages(path: Path):
    """Страницы справки .zip или .chm: (заголовок, текст)."""
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if name.lower().endswith((".htm", ".html")):
                    title, text = html_text(z.read(name))
                    yield title or Path(name).stem, text
        return
    with tempfile.TemporaryDirectory(prefix="binahelp", ignore_cleanup_errors=True) as tmp:
        if not decompile_chm(path, Path(tmp)):
            raise ValueError("справку .chm не удалось распаковать")
        for page in sorted(Path(tmp).rglob("*.htm*")):
            title, text = html_text(page.read_bytes())
            yield title or page.stem, text


# ---------- папка «Руководства» ----------
def aliases(prog: str) -> list:
    """Как ещё называют программу: эти слова добавляются в указатель к каждому её фрагменту."""
    words = re.sub(r"\\w\*|[?|]", " ", PROGRAMS[prog]["words"])
    return list(dict.fromkeys(tokens(f"{prog} {words}")))


def ensure_folders(root: Path) -> None:
    try:
        for name in PROGRAMS:
            (root / name).mkdir(parents=True, exist_ok=True)
        readme = root / "README.txt"
        if not readme.exists():
            readme.write_text(
                "Кладите сюда руководства по программам — каждое в папку своей программы.\n"
                "Подходят txt, md, html, pdf (с текстом), docx, chm, zip с html. Свои заметки — в .txt.\n"
                "Бина сначала ищет ответ здесь и только потом в интернете.\n"
                f"Вопросы, на которые здесь ответа не нашлось, она записывает в {MISSES}.\n", encoding="utf-8")
    except OSError:
        pass


def note_miss(root: Path, question: str, prog: str) -> None:
    try:
        ensure_folders(root)
        with open(root / MISSES, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M}  [{prog or '?'}]  {question.strip()}\n")
    except OSError:
        pass
