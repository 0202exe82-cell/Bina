"""Надёжное хранение данных Бины: запись без риска испортить файл, копии за последние дни, восстановление.

  • save_text — пишет во временный файл рядом и только потом подменяет им настоящий. Если выключится свет,
    на диске останется либо прежняя версия, либо новая, но не обрывок.
  • prepare — при запуске: испорченный файл состояния заменяется последней целой копией (испорченный остаётся
    рядом с пометкой .bad), затем делается копия за сегодня. Копии лежат в папке backups, хранятся KEEP_DAYS дней.
  • scrub и forget — удалённое пользователем стирается и из копий: «забудь» должно значить «забудь».
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

FOLDER = "backups"
KEEP_DAYS = 7
# файлы, которые Бина пишет сама: испорченный можно заменить копией
STATE = ("settings.json", "personalization.json", "hidden_sessions.json", "reminders.json", "initiative.json",
         "feelings.json", "emotions.json", "plans.json", "episodes_state.json", "mood.json",
         "bond.json", "self_story.json", "growth.json", "inner.json",
         "titles.json", "rituals.json", "life.json", "jokes.json", "topic.json", "suggested_topics.json", "avatar.json",
         "referat_profile.json", "knowledge.json")
# эти файлы правит и человек (или они построчные): только копируем, сами не подменяем
COPY_ONLY = ("history.jsonl", "memory.txt", "profile.txt", "episodes.jsonl", "diary.jsonl", "agent.jsonl",
             "story.json", "story.saved.json", "open_commands.json")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_lock = threading.RLock()


def _replace(tmp: Path, target: Path) -> None:
    for attempt in range(6):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:  # Windows: файл на мгновение занял антивирус или индексатор
            if attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


def save_text(path, text: str, encoding: str = "utf-8") -> None:
    """Замена Path.write_text: прежняя версия остаётся целой, пока новая не записана на диск полностью."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding=encoding) as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        try:
            _replace(tmp, path)
        except PermissionError:  # подменить не дают, но сам файл может быть доступен для записи
            path.write_text(text, encoding=encoding)
    finally:
        tmp.unlink(missing_ok=True)


def _good_json(path: Path) -> bool:
    try:
        json.loads(path.read_text(encoding="utf-8-sig"))
        return True
    except ValueError:  # и неверный JSON, и неверная кодировка
        return False


def _days(base: Path) -> list:
    """Папки с копиями, новые первыми."""
    root = Path(base) / FOLDER
    if not root.is_dir():
        return []
    return sorted((d for d in root.iterdir() if d.is_dir() and DAY.fullmatch(d.name)), reverse=True)


def restore(base: Path) -> list:
    """Меняет испорченные файлы состояния на последнюю целую копию. Возвращает сообщения для журнала."""
    base, out = Path(base), []
    with _lock:
        for name in STATE:
            path = base / name
            try:
                if not path.is_file() or _good_json(path):
                    continue
                source = next((d / name for d in _days(base) if (d / name).is_file() and _good_json(d / name)), None)
                shutil.copy2(path, base / (name + ".bad"))
                if source is None:
                    out.append(f"[хранение: {name} испорчен, копии нет; испорченный сохранён как {name}.bad]")
                    continue
                save_text(path, source.read_text(encoding="utf-8-sig"))
                out.append(f"[хранение: {name} был испорчен, восстановлен из копии за {source.parent.name}]")
            except OSError as e:
                out.append(f"[хранение: {name}: {e}]")
    return out


def backup(base: Path, today: str = "") -> int:
    """Копия за сегодня: недостающие файлы дописываются, готовые не трогаются. Старые дни удаляются."""
    base, day, made = Path(base), today or time.strftime("%Y-%m-%d"), 0
    with _lock:
        folder = base / FOLDER / day
        for name in STATE + COPY_ONLY:
            src, dst = base / name, folder / name
            try:
                if dst.exists() or not src.is_file() or not src.stat().st_size:
                    continue
                if name in STATE and not _good_json(src):
                    continue
                folder.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_name(name + ".tmp")
                shutil.copy2(src, tmp)
                _replace(tmp, dst)
                made += 1
            except OSError:
                continue
        for old in _days(base)[KEEP_DAYS:]:
            shutil.rmtree(old, ignore_errors=True)
    return made


def prepare(base: Path) -> list:
    out = restore(base)
    backup(base)
    return out


def _key(line: str, rows: bool):
    """Строка для сравнения. В .jsonl сравниваются сами записи, а не их запись буквами; None — испорченная."""
    if not rows:
        return line.strip()
    try:
        return json.dumps(json.loads(line), ensure_ascii=False, sort_keys=True)
    except ValueError:
        return None


def scrub(path, removed) -> None:
    """Стирает удалённые строки (реплики, факты) из всех копий этого файла."""
    path = Path(path)
    keys = {_key(r, path.suffix == ".jsonl") for r in removed if r.strip()} | {None}
    if len(keys) == 1:
        return
    with _lock:
        for day in _days(path.parent):
            copy = day / path.name
            if not copy.is_file():
                continue
            rows = path.suffix == ".jsonl"  # недописанная строка тоже может содержать удалённое: её не оставляем
            lines = copy.read_text(encoding="utf-8", errors="replace").split("\n")
            kept = [x for x in lines if x.strip() and _key(x, rows) not in keys]
            if len(kept) != len(lines):
                save_text(copy, "".join(x + "\n" for x in kept))


def forget(*paths) -> None:
    """Из файла что-то удалили: старые копии стираются, вместо них сразу делается копия нынешнего состояния."""
    with _lock:
        for path in map(Path, paths):
            days = _days(path.parent)
            path.with_name(path.name + ".bad").unlink(missing_ok=True)
            for day in days:
                (day / path.name).unlink(missing_ok=True)
            if days:
                backup(path.parent)
