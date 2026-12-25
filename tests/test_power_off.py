"""«Выключи пк через 5 минут», «перезагрузи компьютер», «отмена»."""
import unittest
from datetime import datetime
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import power


class ParseTests(unittest.TestCase):
    def test_requests(self):
        for t in ("выключи пк через 5 минут", "Выключи компьютер", "выключи комп в 23:30", "заверши работу"):
            self.assertEqual(power.power_off_request(t), "shutdown", t)
        self.assertEqual(power.power_off_request("перезагрузи пк"), "restart")
        for t in ("как выключить пк?", "выключи музыку", "не выключай компьютер", "напомни выключить пк"):
            self.assertEqual(power.power_off_request(t), "", t)

    def test_delay(self):
        now = datetime(2026, 12, 8, 23, 20)
        self.assertEqual(power.delay_seconds("выключи пк через 5 минут", now), 300)
        self.assertEqual(power.delay_seconds("выключи пк в 23:30", now), 600)
        self.assertIsNone(power.delay_seconds("выключи пк", now))


class EngineTests(unittest.TestCase):
    def test_schedules_and_cancels(self):
        calls = []
        b = engine.Bina()
        with patch.object(power, "_run", lambda args: calls.append(args) or "ok"):
            reply = b.sleep_request("выключи пк через 5 минут")
            self.assertIn("выключу компьютер через 5 мин", reply)
            self.assertEqual(calls[-1][:4], ["shutdown", "/s", "/t", "300"])
            self.assertIn("отменила", b.sleep_request("отмена"))
            self.assertEqual(calls[-1], ["shutdown", "/a"])

    def test_now_gets_a_minute(self):
        calls = []
        with patch.object(power, "_run", lambda args: calls.append(args) or "ok"):
            reply = engine.Bina().sleep_request("выключи компьютер")
        self.assertIn("через минуту", reply)
        self.assertEqual(calls[-1][3], "60")
