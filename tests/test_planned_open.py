"""«К 18:00 запусти blender и яндекс музыку»: разбор, срабатывание, открытие, ярлык программы лучше сайта."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import initiative as ini
import opener
import reminders as rm

NOW = datetime(2026, 11, 14, 14, 20)


class ParseTests(unittest.TestCase):
    def test_phrases(self):
        x = rm.parse_open("к 18:00 запусти blender и яндекс музыку", NOW)
        self.assertEqual((x["targets"], x["repeat"], datetime.fromtimestamp(x["at"])),
                         (["blender", "яндекс музыку"], "once", datetime(2026, 11, 14, 18, 0)))
        self.assertEqual(x["text"], "открыть blender, яндекс музыку")
        self.assertEqual(rm.parse_open("каждый день в 9 утра открывай почту", NOW)["repeat"], "daily")
        self.assertEqual(rm.parse_open("Бина, через 10 минут включи музыку", NOW)["targets"], ["музыку"])
        self.assertEqual(rm.parse_open("запусти в 18:00 стим, дискорд и ютуб", NOW)["targets"],
                         ["стим", "дискорд", "ютуб"])
        for t in ("открой блендер", "напомни в 18:00 открыть блендер", "включи свет"):
            self.assertIsNone(rm.parse_open(t, NOW), t)


class OpenerTests(unittest.TestCase):
    def test_installed_app_beats_partial_site_match(self):
        d = Path(tempfile.mkdtemp())
        (d / "Яндекс Музыка.lnk").write_text("x")
        with patch.object(opener, "shortcut_dirs", lambda: [d]):
            kind, target, _ = opener.resolve("яндекс музыку")
            self.assertEqual((kind, Path(target).name), ("app", "Яндекс Музыка.lnk"))
        with patch.object(opener, "shortcut_dirs", lambda: []):
            self.assertEqual(opener.resolve("яндекс музыку")[:2], ("url", "https://music.yandex.ru"))
            self.assertEqual(opener.resolve("яндекс")[:2], ("url", "https://ya.ru"))


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.saved = engine.HISTORY_FILE, engine.LEARN, engine.reminder_store
        tmp = Path(tempfile.mkdtemp())
        engine.HISTORY_FILE, engine.LEARN = tmp / "h.jsonl", False
        engine.reminder_store = rm.Reminders(tmp / "r.json")
        self.spoken, self.opened = [], []

    def tearDown(self):
        engine.HISTORY_FILE, engine.LEARN, engine.reminder_store = self.saved

    def run_gen(self, gen):
        def dispatch(tool, args):
            self.opened.append(args["target"])
            return "ok"
        resolve = lambda q: ("app", q, f"Запускаю {q}") if q != "нечто" else []
        with patch.object(engine, "say", lambda t, **k: self.spoken.append(t)), \
             patch.object(engine.bts_dispatcher, "dispatch", dispatch), patch.object(engine.opener, "resolve", resolve):
            return list(gen)

    def test_plan_then_fire(self):
        b = engine.Bina()
        out = self.run_gen(b.handle("к 18:00 запусти blender и яндекс музыку"))
        self.assertRegex(out[0]["v"], r"^Хорошо, (сегодня|завтра) в 18:00 запущу: blender, яндекс музыку\.$")
        item = engine.reminder_store.items[0]
        self.assertEqual(item["action"], "open")
        # срабатывание через наблюдателя
        clock = lambda: item["at"] + 5
        engine.reminder_store.clock = clock
        got = []
        w = ini.Watcher(ini.Policy(None, clock=clock), lambda ev: got.append(ev), probe=None, clock=clock,
                        reminders=engine.reminder_store)
        w.step()
        self.assertEqual((got[0]["action"], got[0]["targets"]), ("open", ["blender", "яндекс музыку"]))
        events = self.run_gen(b.initiate(got[0]))
        self.assertEqual(self.opened, ["blender", "яндекс музыку"])
        self.assertEqual(events[0]["v"], "Уже 18:00 — запускаю blender, яндекс музыку, как ты просил.")
        self.assertEqual(engine.reminder_store.items, [])

    def test_missing_target_reported(self):
        b = engine.Bina()
        ev = {"kind": "reminder", "id": 1, "text": "открыть нечто", "time": "18:00", "action": "open",
              "targets": ["нечто"], "late_min": 0}
        events = self.run_gen(b.initiate(ev))
        self.assertEqual([e["t"] for e in events], ["note"])
        self.assertIn("не получилось открыть «нечто»", events[0]["v"])


if __name__ == "__main__":
    unittest.main()
