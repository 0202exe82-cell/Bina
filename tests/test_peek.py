"""Бина сама иногда смотрит на экран (только окно на переднем плане) и спрашивает о том, что увидела."""
import unittest
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import initiative as ini
from test_initiative import Clock, DAY, FakeProbe

NOTEPAD = ("notepad.exe", r"C:\Windows\notepad.exe", "план.txt - Блокнот", False)
TELEGRAM = ("telegram.exe", r"C:\Telegram\Telegram.exe", "Telegram", False)


class RectProbe(FakeProbe):
    def window_rect(self):
        return (0, 0, 1200, 800)


class PeekWatcherTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(DAY - 3600)
        self.policy = ini.Policy(None, clock=self.clock)
        self.policy.peek_every_min = 30
        self.clock.t = DAY
        self.events = []
        self.probe = RectProbe()
        self.w = ini.Watcher(self.policy, lambda ev: self.events.append(ev), probe=self.probe, clock=self.clock,
                             talked_today=lambda: True)

    def run_for(self, seconds, step=10):
        for _ in range(seconds // step):
            self.clock.t += step
            self.w.step()

    def test_peeks_after_settling_then_waits(self):
        self.probe.fg = NOTEPAD
        self.run_for(100)
        self.assertEqual(self.events, [])  # в окне меньше 2 минут
        self.run_for(40)
        self.assertEqual([e["kind"] for e in self.events], ["peek"])
        self.assertEqual(self.events[0]["rect"], (0, 0, 1200, 800))
        self.run_for(20 * 60)
        self.assertEqual(len(self.events), 1)  # не чаще раза в 30 минут

    def test_never_in_telegram(self):
        self.probe.fg = TELEGRAM
        self.run_for(10 * 60)
        self.assertEqual(self.events, [])

    def test_off_by_default(self):
        self.policy.peek_every_min = 0
        self.probe.fg = NOTEPAD
        self.run_for(10 * 60)
        self.assertEqual(self.events, [])


class PeekEngineTests(unittest.TestCase):
    def test_initiate_describes_window_and_asks(self):
        b = engine.Bina()
        sent = []
        ev = {"kind": "peek", "exe": "notepad.exe", "name": "Блокнот", "title": "план.txt", "rect": (0, 0, 800, 600)}
        with patch.object(engine.vision, "grab_region", lambda r: b"\xff\xd8img") as g, \
             patch.object(engine, "vision_ask", lambda img, q, system="": "Открыт список покупок для платы."), \
             patch.object(engine, "stream_reply", lambda m, msgs: sent.append(msgs) or iter(["Собираешь плату?"])), \
             patch.object(engine, "say", lambda *a, **k: None), patch.object(engine, "log", lambda *a, **k: None):
            out = list(b.initiate(ev))
        self.assertTrue(any("Взглянула на экран" in str(e.get("v")) for e in out))
        self.assertIn("список покупок", sent[0][-1]["content"])
        self.assertIn("ты взглянула на экран", b.history[-2]["content"])

    def test_failed_look_stays_silent(self):
        b = engine.Bina()
        ev = {"kind": "peek", "exe": "notepad.exe", "name": "Блокнот", "title": "", "rect": (0, 0, 800, 600)}
        with patch.object(engine.vision, "grab_region", side_effect=engine.vision.VisionError("нет pillow")):
            self.assertEqual(list(b.initiate(ev)), [])

    def test_command(self):
        saved = (engine.PEEK_MIN, list(engine.PEEK_EXCLUDE))
        try:
            with patch.object(engine, "save_settings", lambda: None):
                out = engine.peek_command("вкл")
                self.assertIn("раз в 45 мин", out)
                self.assertIn("telegram.exe", out)
                engine.peek_command("исключить keepass")
                self.assertIn("keepass.exe", engine.policy.peek_exclude)
                self.assertIn("выкл", engine.peek_command("выкл"))
        finally:
            engine.PEEK_MIN, engine.PEEK_EXCLUDE = saved
            engine.peek_apply()
