"""Напоминания: разбор фраз, расписание, срабатывание через наблюдателя, «ещё 15 минут», команды."""
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import initiative as ini
import reminders as rm

NOW = datetime(2026, 11, 13, 1, 20)  # пятница, ночь


class ParseTests(unittest.TestCase):
    def check(self, text, what, repeat, when):
        r = rm.parse(text, NOW)
        self.assertEqual((r["text"], r["repeat"], datetime.fromtimestamp(r["at"])), (what, repeat, when), text)

    def test_phrases(self):
        self.check("напомни в 23:00 идти спать", "идти спать", "once", datetime(2026, 11, 13, 23, 0))
        self.check("Напоминай каждый день в 23:00 ложиться спать", "ложиться спать", "daily",
                   datetime(2026, 11, 13, 23, 0))
        self.check("каждый день в 23:00 напоминай идти спать", "идти спать", "daily", datetime(2026, 11, 13, 23, 0))
        self.check("Бина, пожалуйста, напомни в 11 вечера о том, что пора спать", "пора спать", "once",
                   datetime(2026, 11, 13, 23, 0))
        self.check("напомни через 20 минут проверить печать", "проверить печать", "once",
                   datetime(2026, 11, 13, 1, 40))
        self.check("напомни через полчаса выключить паяльник", "выключить паяльник", "once",
                   datetime(2026, 11, 13, 1, 50))
        self.check("завтра в 9 утра напомни позвонить", "позвонить", "once", datetime(2026, 11, 14, 9, 0))
        self.check("напомни в 1:10 выпить воды", "выпить воды", "once", datetime(2026, 11, 14, 1, 10))  # уже прошло
        self.check("напомни мне в 23 30 лечь", "лечь", "once", datetime(2026, 11, 13, 23, 30))
        self.check("напомни купить хлеб в 18:30", "купить хлеб", "once", datetime(2026, 11, 13, 18, 30))

    def test_weekdays_skip_weekend(self):
        sat = datetime(2026, 11, 14, 12, 0)
        r = rm.parse("по будням напомни в 8 утра про зарядку", sat)
        self.assertEqual(datetime.fromtimestamp(r["at"]), datetime(2026, 11, 16, 8, 0))  # понедельник
        self.assertEqual(r["text"], "про зарядку")

    def test_not_a_reminder_or_no_time(self):
        for t in ("напомни, о чём мы говорили вчера", "напомни как зовут того автора", "что такое резистор"):
            with self.assertRaisesRegex(rm.ParseError, "не просьба"):
                rm.parse(t, NOW)
        with self.assertRaisesRegex(rm.ParseError, "не поняла"):
            rm.parse("напомни купить хлеб", NOW)
        with self.assertRaises(rm.ParseError):
            rm.parse("напомни в 25:00 спать", NOW)

    def test_snooze(self):
        cases = {"ещё 15 минут": 15, "позже": 15, "потом": 15, "через 10 минут": 10, "полчаса": 30, "ещё час": 60,
                 "давай через 5 минут": 5}
        for t, n in cases.items():
            self.assertEqual(rm.snooze_minutes(t), n, t)
        for t in ("нет, спасибо", "уже иду", "расскажи что-нибудь про звёзды"):
            self.assertIsNone(rm.snooze_minutes(t), t)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.t = NOW.timestamp()
        self.path = Path(tempfile.mkdtemp()) / "r.json"
        self.store = rm.Reminders(self.path, clock=lambda: self.t)

    def test_once_daily_and_late(self):
        once = self.store.add(rm.parse("напомни через 20 минут проверить печать", NOW))
        daily = self.store.add(rm.parse("каждый день в 23:00 напоминай идти спать", NOW))
        self.assertEqual(self.store.due(), [])
        self.t += 21 * 60
        due = self.store.due()
        self.assertEqual([d["id"] for d in due], [once["id"]])
        self.store.done(once["id"])
        self.assertEqual(len(self.store.items), 1)
        self.t = datetime(2026, 11, 13, 23, 0, 5).timestamp()
        self.assertEqual(self.store.due()[0]["text"], "идти спать")
        self.store.done(daily["id"])
        self.assertEqual(datetime.fromtimestamp(self.store.items[0]["at"]), datetime(2026, 11, 14, 23, 0))
        # ПК был выключен весь следующий вечер: старое напоминание не звучит, а ждёт следующего дня
        self.t = datetime(2026, 11, 15, 9, 0).timestamp()
        self.assertEqual(self.store.due(), [])
        self.assertEqual(datetime.fromtimestamp(self.store.items[0]["at"]), datetime(2026, 11, 15, 23, 0))
        again = rm.Reminders(self.path)
        self.assertEqual(len(again.items), 1)

    def test_listing_and_remove(self):
        self.assertIn("напоминаний нет", self.store.listing())
        self.store.add(rm.parse("каждый день в 23:00 напоминай идти спать", NOW))
        self.assertIn("1. каждый день в 23:00: идти спать", self.store.listing())
        self.assertIsNotNone(self.store.remove(1))
        self.assertIsNone(self.store.remove(1))


