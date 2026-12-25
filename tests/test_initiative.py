"""Бина сама начинает разговор: правила, наблюдатель, ответ модели, «не сейчас», /тихо, канал в окно."""
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import initiative as ini

DAY = datetime(2026, 11, 13, 15, 0).timestamp()  # пятница, 15:00


class Clock:
    def __init__(self, t=DAY):
        self.t = t

    def __call__(self):
        return self.t


class FakeProbe:
    def __init__(self):
        self.idle, self.fg = 0.0, ("explorer.exe", r"C:\Windows\explorer.exe", "", False)

    def idle_seconds(self):
        return self.idle

    def foreground(self):
        return self.fg


BLENDER = ("blender.exe", r"C:\Program Files\Blender\blender.exe", "korpus_meteo.blend - Blender 4.2", False)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(DAY - 3600)
        self.p = ini.Policy(None, clock=self.clock)
        self.clock.t = DAY  # после запуска прошёл час
        self.app = {"kind": "app", "exe": "blender.exe"}

    def test_limits(self):
        self.assertEqual(self.p.allowed(self.app), "")
        self.p.spoke(self.app)
        self.clock.t += 60
        self.assertEqual(self.p.allowed({"kind": "back"}), "недавно уже говорила")
        self.clock.t += ini.MIN_GAP_MIN * 60
        self.assertEqual(self.p.allowed(self.app), "про эту программу уже говорила")
        self.assertEqual(self.p.allowed({"kind": "app", "exe": "kicad.exe"}), "")
        self.assertEqual(self.p.allowed(self.app, fullscreen=True), "полный экран")

    def test_daily_cap_and_new_day(self):
        self.p.max_per_day = 2
        for exe in ("a.exe", "b.exe"):
            self.p.spoke({"kind": "app", "exe": exe})
        self.clock.t += 3 * 3600
        self.assertEqual(self.p.allowed({"kind": "back"}), "лимит на сегодня")
        self.clock.t += 24 * 3600
        self.assertEqual(self.p.allowed({"kind": "back"}), "")

    def test_quiet_night_chat_startup(self):
        self.p.quiet(60)
        self.assertEqual(self.p.allowed(self.app), "тихий режим")
        self.p.quiet(0)
        self.p.chat_activity()
        self.assertEqual(self.p.allowed(self.app), "идёт разговор")
        self.clock.t += 600
        self.assertEqual(self.p.allowed(self.app), "")
        self.clock.t = datetime(2026, 11, 14, 3, 0).timestamp()
        self.assertEqual(self.p.allowed(self.app), "ночь")
        self.assertEqual(self.p.allowed({"kind": "back"}), "")  # вернулся к ПК ночью — встретить можно
        fresh = ini.Policy(None, clock=self.clock)
        self.assertEqual(fresh.allowed({"kind": "back"}), "только что запустилась")
        fresh.enabled = False
        self.assertEqual(fresh.allowed({"kind": "back"}), "выключено")

    def test_saved_between_runs(self):
        path = Path(tempfile.mkdtemp()) / "initiative.json"
        p = ini.Policy(path, clock=self.clock)
        p.spoke(self.app)
        p.quiet(30)
        q = ini.Policy(path, clock=self.clock)
        self.assertEqual(q.apps, {"blender.exe": DAY})
        self.assertGreater(q.dnd_until, DAY)


class WatcherTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(DAY - 3600)
        self.policy = ini.Policy(None, clock=self.clock)
        self.clock.t = DAY
        self.events, self.answer = [], None
        self.probe = FakeProbe()
        self.w = ini.Watcher(self.policy, self.on_event, probe=self.probe, clock=self.clock)

    def on_event(self, ev):
        self.events.append(ev)
        return self.answer

    def tick(self, seconds=5):
        self.clock.t += seconds
        return self.w.step()

    def test_app_after_settling(self):
        self.probe.fg = BLENDER
        self.tick()
        self.tick(10)
        self.assertEqual(self.events, [])  # меньше 25 с — ещё не повод
        ev = self.tick(20)
        self.assertEqual(ev["cat"], "3d")
        self.assertEqual(ev["name"], "Blender")
        self.assertEqual(ev["title"], "korpus_meteo.blend")
        self.tick(30)
        self.assertEqual(len(self.events), 1)  # второй раз — нет

    def test_busy_does_not_count(self):
        self.probe.fg = BLENDER
        self.tick()
        self.answer = False  # Бина занята ответом
        self.tick(30)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.policy.count, 0)
        self.answer = None
        self.tick(5)
        self.assertEqual(len(self.events), 2)
        self.assertEqual(self.policy.count, 1)

    def test_games_and_unknown_apps_are_quiet(self):
        self.probe.fg = ("game.exe", r"D:\SteamLibrary\steamapps\common\Game\game.exe", "Game", True)
        for _ in range(10):
            self.tick(10)
        self.probe.fg = ("chrome.exe", r"C:\chrome.exe", "Новости", False)
        for _ in range(10):
            self.tick(10)
        self.assertEqual(self.events, [])

    def test_back_after_break(self):
        self.probe.idle = 25 * 60
        self.tick()
        self.probe.idle = 2
        self.tick()
        self.assertEqual(self.events, [])
        ev = self.tick(25)
        self.assertEqual(ev, {"kind": "back", "away_min": 25})
        self.tick(30)
        self.assertEqual(len(self.events), 1)

    def test_evening_when_not_talked(self):
        self.clock.t = datetime(2026, 11, 13, 20, 0).timestamp()
        self.w.talked_today = lambda: False
        self.w.active_since = self.clock.t
        self.tick(5)
        self.assertEqual(self.events, [])
        ev = self.tick(600)
        self.assertEqual(ev, {"kind": "evening"})


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.HISTORY_FILE, engine.SETTINGS_FILE, engine.policy, engine.LEARN,
                      engine.INITIATIVE)
        tmp = Path(tempfile.mkdtemp())
        engine.HISTORY_FILE, engine.SETTINGS_FILE = tmp / "h.jsonl", tmp / "s.json"
        engine.policy = ini.Policy(tmp / "i.json")
        engine.LEARN = False
        self.sent, self.spoken = [], []

    def tearDown(self):
        (engine.HISTORY_FILE, engine.SETTINGS_FILE, engine.policy, engine.LEARN,
         engine.INITIATIVE) = self.saved

    def chat(self, **kw):
        self.sent.append(kw["messages"])
        return iter([{"message": {"content": "Вижу, ты в Blender. Что будешь моделить — корпус для метеостанции?"}}])

    def run_gen(self, gen):
        with patch.object(engine.ollama, "chat", self.chat), \
             patch.object(engine, "say", lambda t, **k: self.spoken.append(t)):
            return list(gen)

    def test_initiate_app(self):
        b = engine.Bina()
        ev = {"kind": "app", "exe": "blender.exe", "cat": "3d", "name": "Blender", "title": "korpus_meteo.blend"}
        events = self.run_gen(b.initiate(ev))
        text = "".join(e["v"] for e in events if e["t"] == "token")
        self.assertIn("Blender", text)
        prompt = self.sent[0][-1]["content"]
        self.assertIn("сел работать в Blender (3D-моделирование)", prompt)
        self.assertIn("«korpus_meteo.blend»", prompt)
        self.assertIn("сама начинаешь разговор", prompt)
        self.assertEqual(b.history[-2], {"role": "user", "content": "[открыл Blender (korpus_meteo.blend)]"})
        self.assertEqual(b.history[-1]["role"], "assistant")
        self.assertTrue(self.spoken)
        rows = engine.read_history()
        self.assertEqual([r["role"] for r in rows], ["assistant"])

    def test_not_now_silences(self):
        b = engine.Bina()
        self.run_gen(b.initiate({"kind": "back", "away_min": 30}))
        n = len(self.sent)
        events = self.run_gen(b.handle("не сейчас"))
        self.assertEqual(events, [{"t": "token", "v": "Хорошо, не буду отвлекать."}])
        self.assertEqual(len(self.sent), n)  # модель не спрашивали
        self.assertEqual(engine.policy.allowed({"kind": "back"}), "тихий режим")
        # «не сейчас» без её реплики — обычное сообщение
        self.run_gen(b.handle("не сейчас"))
        self.assertEqual(len(self.sent), n + 1)

    def test_quiet_and_toggle_commands(self):
        b = engine.Bina()
        out = self.run_gen(b.handle("/тихо 3"))
        self.assertIn("не буду заговаривать сама до", out[0]["v"])
        self.assertAlmostEqual(engine.policy.dnd_until - engine.policy.clock(), 3 * 3600, delta=5)
        self.run_gen(b.handle("/тихо 30 мин"))
        self.assertAlmostEqual(engine.policy.dnd_until - engine.policy.clock(), 1800, delta=5)
        self.run_gen(b.handle("/тихо выкл"))
        self.assertEqual(engine.policy.dnd_until, 0)
        self.run_gen(b.handle("/сама выкл"))
        self.assertFalse(engine.INITIATIVE)
        engine.load_settings()
        self.assertFalse(engine.policy.enabled)
        self.run_gen(b.handle("/сама вкл"))
        self.assertTrue(engine.policy.enabled)

    def test_talked_today(self):
        self.assertFalse(engine.talked_today())
        engine.log("s", "user", "привет")
        self.assertTrue(engine.talked_today())

    def test_initiate_skipped_in_coder_mode(self):
        b = engine.Bina()
        b.coder = True
        self.assertEqual(self.run_gen(b.initiate({"kind": "back", "away_min": 30})), [])


