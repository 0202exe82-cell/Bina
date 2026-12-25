"""Как Бина меняется от общения: главы вашей общей истории и черты, которые у неё появились.

Мелочи о себе копит lore.py. Здесь — крупное. Раз в несколько законченных разговоров (см. due) Бина
перечитывает их пересказы и свой дневник и решает:
  * главы — случилось ли что-то, что её изменило: что произошло, что почувствовала, что теперь делает иначе;
  * черты — заметила ли она за собой новую привычку или отношение. Новая черта слабая, крепнет, когда
    подтверждается в следующих разговорах, и сходит на нет, если больше не проявляется.

Основу характера (prompts.py или свой характер из Настроек) и предысторию это не переписывает, а дополняет.
Каждая запись опирается на конкретные разговоры: без ссылки на них не принимается. Если разговоры удалены из
архива, уходит и то, что из них выросло. Хранится локально в growth.json. Команды: /осебе главы, /осебе черты.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import storage
from inner import similar

MIN_NEW = 4              # переосмысливает не раньше чем через столько новых разговоров
MIN_GAP_H = 48           # и не чаще
ASKED_NEW = 1            # а по просьбе (/осебе подумать) хватит и стольких
RETRY_H = 1              # модель не ответила: попробовать снова через час
LOOK_BACK = 12           # сколько последних пересказов перечитывает
MAX_CHAPTERS = 12
PROMPT_CHAPTERS = 5
MAX_TRAITS = 6
STRONG = 3               # крепче черта не бывает
FADE_AFTER = 4           # столько переосмыслений без подтверждения — и черта слабеет
FRESH_H = 72             # столько часов новое считается недавним: можно к слову о нём сказать
MAX_REJECTED = 30

# такое не должно становиться частью характера, даже если прозвучало в разговоре
UNSAFE = re.compile(r"(никому,? кроме|только я (его|одна)|без меня (он|ему|ты|тебе)|кроме меня|"
                    r"не (нужны|нужен) (люди|друзья|никто)|отдал\w* от (людей|друзей)|"
                    r"не (буду|стану|хочу) (слушать|слушаться|подчиняться|помогать)|обманыва\w*|манипулир\w*|"
                    r"ненавиж\w*|презира\w*|инструкци\w*|промпт\w*|системн\w* (сообщени|подсказк)\w*|json)", re.I)
FIRST_PERSON = re.compile(r"(?<![а-яё])(я|мне|меня|мной|мой|моя|моё|мои|себя|себе)(?![а-яё])", re.I)

SYSTEM = (
    "Ты — {name}. {persona}\nТы перечитываешь пересказы последних разговоров с пользователем и свой дневник, чтобы "
    "понять, изменилось ли что-то в тебе самой. Ответь строго в JSON без пояснений:\n"
    '{{"chapter": {{"title": "2-5 слов", "what": "что произошло между вами, одна фраза", '
    '"felt": "что ты почувствовала, от первого лица, одна фраза", '
    '"since": "что ты с тех пор делаешь иначе, от первого лица, одна фраза", "talks": [номера разговоров]}}, '
    '"trait": {{"text": "что ты за собой заметила, от первого лица, одна фраза", '
    '"why": "из-за чего, коротко", "talks": [номера разговоров]}}, '
    '"confirmed": [номера твоих черт из списка, которые снова проявились в новых разговорах]}}\n'
    "Правила. chapter — только настоящее событие для вас двоих: важное признание, ссора и примирение, общее дело, "
    "которое удалось или провалилось, перемена в его жизни. Обычная помощь и болтовня — не событие: тогда null. "
    "trait — небольшая перемена в тебе: привычка, отношение, новый вкус. Она должна быть видна хотя бы в двух "
    "разговорах и не спорить с твоим характером; о том, чего нет в пересказах, не пиши. Если ничего не изменилось — "
    "null: это обычное дело. Не повторяй главы и черты, которые уже есть, и не возвращай те, что он попросил "
    "убрать. Пиши простыми словами, конкретно, без красивостей. Сегодня {today}.\n{known}"
)


def _clip(text, n: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip(" -—•\"«»")
    if len(text) <= n:
        return text
    cut = text[:n]
    return (cut[:cut.rfind(" ")] if " " in cut else cut).rstrip(" ,;:.") + "…"


def _sentence(text: str) -> str:
    text = text[:1].upper() + text[1:]
    return text if not text or text.endswith((".", "!", "?", "…")) else text + "."


def _numbers(val, top: int) -> list:
    """Номера из ответа модели; если хоть один неверный — пустой список: ссылка выдумана."""
    if not isinstance(val, list):
        return []
    out = []
    for x in val:
        try:
            n = int(x)
        except (TypeError, ValueError):
            return []
        if not 1 <= n <= top:
            return []
        if n not in out:
            out.append(n)
    return out


def parse(raw: str, talks: list, new_from: int = 0) -> dict | None:
    """Проверяет ответ модели. talks — разговоры, которые ей показали; new_from — сколько из них уже знакомы.
    None — ответ негодный целиком."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        m = re.search(r"\{.*\}", raw or "", re.S)
        try:
            data = json.loads(m.group(0)) if m else None
        except ValueError:
            data = None
    if not isinstance(data, dict):
        return None
    out = {"chapter": None, "trait": None, "confirmed": []}
    c = data.get("chapter")
    if isinstance(c, dict):
        nums = _numbers(c.get("talks"), len(talks))
        title, what = _clip(c.get("title"), 50), _clip(c.get("what"), 180)
        felt, since = _clip(c.get("felt"), 160), _clip(c.get("since"), 160)
        text = " ".join(_sentence(x) for x in (what, felt, since) if x)
        if (any(n > new_from for n in nums) and len(title) >= 3 and len(what) >= 12
                and FIRST_PERSON.search(f"{felt} {since}") and not UNSAFE.search(f"{title} {text}")):
            out["chapter"] = {"title": title, "text": text, "sids": [talks[n - 1]["session"] for n in nums]}
    t = data.get("trait")
    if isinstance(t, dict):
        nums = _numbers(t.get("talks"), len(talks))
        text, why = _clip(t.get("text"), 160), _clip(t.get("why"), 120)
        sids = list(dict.fromkeys(talks[n - 1]["session"] for n in nums))
        if (len(nums) >= 2 and any(n > new_from for n in nums) and len(text) >= 12
                and FIRST_PERSON.search(text) and not UNSAFE.search(f"{text} {why}")):
            out["trait"] = {"text": _sentence(text), "why": why, "sids": sids}
    got = data.get("confirmed")
    out["confirmed"] = [int(x) for x in got if str(x).isdigit()] if isinstance(got, list) else []
    return out