class WatcherTests(unittest.TestCase):
    def test_reminder_fires_even_when_quiet_and_retries_when_busy(self):
        t = [datetime(2026, 11, 13, 22, 59, 58).timestamp()]
        clock = lambda: t[0]
        store = rm.Reminders(None, clock=clock)
        store.add(rm.parse("напомни в 23:00 идти спать", datetime.fromtimestamp(t[0])))
        policy = ini.Policy(None, clock=clock)
        policy.quiet(600)  # тихий режим не мешает напоминанию
        got, answer = [], [False]
        w = ini.Watcher(policy, lambda ev: (got.append(ev), answer[0])[1], probe=None, clock=clock, reminders=store)
        self.assertIsNone(w.step())
        t[0] += 5
        self.assertIsNone(w.step())  # Бина занята — повторит
        answer[0] = None
        t[0] += 5
        ev = w.step()
        self.assertEqual((ev["kind"], ev["text"], ev["time"]), ("reminder", "идти спать", "23:00"))
        self.assertEqual(len(got), 2)
        self.assertEqual(store.items, [])
        t[0] += 5
        self.assertIsNone(w.step())


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.HISTORY_FILE, engine.LEARN, engine.reminder_store, engine.policy)
        tmp = Path(tempfile.mkdtemp())
        engine.HISTORY_FILE = tmp / "h.jsonl"
        engine.LEARN = False
        engine.reminder_store = rm.Reminders(tmp / "r.json")
        engine.policy = ini.Policy(None)
        self.sent, self.spoken = [], []
        self.answer = "Уже 23:00 — ты просил напомнить: пора спать. Доделаешь завтра со свежей головой."

    def tearDown(self):
        engine.HISTORY_FILE, engine.LEARN, engine.reminder_store, engine.policy = self.saved

    def run_gen(self, gen, fail=False):
        def chat(**kw):
            if fail:
                raise ConnectionError("ollama не запущена")
            self.sent.append(kw["messages"])
            return iter([{"message": {"content": self.answer}}])
        with patch.object(engine.ollama, "chat", chat), \
             patch.object(engine, "say", lambda t, **k: self.spoken.append(t)):
            return list(gen)

    def text(self, events):
        return "".join(e["v"] for e in events if e["t"] in ("token", "note"))

    def test_ask_by_words(self):
        b = engine.Bina()
        out = self.text(self.run_gen(b.handle("Напоминай каждый день в 23:00 идти спать")))
        self.assertEqual(out, "Хорошо, напомню: каждый день в 23:00: идти спать.")
        self.assertEqual(self.sent, [])  # без модели
        self.assertEqual(self.spoken, [out])
        self.assertEqual(engine.reminder_store.items[0]["repeat"], "daily")
        out = self.text(self.run_gen(b.handle("напомни купить хлеб")))
        self.assertIn("Не поняла, когда напомнить", out)
        self.run_gen(b.handle("напомни, о чём мы говорили вчера"))
        self.assertEqual(len(self.sent), 1)  # это вопрос к модели, а не напоминание
        self.assertIn("1. каждый день в 23:00: идти спать", self.text(self.run_gen(b.handle("/напоминания"))))
        self.assertIn("удалено", self.text(self.run_gen(b.handle("/напоминания удалить 1"))))
        self.assertEqual(engine.reminder_store.items, [])

    def test_fire_and_snooze(self):
        b = engine.Bina()
        ev = {"kind": "reminder", "id": 1, "text": "идти спать", "time": "23:00", "late_min": 0}
        self.assertIn("пора спать", self.text(self.run_gen(b.initiate(ev))))
        prompt = self.sent[0][-1]["content"]
        self.assertIn("просил напомнить: «идти спать»", prompt)
        self.assertEqual(b.history[-2]["content"], "[время напоминания 23:00: идти спать]")
        out = self.text(self.run_gen(b.handle("ещё 15 минут")))
        self.assertEqual(out, "Хорошо, напомню через 15 мин.")
        item = engine.reminder_store.items[0]
        self.assertAlmostEqual(item["at"] - time.time(), 900, delta=5)
        self.assertEqual(item["text"], "идти спать")

    def test_reminder_without_model_and_in_coder_mode(self):
        b = engine.Bina()
        b.coder = True
        ev = {"kind": "reminder", "id": 1, "text": "идти спать", "time": "23:00", "late_min": 0}
        out = self.text(self.run_gen(b.initiate(ev), fail=True))
        self.assertEqual(out, "Напоминаю: идти спать.")
        self.assertEqual(self.spoken, ["Напоминаю: идти спать."])


if __name__ == "__main__":
    unittest.main()
