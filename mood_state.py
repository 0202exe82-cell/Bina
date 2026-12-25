"""Настроение и ритм дня.

* Энергия зависит от времени суток: утром Бина чуть сонная и отвечает короче, днём ровная, вечером разговорчивее,
  глубокой ночью тихая.
* У каждого дня свой оттенок (задумчивый, игривый, мечтательный…) — выбирается по дате, чтобы дни отличались.
* Настроение (от −1 до 1) меняется от разговора: благодарность, забота, шутки — теплее; грубость, игнор — хуже.
  Со временем возвращается к обычному для этого дня.
* Погода с метеостанции чуть влияет на фон: падает давление и пасмурно — немного меланхоличнее.

В промпт идёт одна строка «как ты себя чувствуешь»; голос немного меняет темп (см. prosody.py).
"""
from __future__ import annotations

import json
import math
import random
import re
import time
from datetime import datetime
from pathlib import Path

import storage

HALF_LIFE_H = 3.0
FLAVORS = ["задумчивом", "спокойном", "игривом",
           "немного меланхоличном", "бодром",
           "мечтательном", "ироничном"]

KIND = re.compile(r"(спасибо|благодарю|ты молодец|ты умница|умничка|класс|круто|обожаю|люблю тебя|ты лучшая|"
                  r"скучал|рад тебя|как ты|как у тебя|как дела|thank|love you|you're great)", re.I)
JOKE = re.compile(r"(ахах|хаха|хех|лол|ржу|смешно|😂|🤣|\bxd\b|haha|lol)", re.I)
RUDE = re.compile(r"(дура\b|тупая|идиотк|заткнись|бесишь|отвали|пошла ты|нахуй|нахер|сука|ненавижу тебя|"
                  r"ты бесполезн|stupid|shut up)", re.I)


def energy_at(hour: float) -> float:
    """0…1: ночь — тихо, утро — сонно, день — ровно, вечер — разговорчивее."""
    points = [(0, 0.35), (4, 0.15), (7, 0.3), (10, 0.6), (14, 0.7), (18, 0.85), (22, 0.75), (24, 0.35)]
    for (h1, e1), (h2, e2) in zip(points, points[1:]):
        if h1 <= hour <= h2:
            return e1 + (e2 - e1) * (hour - h1) / (h2 - h1)
    return 0.5


class Mood:
    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.offset = 0.0     # отклонение от фона дня, затухает
        self.offset_ts = clock()
        self.weather = 0.0    # поправка от погоды
        self.load()

    def load(self):
        if not self.path:
            return
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.offset, self.offset_ts = float(d.get("offset", 0)), float(d.get("ts", self.clock()))
        except (OSError, ValueError, TypeError):
            pass

    def save(self):
        if not self.path:
            return
        try:
            storage.save_text(self.path, json.dumps({"offset": self.offset, "ts": self.offset_ts}))
        except OSError:
            pass

    # ---------- шкалы ----------
    def _day(self):
        d = datetime.fromtimestamp(self.clock())
        rng = random.Random(d.strftime("%Y%m%d"))
        return rng.choice(FLAVORS), rng.uniform(-0.2, 0.25)

    def energy(self) -> float:
        d = datetime.fromtimestamp(self.clock())
        return energy_at(d.hour + d.minute / 60)

    def valence(self) -> float:
        _, base = self._day()
        hours = max(0.0, (self.clock() - self.offset_ts) / 3600)
        decayed = self.offset * math.pow(0.5, hours / HALF_LIFE_H)
        return max(-1.0, min(1.0, base + decayed + self.weather))

    def nudge(self, delta: float) -> None:
        hours = max(0.0, (self.clock() - self.offset_ts) / 3600)
        self.offset = max(-1.0, min(1.0, self.offset * math.pow(0.5, hours / HALF_LIFE_H) + delta))
        self.offset_ts = self.clock()
        self.save()

    def on_message(self, text: str) -> None:
        if RUDE.search(text):
            self.nudge(-0.3)
        elif KIND.search(text):
            self.nudge(+0.15)
        if JOKE.search(text):
            self.nudge(+0.1)

    def set_weather(self, data: dict | None, pressure_delta) -> None:
        """Пасмурно и падает давление — чуть грустнее; солнечно — чуть веселее."""
        w = 0.0
        if pressure_delta is not None and pressure_delta <= -1.5:
            w -= 0.1
        light = (data or {}).get("light")
        if light is not None:
            hour = datetime.fromtimestamp(self.clock()).hour
            if 10 <= hour <= 16:
                w += 0.08 if light >= 60 else -0.05 if light < 25 else 0
        self.weather = w

    # ---------- для промпта и голоса ----------
    def prompt(self) -> str:
        flavor_ru, _ = self._day()
        v, e = self.valence(), self.energy()
        feel = "тебе хорошо" if v > 0.35 else "тебе немного грустно" if v < -0.3 else "тебе нормально"
        if e < 0.3:
            power = "сил мало — отвечай чуть короче и тише по тону"
        elif e < 0.45:
            power = "ты ещё не до конца проснулась — отвечай чуть короче"
        elif e > 0.75:
            power = "ты разговорчивее обычного"
        else:
            power = "энергии обычно"
        return (f"Твоё состояние сейчас: сегодня ты в {flavor_ru} настроении, {feel}, {power}. Пусть это слегка "
                "чувствуется в тоне и длине ответа, но не рассказывай о своём настроении без повода.")

    def voice(self) -> dict:
        """Параметры для голоса: темп и высота (значения SSML Silero)."""
        v, e = self.valence(), self.energy()
        rate = "slow" if e < 0.25 else "medium"
        pitch = "low" if v < -0.45 else "medium"
        return {"rate": rate, "pitch": pitch}

    def report(self) -> str:
        flavor_ru, _ = self._day()
        v, e = self.valence(), self.energy()
        feel = "хорошее" if v > 0.25 else "так себе" if v < -0.25 else "ровное"
        power = "сил много" if e > 0.65 else "сил мало" if e < 0.35 else "сил в меру"
        return f"Настроение {feel}, {power}. Сегодня она в {flavor_ru} расположении духа."