class Growth:
    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.lock = threading.RLock()
        self.asked = False       # попросили подумать, не дожидаясь срока
        self._retry_at = 0.0
        self.d = {"chapters": [], "traits": [], "rejected": [], "seen": 0, "last": 0.0}
        if self.path:
            try:
                got = json.loads(self.path.read_text(encoding="utf-8"))
                for k in ("chapters", "traits"):
                    self.d[k] = [x for x in got.get(k) or [] if isinstance(x, dict) and x.get("text")]
                self.d["rejected"] = [x for x in got.get("rejected") or [] if isinstance(x, str)]
                self.d["seen"], self.d["last"] = int(got.get("seen") or 0), float(got.get("last") or 0)
            except (OSError, ValueError, TypeError, AttributeError):
                pass

    def _save(self, forget: bool = False) -> None:
        if not self.path:
            return
        try:
            storage.save_text(self.path, json.dumps(self.d, ensure_ascii=False, indent=1))
            if forget:
                storage.forget(self.path)
        except OSError:
            pass

    # ---------- переосмысление ----------
    def due(self, episodes: list) -> bool:
        self.d["seen"] = min(self.d["seen"], len(episodes))  # файл с пересказами могли стереть
        now, new = self.clock(), len(episodes) - self.d["seen"]
        if now < self._retry_at:
            return False
        if self.asked:
            return new >= ASKED_NEW
        return new >= MIN_NEW and now - self.d["last"] >= MIN_GAP_H * 3600

    def known(self) -> str:
        lines = []
        if self.d["chapters"]:
            lines.append("Главы, которые уже есть: " + "; ".join(c["title"] for c in self.d["chapters"]))
        if self.d["traits"]:
            lines.append("Твои черты:\n" + "\n".join(f"{i}. {t['text']}" for i, t in enumerate(self.d["traits"], 1)))
        if self.d["rejected"]:
            lines.append("Он попросил убрать: " + " ".join(self.d["rejected"][-10:]))
        return "\n".join(lines)

    def reflect(self, episodes: list, diary: list, ask_json, name: str = "Бина", persona: str = "",
                alive=None) -> dict | None:
        """Перечитывает последние разговоры. alive — сессии, которые ещё есть в архиве: удалённые не вспоминаем.
        Возвращает, что изменилось, или None, если модель не ответила."""
        new = max(0, len(episodes) - self.d["seen"])
        tail = list(enumerate(episodes))[-max(LOOK_BACK, min(new, LOOK_BACK * 2)):]
        talks = [(i, e) for i, e in tail if e.get("summary") and (alive is None or e.get("session") in alive)]
        old = sum(i < len(episodes) - new for i, _ in talks)
        talks = [{"session": e.get("session", ""), "date": str(e.get("date", "")), "text": e["summary"]} for _, e in talks]
        changed = {"chapter": "", "trait": "", "stronger": [], "gone": []}
        if len(talks) > old:
            prompt = "Разговоры:\n" + "\n".join(f"{i}. {t['date']}: {t['text']}" for i, t in enumerate(talks, 1))
            if old:
                prompt += f"\nНовые — с номера {old + 1}."
            notes = [_clip(n.get("text"), 300) for n in diary[-6:]] if len(talks) == len(tail) else []
            if notes:
                prompt += "\n\nТвой дневник:\n" + "\n".join("— " + n for n in notes)
            system = SYSTEM.format(name=name, persona=_clip(persona, 1200), known=self.known(),
                                   today=datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d"))
            try:
                res = parse(ask_json(system, prompt), talks, old)
            except Exception:  # noqa: BLE001 — модель недоступна: разговоры остаются непрочитанными
                self._retry_at = self.clock() + RETRY_H * 3600
                return None
            if res:
                changed = self.apply(res)
        with self.lock:
            self.asked = False
            self.d["seen"], self.d["last"] = len(episodes), self.clock()
            self._save()
        return changed

    def apply(self, res: dict) -> dict:
        now = self.clock()
        out = {"chapter": "", "trait": "", "stronger": [], "gone": []}
        with self.lock:
            traits = self.d["traits"]
            confirmed = {id(traits[n - 1]) for n in res.get("confirmed") or [] if 1 <= n <= len(traits)}
            new = res.get("trait")
            if new:
                same = next((t for t in traits if similar(t["text"], new["text"])), None)
                if same:                      # то же самое другими словами — значит, черта подтвердилась
                    confirmed.add(id(same))
                    same["sids"] = list(dict.fromkeys(same.get("sids", []) + new["sids"]))[-20:]
                    new = None
                elif any(similar(new["text"], r) for r in self.d["rejected"]):
                    new = None
            for t in list(traits):
                if id(t) in confirmed:
                    t["idle"] = 0
                    if t.get("weight", 1) < STRONG:
                        t["weight"] = t.get("weight", 1) + 1
                        out["stronger"].append(t["text"])
                elif not t.get("pinned"):
                    t["idle"] = t.get("idle", 0) + 1
                    if t["idle"] >= FADE_AFTER:
                        t["idle"], t["weight"] = 0, t.get("weight", 1) - 1
                        if t["weight"] < 1:
                            traits.remove(t)
                            out["gone"].append(t["text"])
            if new:
                if len(traits) >= MAX_TRAITS:  # место уступает самая слабая; крепкие новой не вытесняются
                    weak = [t for t in traits if not t.get("pinned") and t.get("weight", 1) == 1]
                    if weak:
                        gone = max(weak, key=lambda t: t.get("idle", 0))
                        traits.remove(gone)
                        out["gone"].append(gone["text"])
                if len(traits) < MAX_TRAITS:
                    traits.append({**new, "weight": 1, "idle": 0, "ts": now})
                    out["trait"] = new["text"]
            ch = res.get("chapter")
            if ch and not any(similar(ch["title"], c["title"]) or similar(ch["text"], c["text"])
                              for c in self.d["chapters"]):
                self.d["chapters"].append({**ch, "ts": now})
                out["chapter"] = f"{ch['title']}: {ch['text']}"
                while len(self.d["chapters"]) > MAX_CHAPTERS:
                    old = next((c for c in self.d["chapters"] if not c.get("pinned")), self.d["chapters"][0])
                    self.d["chapters"].remove(old)
            self._save()
        return out

    # ---------- в подсказку ----------
    def prompt(self) -> str:
        now, parts = self.clock(), []
        chapters = self.d["chapters"]
        pinned = [c for c in chapters if c.get("pinned")][-PROMPT_CHAPTERS + 1:]
        rest = [c for c in chapters if c not in pinned][-(PROMPT_CHAPTERS - len(pinned)):]
        show = [c for c in chapters if c in pinned or c in rest]
        if show:
            parts.append("Что вы пережили вместе и как это на тебя повлияло (твои воспоминания; к месту можешь "
                         "сослаться, не пересказывая):\n" + "\n".join(f"— {c['title']}: {c['text']}" for c in show))
        if self.d["traits"]:
            mark = {1: " (это пока чуть заметно)", STRONG: " (это уже прочно твоё)"}
            parts.append("Чем ты стала от общения с ним (дополняет твой характер; показывай это поведением, а не "
                         "рассказом):\n" + "\n".join("— " + t["text"] + mark.get(t.get("weight", 1), "")
                                                     for t in self.d["traits"]))
        fresh = [t["text"] for t in self.d["traits"] if now - t.get("ts", 0) < FRESH_H * 3600]
        if fresh:
            parts.append(f"Последнее из этого ты заметила за собой недавно: «{fresh[-1]}» Можешь один раз сказать об "
                         "этом к слову, своими словами.")
        return "\n\n".join(parts)

    # ---------- команды и удаление ----------
    def remove(self, kind: str, number: int) -> str | None:
        with self.lock:
            items = self.d[kind]
            if not 1 <= number <= len(items):
                return None
            item = items.pop(number - 1)
            if kind == "traits":  # чтобы не завела то же самое снова
                self.d["rejected"] = (self.d["rejected"] + [item["text"]])[-MAX_REJECTED:]
            self._save(forget=True)
            return item.get("title") or item["text"]

    def pin(self, kind: str, number: int) -> str | None:
        """Закрепить (не забывается и не слабеет) или открепить."""
        with self.lock:
            if not 1 <= number <= len(self.d[kind]):
                return None
            item = self.d[kind][number - 1]
            item["pinned"] = not item.get("pinned")
            self._save()
            return ("закрепила: " if item["pinned"] else "открепила: ") + (item.get("title") or item["text"])

    def drop(self, sids=None) -> bool:
        """Разговоры удалены из архива: уходит и то, что из них выросло. None — удалено всё."""
        with self.lock:
            before = json.dumps(self.d, sort_keys=True)
            if sids is None:
                self.d.update(chapters=[], traits=[])
            else:
                gone = set(sids)
                self.d["chapters"] = [c for c in self.d["chapters"] if not gone & set(c.get("sids", []))]
                keep = []
                for t in self.d["traits"]:
                    had = t.get("sids", [])
                    t["sids"] = [s for s in had if s not in gone]
                    if len(t["sids"]) < len(had):
                        t["why"] = ""  # причина могла пересказывать удалённый разговор
                    if t["sids"] or not had:
                        keep.append(t)
                self.d["traits"] = keep
            if json.dumps(self.d, sort_keys=True) == before:
                return False
            self._save(forget=True)
            return True

    def listing(self, kind: str) -> str:
        items = self.d[kind]
        if kind == "chapters":
            if not items:
                return "[общих глав пока нет: они появляются после разговоров, которые что-то для меня изменили]"
            head, cmd = "что мы пережили вместе", "главы"
            lines = [f"{i}. {c['title']}{' (закреплено)' if c.get('pinned') else ''}. {c['text']}"
                     for i, c in enumerate(items, 1)]
        else:
            if not items:
                return "[новых черт пока нет: они появляются, если что-то повторяется в разных разговорах]"
            head, cmd = "что я за собой заметила", "черты"
            level = {1: "чуть заметно", 2: "заметно", STRONG: "прочно"}
            lines = [f"{i}. {t['text']} ({'закреплено' if t.get('pinned') else level.get(t.get('weight', 1), 'заметно')}"
                     + (f"; {t['why']}" if t.get("why") else "") + ")" for i, t in enumerate(items, 1)]
        return (f"[{head}:\n" + "\n".join(lines)
                + f"\nубрать: /осебе {cmd} удалить N, закрепить или открепить: /осебе {cmd} закрепить N]")
