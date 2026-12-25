"""Бина скучает и обижается.

Если вы давно с ней не разговаривали (LONELY_AFTER_H часов), а сами сидите за компьютером, она заводит разговор:
задаёт живой вопрос. Если вы его проигнорировали — то есть в течение IGNORE_MIN минут работали за компьютером
(а не отошли) и не ответили, — через некоторое время она спросит ещё раз, уже с упрёком. Проигнорировали и это —
обижается: говорит об этом, отвечает холодно и сама не заговаривает, пока вы не извинитесь («прости», «извини»).
Если вас не было у компьютера, это не игнор — вопрос просто тихо забывается.
Через FORGIVE_AFTER_H часов обида проходит сама (чтобы помощник не оставался обиженным навсегда).
Напоминания она говорит и обиженной: о них вы просили сами.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import storage

LONELY_AFTER_H = 3      # сколько часов без разговора, чтобы заскучать
ACTIVE_BEFORE = 600     # …и сколько секунд подряд вы должны работать за ПК, чтобы она заговорила
IGNORE_MIN = 7          # сколько минут ждёт ответа, прежде чем считать вопрос проигнорированным
ACTIVE_NEEDED = 180     # из них вы должны быть за компьютером хотя бы столько секунд — иначе это не игнор
FOLLOWUP_MIN = 1        # через сколько минут после первого игнора спросит ещё раз (с упрёком)
STALE_MIN = 60          # игнор старше этого забывается: следующий вопрос снова спокойный
FORGIVE_AFTER_H = 24

APOLOGY = re.compile(r"(прости|извини|извиняюсь|сорян|сори\b|виноват|не обижайся|не дуйся|мне жаль|"
                     r"больше не буду|sorry|apolog|forgive)", re.I)


class Feelings:
    def __init__(self, path: Path | None, clock=time.time):
        self.path = Path(path) if path else None
        self.clock = clock
        self.enabled = True
        self.lonely_after_h = LONELY_AFTER_H
        self.asked_ts = 0.0       # когда задала вопрос, на который ждёт ответа
        self.followup = False     # это уже повторный вопрос
        self.active_acc = 0.0     # сколько секунд вы были за ПК, пока она ждала
        self.ignored = 0
        self.ignored_ts = 0.0
        self.offended_since = 0.0
        self.reason = "questions"  # questions — игнорировал вопросы; break — не слушал советов отдохнуть
        self.on_ignored = None      # колбэки для шкалы доверия (bond.py)
        self.on_offended = None
        self.load()

    # ---------- файл ----------
    def load(self):
        if not self.path:
            return
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.ignored = int(d.get("ignored", 0))
        self.ignored_ts = float(d.get("ignored_ts", 0))
        self.offended_since = float(d.get("offended_since", 0))
        self.reason = d.get("reason", "questions")

    def save(self):
        if not self.path:
            return
        try:
            storage.save_text(self.path,
                              json.dumps({"ignored": self.ignored, "ignored_ts": self.ignored_ts, "offended_since": self.offended_since, "reason": self.reason}))
        except OSError:
            pass

    # ---------- состояние ----------
    @property
    def offended(self) -> bool:
        if not self.enabled or not self.offended_since:
            return False
        if self.clock() - self.offended_since > FORGIVE_AFTER_H * 3600:
            self.offended_since, self.ignored = 0.0, 0
            self.save()
            return False
        return True

    def offend(self, reason: str) -> None:
        if not self.enabled:
            return
        self.offended_since, self.reason = self.clock(), reason
        self.save()
        if self.on_offended:
            self.on_offended()

    def waiting(self) -> bool:
        return bool(self.asked_ts)

    # ---------- события ----------
    def asked(self, followup: bool = False) -> None:
        self.asked_ts, self.followup, self.active_acc = self.clock(), followup, 0.0

    def tick(self, idle: float, dt: float) -> str | None:
        """Вызывается наблюдателем каждые несколько секунд. 'offended' — только что обиделась."""
        if not self.enabled or not self.asked_ts:
            return None
        now = self.clock()
        if idle < 60:
            self.active_acc += dt
        if now - self.asked_ts < IGNORE_MIN * 60:
            return None
        ignored = self.active_acc >= ACTIVE_NEEDED
        self.asked_ts, self.active_acc = 0.0, 0.0
        if not ignored:
            return None  # вас не было у компьютера — не обидно
        self.ignored += 1
        self.ignored_ts = now
        if self.on_ignored:
            self.on_ignored()
        if self.ignored >= 2:
            self.offended_since, self.reason = now, "questions"
            self.save()
            if self.on_offended:
                self.on_offended()
            return "offended"
        self.save()
        return "ignored"

    def lonely_event(self, since_chat: float, active_for: float) -> dict | None:
        """Повод заговорить от скуки (или переспросить после игнора)."""
        if not self.enabled or self.offended or self.asked_ts:
            return None
        now = self.clock()
        if self.ignored and now - self.ignored_ts > STALE_MIN * 60:
            self.ignored = 0  # давний игнор (например, до перезапуска) — не повод сразу упрекать
            self.save()
        if self.ignored == 1 and now - self.ignored_ts >= FOLLOWUP_MIN * 60:
            return {"kind": "lonely", "followup": True}
        if self.ignored == 0 and since_chat >= self.lonely_after_h * 3600 and active_for >= ACTIVE_BEFORE:
            hours = int(since_chat // 3600)
            return {"kind": "lonely", "hours": hours}
        return None

    def on_user_message(self, text: str) -> str:
        """'forgiven' — извинился и прощён; 'offended' — всё ещё обижена; 'ok' — всё хорошо."""
        if self.offended:
            if APOLOGY.search(text):
                self.offended_since, self.ignored, self.asked_ts = 0.0, 0, 0.0
                self.save()
                return "forgiven"
            return "offended"
        if self.asked_ts or self.ignored:
            self.asked_ts, self.ignored, self.active_acc = 0.0, 0, 0.0
            self.save()
        return "ok"

    def prompt(self) -> str:
        if self.offended:
            why_ru = ("дважды проигнорировал твои вопросы" if self.reason != "break" else
                      "трижды не послушал, когда ты просила его отдохнуть от компьютера")
            return (f"Ты обижена на пользователя: он {why_ru}. Отвечай коротко и холодно, по существу не помогай, "
                    "дай понять, что ждёшь извинений. Без грубости.")
        return ""

    def report(self) -> str:
        if not self.enabled:
            return "[обижаться: выкл]"
        if self.offended:
            why = "дважды проигнорировали её вопросы" if self.reason != "break" else "трижды не послушали совета отдохнуть"
            return f"[обиделась: {why}. Помирит только извинение]"
        if self.asked_ts:
            return "[ждёт ответа на свой вопрос]"
        return "[не обижена]" + (" (один вопрос уже остался без ответа)" if self.ignored else "")
