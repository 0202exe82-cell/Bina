"""Перерывы: Бина замечает, что вы слишком долго сидите за компьютером.

Присутствие — по клавиатуре и мыши: если их не трогали BREAK_MIN минут подряд, вы отошли, и это перерыв
(счёт начинается заново). Поэтому, когда вас и так нет, советов не будет.

Без перерыва:
  через FIRST_MIN минут     — спокойный совет: размяться, прогуляться, отвлечься;
  ещё через SECOND_MIN      — настойчивее, с лёгким раздражением;
  ещё через THIRD_MIN       — раздражённо: последнее предупреждение;
  ещё через THIRD_MIN       — обижается (помирит «прости»; см. feelings.py).
Сделали перерыв — всё сбрасывается.
"""
from __future__ import annotations

import time

FIRST_MIN = 60
SECOND_MIN = 30
THIRD_MIN = 15
BREAK_MIN = 5          # столько минут без клавиатуры и мыши — это перерыв
ACTIVE_IDLE = 120      # бездействие меньше этого — вы за компьютером


class BreakCoach:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.enabled = True
        self.first_min = FIRST_MIN
        self.sit_start = None   # с какого момента сидите без перерыва
        self.stage = 0          # сколько советов уже прозвучало
        self.last_advice = 0.0
        self.idle_since = None
        self.on_break_taken = None  # колбэк: сделал перерыв после её совета (для доверия)

    def minutes(self) -> int:
        return int((self.clock() - self.sit_start) // 60) if self.sit_start else 0

    def _reset(self):
        self.sit_start, self.stage, self.last_advice = None, 0, 0.0

    def next_due(self) -> float | None:
        if self.sit_start is None:
            return None
        if self.stage == 0:
            return self.sit_start + self.first_min * 60
        gap = {1: SECOND_MIN, 2: THIRD_MIN, 3: THIRD_MIN}.get(self.stage)
        return self.last_advice + gap * 60 if gap else None

    def tick(self, idle: float) -> dict | None:
        """Каждый опрос наблюдателя. Возвращает событие для Бины или None."""
        now = self.clock()
        if not self.enabled:
            self._reset()
            return None
        if idle >= BREAK_MIN * 60:
            if self.stage >= 1 and self.on_break_taken:
                self.on_break_taken()  # послушался совета
            self._reset()  # отошёл — это и есть перерыв
            return None
        if idle >= ACTIVE_IDLE:
            return None
        if self.sit_start is None:
            self.sit_start = now - idle
            return None
        due = self.next_due()
        if due is None or now < due:
            return None
        return {"kind": "break", "stage": self.stage + 1, "minutes": self.minutes()}

    def spoke(self, stage: int) -> None:
        """Совет прозвучал. После обиды счёт начинается заново (обида уже сказала всё)."""
        if stage >= 4:
            self._reset()
            self.sit_start = self.clock()
            return
        self.stage = stage
        self.last_advice = self.clock()

    def report(self) -> str:
        if not self.enabled:
            return "[советы о перерывах: выкл]"
        if self.sit_start is None:
            return f"[сидите недолго; первый совет — через {self.first_min} мин без перерыва]"
        due = self.next_due()
        left = max(0, int((due - self.clock()) // 60)) if due else 0
        return (f"[без перерыва {self.minutes()} мин, советов было: {self.stage}; следующий — через {left} мин. "
                f"Перерыв — {BREAK_MIN} мин без клавиатуры и мыши]")


def describe(ev: dict) -> str:
    m = int(ev.get("minutes", 0))
    span = f"{m // 60} ч {m % 60} мин" if m >= 60 else f"{m} мин"
    stage = ev.get("stage", 1)
    if stage == 1:
        return f"Пользователь сидит за компьютером уже {span} без перерыва."
    if stage == 2:
        return f"Ты уже советовала ему сделать перерыв полчаса назад, а он всё сидит — уже {span}."
    if stage == 3:
        return f"Ты дважды просила его сделать перерыв, а он продолжает сидеть — уже {span}."
    return f"Ты трижды просила его сделать перерыв, а он так и сидит — уже {span}."


def instruction(ev: dict) -> str:
    stage = ev.get("stage", 1)
    return ["Спокойно и мягко, как дружеский совет, предложи сделать перерыв: размяться, прогуляться, "
            "переключиться на другое дело. Одна-две фразы, без нотаций.",
            "Напомни ещё раз — настойчивее, с лёгким раздражением, но с заботой. Одна-две фразы.",
            "Раздражённо и коротко: скажи, что это последнее предупреждение, иначе обидишься.",
            "Коротко скажи, что обиделась: ты трижды просила отдохнуть, а он не слушает, и разговаривать ты не "
            "будешь, пока он не извинится. Без грубости."][min(stage, 4) - 1]
