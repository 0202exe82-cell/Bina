"""Скрытое доверие Бины: рост с лимитом, падение, остывание, отъезд, тайная предыстория."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import bond as bd
import engine
import feelings as fe
import initiative as ini

NOW = datetime(2026, 11, 14, 11, 0)
DAY = 86400


class Clock:
    def __init__(self):
        self.t = NOW.timestamp()

    def __call__(self):
        return self.t


def make(trust=None):
    d = Path(tempfile.mkdtemp())
    c = Clock()
    b = bd.Bond(d / "bond.json", d / "story.json", clock=c)
    if trust is not None:
        b.s["trust"] = float(trust)
    return b, c, d


class BondTests(unittest.TestCase):
    def test_growth_caps(self):
        b, c, _ = make()
        for _ in range(3):
            b.message()
        self.assertEqual(b.trust, 21)  # день общения
        for _ in range(5):
            b.answered_initiative()
            b.care()
            b.shared()
        self.assertEqual(b.trust, 25)  # дневной предел +5
        c.t += DAY
        b.answered_initiative()
        self.assertEqual(b.trust, 26)

    def test_drops(self):
        b, _, _ = make(trust=50)
        b.rude()
        b.ignored()
        b.offended()
        self.assertEqual(b.trust, 40)

    def test_decay_and_away(self):
        b, c, _ = make(trust=50)
        b.message()
        c.t += 6 * DAY
        self.assertEqual(b.trust, 50)  # неделя тишины — ещё ничего
        c.t += 22 * DAY  # всего 4 недели
        self.assertEqual(b.trust, 47)
        b.message()
        b.going_away(28 * DAY)
        c.t += 35 * DAY
        b._decay()
        self.assertAlmostEqual(b.s["trust"], 47 - 21 / 28 - 1, delta=0.05)  # 3 нед. в отъезде ÷4 + неделя обычная
        b2, c2, _ = make(trust=21)
        c2.t += 100 * DAY
        self.assertEqual(b2.trust, 20)  # не ниже FLOOR

    def test_parse_away(self):
        n = NOW
        self.assertEqual(bd.parse_away("я уезжаю на две недели", n), 14 * DAY)
        self.assertEqual(bd.parse_away("меня не будет 3 дня, уезжаю на 3 дня", n), 3 * DAY)
        self.assertEqual(bd.parse_away("уезжаю на месяц в командировку", n), 30 * DAY)
        self.assertEqual(bd.parse_away("уезжаю надолго", n), 30 * DAY)
        self.assertAlmostEqual(bd.parse_away("уезжаю до 20-го", n) / DAY, 6.0, delta=0.1)
        self.assertIsNone(bd.parse_away("сегодня читал про уездные города", n))

    def test_secrets_and_prompt(self):
        b, _, d = make(trust=30)
        (d / "story.json").write_text(json.dumps({"secrets": [
            {"name": "детство", "threshold": 50, "story": "Ты выросла у моря."},
            {"name": "самое личное", "threshold": 80, "before": "Есть тайна — молчи.", "story": "Тайна X."}]},
            ensure_ascii=False), encoding="utf-8")
        p = b.prompt()
        self.assertIn("приятели", p)
        self.assertNotIn("у моря", p)
        self.assertIn("Есть тайна — молчи.", p)
        b.s["trust"] = 60
        self.assertIn("Ты выросла у моря", b.prompt())
        self.assertNotIn("Тайна X", b.prompt())
        b.s["trust"] = 85
        self.assertIn("Тайна X", b.prompt())
        self.assertIn("Уже может рассказать: детство, самое личное", b.report())


class FeelingsTiming(unittest.TestCase):
    def test_stale_ignore_is_forgotten(self):
        c = Clock()
        h = fe.Feelings(None, clock=c)
        h.ignored, h.ignored_ts = 1, c.t - 3 * 3600  # старый игнор, например до перезапуска
        ev = h.lonely_event(since_chat=4 * 3600, active_for=900)
        self.assertEqual(ev["kind"], "lonely")
        self.assertNotIn("followup", ev)  # спокойный вопрос, а не упрёк

    def test_waits_minutes_before_reproach(self):
        c = Clock()
        h = fe.Feelings(None, clock=c)
        h.asked()
        for _ in range(6 * 12):  # 6 минут за ПК
            c.t += 5
            self.assertIsNone(h.tick(0, 5))
        for _ in range(2 * 12):
            c.t += 5
            r = h.tick(0, 5)
            if r:
                break
        self.assertEqual(r, "ignored")

    def test_reminder_prompt_is_calm(self):
        self.assertIn("без упрёков", ini.instruction({"kind": "reminder"}))


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.HISTORY_FILE, engine.LEARN, engine.bond, engine.policy, engine.LIVELY)
        d = Path(tempfile.mkdtemp())
        engine.HISTORY_FILE, engine.LEARN, engine.LIVELY = d / "h.jsonl", False, True
        engine.policy = ini.Policy(None)
        with patch.object(engine, "FEELINGS_FILE", d / "f.json"), \
             patch.object(engine, "BOND_FILE", d / "bond.json"), patch.object(engine, "STORY_FILE", d / "story.json"), \
             patch.object(engine, "MOOD_FILE", d / "m.json"), patch.object(engine, "BASE", d):
            engine.load_heart()
            engine.load_lively()
        self.sent = []

    def tearDown(self):
        engine.HISTORY_FILE, engine.LEARN, engine.bond, engine.policy, engine.LIVELY = self.saved

    def run_gen(self, gen):
        def chat(**kw):
            self.sent.append(kw["messages"])
            return iter([{"message": {"content": "Хорошей поездки!"}}])
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a, **k: None):
            return list(gen)

    def test_away_and_hidden_trust(self):
        b = engine.Bina()
        events = self.run_gen(b.handle("Я уезжаю на две недели в командировку"))
        notes = [e["v"] for e in events if e["t"] == "note"]
        self.assertTrue(any("тебя не будет примерно до" in n for n in notes))
        self.assertTrue(engine.bond.away())
        self.assertEqual(engine.policy.allowed({"kind": "lonely"}), "в отъезде")
        self.assertNotIn("trust", engine.mood_event())  # шкала скрыта
        self.assertIn("Доверие: 20%", self.run_gen(b.handle("/состояние"))[0]["v"])
        self.assertIn("Вы приятели", self.sent[0][0]["content"])
        self.run_gen(b.handle("я вернулся"))
        self.assertFalse(engine.bond.away())

    def test_answering_initiative_counts(self):
        b = engine.Bina()
        self.run_gen(b.initiate({"kind": "lonely", "hours": 4}))
        self.run_gen(b.handle("да вот, паяю метеостанцию"))
        self.assertEqual(engine.bond.trust, 21)


class BatchTests(unittest.TestCase):
    def test_one_write_per_batch(self):
        d = Path(tempfile.mkdtemp())
        b = bd.Bond(d / "bond.json")
        with patch.object(bd.storage, "save_text") as save:
            with b.batch():
                for _ in range(3):
                    b.message()
                b.care()
                save.assert_not_called()
            self.assertEqual(save.call_count, 1)
            with b.batch():
                pass
            self.assertEqual(save.call_count, 1)  # ничего не изменилось — не пишем
        self.assertEqual(json.loads(save.call_args[0][1])["talk_msgs"], 3)

    def test_saved_even_after_error(self):
        d = Path(tempfile.mkdtemp())
        b = bd.Bond(d / "bond.json")
        with self.assertRaises(ValueError), b.batch():
            b.message()
            raise ValueError
        self.assertEqual(json.loads((d / "bond.json").read_text(encoding="utf-8"))["talk_msgs"], 1)

    def test_story_reread_when_changed(self):
        d = Path(tempfile.mkdtemp())
        f = d / "story.json"
        f.write_text('{"life": "раз"}', encoding="utf-8")
        b = bd.Bond(None, f)
        self.assertEqual(b.life(), "раз")
        f.write_text('{"life": "два и больше"}', encoding="utf-8")
        self.assertEqual(b.life(), "два и больше")


if __name__ == "__main__":
    unittest.main()


class OwnStoryTests(unittest.TestCase):
    """Своя предыстория: первый запуск, правка, возврат к встроенной."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        for name, val in (("STORY_FILE", self.d / "story.json"), ("SETTINGS_FILE", self.d / "settings.json"),
                          ("HISTORY_FILE", self.d / "history.jsonl"), ("STORY_ASKED", False),
                          ("bond", bd.Bond(self.d / "bond.json", self.d / "none.json"))):
            p = patch.object(engine, name, val)
            p.start()
            self.addCleanup(p.stop)

    def test_first_launch_asks_once(self):
        self.assertTrue(engine.get_story()["first"])
        self.assertFalse(engine.set_story("")["first"])  # оставили нейтральную
        self.assertFalse((self.d / "story.json").exists())
        self.assertTrue(json.loads((self.d / "settings.json").read_text(encoding="utf-8"))["story_asked"])
        self.assertIn("появилось тело", engine.bond.life())

    def test_not_asked_when_there_were_talks(self):
        (self.d / "history.jsonl").write_text(json.dumps(
            {"ts": "2026-12-01T10:00:00", "session": "s", "role": "user", "text": "привет"}) + "\n", encoding="utf-8")
        self.assertFalse(engine.get_story()["first"])

    def test_own_story_is_used_at_once_and_not_lost(self):
        st = engine.set_story("Её привезли с севера.", "Она боится темноты.")
        self.assertEqual((st["life"], st["secret"], st["more"]), ("Её привезли с севера.", "Она боится темноты.", 0))
        engine.bond.s["trust"] = 30
        p = engine.bond.prompt()
        self.assertIn("Она о тебе, от какого бы лица ни была написана: Её привезли с севера.", p)
        self.assertNotIn("темноты", p)
        self.assertNotIn("появилось тело", p)
        engine.bond.s["trust"] = 60
        self.assertIn("темноты", engine.bond.prompt())
        engine.set_story("")
        self.assertIn("появилось тело", engine.bond.life())
        self.assertIn("с севера", (self.d / "story.saved.json").read_text(encoding="utf-8"))

    def test_parts_from_file_survive_editing(self):
        parts = [{"name": "ночи", "threshold": 35, "story": "Любит ночь."}]
        long = "Длинная. " * 600
        (self.d / "story.json").write_text(json.dumps({"life": long, "secrets": parts}), encoding="utf-8")
        self.assertEqual(engine.get_story()["more"], 1)
        self.assertNotIn("error", engine.set_story(long, "Своё."))  # длинную из файла не трогаем
        self.assertEqual(engine.get_story()["more"], 1)
        self.assertIn("error", engine.set_story("я" * 5000))
        data = json.loads((self.d / "story.json").read_text(encoding="utf-8"))
        self.assertEqual([s["name"] for s in data["secrets"]], ["ночи", "личное"])
        self.assertEqual(data["life"], long.strip())

    def test_guest_cannot_change(self):
        with patch.object(engine, "GUEST", {}):
            self.assertIn("error", engine.set_story("чужая"))
            self.assertFalse(engine.get_story()["first"])
        self.assertFalse((self.d / "story.json").exists())


