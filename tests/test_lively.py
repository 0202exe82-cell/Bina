"""Живое общение: пересказ разговоров, планы и «как прошло?», дневник, настроение, паузы в голосе."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import episodes as ep
import initiative as ini
import mood_state as ms
import prosody

NOW = datetime(2026, 11, 13, 18, 30)


class Clock:
    def __init__(self, t=NOW):
        self.t = t.timestamp()

    def __call__(self):
        return self.t


def rows(session, start, texts):
    out = []
    for i, (role, text) in enumerate(texts):
        out.append({"session": session, "role": role, "text": text,
                    "ts": (start + timedelta(minutes=i)).isoformat(timespec="seconds")})
    return out


DIALOG = [("user", "Завтра хочу распечатать корпус для метеостанции"), ("assistant", "Круто. PETG или PLA?"),
          ("user", "PETG, он не так боится солнца"), ("assistant", "Логично.")]
GOOD = json.dumps({"summary": "Обсуждали корпус для метеостанции: он будет печатать его из PETG.",
                   "open": [{"text": "распечатать корпус для метеостанции", "due": "2026-11-14"}],
                   "diary": "Мне нравится, когда он что-то мастерит — сразу оживляется."}, ensure_ascii=False)


class EpisodesTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.clock = Clock()
        self.e = ep.Episodes(self.dir, clock=self.clock)

    def test_parse_digest(self):
        today = datetime(2026, 11, 13)
        d = ep.parse_digest(GOOD, today)
        self.assertEqual(d["open"], [{"text": "распечатать корпус для метеостанции", "due": "2026-11-14"}])
        self.assertIsNone(ep.parse_digest("не JSON", today))
        self.assertIsNone(ep.parse_digest('{"summary": ""}', today))
        d = ep.parse_digest('Вот: {"summary": "Болтали о погоде и котах.", "open": ["x", {"text": "сходить к врачу", '
                            '"due": "вчера"}], "diary": ""}', today)
        self.assertEqual(d["open"], [{"text": "сходить к врачу", "due": ""}])
        self.assertEqual(d["diary"], "")

    def test_pending_digest_and_prompt(self):
        history = rows("s1", NOW - timedelta(hours=2), DIALOG) + rows("s2", NOW - timedelta(minutes=3), DIALOG)
        pend = self.e.pending(history)
        self.assertEqual([sid for sid, _ in pend], ["s1"])  # s2 ещё идёт
        prompts = []
        res = self.e.digest("s1", pend[0][1], lambda sys, p: (prompts.append((sys, p)), GOOD)[1], "Бина",
                            "Ты умная и наблюдательная.")
        self.assertIn("Ты умная и наблюдательная", prompts[0][0])
        self.assertIn("Пользователь: Завтра хочу распечатать корпус", prompts[0][1])
        self.assertEqual(res["summary"][:16], "Обсуждали корпус")
        self.assertEqual(self.e.pending(history), [])  # уже пересказан
        text = self.e.prompt("s2")
        self.assertIn("13.11: Обсуждали корпус", text)
        self.assertIn("— распечатать корпус для метеостанции (14.11)", text)
        self.assertIn("сразу оживляется", text)
        again = ep.Episodes(self.dir, clock=self.clock)
        self.assertEqual(len(again.plans), 1)
        self.assertIn("сразу оживляется", again.diary_listing())

    def test_due_plan_and_ask_once(self):
        self.e.digest("s1", rows("s1", NOW - timedelta(hours=2), DIALOG), lambda s, p: GOOD)
        self.assertIsNone(self.e.due_plan())  # срок — завтра
        self.clock.t += 20 * 3600
        plan = self.e.due_plan()
        self.assertEqual(plan["text"], "распечатать корпус для метеостанции")
        self.e.mark_asked(plan["id"])
        self.assertIsNone(self.e.due_plan())
        self.assertIn("нет планов", self.e.plans_listing())

    def test_undated_plan_and_remove(self):
        raw = json.dumps({"summary": "Говорили о гитаре.", "open": [{"text": "поменять струны", "due": ""}],
                          "diary": ""}, ensure_ascii=False)
        self.e.digest("s1", rows("s1", NOW - timedelta(hours=1), DIALOG), lambda s, p: raw)
        self.assertIsNone(self.e.due_plan())
        self.clock.t += 21 * 3600
        self.assertEqual(self.e.due_plan()["text"], "поменять струны")
        self.assertIn("1. поменять струны", self.e.plans_listing())
        self.assertEqual(self.e.remove_plan(1)["text"], "поменять струны")
        self.assertIsNone(self.e.due_plan())

    def test_bad_model_answer_still_marks_done(self):
        history = rows("s1", NOW - timedelta(hours=2), DIALOG)
        self.assertIsNone(self.e.digest("s1", history, lambda s, p: "ерунда"))
        self.assertEqual(self.e.pending(history), [])
        self.assertEqual(self.e.episodes(), [])


class MoodTests(unittest.TestCase):
    def test_energy_curve(self):
        self.assertLess(ms.energy_at(5), 0.3)
        self.assertLess(ms.energy_at(8), ms.energy_at(15))
        self.assertGreater(ms.energy_at(19), ms.energy_at(15))

    def test_nudge_decay_and_prompt(self):
        clock = Clock(datetime(2026, 11, 13, 8, 0))
        m = ms.Mood(None, clock=clock)
        base = m.valence()
        m.on_message("спасибо тебе, ахах")
        self.assertAlmostEqual(m.valence() - base, 0.25, places=2)
        clock.t += 3 * 3600
        self.assertAlmostEqual(m.valence() - base, 0.125, places=2)
        clock.t = datetime(2026, 11, 13, 8, 0).timestamp()
        self.assertIn("ещё не до конца проснулась", m.prompt())
        clock.t = datetime(2026, 11, 13, 19, 0).timestamp()
        self.assertIn("разговорчивее обычного", m.prompt())
        m.on_message("заткнись")
        m.on_message("заткнись")
        m.on_message("заткнись")
        self.assertIn("немного грустно", m.prompt())
        self.assertEqual(m.voice()["pitch"], "low")

    def test_days_differ_and_saved(self):
        path = Path(tempfile.mkdtemp()) / "mood.json"
        clock = Clock()
        m = ms.Mood(path, clock=clock)
        flavors = set()
        for d in range(10):
            clock.t = (NOW + timedelta(days=d)).timestamp()
            flavors.add(m._day()[0][0])
        self.assertGreater(len(flavors), 2)
        m.nudge(0.4)
        self.assertAlmostEqual(ms.Mood(path, clock=clock).offset, 0.4)

    def test_weather(self):
        clock = Clock(datetime(2026, 11, 13, 12, 0))
        m = ms.Mood(None, clock=clock)
        v = m.valence()
        m.set_weather({"light": 10}, -2.5)
        self.assertLess(m.valence(), v)


class ProsodyTests(unittest.TestCase):
    def test_ssml(self):
        s = prosody.to_ssml("Хм… Интересно — правда. А потом... посмотрим & решим")
        self.assertTrue(s.startswith('<speak>Хм<break time="350ms"/>'))
        self.assertIn('<break time="200ms"/>', s)
        self.assertIn('<break time="450ms"/>', s)
        self.assertIn("&amp;", s)
        self.assertIn('<prosody rate="slow" pitch="low">', prosody.to_ssml("Да.", "slow", "low"))
        self.assertEqual(prosody.to_ssml("Да.", "bogus", "x"), "<speak>Да.</speak>")
        self.assertFalse(prosody.needs_ssml("Просто фраза.", {"rate": "medium", "pitch": "medium"}))
        self.assertTrue(prosody.needs_ssml("Ну, ладно.", {}))


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.HISTORY_FILE, engine.LEARN, engine.memory_ep, engine.mood, engine.LIVELY, engine.tts,
                      engine.policy)
        self.dir = Path(tempfile.mkdtemp())
        engine.HISTORY_FILE, engine.LEARN, engine.LIVELY = self.dir / "h.jsonl", False, True
        engine.memory_ep = ep.Episodes(self.dir)
        engine.mood = ms.Mood(None)
        engine.policy = ini.Policy(None)
        self.sent = []

    def tearDown(self):
        (engine.HISTORY_FILE, engine.LEARN, engine.memory_ep, engine.mood, engine.LIVELY, engine.tts,
         engine.policy) = self.saved

    def run_gen(self, gen):
        def chat(**kw):
            self.sent.append(kw["messages"])
            if kw.get("format") == "json":
                return {"message": {"content": GOOD}}
            return iter([{"message": {"content": "Ну что, распечатал корпус?"}}])
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a, **k: None):
            return list(gen)

    def test_digest_pending_prompt_and_followup(self):
        old = rows("old", NOW - timedelta(days=1), DIALOG)
        with open(engine.HISTORY_FILE, "w", encoding="utf-8") as f:
            for r in old:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        with patch.object(engine.ollama, "chat", lambda **kw: {"message": {"content": GOOD}}):
            self.assertEqual(engine.digest_pending(), 1)
        b = engine.Bina()
        self.run_gen(b.handle("привет"))
        system = self.sent[-1][0]["content"]
        self.assertIn("Твоё состояние сейчас", system)
        self.assertIn("Обсуждали корпус для метеостанции", system)
        self.assertIn("сразу оживляется", system)
        plan = engine.memory_ep.plans[0]
        self.run_gen(b.initiate({"kind": "followup", "id": plan["id"], "text": plan["text"]}))
        self.assertIn("собирается: распечатать корпус", self.sent[-1][-1]["content"])
        self.assertTrue(engine.memory_ep.plans[0]["asked"])
        self.assertIn("сразу оживляется", self.run_gen(b.handle("/дневник"))[0]["v"])

    def test_ssml_voice_and_fallback(self):
        calls = []

        class Audio:
            def numpy(self):
                return [0.0]

        class TTS:
            def apply_tts(self, text=None, ssml_text=None, **k):
                calls.append(("ssml" if ssml_text else "text", ssml_text or text))
                if ssml_text and "сломай" in ssml_text:
                    raise ValueError("bad ssml")
                return Audio()
        engine.tts = TTS()
        noon = datetime.now().replace(hour=13).timestamp()  # рано утром она говорит медленнее
        engine.mood = engine.mood_state.Mood(None, clock=lambda: noon)
        engine._synth_item("Хм… дай подумать.", None)
        engine._synth_item("Ну, сломай мне SSML.", None)
        engine._synth_item("Обычная фраза.", None)
        while not engine.audio_q.empty():
            engine.audio_q.get_nowait()
        self.assertEqual(calls[0][0], "ssml")
        self.assertEqual([c[0] for c in calls[1:3]], ["ssml", "text"])  # SSML не прошёл — обычный текст
        self.assertEqual(calls[-1], ("text", "Обычная фраза."))

    def test_lively_off(self):
        engine.LIVELY = False
        b = engine.Bina()
        self.run_gen(b.handle("привет"))
        self.assertNotIn("Твоё состояние сейчас", self.sent[-1][0]["content"])


class WatcherHooks(unittest.TestCase):
    def test_followup_candidate_and_maintenance(self):
        clock = Clock(NOW - timedelta(hours=1))
        policy = ini.Policy(None, clock=clock)
        clock.t = NOW.timestamp()

        class Probe:
            def idle_seconds(self):
                return 0

            def foreground(self):
                return ("explorer.exe", "", "", False)
        maint, got = [], []
        w = ini.Watcher(policy, lambda ev: got.append(ev), probe=Probe(), clock=clock,
                        followup=lambda: {"id": 7, "text": "поменять струны"}, maintenance=lambda: maint.append(1))
        w.active_since = clock.t - 120
        clock.t += 5
        ev = w.step()
        self.assertEqual(ev, {"kind": "followup", "id": 7, "text": "поменять струны"})
        self.assertEqual(maint, [1])


class ManySessionsTests(unittest.TestCase):
    def test_each_talk_is_retold_once(self):
        import datetime as dt
        import episodes
        e = episodes.Episodes(Path(tempfile.mkdtemp()))
        start = dt.datetime(2026, 1, 1)
        rows = [{"ts": (start + dt.timedelta(hours=i, minutes=k)).isoformat(), "session": f"s{i}", "role": "user",
                 "text": "привет, как дела"} for i in range(420) for k in range(6)]
        e.clock = lambda: dt.datetime(2026, 6, 1).timestamp()
        n = 0
        for sid, new in e.pending(rows):
            e.digest(sid, new, lambda s, q: '{"summary": "x"}')
            n += 1
        self.assertEqual(n, 420)
        self.assertEqual(e.pending(rows), [])  # раньше после 400 разговоров старые шли на второй круг


if __name__ == "__main__":
    unittest.main()
