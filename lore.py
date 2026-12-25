"""Её собственная история: то, что Бина сама рассказала о себе, запоминается и становится частью её характера.

Основу задаёт предыстория (story_bina.json / story.json, открывается по доверию — см. bond.py). Мелочи — вкусы,
привычки, ощущения, небольшие случаи — модель додумывает сама в разговоре. После разговора, при пересказе
(episodes.py), такие подробности вынимаются из её реплик и дописываются сюда (self_story.json), а дальше
подаются ей в подсказке, чтобы она себе не противоречила. Так история растёт по мере общения.

Подсказка меняется только между разговорами (пересказ идёт, когда разговор закончен), поэтому кэш модели
посреди разговора не сбрасывается. Посмотреть и поправить: /осебе, /осебе удалить номер.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

import storage

MAX_FACTS = 40      # больше — забываются мелочи, к которым она реже возвращалась, старые раньше новых
MAX_LEN = 170
PER_TALK = 3        # не больше стольких новых подробностей за один разговор
SIMILAR = 0.72
FIRST_PERSON = re.compile(r"(?<![а-яё])(я|мне|меня|мной|мой|моя|моё|мои|моих|моей|у меня|себя|себе)(?![а-яё])", re.I)
# то, что она умеет как программа, и слова о пользователе — не её история
NOT_LORE = re.compile(r"(?<![а-яё])(я (могу|умею) (открыть|запустить|напомнить|найти|поискать)|/[а-яa-z]+|"
                      r"как ии-ассистент|языковая модель|у меня нет (доступа|чувств|тела))", re.I)

# насколько она открыта — по доверию (чем ближе, тем больше рассказывает и додумывает о себе)
OPENNESS = [
    (0, "О себе пока говоришь скупо: одна небольшая деталь, и то если он спросит."),
    (35, "О себе говоришь охотнее: иногда сама роняешь мелочь — что тебе нравится, что тебя раздражает."),
    (50, "С ним ты открыта: сама делишься воспоминаниями и ощущениями, когда разговор к этому подходит."),
    (80, "От него у тебя почти нет секретов: говоришь о личном прямо, без шуток вместо ответа."),
]


def openness(trust: int) -> str:
    return [t for lvl, t in OPENNESS if trust >= lvl][-1]


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[а-яёa-z0-9]+", text.lower()))


def clean(fact) -> str:
    """Годная подробность — короткая фраза от первого лица; иначе пустая строка."""
    text = re.sub(r"\s+", " ", str(fact or "")).strip(" -—•\"«»")
    if not 12 <= len(text) <= 400 or not FIRST_PERSON.search(text) or NOT_LORE.search(text):
        return ""
    if len(text) > MAX_LEN:
        cut = text[:MAX_LEN]
        text = cut[:max(cut.rfind(". "), cut.rfind("; "), cut.rfind(", "))].rstrip(" ,;.") or cut.rstrip()
    return text if text.endswith((".", "!", "…")) else text + "."


class Lore:
    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.lock = threading.Lock()
        self.facts: list = []
        if self.path:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.facts = [f for f in data if isinstance(f, dict) and f.get("text")]
            except (OSError, ValueError):
                pass

    def _save(self) -> None:
        if self.path:
            try:
                storage.save_text(self.path, json.dumps(self.facts, ensure_ascii=False, indent=1))
            except OSError:
                pass

    def same(self, text: str) -> dict | None:
        n = _norm(text)
        return next((f for f in self.facts if SequenceMatcher(None, n, _norm(f["text"])).ratio() >= SIMILAR), None)

    def add(self, facts, trust: int = 0, canon: str = "") -> list:
        """Дописывает новые подробности (без повторов). Возвращает добавленные."""
        added, again = [], []
        with self.lock:
            for raw in (facts or [])[:10]:
                text = clean(raw)
                if not text or _norm(text) in _norm(canon):
                    continue
                old = self.same(text)
                if old:  # вернулась к тому же — значит, это для неё важно
                    if old["text"] not in added and old not in again:
                        old["n"] = old.get("n", 1) + 1
                        again.append(old)
                    continue
                self.facts.append({"text": text, "date": datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d"),
                                   "trust": int(trust)})
                added.append(text)
                if len(added) >= PER_TALK:
                    break
            while len(self.facts) > MAX_FACTS:
                last = len(self.facts) - len(added)  # только что рассказанное не забываем
                self.facts.pop(min(range(last), key=lambda i: (self.facts[i].get("n", 1), i)))
            if added or again:
                self._save()
        return added

    def remove(self, number: int) -> str | None:
        with self.lock:
            if not 1 <= number <= len(self.facts):
                return None
            text = self.facts.pop(number - 1)["text"]
            self._save()
            if self.path:
                storage.forget(self.path)
            return text

    def prompt(self, trust: int = 0) -> str:
        lines = [openness(trust)]
        if self.facts:
            lines.append("Что ты уже рассказывала о себе — это часть тебя, не противоречь этому и не повторяй "
                         "без повода:\n" + "\n".join("— " + f["text"] for f in self.facts))
        return "\n".join(lines)

    def listing(self) -> str:
        if not self.facts:
            return "[пока ничего: она ещё не рассказывала о себе подробностей]"
        return "\n".join(f"{i}. {f['text']} ({f['date'][8:10]}.{f['date'][5:7]})" for i, f in enumerate(self.facts, 1))
