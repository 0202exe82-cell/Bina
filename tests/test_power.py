"""Спящий режим: распознавание просьб, сон ко времени, отмена."""
import unittest
from datetime import datetime
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import power

NOW = datetime(2026, 11, 14, 16, 30)


class ParseTests(unittest.TestCase):
    def test_requests(self):
        for t in ("усыпи пк", "Бина, переведи компьютер в спящий режим", "спящий режим", "пк в сон",
                  "отправь комп спать", "усыпить ноутбук", "режим сна"):
            self.assertTrue(power.is_sleep_request(t), t)
        for t in ("иду спать", "напомни в 23:00 идти спать", "как перевести пк в спящий режим",
                  "не переводи пк в спящий режим", "пк не уходит в сон?", "хочу спать", "спокойной ночи"):
            self.assertFalse(power.is_sleep_request(t), t)

    def test_scheduled(self):
        x = power.parse_sleep_at("в 23:30 усыпи пк", NOW)
        self.assertEqual((x["action"], x["repeat"], datetime.fromtimestamp(x["at"])),
                         ("sleep", "once", datetime(2026, 11, 14, 23, 30)))
        self.assertEqual(power.parse_sleep_at("каждый день в 1:00 переводи пк в спящий режим", NOW)["repeat"],
                         "daily")
        self.assertIsNone(power.parse_sleep_at("усыпи пк", NOW))
        self.assertIsNone(power.parse_sleep_at("в 23:00 иду спать", NOW))


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.b = engine.Bina.__new__(engine.Bina)
        self.b.sleep_timer = None
        self.slept = []

    def test_sleep_and_cancel(self):
        with patch.object(engine.power, "sleep_now", lambda: self.slept.append(1) or "ok"):
            self.assertIn("Перевожу ПК", self.b.sleep_request("усыпи пк"))
            self.assertTrue(self.b.sleep_timer.is_alive())
            self.assertEqual(self.b.sleep_request("отмена"), "Хорошо, не усыпляю.")
            self.assertIsNone(self.b.sleep_timer)
            self.assertIsNone(self.b.sleep_request("отмена"))  # нечего отменять — обычная реплика
            self.b.schedule_sleep(0.01)
            self.b.sleep_timer.join(1) if self.b.sleep_timer else None
        self.assertEqual(self.slept, [1])

    def test_scheduled_sleep_event(self):
        with patch.object(engine, "say", lambda *a: None), patch.object(engine, "log", lambda *a: None), \
                patch.object(self.b, "schedule_sleep", lambda d: self.slept.append(d)):
            self.b.coder = self.b.doc = self.b.table = self.b.pending = self.b.task_plan = None
            out = list(self.b.initiate({"kind": "reminder", "action": "sleep", "time": "23:30", "late_min": 0}))
            self.assertIn("спящий режим", out[0]["v"])
            self.assertEqual(self.slept, [20])
            out = list(self.b.initiate({"kind": "reminder", "action": "sleep", "time": "23:30", "late_min": 60}))
            self.assertIn("пропущен", out[0]["v"])
            self.assertEqual(self.slept, [20])

if __name__ == "__main__":
    unittest.main()
