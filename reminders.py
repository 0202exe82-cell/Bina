"""Напоминания: «напомни в 23:00 идти спать», «каждый день в 23:00 напоминай ложиться спать»,
«напомни через 20 минут проверить печать», «по будням в 8 утра напомни про зарядку».

Хранятся в reminders.json. В нужное время Бина сама говорит о них вслух (см. initiative.Watcher), даже в тихом
режиме и в игре: напоминание вы просили сами. Если Бина в этот момент отвечает на сообщение — скажет сразу после.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import storage

LATE_LIMIT = 3 * 3600   # напоминание, пропущенное больше чем на 3 часа (ПК был выключен), уже не говорим
REPEATS = {"once": "один раз", "daily": "каждый день", "weekdays": "по будням", "weekends": "по выходным"}

TRIGGER = re.compile(r"(?<![а-яё])(напомни|напоминай|поставь напоминание|создай напоминание|remind me)(?![а-яё])", re.I)
PREFIX_OK = re.compile(r"^[\s,]*(?:(?:пожалуйста|бина|bina|каждый день|ежедневно|каждый вечер|каждое утро|по будням|"
                       r"по выходным|завтра|сегодня|а|и|ещё|еще|в\s+полночь|в\s+\d{1,2}(?:[:.]\d{2})?(?:\s+(?:утра|дня|вечера|ночи))?|через\s+\S+(?:\s+(?:минут\w*|час\w*))?)[\s,]*)*$", re.I)
SNOOZE = re.compile(r"^\s*(?:ещё|еще|давай|ну)?\s*(?:через\s*)?(\d+|пять|десять|пятнадцать|двадцать|полчаса|час)?"
                    r"\s*(минут\w*|мин|час\w*)?\s*(?:ещё|еще)?\s*(позже|потом|подожди|сейчас|ладно)?[.!]*\s*$", re.I)
RECALL = re.compile(r"^[\s,]*(?:мне\s+|нам\s+)?(?:о\s+ч[её]м|про\s+что|что|как|где|кто|как\w+|сколько|когда|"
                    r"зачем|почему|чем|откуда|сам\w*|снова|ещё раз|еще раз)\b", re.I)
WORD_NUM = {"пять": 5, "десять": 10, "пятнадцать": 15, "двадцать": 20, "полчаса": 30, "час": 60, "одну": 1,
            "один": 1, "два": 2, "две": 2, "три": 3, "полтора": 1.5}


class ParseError(ValueError):
    pass


def _num(s: str) -> float:
    s = s.lower()
    return float(WORD_NUM[s]) if s in WORD_NUM else float(s.replace(",", "."))


def parse(text: str, now: datetime | None = None) -> dict:
    """Разбирает просьбу. Возвращает {"text", "repeat", "time": "HH:MM", "at": ts} или бросает ParseError."""
    now = now or datetime.now()
    m = TRIGGER.search(text)
    if not m or not PREFIX_OK.match(text[:m.start()]):
        raise ParseError("это не просьба о напоминании")
    verb = m.group(1).lower()
    rest = text[:m.start()] + " " + text[m.end():]
    rest = re.sub(r"(?<![а-яё])(бина|bina|пожалуйста)(?![а-яё]),?", " ", rest, flags=re.I)
    low = rest.lower()

    repeat = "daily" if verb == "напоминай" else "once"
    for pat, rep in ((r"\b(каждый день|ежедневно|каждый вечер|каждое утро|каждую ночь|всегда)\b", "daily"),
                     (r"\bпо будням\b", "weekdays"), (r"\bпо выходным\b", "weekends")):
        if re.search(pat, low):
            repeat = rep
            rest = re.sub(pat, " ", rest, flags=re.I)
    day_shift = 0
    if re.search(r"\bзавтра\b", low):
        day_shift = 1
        rest = re.sub(r"\bзавтра\b", " ", rest, flags=re.I)
    rest = re.sub(r"\bсегодня\b", " ", rest, flags=re.I)

    at = None
    # через N минут / часов
    m = re.search(r"\bчерез\s+(полчаса|полтора часа|час|(\d+(?:[.,]\d+)?|пять|десять|пятнадцать|двадцать|"
                  r"один|одну|два|две|три)\s*(минут\w*|мин\b|час\w*|ч\b))", rest, re.I)
    if m:
        whole = m.group(1).lower()
        if whole == "полчаса":
            minutes = 30
        elif whole == "полтора часа":
            minutes = 90
        elif whole == "час":
            minutes = 60
        else:
            n = _num(m.group(2))
            minutes = n * 60 if m.group(3).lower().startswith("ч") else n
        at = now + timedelta(minutes=minutes)
        rest = rest[:m.start()] + " " + rest[m.end():]
        if repeat != "once":
            raise ParseError("«через» и «каждый день» вместе: скажите время, например «каждый день в 23:00»")
    else:
        m = re.search(r"\b(?:в|к)\s+полночи?\b", rest, re.I)
        if m:
            hh, mm = 0, 0
        else:
            m = re.search(r"\b(?:в|на|к)\s+(\d{1,2})(?:(?:[:.]|\s(?=\d{2}\b))(\d{2})|\s+час\w*(?:\s+(\d{1,2})\s+мин\w*)?)?"
                          r"(?:\s+(утра|дня|вечера|ночи))?\b", rest, re.I)
            if not m:
                if RECALL.match(rest):  # «напомни, о чём мы говорили» — вопрос, а не напоминание
                    raise ParseError("это не просьба о напоминании")
                raise ParseError("не поняла, когда напомнить")
            hh = int(m.group(1))
            mm = int(m.group(2) or m.group(3) or 0)
            part = (m.group(4) or "").lower()
            if part in ("дня", "вечера") and hh < 12:
                hh += 12
            if part == "ночи" and hh == 12:
                hh = 0
            if hh > 23 or mm > 59:
                raise ParseError("такого времени не бывает")
        rest = rest[:m.start()] + " " + rest[m.end():]
        base = now.replace(hour=hh, minute=mm, second=0, microsecond=0) + timedelta(days=day_shift)
        if base <= now:
            base += timedelta(days=1)
        at = base
        if repeat != "once":
            at = datetime.fromtimestamp(next_time({"time": f"{hh:02d}:{mm:02d}", "repeat": repeat}, now.timestamp()))

    what = re.sub(r"\s+", " ", rest).strip(" ,.!?—-")
    what = re.sub(r"^(?:мне|нам)\s+", "", what, flags=re.I)
    what = re.sub(r"^(?:о том,?\s*что|о том,?\s*чтобы|чтобы|что)\s+", "", what, flags=re.I)
    what = re.sub(r"^(?:мне|нам)\s+", "", what, flags=re.I).strip(" ,.!?—-")
    if not what:
        what = "напоминание"
    return {"text": what, "repeat": repeat, "time": at.strftime("%H:%M"), "at": at.timestamp()}


OPEN_AT = re.compile(r"(?<![а-яё])(открой|открыть|запусти|запустить|запускай|открывай|включи|включить|включай)"
                     r"(?![а-яё])", re.I)
WHEN = re.compile(r"(?<![а-яё])(в|к|на)\s+(\d{1,2}([:.]\d{2})?|полноч)|через\s+\S+|каждый день|ежедневно|по будням|"
                  r"по выходным|завтра", re.I)


def parse_open(text: str, now: datetime | None = None) -> dict | None:
    """«к 18:00 запусти blender и яндекс музыку», «каждый день в 9 открывай почту» → запланированное открытие
    {"text", "action": "open", "targets": [...], "repeat", "time", "at"}; None — если это не такая просьба."""
    now = now or datetime.now()
    m = OPEN_AT.search(text or "")
    if not m or not WHEN.search(text) or TRIGGER.search(text):
        return None
    verb = m.group(1).lower()
    core = text[:m.start()] + " " + text[m.end():]
    try:
        item = parse("напоминай " + core if verb.endswith("ай") else "напомни " + core, now)
    except ParseError:
        return None
    import opener
    what = re.sub(r"^(?:мне|пожалуйста)\s+", "", item["text"], flags=re.I)
    targets = opener.split_targets(what)
    if not targets or item["text"] == "напоминание":
        return None
    item.update({"action": "open", "targets": targets, "text": "открыть " + ", ".join(targets)})
    return item


def snooze_minutes(text: str) -> float | None:
    """«ещё 15 минут», «через 10 минут», «позже», «потом», «полчаса» → минуты; иначе None."""
    t = text.strip().lower()
    if not t or len(t) > 40:
        return None
    m = SNOOZE.match(t)
    if not m or not (m.group(1) or m.group(3)):
        return None
    if m.group(1):
        n = _num(m.group(1))
        unit = (m.group(2) or "").lower()
        return n if m.group(1).lower() in ("полчаса", "час") else (n * 60 if unit.startswith("час") else n)
    return 15.0


def _matches_day(repeat: str, d: datetime) -> bool:
    if repeat == "weekdays":
        return d.weekday() < 5
    if repeat == "weekends":
        return d.weekday() >= 5
    return True


def next_time(item: dict, after: float) -> float | None:
    """Следующее срабатывание повторяющегося напоминания после момента after."""
    hh, mm = map(int, item["time"].split(":"))
    d = datetime.fromtimestamp(after).replace(hour=hh, minute=mm, second=0, microsecond=0)
    if d.timestamp() <= after:
        d += timedelta(days=1)
    for _ in range(8):
        if _matches_day(item["repeat"], d):
            return d.timestamp()
        d += timedelta(days=1)
    return None


def when_text(item: dict) -> str:
    """«сегодня в 18:00», «завтра в 9:00», «каждый день в 23:00»."""
    when = datetime.fromtimestamp(item["at"])
    if item["repeat"] == "once":
        today = datetime.now().date()
        day = ("сегодня" if when.date() == today else "завтра" if when.date() == today + timedelta(days=1)
               else when.strftime("%d.%m"))
        return f"{day} в {when:%H:%M}"
    return f"{REPEATS[item['repeat']]} в {item['time']}"


def describe(item: dict) -> str:
    return f"{when_text(item)}: {item['text']}"


class Reminders:
    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.items: list = []
        self._lock = threading.Lock()
        self._next_id = 1
        self.load()

    def load(self):
        if not self.path:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.items = [i for i in data if isinstance(i, dict) and {"text", "repeat", "time", "at"} <= set(i)]
        self._next_id = max([i.get("id", 0) for i in self.items] + [0]) + 1

    def save(self):
        if not self.path:
            return
        try:
            storage.save_text(self.path, json.dumps(self.items, ensure_ascii=False, indent=1))
        except OSError:
            pass

    def add(self, item: dict) -> dict:
        with self._lock:
            item = {"id": self._next_id, **item}
            self._next_id += 1
            self.items.append(item)
            self.items.sort(key=lambda i: i["at"])
            self.save()
            return item

    def remove(self, number: int) -> dict | None:
        """Удаляет по номеру из списка (1, 2, …)."""
        with self._lock:
            if 1 <= number <= len(self.items):
                item = self.items.pop(number - 1)
                self.save()
                if self.path:
                    storage.forget(self.path)
                return item
        return None

    def due(self) -> list:
        """Напоминания, время которых наступило. Слишком старые (ПК был выключен) переносятся без звука."""
        now = self.clock()
        out = []
        with self._lock:
            changed = False
            for item in list(self.items):
                if item["at"] > now:
                    continue
                if now - item["at"] > LATE_LIMIT:
                    self._advance(item, now)
                    changed = True
                    continue
                out.append(dict(item))
            if changed:
                self.save()
        return out

    def _advance(self, item: dict, now: float) -> None:
        if item["repeat"] == "once":
            self.items.remove(item)
        else:
            item["at"] = next_time(item, now) or now + 86400
        self.items.sort(key=lambda i: i["at"])

    def done(self, item_id: int) -> None:
        """Напоминание сказано: одноразовое удаляется, повторяющееся ждёт следующего раза."""
        now = self.clock()
        with self._lock:
            for item in self.items:
                if item.get("id") == item_id:
                    self._advance(item, max(now, item["at"]))
                    self.save()
                    return

    def listing(self) -> str:
        if not self.items:
            return "[напоминаний нет. Например: «напомни в 23:00 идти спать» или «каждый день в 23:00 напоминай ложиться спать»]"
        lines = [f"{n}. {describe(i)}" for n, i in enumerate(self.items, 1)]
        return "[напоминания:\n" + "\n".join(lines) + "\nудалить: /напоминания удалить номер]"
