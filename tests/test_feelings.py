"""Скучает и обижается: вопрос от скуки, игнор, повторный вопрос, обида, извинение."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import feelings as fe
import initiative as ini

DAY = datetime(2026, 11, 13, 15, 0).timestamp()


class Clock:
    def __init__(self, t=DAY):
        self.t = t

    def __call__(self):
        return self.t


class Probe:
    def __init__(self):
        self.idle = 0.0

    def idle_seconds(self):
        return self.idle

    def foreground(self):
        return ("explorer.exe", r"C:\Windows\explorer.exe", "", False)


class WatcherFlow(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(DAY - 7200)
        self.policy = ini.Policy(None, clock=self.clock)
        self.heart = fe.Feelings(None, clock=self.clock)
        self.clock.t = DAY
        self.probe = Probe()
        self.events = []
        self.since_chat = 4 * 3600
        self.w = ini.Watcher(self.policy, lambda ev: self.events.append(ev), probe=self.probe, clock=self.clock,
                             feelings=self.heart, since_chat=lambda: self.since_chat)

    def run_for(self, seconds, step=5):
        out = []
        for _ in range(int(seconds / step)):
            self.clock.t += step
            ev = self.w.step()
            if ev:
                out.append(ev)
        return out

    def test_lonely_ignored_twice_then_offended(self):
        got = self.run_for(11 * 60)  # 10 минут работы за ПК — и она заговаривает
        self.assertEqual(got, [{"kind": "lonely", "hours": 4}])
        self.assertTrue(self.heart.waiting())
        got = self.run_for(fe.IGNORE_MIN * 60 + fe.FOLLOWUP_MIN * 60 + 10)
        self.assertEqual(got, [{"kind": "lonely", "followup": True}])
        self.assertEqual(self.heart.ignored, 1)
        got = self.run_for(fe.IGNORE_MIN * 60 + 10)
        self.assertEqual(got, [{"kind": "offended"}])
        self.assertTrue(self.heart.offended)
        self.assertEqual(self.run_for(3 * 3600), [])  # обиженная сама не заговаривает

    def test_away_is_not_ignoring(self):
        self.run_for(11 * 60)
        self.probe.idle = 30 * 60  # ушёл от компьютера
        self.run_for(fe.IGNORE_MIN * 60 + 10)
        self.assertEqual(self.heart.ignored, 0)
        self.assertFalse(self.heart.waiting())

    def test_answer_resets(self):
        self.run_for(11 * 60)
        self.assertEqual(self.heart.on_user_message("да вот, паяю"), "ok")
        self.assertFalse(self.heart.waiting())
        self.since_chat = 0
        self.assertEqual(self.run_for(2 * 3600), [])


class FeelingsUnit(unittest.TestCase):
    def test_apology_and_auto_forgive(self):
        clock = Clock()
        path = Path(tempfile.mkdtemp()) / "f.json"
        h = fe.Feelings(path, clock=clock)
        h.offended_since = clock.t
        h.save()
        h2 = fe.Feelings(path, clock=clock)
        self.assertTrue(h2.offended)
        self.assertEqual(h2.on_user_message("ну и ладно"), "offended")
        self.assertEqual(h2.on_user_message("Прости, пожалуйста, я был занят"), "forgiven")
        self.assertFalse(h2.offended)
        h2.offended_since = clock.t
        clock.t += 25 * 3600
        self.assertFalse(h2.offended)
        h2.enabled = False
        h2.offended_since = clock.t
        self.assertFalse(h2.offended)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.HISTORY_FILE, engine.LEARN, engine.heart, engine.policy)
        tmp = Path(tempfile.mkdtemp())
        engine.HISTORY_FILE, engine.LEARN = tmp / "h.jsonl", False
        engine.policy = ini.Policy(None)
        with patch.object(engine, "FEELINGS_FILE", tmp / "f.json"):
            engine.load_heart()
        self.sent = []

    def tearDown(self):
        engine.HISTORY_FILE, engine.LEARN, engine.heart, engine.policy = self.saved

    def run_gen(self, gen):
        def chat(**kw):
            self.sent.append(kw["messages"])
            return iter([{"message": {"content": "Ладно."}}])
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a, **k: None):
            return list(gen)

    def test_offended_prompt_and_forgiveness(self):
        b = engine.Bina()
        events = self.run_gen(b.initiate({"kind": "offended"}))
        self.assertIn("дважды проигнорировал", self.sent[-1][-1]["content"])
        engine.heart.offended_since = engine.heart.clock()
        self.assertEqual(engine.policy.allowed({"kind": "back"}), "обижена")
        events = self.run_gen(b.handle("помоги с кодом"))
        self.assertIn("Ты обижена на пользователя", self.sent[-1][0]["content"])
        self.assertIn({"t": "mood", "offended": True}, events)
        events = self.run_gen(b.handle("прости меня"))
        self.assertIn("только что извинился", self.sent[-1][0]["content"])
        self.assertIn({"t": "mood", "offended": False}, events)
        self.run_gen(b.handle("как дела?"))
        self.assertNotIn("извинился", self.sent[-1][0]["content"])
        self.assertIn("не обижена", self.run_gen(b.handle("/обида"))[0]["v"])

    def test_lonely_prompt_and_since_chat(self):
        self.assertGreater(engine.seconds_since_chat(), 10 ** 8)
        engine.log("s", "user", "привет")
        self.assertLess(engine.seconds_since_chat(), 5)
        b = engine.Bina()
        self.run_gen(b.initiate({"kind": "lonely", "hours": 5}))
        self.assertIn("не разговаривали уже 5 ч", self.sent[-1][-1]["content"])
        self.run_gen(b.initiate({"kind": "lonely", "followup": True}))
        self.assertIn("Ты меня игнорируешь?", self.sent[-1][-1]["content"])

    def test_enabled_after_load(self):
        self.assertTrue(engine.heart.enabled)
        engine.set_settings(sulk=False)
        self.assertFalse(engine.heart.enabled)
        engine.set_settings(sulk=True)


if __name__ == "__main__":
    unittest.main()
