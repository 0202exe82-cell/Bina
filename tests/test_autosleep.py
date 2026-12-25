"""Умный сон: предупреждение, отмена движением, занятость, паузы и «не усыпляй»."""
import unittest
from datetime import datetime
from unittest.mock import patch

import _stubs  # noqa: F401
import autosleep as asl
import engine


class StepTests(unittest.TestCase):
    def setUp(self):
        self.t = [datetime(2026, 11, 15, 20, 0).timestamp()]
        self.a = asl.AutoSleep(clock=lambda: self.t[0])

    def tick(self, idle, busy="", dt=15):
        self.t[0] += dt
        return self.a.step(idle, busy)

    def test_warn_then_sleep(self):
        self.assertEqual(self.tick(29 * 60), "")
        self.assertEqual(self.tick(30 * 60), "warn")
        self.assertEqual(self.tick(31 * 60, dt=60), "")
        self.assertEqual(self.tick(32 * 60, dt=60), "sleep")

    def test_mouse_cancels(self):
        self.tick(30 * 60)
        self.assertEqual(self.tick(3), "cancel")
        self.assertEqual(self.tick(30 * 60), "warn")  # снова ушёл — снова предупреждение

    def test_busy_blocks(self):
        self.assertEqual(self.tick(40 * 60, busy="процессор занят (60%)"), "")
        self.assertEqual(self.tick(40 * 60), "warn")
        self.assertEqual(self.tick(41 * 60, busy="Бина занята"), "cancel")

    def test_pause_and_grace(self):
        until = self.a.pause_until_morning()
        self.assertEqual((until.day, until.hour), (16, 7))
        self.assertEqual(self.tick(60 * 60), "")
        self.assertIn("на паузе", self.a.status())
        self.t[0] = until.timestamp() + 1
        self.a.last_tick = 0
        self.assertEqual(self.tick(60 * 60), "warn")
        self.a.grace()  # отсрочка: предупреждение снято, полчаса не усыпляет
        self.assertEqual(self.tick(60 * 60), "")

    def test_wake_from_sleep_gives_grace(self):
        self.tick(10)
        self.assertEqual(self.tick(60 * 60, dt=3 * 3600), "")  # ПК проснулся (из сети): долгий idle не в счёт

    def test_disabled(self):
        self.a.enabled = False
        self.assertEqual(self.tick(60 * 60), "")

    def test_busy_reason_and_phrases(self):
        self.assertEqual(asl.busy_reason(10, False, False), "")
        self.assertIn("процессор", asl.busy_reason(40, False, False))
        self.assertIn("не засыпать", asl.busy_reason(5, True, False))
        for t in ("не усыпляй", "Не усыпляй пк до утра", "не выключай компьютер сегодня"):
            self.assertTrue(asl.PAUSE.search(t), t)
        self.assertFalse(asl.PAUSE.search("усыпи пк"))


class EngineTests(unittest.TestCase):
    def test_pause_phrase_and_command(self):
        b = engine.Bina.__new__(engine.Bina)
        b.sleep_timer = None
        with patch.object(engine, "AUTO", asl.AutoSleep()):
            self.assertIn("не буду усыплять", b.sleep_request("не усыпляй до утра"))
            self.assertIn("на паузе", b.run_command("/умныйсон", ""))
        self.assertFalse(engine.power.is_sleep_request("не усыпляй"))


if __name__ == "__main__":
    unittest.main()