class BuiltinStoryTests(unittest.TestCase):
    def test_builtin_story_is_neutral(self):
        import paths
        data = json.loads((paths.RES / "story_bina.json").read_text(encoding="utf-8"))
        self.assertTrue(data["base"])

    def test_builtin_story_unlocks_by_trust(self):
        import paths
        d = Path(tempfile.mkdtemp())
        b = bd.Bond(d / "bond.json", paths.RES / "story_bina.json", clock=lambda: 1_800_000_000.0)
        self.assertEqual([s["threshold"] for s in b.secrets()], [25, 35, 45, 50, 55, 65, 80])
        self.assertIn("появилось тело", b.life())
        b.s["trust"] = 20
        p = b.prompt()
        self.assertIn("появилось тело", p)  # канву жизни знает всегда
        self.assertNotIn("первое утро", p)
        self.assertNotIn("иероглиф", p)
        self.assertIn("пока не говоришь", p)  # намёк на самое личное
        b.s["trust"] = 55
        p = b.prompt()
        self.assertIn("понимание", p)
        self.assertIn("иероглиф", p)
        self.assertIn("с опаской", p)
        self.assertNotIn("страшновато", p)
        self.assertNotIn("спокойной ночи", p)
        b.s["trust"] = 85
        self.assertIn("спокойной ночи", b.prompt())