class PushChannelTests(unittest.TestCase):
    def test_push_and_busy(self):
        import test_app  # noqa: F401  (заглушки fastapi/uvicorn/pydantic)
        import bina
        tmp = Path(tempfile.mkdtemp())
        saved = engine.HISTORY_FILE, engine.LEARN
        engine.HISTORY_FILE, engine.LEARN = tmp / "h.jsonl", False
        try:
            bina.bina = engine.Bina()
            start = bina.get_push(after=-1)["seq"]
            got = {}
            t = threading.Thread(target=lambda: got.update(bina.get_push(after=start, wait=5)))
            t.start()
            chat = lambda **kw: iter([{"message": {"content": "Ты вернулся. Как прошло?"}}])
            with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a, **k: None):
                self.assertTrue(bina.run_initiative({"kind": "back", "away_min": 40}))
                with bina.lock:  # идёт ответ на сообщение — повод пропускается
                    self.assertFalse(bina.run_initiative({"kind": "back", "away_min": 40}))
            t.join(5)
            self.assertTrue(got["events"])  # ожидание проснулось на первом событии
            kinds = [e["t"] for e in bina.get_push(after=start, wait=0)["events"]]
            self.assertEqual(kinds[0], "begin")
            self.assertEqual(kinds[-1], "end")
            self.assertIn("token", kinds)
        finally:
            engine.HISTORY_FILE, engine.LEARN = saved


class ScreenTests(unittest.TestCase):
    def test_lonely_knows_or_admits_not_knowing(self):
        unknown = ini.describe({"kind": "lonely", "hours": 50})
        self.assertIn("ты не знаешь", unknown)
        known = ini.describe({"kind": "lonely", "hours": 50,
                                     "fg": {"name": "Browser", "title": "Mixamo"}})
        self.assertIn("Browser («Mixamo»)", known)
        self.assertNotIn("видишь только", ini.instruction({"kind": "lonely", "hours": 5}))
        self.assertNotIn("переднем плане", ini.describe({"kind": "reminder", "time": "10:00", "text": "чай"}))


if __name__ == "__main__":
    unittest.main()
