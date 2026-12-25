"""Песочница Бины — единственная папка, в которую ей разрешено писать.

Границу даёт не отдельный диск, а проверка пути: он сначала полностью
разрешается (".." , симлинки, junction-точки Windows), и только потом
сравнивается с корнем. Проверка «по строке» обходится через
D:\\Bina\\out\\..\\..\\Windows, а junction-точка внутри песочницы уводит
куда угодно.

Корень задаётся в настройках ключом "sandbox" (команда /песочница).
Пока он не задан, песочница выключена: enabled() возвращает False,
и инструменты записи должны отказываться работать.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import paths

MIN_FREE_MB = 512  # ниже этого порога запись отклоняется

# Подпапки песочницы и что в них лежит.
LAYOUT: dict[str, str] = {
    "in": "входящие: фото счётчиков, документы на распознавание",
    "out": "готовое: таблицы, рефераты, отчёты",
    "work": "рабочие копии проекта для /правка и прогона тестов",
    "backups": "резервные копии перед правками",
    "logs": "журналы вызовов инструментов",
    "tmp": "временное, чистится автоматически",
    "quarantine": "убранное из «Загрузок» — вместо удаления",
    "models": "веса моделей",
}

# Зарезервированные имена устройств Windows: открытие такого «файла»
# обращается к устройству, а не к диску.
_WIN_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_ROOT: Path | None = None  # кэш; задаётся через configure()/load()


class SandboxError(Exception):
    """Любая ошибка песочницы."""


class PathOutside(SandboxError):
    """Путь ведёт за пределы разрешённой области."""


# ---------- служебное ----------

def _real(p: str | os.PathLike) -> Path:
    """Полное разрешение пути: симлинки, junction-точки, «..», регистр диска."""
    return Path(os.path.realpath(os.path.abspath(os.fspath(p))))


def _inside(child: Path, parent: Path) -> bool:
    """child внутри parent или равен ему. На Windows регистр не важен."""
    c, p = str(child), str(parent)
    if os.name == "nt":
        c, p = c.casefold(), p.casefold()
    return c == p or c.startswith(p.rstrip("\\/") + os.sep)


def _check_name(p: Path) -> None:
    """Отсечь имена, которые на Windows значат не то, чем выглядят."""
    for i, part in enumerate(p.parts):
        if "\x00" in part:
            raise SandboxError("нулевой байт в пути")
        if i == 0:
            continue  # корень или буква диска: «D:\\», «/»
        if part.split(".")[0].strip().upper() in _WIN_RESERVED:
            raise SandboxError(f"зарезервированное имя устройства: {part}")
        if ":" in part:
            raise SandboxError(f"альтернативный поток данных запрещён: {part}")


# ---------- корень ----------

def load(value: str | None) -> None:
    """Задать корень из настроек при запуске. Пустое значение выключает песочницу."""
    global _ROOT
    value = (value or "").strip().strip('"')
    if not value:
        _ROOT = None
        return
    try:
        rp = _check_root(value)
    except SandboxError:
        _ROOT = None  # неверный путь в настройках не должен ронять запуск
        return
    # Диск могли отключить или настройку перенести на другой компьютер:
    # тогда песочница просто выключена, а не падает при первой записи.
    _ROOT = rp if (rp.exists() or rp.parent.exists()) else None


def _check_root(value: str) -> Path:
    raw = os.path.expandvars(os.path.expanduser(value.strip().strip('"')))
    if not os.path.isabs(raw):
        raise SandboxError("путь должен быть полным, например D:\\Bina")
    rp = _real(raw)
    _check_name(rp)
    if rp.parent == rp:
        raise SandboxError("корнем песочницы не может быть корень диска")
    if _inside(_real(paths.DATA), rp):
        raise SandboxError("внутри песочницы окажется сама программа — выбери отдельную папку")
    home = _real(Path.home())
    for risky in (home, _real(Path(os.environ.get("SystemRoot", "C:\\Windows")))):
        if rp == risky:
            raise SandboxError(f"нельзя делать песочницей {risky}")
    return rp


def root() -> Path | None:
    return _ROOT


def enabled() -> bool:
    return _ROOT is not None


def _require() -> Path:
    if _ROOT is None:
        raise SandboxError("песочница не настроена: укажи папку командой /песочница D:\\Bina")
    return _ROOT


def configure(value: str) -> Path:
    """Проверить путь, создать разметку и запомнить корень. Возвращает корень."""
    global _ROOT
    rp = _check_root(value)
    _ROOT = rp
    ensure_layout()
    return rp


def off() -> None:
    global _ROOT
    _ROOT = None


# ---------- разметка ----------

def ensure_layout() -> list[Path]:
    """Создать корень и подпапки. Возвращает то, что создала."""
    rp = _require()
    created: list[Path] = []
    for d in (rp, *(rp / n for n in LAYOUT)):
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)
            created.append(d)
    readme = rp / "README.txt"
    if not readme.exists():
        lines = ["Рабочая папка Бины. Создана автоматически, её можно удалить целиком.", ""]
        lines += [f"{n:<11} — {d}" for n, d in LAYOUT.items()]
        try:
            readme.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass
    return created


# ---------- пути ----------

def resolve_write(p: str | os.PathLike) -> Path:
    """Путь для записи. Только внутри корня песочницы."""
    rp = _require()
    target = _real(p)
    _check_name(target)
    if not _inside(target, rp):
        raise PathOutside(f"запись разрешена только внутри {rp}")
    free = free_mb()
    if free < MIN_FREE_MB:
        raise SandboxError(f"на диске песочницы осталось {free} МБ (порог {MIN_FREE_MB} МБ)")
    return target


def resolve_read(p: str | os.PathLike) -> Path:
    """Путь для чтения: песочница или папка самой программы."""
    target = _real(p)
    _check_name(target)
    allowed = [_real(paths.DATA)] + ([_ROOT] if _ROOT else [])
    if not any(_inside(target, a) for a in allowed):
        raise PathOutside("чтение этого пути не разрешено")
    return target


def area(name: str, *parts: str) -> Path:
    """Путь внутри подпапки: sandbox.area("out", "отчёт.xlsx")."""
    if name not in LAYOUT:
        raise SandboxError(f"нет такой области песочницы: {name}")
    return resolve_write(_require().joinpath(name, *parts))


# ---------- место ----------

def free_mb() -> int:
    try:
        return shutil.disk_usage(_require()).free // (1024 * 1024)
    except OSError as exc:
        raise SandboxError(f"не удалось проверить место на диске: {exc}") from exc


# ---------- запись ----------

def write_text(p: str | os.PathLike, text: str) -> Path:
    """Запись через временный файл: обрыв не портит предыдущую версию."""
    target = resolve_write(p)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".part{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return target


def write_bytes(p: str | os.PathLike, data: bytes) -> Path:
    target = resolve_write(p)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".part{os.getpid()}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return target


def read_text(p: str | os.PathLike) -> str:
    return resolve_read(p).read_text(encoding="utf-8")


# ---------- временные файлы ----------

def tmp_path(suffix: str = "") -> Path:
    return area("tmp", f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}{suffix}")


def clean_tmp(older_than_hours: float = 24) -> int:
    """Убрать старое из tmp. Возвращает число удалённых объектов."""
    if not enabled():
        return 0
    tmp = _require() / "tmp"
    if not tmp.is_dir():
        return 0
    cutoff = time.time() - older_than_hours * 3600
    removed = 0
    for item in tmp.iterdir():
        try:
            if item.stat().st_mtime >= cutoff:
                continue
            if item.is_dir() and not item.is_symlink():
                shutil.rmtree(item)
            else:
                item.unlink()
            removed += 1
        except OSError:
            continue
    return removed


# ---------- журнал ----------

def log_path() -> Path:
    return _require() / "logs" / "tools.jsonl"


def log(tool: str, args: dict, result: str) -> None:
    """Одна строка на вызов инструмента. Журнал не должен ломать работу."""
    if not enabled():
        return
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool": tool,
        "args": args,
        "result": str(result)[:500],
    }
    try:
        p = log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_log(limit: int | None = None) -> list[dict]:
    if not enabled() or not log_path().exists():
        return []
    out: list[dict] = []
    try:
        with log_path().open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return out[-limit:] if limit else out


# ---------- сведения ----------

def info() -> str:
    if not enabled():
        return ("Песочница не настроена. Укажи отдельную папку: /песочница D:\\Bina — "
                "только в неё мне будет разрешено писать.")
    rp = _require()
    lines = [f"Песочница: {rp}", f"Свободно: {free_mb() / 1024:.1f} ГиБ (порог {MIN_FREE_MB} МБ)"]
    for name, what in LAYOUT.items():
        d = rp / name
        try:
            count = sum(1 for _ in d.iterdir()) if d.is_dir() else 0
            lines.append(f"  {name:<11} {count:>4} объектов — {what}")
        except OSError:
            lines.append(f"  {name:<11}    ? — {what}")
    calls = len(read_log())
    lines.append(f"Вызовов в журнале: {calls}. Писать за пределы этой папки я не могу.")
    return "\n".join(lines)
