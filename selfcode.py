"""Бина правит свой код: карта кода, чтение функций, правки «было → стало» в копии проекта с тестами,
применение только после «да» пользователя, резервная копия перед каждой правкой и откат.

Сама Бина здесь ничего не решает: модель только предлагает текст правки, а всё остальное
(какие файлы можно трогать, проверка синтаксиса, тесты, запись на диск) делает этот модуль.
Нельзя трогать: тесты, этот файл, правила безопасности инструментов, сборку и папку _claude.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Optional

import paths

CODE_SUFFIXES = {".py", ".html", ".js", ".css"}
EDITABLE_EXTRA = {"story_bina.json", "README.md", "README.en.md"}  # текст, который тоже можно править
SKIP_DIRS = {".git", "backups", ".build-venv", "__pycache__", "BinaApp", "build", "dist", "electron",
             "node_modules", "selfcode", ".idea", ".vscode"}
PROTECTED_FILES = {"selfcode.py", "bts_permissions.json", "bts_dispatcher.py", "paths.py", "bina.spec",
                   "build_exe.py", "rebuild.py", ".gitignore"}
PROTECTED_DIRS = {"tests", "_claude", ".git", ".build-venv", "BinaApp", "electron"}
MAX_FILE_COPY = 8 * 1024 * 1024   # в песочницу не копируем большие файлы (модели, видео)
MAX_REMOVED_LINES = 300           # правка, которая удаляет больше строк, — не «маленькая правка»
TEST_TIMEOUT = 300
ATTEMPTS = 2                      # сколько раз модель может исправить свою правку после ошибки

BLOCK_RE = re.compile(r"^<{5,9} ?SEARCH\s*\n(.*?)^={5,9}\s*\n(.*?)^>{5,9} ?REPLACE\s*$", re.M | re.S)
NEED_RE = re.compile(r"NEED:\s*([\w./\\-]+(?::[\w.]+)?)")

EDIT_SYSTEM = (
    "Ты правишь исходный код программы «Бина» — это ты сама, голосовой ИИ-компаньон на Python. "
    "Тебе дана задача и фрагменты текущего кода. Внеси минимальную правку, которая решает задачу: "
    "не меняй ничего лишнего, не переписывай фрагменты целиком, сохраняй отступы, стиль и язык комментариев.\n"
    "Ответ: сначала одно-два предложения обычным текстом — что меняешь. Затем блоки правок строго в таком виде:\n\n"
    "путь/к/файлу.py\n<<<<<<< SEARCH\nточная копия нескольких строк текущего кода\n=======\nновые строки\n"
    ">>>>>>> REPLACE\n\n"
    "Правила: в SEARCH копируй строки из фрагмента символ в символ, с теми же отступами; бери 2–8 строк — "
    "столько, чтобы они встречались в файле ровно один раз. Несколько изменений — несколько блоков. "
    "Новый файл — пустой SEARCH. Файлы из папок tests и _claude, selfcode.py, paths.py и bts_* не трогай. "
    "Если по этим фрагментам задачу не решить и нужен другой кусок кода, напиши строку "
    "NEED: файл.py:ИмяФункции (или Класс.метод) и не пиши блоков."
)
PICK_FILES_SYSTEM = (
    "Ты помогаешь найти нужное место в коде программы «Бина». По задаче и списку модулей выбери до трёх файлов, "
    "где, скорее всего, нужный код, и придумай до восьми слов для поиска (имена функций, переменных, слова из "
    "текстов и комментариев, по-русски и по-английски). Ответь JSON: {\"files\": [...], \"words\": [...]}"
)
PICK_SYMBOLS_SYSTEM = (
    "Ты помогаешь найти нужное место в коде программы «Бина». По задаче и списку функций выбери до пяти, "
    "которые нужно прочитать (звёздочкой отмечены те, где встречаются слова поиска). "
    "Ответь JSON: {\"symbols\": [\"файл.py:Имя\", ...]}"
)
EXPLAIN_SYSTEM = (
    "Ты — Бина и объясняешь, как устроен твой собственный код. Отвечай по-русски, простыми словами и по делу, "
    "называй файлы и функции. Опирайся только на данные фрагменты; если ответа в них нет — так и скажи, "
    "ничего не выдумывай. Код показывай только если без него непонятно, коротко."
)


# ---------- где исходники и чем запускать тесты ----------

def source_root() -> Optional[Path]:
    """Папка с исходниками: рядом с этим файлом, а в Bina.exe — папка над BinaApp."""
    cands = []
    if os.environ.get("BINA_SOURCE"):
        cands.append(Path(os.environ["BINA_SOURCE"]))
    cfg = paths.DATA / "selfcode_root.txt"
    if cfg.exists():
        cands.append(Path(cfg.read_text(encoding="utf-8").strip().strip('"')))
    if paths.FROZEN:
        exe = Path(sys.executable).resolve().parent
        cands += [exe.parent, exe]
    else:
        cands.append(Path(__file__).resolve().parent)
    for c in cands:
        try:
            if (c / "engine.py").is_file() and (c / "tests").is_dir():
                return c.resolve()
        except OSError:
            continue
    return None


def _no_window() -> dict:
    return {"creationflags": 0x08000000} if os.name == "nt" else {}   # без мигающего окна консоли


def python_cmd() -> Optional[list]:
    if not paths.FROZEN:
        return [sys.executable]
    for cmd in (["py", "-3.12"], ["py", "-3"], ["python"]):
        exe = shutil.which(cmd[0])
        if not exe:
            continue
        try:
            r = subprocess.run([exe, *cmd[1:], "-c", "import sys"], capture_output=True, timeout=30, **_no_window())
            if r.returncode == 0:
                return [exe, *cmd[1:]]
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def run_tests(folder: Path) -> dict:
    """Все тесты проекта в папке folder. {'ok': bool|None, 'summary': str, 'fails': [..], 'tail': str}"""
    py = python_cmd()
    if not py:
        return {"ok": None, "summary": "тесты не запускались: не нашла Python (py -3.12)", "fails": [], "tail": ""}
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    env.pop("BINA_SOURCE", None)
    try:
        r = subprocess.run([*py, "-m", "unittest", "discover", "-s", "tests"], cwd=str(folder), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=TEST_TIMEOUT, env=env,
                           **_no_window())
    except subprocess.TimeoutExpired:
        return {"ok": False, "summary": f"тесты не уложились в {TEST_TIMEOUT} с", "fails": ["timeout"], "tail": ""}
    except OSError as e:
        return {"ok": None, "summary": f"тесты не запустились: {e}", "fails": [], "tail": ""}
    out = (r.stdout + "\n" + r.stderr).strip()
    lines = out.splitlines()
    fails = [l for l in lines if l.startswith(("FAIL:", "ERROR:"))]
    ran = next((l for l in reversed(lines) if l.startswith("Ran ")), "")
    last = lines[-1] if lines else ""
    ok = r.returncode == 0
    summary = (f"{ran}: {'всё прошло' if ok else last}" if ran else (last or "тесты ничего не вывели"))
    return {"ok": ok, "summary": summary, "fails": fails, "tail": out[-2500:]}


# ---------- карта кода ----------

def _doc_line(text: str) -> str:
    return (text or "").strip().split("\n")[0].strip()[:90]


def code_files(root: Path) -> list:
    """Файлы с кодом (относительные пути, через /), без тестов, сборки и служебных папок."""
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS or part in PROTECTED_DIRS for part in rel.parts[:-1]):
            continue
        if p.is_file() and p.suffix in CODE_SUFFIXES and len(rel.parts) <= 2:
            out.append(rel.as_posix())
    return out


def module_doc(root: Path, rel: str) -> str:
    p = root / rel
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if p.suffix == ".py":
        try:
            return _doc_line(ast.get_docstring(ast.parse(text)) or "")
        except SyntaxError:
            return "(синтаксическая ошибка)"
    m = re.search(r"<title>(.*?)</title>", text)
    return m.group(1).strip()[:90] if m else ""


def symbols(root: Path, rel: str) -> list:
    """[{'name', 'start', 'end', 'doc'}]: функции, классы, методы и большие константы (PERSONA_RU = ...)."""
    p = root / rel
    text = p.read_text(encoding="utf-8", errors="replace")
    out = []
    if p.suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append({"name": node.name, "start": node.lineno, "end": node.end_lineno,
                            "doc": _doc_line(ast.get_docstring(node) or "")})
            elif isinstance(node, ast.ClassDef):
                out.append({"name": node.name, "start": node.lineno, "end": node.lineno,
                            "doc": _doc_line(ast.get_docstring(node) or ""), "cls": True})
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        out.append({"name": f"{node.name}.{sub.name}", "start": sub.lineno, "end": sub.end_lineno,
                                    "doc": _doc_line(ast.get_docstring(sub) or "")})
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names = [t.id for t in targets if isinstance(t, ast.Name)]
                if names and names[0].isupper() and node.end_lineno - node.lineno >= 2:
                    out.append({"name": names[0], "start": node.lineno, "end": node.end_lineno, "doc": "константа"})
        return out
    lines = text.split("\n")
    marks = [(i + 1, m.group(1)) for i, l in enumerate(lines)
             for m in [re.search(r"\bfunction\s+([\w$]+)\s*\(|^\s*(?:const|let)\s+([\w$]+)\s*=\s*(?:async\s*)?\(", l)]
             if m and (m.group(1) or m.group(2))]
    marks = [(n, name or re.search(r"(?:const|let)\s+([\w$]+)", lines[n - 1]).group(1)) for n, name in marks]
    for k, (n, name) in enumerate(marks):
        end = marks[k + 1][0] - 1 if k + 1 < len(marks) else len(lines)
        out.append({"name": name, "start": n, "end": min(end, n + 120), "doc": ""})
    return out


def code_map(root: Path) -> str:
    rows = []
    for rel in code_files(root):
        try:
            n = (root / rel).read_text(encoding="utf-8", errors="replace").count("\n") + 1
        except OSError:
            continue
        doc = module_doc(root, rel)
        rows.append(f"{rel} ({n} стр.)" + (f" — {doc}" if doc else ""))
    return "\n".join(rows)


def file_index(root: Path, rel: str, words=(), limit: int = 0) -> str:
    """Список функций файла; со звёздочкой — где встречаются слова поиска. limit — предел длины в символах."""
    lines = (root / rel).read_text(encoding="utf-8", errors="replace").split("\n")
    rows = []
    for s in symbols(root, rel):
        body = "\n".join(lines[s["start"] - 1:s["end"]]).lower()
        hit = any(w in body for w in words)
        doc = f" — {s['doc'][:60]}" if s["doc"] else ""
        rows.append((hit, f"{'*' if hit else ' '} {rel}:{s['name']} [{s['start']}–{s['end']}]{doc}"))
    text = "\n".join(r for _, r in rows)
    if limit and len(text) > limit:   # длинный файл: сначала те, где есть слова поиска
        keep, size = [], 0
        for hit, r in sorted(rows, key=lambda x: not x[0]):
            if size + len(r) > limit:
                break
            keep.append(r)
            size += len(r) + 1
        text = "\n".join(keep) + "\n…(список обрезан)"
    return text


def keywords(text: str) -> list:
    """Слова для поиска из задачи: длинные слова, у русских — основа без окончания."""
    out = []
    for w in re.findall(r"[A-Za-z_][\w]{3,}|[а-яё]{4,}", text.lower()):
        w = w[:6] if re.match(r"[а-яё]", w) else w
        if w not in out:
            out.append(w)
    return out[:12]


def read_symbol(root: Path, ref: str, budget: int, words=()) -> Optional[dict]:
    """ref = 'engine.py:Bina.run_command' (или просто 'engine.py'). Длинную функцию отдаём кусками вокруг слов поиска."""
    rel, _, name = ref.replace("\\", "/").partition(":")
    rel = rel.strip()
    p = root / rel
    if not _inside(root, p) or not p.is_file():
        return None
    lines = p.read_text(encoding="utf-8", errors="replace").split("\n")
    if name:
        sym = next((s for s in symbols(root, rel) if s["name"] == name), None)
        if not sym:
            sym = next((s for s in symbols(root, rel) if s["name"].split(".")[-1] == name.split(".")[-1]), None)
        if not sym:
            return None
        start, end = sym["start"], sym["end"]
        if sym.get("cls"):
            end = start + 15
    else:
        start, end = 1, len(lines)
    # декораторы и комментарий прямо над функцией тоже нужны
    while start > 1 and lines[start - 2].lstrip().startswith(("@", "#")):
        start -= 1
    body = lines[start - 1:end]
    text = "\n".join(body)
    if len(text) <= budget:
        return {"ref": f"{rel}:{name}" if name else rel, "file": rel, "start": start, "end": end, "text": text}
    hits = [i for i, l in enumerate(body) if any(w in l.lower() for w in words)] or [0]
    keep = set()
    for h in hits:
        keep.update(range(max(0, h - 12), min(len(body), h + 13)))
    keep.update(range(0, min(len(body), 6)))
    parts, prev, size = [], -2, 0
    for i in sorted(keep):
        if i != prev + 1:
            parts.append("    # …")
        parts.append(body[i])
        size += len(body[i]) + 1
        prev = i
        if size > budget:
            parts.append("    # …(обрезано)")
            break
    return {"ref": f"{rel}:{name}" if name else rel, "file": rel, "start": start, "end": end,
            "text": "\n".join(parts), "cut": True}


# ---------- правки «было → стало» ----------

def _read(p: Path) -> str:
    """Текст файла с переводами строк \n (файлы с CRLF при записи останутся CRLF)."""
    return p.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _write(p: Path, text: str) -> None:
    crlf = p.exists() and b"\r\n" in p.read_bytes()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))


def _inside(root: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def editable(root: Path, rel: str) -> Optional[str]:
    """None, если файл можно править; иначе — почему нельзя."""
    rel = rel.replace("\\", "/").strip()
    p = root / rel
    if not rel or rel.startswith("/") or ".." in Path(rel).parts or not _inside(root, p):
        return "файл вне папки Бины"
    parts = Path(rel).parts
    if parts[0] in PROTECTED_DIRS or any(x in SKIP_DIRS for x in parts):
        return f"папку {parts[0]} менять нельзя"
    if Path(rel).name in PROTECTED_FILES:
        return f"{Path(rel).name} менять нельзя"
    if Path(rel).suffix not in CODE_SUFFIXES and Path(rel).name not in EDITABLE_EXTRA:
        return f"файлы {Path(rel).suffix or 'без расширения'} я не правлю"
    return None


def parse_blocks(reply: str) -> list:
    """[{'file', 'search', 'replace'}] из ответа модели."""
    blocks = []
    for m in BLOCK_RE.finditer(reply):
        before = reply[:m.start()].rstrip("\n").split("\n")
        name = ""
        for line in reversed(before[-4:]):
            line = line.strip()
            if not line or line.startswith("```"):
                continue
            line = re.sub(r"^(файл|file|path|путь)\s*[:：]\s*", "", line.strip("#*` "), flags=re.I).strip("`* ")
            if re.fullmatch(r"[\w./\\-]+\.\w+", line):
                name = line.replace("\\", "/")
            break
        if not name and blocks:   # второй блок подряд без имени — тот же файл
            name = blocks[-1]["file"]
        blocks.append({"file": name, "search": m.group(1), "replace": m.group(2)})
    return blocks


def _indent(s: str) -> str:
    return s[:len(s) - len(s.lstrip())]


def apply_block(text: str, search: str, replace: str):
    """(новый текст, None) или (None, ошибка). Сначала точное совпадение, потом без учёта пробелов по краям строк."""
    if search.strip() == "":
        return None, "пустой SEARCH для существующего файла"
    n = text.count(search)
    if n == 1:
        return text.replace(search, replace, 1), None
    if n > 1:
        return None, "этот кусок встречается в файле несколько раз — нужно взять строк побольше"
    src = text.split("\n")
    want = [l for l in search.rstrip("\n").split("\n")]
    while want and not want[0].strip():
        want.pop(0)
    while want and not want[-1].strip():
        want.pop()
    if not want:
        return None, "пустой SEARCH"
    key = [l.strip() for l in want]
    found = [i for i in range(len(src) - len(want) + 1) if [l.strip() for l in src[i:i + len(want)]] == key]
    if not found:
        return None, "не нашла в файле эти строки: " + want[0].strip()[:80]
    if len(found) > 1:
        return None, "этот кусок встречается в файле несколько раз — нужно взять строк побольше"
    i = found[0]
    have, got = _indent(src[i]), _indent(want[0])
    new = []
    for line in replace.rstrip("\n").split("\n"):
        if line.strip() and got and line.startswith(got):
            line = have + line[len(got):]
        elif line.strip() and not got:
            line = have + line
        new.append(line)
    return "\n".join(src[:i] + new + src[i + len(want):]), None


def check_syntax(rel: str, text: str) -> Optional[str]:
    if not rel.endswith(".py"):
        return None
    try:
        compile(text, rel, "exec")
        return None
    except SyntaxError as e:
        return f"{rel}, строка {e.lineno}: {e.msg}"


def build_changes(root: Path, blocks: list):
    """Применяет блоки к тексту в памяти. (orig {rel: text|None}, new {rel: text}, [ошибки])."""
    orig, new, errors = {}, {}, []
    for k, b in enumerate(blocks, 1):
        rel = b["file"]
        if not rel:
            errors.append(f"блок {k}: не указан файл")
            continue
        why = editable(root, rel)
        if why:
            errors.append(f"блок {k} ({rel}): {why}")
            continue
        p = root / rel
        if rel not in new:
            orig[rel] = _read(p) if p.exists() else None
            new[rel] = orig[rel]
        if new[rel] is None:
            if b["search"].strip():
                errors.append(f"блок {k}: файла {rel} нет")
                continue
            new[rel] = b["replace"]
            continue
        if not b["search"].strip():
            errors.append(f"блок {k}: файл {rel} уже есть, а SEARCH пустой")
            continue
        text, err = apply_block(new[rel], b["search"], b["replace"])
        if err:
            errors.append(f"блок {k} ({rel}): {err}")
        else:
            new[rel] = text
    for rel, text in new.items():
        if text is None:
            continue
        err = check_syntax(rel, text)
        if err:
            errors.append("синтаксическая ошибка: " + err)
    removed = sum(1 for rel in new for l in difflib.ndiff((orig[rel] or "").split("\n"), (new[rel] or "").split("\n"))
                  if l.startswith("- "))
    if removed > MAX_REMOVED_LINES:
        errors.append(f"правка удаляет {removed} строк — это уже не маленькая правка, такое лучше делать с Claude")
    return orig, {r: t for r, t in new.items() if t is not None and t != orig[r]}, errors


def make_diff(orig: dict, new: dict, max_lines: int = 160) -> str:
    out = []
    for rel, text in new.items():
        a = (orig.get(rel) or "").splitlines()
        out += list(difflib.unified_diff(a, text.splitlines(), f"{rel} (было)", f"{rel} (стало)", n=2, lineterm=""))
    if len(out) > max_lines:
        out = out[:max_lines] + [f"… ещё {len(out) - max_lines} строк"]
    return "\n".join(out)


def _sha(text) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()


def copy_project(root: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    skip_abs = {(paths.DATA / "selfcode").resolve()}

    def ignore(folder, names):
        out = set()
        for n in names:
            p = Path(folder) / n
            if n in SKIP_DIRS or p.resolve() in skip_abs:
                out.add(n)
            elif p.is_file():
                try:
                    if p.stat().st_size > MAX_FILE_COPY or n.endswith((".pyc", ".log")):
                        out.add(n)
                except OSError:
                    out.add(n)
        return out
    shutil.copytree(root, dest, ignore=ignore)


# ---------- мастерская ----------

def _json(text: str) -> dict:
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {}
    except (ValueError, TypeError):
        m = re.search(r"\{.*\}", text or "", re.S)
        try:
            return json.loads(m.group(0)) if m else {}
        except ValueError:
            return {}


class Workshop:
    """Состояние правок: подготовленная правка ждёт «/применить», применённые лежат в резервных копиях."""

    def __init__(self, ask: Callable[[str, str], str], ask_json: Callable[[str, str], str],
                 budget: Callable[[], int], root: Optional[Path] = None, data: Optional[Path] = None,
                 tests: Callable[[Path], dict] = run_tests):
        self.ask, self.ask_json, self.budget, self.tests = ask, ask_json, budget, tests
        self._root = root
        self._data = data
        self.patch: Optional[dict] = None

    @property
    def root(self) -> Optional[Path]:
        return self._root or source_root()

    @property
    def data(self) -> Path:
        d = self._data or (paths.DATA / "selfcode")
        d.mkdir(parents=True, exist_ok=True)
        return d

    # --- поиск нужного кода ---
    def gather(self, task: str, progress=lambda s: None) -> list:
        root = self.root
        words = keywords(task)
        mods = []
        for rel in code_files(root):
            try:
                body = (root / rel).read_text(encoding="utf-8", errors="replace").lower()
            except OSError:
                continue
            hits = sum(body.count(w) for w in words)
            doc = module_doc(root, rel)
            mods.append(f"{rel}" + (f" — {doc}" if doc else "") + (f" [совпадений: {hits}]" if hits else ""))
        pick = _json(self.ask_json(PICK_FILES_SYSTEM, f"Задача: {task}\n\nМодули:\n" + "\n".join(mods)))
        files = [f.strip().replace("\\", "/") for f in pick.get("files", []) if isinstance(f, str)]
        files = [f for f in files if (root / f).is_file() and _inside(root, root / f)][:3]
        words += [w.lower() for w in pick.get("words", []) if isinstance(w, str) and len(w) >= 3]
        if not files:   # модель не выбрала — берём файлы с наибольшим числом совпадений
            ranked = sorted(code_files(root), key=lambda r: -sum(
                (root / r).read_text(encoding="utf-8", errors="replace").lower().count(w) for w in words))
            files = ranked[:2]
        progress("смотрю: " + ", ".join(files))
        per = max(1500, int(self.budget() * 0.9 / max(1, len(files))))
        index = "\n\n".join(file_index(root, f, words, limit=per) for f in files)
        pick = _json(self.ask_json(PICK_SYMBOLS_SYSTEM, f"Задача: {task}\n\nФункции:\n{index}"))
        refs = [r for r in pick.get("symbols", []) if isinstance(r, str)][:5]
        if not refs:   # запасной вариант: функции, где есть слова поиска
            refs = [ln.strip()[2:].split(" [")[0] for ln in index.split("\n") if ln.startswith("*")][:4]
        return self.read_refs(refs, words)

    def read_refs(self, refs: list, words, have: Optional[list] = None) -> list:
        root, budget = self.root, self.budget()
        out = list(have or [])
        used = sum(len(x["text"]) for x in out)
        for ref in refs:
            if any(x["ref"] == ref for x in out):
                continue
            left = budget - used
            if left < 600:
                break
            frag = read_symbol(root, ref, left, words)
            if frag and frag["text"].strip():
                out.append(frag)
                used += len(frag["text"])
        return out

    @staticmethod
    def show(frags: list) -> str:
        return "\n\n".join(f"### {f['file']} — {f['ref'].partition(':')[2] or 'файл целиком'} "
                           f"(строки {f['start']}–{f['end']}{', показаны куски' if f.get('cut') else ''})\n"
                           f"```\n{f['text']}\n```" for f in frags)

    # --- 1. читает себя ---
    def explain(self, question: str, progress=lambda s: None) -> str:
        if not self.root:
            return "[не нашла свои исходники: рядом с программой нет engine.py и папки tests]"
        frags = self.gather(question, progress)
        if not frags:
            return "[не нашла подходящего кода]"
        progress("читаю: " + ", ".join(f["ref"] for f in frags))
        return self.ask(EXPLAIN_SYSTEM, f"Вопрос: {question}\n\nФрагменты моего кода:\n\n{self.show(frags)}")

    # --- 2. предлагает правку ---
    def prepare(self, task: str, progress=lambda s: None) -> dict:
        """Готовит правку и проверяет её в копии проекта. Ничего в настоящих файлах не меняет."""
        root = self.root
        if not root:
            return {"ok": False, "text": "[не нашла свои исходники: рядом с программой нет engine.py и папки tests]"}
        self.patch = None
        words = keywords(task)
        frags = self.gather(task, progress)
        if not frags:
            return {"ok": False, "text": "[не нашла, где в коде это делается — уточни задачу]"}
        progress("читаю: " + ", ".join(f["ref"] for f in frags))
        feedback, last_err, extra_tries = "", "", 1
        attempt = 0
        while attempt < ATTEMPTS:
            attempt += 1
            prompt = f"Задача: {task}\n\nТекущий код:\n\n{self.show(frags)}"
            if feedback:
                prompt += f"\n\nПрошлая попытка не подошла:\n{feedback}\nНапиши блоки заново (к исходному коду выше)."
            progress("пишу правку" + (f" (попытка {attempt})" if attempt > 1 else ""))
            reply = self.ask(EDIT_SYSTEM, prompt)
            blocks = parse_blocks(reply)
            need = NEED_RE.findall(reply)
            if not blocks and need and extra_tries:
                extra_tries -= 1
                attempt -= 1
                frags = self.read_refs(need, words, frags)
                progress("дочитываю: " + ", ".join(need))
                continue
            if not blocks:
                last_err = "в ответе нет блоков правки"
                feedback = last_err + ". Нужен формат: файл, <<<<<<< SEARCH, =======, >>>>>>> REPLACE."
                continue
            orig, new, errors = build_changes(root, blocks)
            if not errors and not new:
                errors = ["правка ничего не меняет"]
            if errors:
                last_err = "; ".join(errors)
                feedback = "\n".join(errors)
                continue
            progress("проверяю тестами в копии проекта")
            res = self.check(orig, new)
            if res["ok"] is False and not res.get("broken_before"):
                last_err = "тесты не прошли: " + "; ".join(res["fails"][:5])
                feedback = "После правки упали тесты:\n" + res["tail"][-1500:]
                continue
            note = reply[:reply.find("<<<<<<<")] if "<<<<<<<" in reply else reply
            note = re.sub(r"\n?[\w./\\-]+\.\w+\s*$", "", note.replace("```", "").strip()).strip()[:600]
            self.patch = {"task": task, "orig": orig, "new": new, "sha": {r: _sha(t) for r, t in orig.items()},
                          "note": note, "tests": res, "time": time.time()}
            return {"ok": True, "patch": self.patch, "diff": make_diff(orig, new)}
        return {"ok": False, "text": f"[не получилось сделать правку: {last_err}]"}

    def check(self, orig: dict, new: dict) -> dict:
        root, box = self.root, self.data / "sandbox"
        copy_project(root, box)
        for rel, text in new.items():
            _write(box / rel, text)
        res = self.tests(box)
        if res["ok"] is False:   # падали ли эти тесты и без правки?
            copy_project(root, box)
            base = self.tests(box)
            if base["ok"] is False and set(res["fails"]) <= set(base["fails"]):
                res["broken_before"] = True
                res["summary"] += " (эти же тесты падали и до правки)"
        shutil.rmtree(box, ignore_errors=True)
        return res

    # --- 3. применяет после «да» ---
    def apply(self) -> str:
        p, root = self.patch, self.root
        if not p:
            return "[нет подготовленной правки: сначала /правка что изменить]"
        for rel, h in p["sha"].items():
            cur = _read(root / rel) if (root / rel).exists() else None
            if _sha(cur) != h:
                self.patch = None
                return f"[файл {rel} изменился, пока правка ждала, — подготовь её заново]"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bdir = self.data / "backups" / stamp
        k = 1
        while bdir.exists():
            k += 1
            bdir = self.data / "backups" / f"{stamp}-{k}"
        (bdir / "files").mkdir(parents=True)
        created = []
        for rel, text in p["orig"].items():
            if rel not in p["new"]:
                continue
            if text is None:
                created.append(rel)
            else:
                _write(bdir / "files" / rel, text)
        manifest = {"task": p["task"], "time": stamp, "files": sorted(p["new"]), "created": created,
                    "after": {r: _sha(t) for r, t in p["new"].items()}, "undone": False}
        (bdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        for rel, text in p["new"].items():
            _write(root / rel, text)
        self.patch = None
        self._journal({"event": "applied", "task": p["task"], "files": sorted(p["new"]), "backup": bdir.name})
        files = ", ".join(sorted(p["new"]))
        return (f"[правка внесена: {files}. Резервная копия: {bdir.name}, отменить — /откат."
                "]")

    def discard(self) -> str:
        had, self.patch = self.patch is not None, None
        return "[правка отброшена, файлы не менялись]" if had else "[нет подготовленной правки]"

    def backups(self) -> list:
        d = self.data / "backups"
        out = []
        for b in sorted(d.iterdir()) if d.exists() else []:
            try:
                out.append((b, json.loads((b / "manifest.json").read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                continue
        return out

    def undo(self) -> str:
        root = self.root
        live = [(b, m) for b, m in self.backups() if not m.get("undone")]
        if not live:
            return "[нечего откатывать]"
        bdir, m = live[-1]
        for rel, h in m.get("after", {}).items():
            cur = _read(root / rel) if (root / rel).exists() else None
            if _sha(cur) != h:
                return (f"[не откатываю: {rel} менялся уже после этой правки. Старая версия лежит в "
                        f"{bdir / 'files'}]")
        for rel in m["files"]:
            if rel in m.get("created", []):
                (root / rel).unlink(missing_ok=True)
            else:
                _write(root / rel, _read(bdir / "files" / rel))
        m["undone"] = True
        m["undone_at"] = time.strftime("%Y%m%d-%H%M%S")
        (bdir / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
        self._journal({"event": "undone", "task": m["task"], "backup": bdir.name})
        return f"[откатила правку «{m['task'][:80]}»: {', '.join(m['files'])}]"

    def history(self, n: int = 10, applied=lambda stamp: None) -> str:
        """applied(время) — вошло ли изменение, сделанное тогда, в собранную программу (None — неизвестно)."""
        def state(m):
            ok = applied(m.get("undone_at") or m["time"])
            return "" if ok is None else "  [в программе]" if ok else "  [ждёт пересборки: /обновить]"

        rows = [f"{m['time']}  {'↩ откачена  ' if m.get('undone') else ''}{m['task'][:90]}  ({', '.join(m['files'])})"
                + state(m)
                for _, m in self.backups()[-n:]]
        return "\n".join(rows) if rows else "[правок ещё не было]"

    def _journal(self, ev: dict) -> None:
        ev["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(self.data / "journal.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
