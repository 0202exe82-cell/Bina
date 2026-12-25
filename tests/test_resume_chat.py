"""Продолжение старого чата: сообщение в открытом архиве уходит в тот же чат."""
import unittest
from unittest.mock import patch

import _stubs  # noqa: F401
import engine


def rows(sid, pairs):
    out = []
    for i, (role, text) in enumerate(pairs):
        out.append({"ts": f"2026-12-0{1 if sid == 'A' else 2}T10:0{i}:00", "session": sid, "role": role, "text": text})
    return out


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.hist = rows("A", [("user", "привет"), ("assistant", "здравствуй"),
                               ("user", "что такое MoE?"), ("assistant", "смесь экспертов")]) + \
            rows("B", [("user", "другой чат"), ("assistant", "ок")])
        self.saved = engine.SESSION
        engine.SESSION = "B"
        self.p = patch.object(engine, "read_history", lambda: list(self.hist))
        self.p.start()
        self.b = engine.Bina()
        self.b.pending = ("x",)
        self.b.history = [{"role": "user", "content": "другой чат"}]

    def tearDown(self):
        self.p.stop()
        engine.SESSION = self.saved

    def test_resume_switches_session_and_context(self):
        self.assertTrue(self.b.resume_chat("A"))
        self.assertEqual(engine.SESSION, "A")
        self.assertEqual([m["content"] for m in self.b.history],
                         ["привет", "здравствуй", "что такое MoE?", "смесь экспертов"])
        self.assertIsNone(self.b.pending)

    def test_resume_current_is_noop(self):
        self.assertTrue(self.b.resume_chat("B"))
        self.assertEqual(engine.SESSION, "B")
        self.assertEqual(len(self.b.history), 1)

    def test_unknown_chat(self):
        self.assertFalse(self.b.resume_chat("ZZZ"))
        self.assertEqual(engine.SESSION, "B")

    def test_history_starts_with_user(self):
        self.hist = rows("A", [("assistant", "приветствие"), ("user", "вопрос"), ("assistant", "ответ")])
        self.assertTrue(self.b.resume_chat("A"))
        self.assertEqual(self.b.history[0]["role"], "user")

    def test_long_chat_is_compacted(self):
        pairs = []
        for i in range(30):
            pairs += [("user", f"вопрос {i}"), ("assistant", f"ответ {i}")]
        self.hist = rows("A", pairs)
        with patch.object(engine, "ask_once", lambda *a, **k: "краткое содержание"):
            self.assertTrue(self.b.resume_chat("A"))
        self.assertLessEqual(len(self.b.history), engine.MAX_HISTORY)
        self.assertEqual(self.b.summary, "краткое содержание")
        self.assertEqual(self.b.history[0]["role"], "user")
        self.assertEqual(self.b.history[-1]["content"], "ответ 29")


class EndpointTests(unittest.TestCase):
    def test_chat_endpoint_resumes_requested_session(self):
        import bina
        calls = []

        class Fake:
            def resume_chat(self, sid):
                calls.append(("resume", sid))
                return sid != "none"

            def handle(self, text):
                calls.append(("handle", text))
                yield {"t": "token", "v": "ok"}

        def run(msg):
            return list(bina.chat_lines(msg))

        saved = bina.bina
        bina.bina = Fake()
        try:
            with patch.object(engine, "SESSION", "B"):
                run(bina.Msg(text="привет", session="A"))
                self.assertEqual(calls, [("resume", "A"), ("handle", "привет")])
                calls.clear()
                run(bina.Msg(text="и ещё"))  # без session: пишем в текущий
                self.assertEqual(calls, [("handle", "и ещё")])
                calls.clear()
                out = run(bina.Msg(text="x", session="none"))
                self.assertIn("не найден", "".join(out))
                self.assertEqual(calls[-1], ("handle", "x"))
        finally:
            bina.bina = saved


class WebNoteTests(unittest.TestCase):
    def test_start_and_done_are_small_web_notes(self):
        a = engine.web_start("курс доллара")
        self.assertEqual((a["t"], a["kind"]), ("note", "web"))
        shown = "Источники:\n[1] A — http://a\n[2] B — http://b"
        b = engine.web_done("курс доллара", "ctx", shown)
        self.assertTrue(b["replace"])
        self.assertIn("источников: 2", b["v"])
        self.assertEqual(b["detail"], shown)

    def test_failed_search_has_no_detail(self):
        b = engine.web_done("x", "", "[ничего не найдено]")
        self.assertIn("ничего не найдено", b["v"])
        self.assertNotIn("detail", b)


class DateHintTests(unittest.TestCase):
    def test_every_hint_has_today(self):
        h = engine.build_hint(5, False, plain=True, user="как дела?")
        self.assertIn(engine.date_line(), h)

    def test_date_question_gets_full_time(self):
        h = engine.build_hint(5, False, plain=True, user="какое сегодня число?")
        self.assertTrue(h.startswith("[Сейчас:") or h.startswith("[Now:"))


class WorkSearchTests(unittest.TestCase):
    def test_poem_analysis_searches_without_asking(self):
        searched = []
        b = engine.Bina()
        with patch.object(engine, "SMART_SEARCH", True), \
             patch.object(engine, "deep_search", lambda q, limit=0: searched.append((q, limit)) or ("ctx", "[1] a — http://a")), \
             patch.object(engine, "route_search", side_effect=AssertionError("роутер не нужен")), \
             patch.object(engine, "stream_reply", lambda *a, **k: iter(["Анализ."])), \
             patch.object(engine, "say", lambda *a, **k: None), patch.object(engine, "log", lambda *a, **k: None):
            ev = list(b.handle("составь краткий анализ стихотворения Эхо"))
        self.assertEqual(searched, [("анализ стихотворения Эхо текст", 3500)])
        self.assertTrue(any(e.get("kind") == "web" for e in ev))


class GapTests(unittest.TestCase):
    def test_no_note_for_short_pause(self):
        from datetime import datetime
        now = datetime(2026, 12, 7, 15, 0)
        self.assertEqual(engine.gap_note(datetime(2026, 12, 7, 13, 0).timestamp(), now), "")
        self.assertEqual(engine.gap_note(0, now), "")

    def test_weekend_pause(self):
        from datetime import datetime
        now = datetime(2026, 12, 7, 15, 30)  # понедельник
        n = engine.gap_note(datetime(2026, 12, 4, 18, 20).timestamp(), now)  # пятница
        self.assertIn("2 дня 21 час", n)
        self.assertIn("пятница, 4 декабря в 18:20", n)
        self.assertIn("понедельник, 7 декабря", n)
        self.assertIn("вчера", engine.gap_note(datetime(2026, 12, 6, 22, 0).timestamp(), now))

    def test_handle_adds_note_to_model_but_not_archive(self):
        import time as _t
        b = engine.Bina()
        b.history = [{"role": "user", "content": "вечером буду паять плату"},
                     {"role": "assistant", "content": "удачи!"}]
        b.last_talk = _t.time() - 3 * 86400
        sent, logged = [], []
        with patch.object(engine, "SMART_SEARCH", False), \
             patch.object(engine, "stream_reply", lambda m, msgs: sent.append(msgs) or iter(["Привет!"])), \
             patch.object(engine, "log", lambda sid, role, text: logged.append(text)), \
             patch.object(engine, "say", lambda *a, **k: None):
            list(b.handle("привет, я вернулся"))
        self.assertIn("[Пауза:", sent[0][-1]["content"])
        self.assertIn("[Пауза:", b.history[-2]["content"])
        self.assertNotIn("Пауза", logged[0])
        self.assertGreater(b.last_talk, _t.time() - 5)


class EssayTests(unittest.TestCase):
    def test_essay_uses_search_as_reference(self):
        import smart_search as ss
        q = "Составь краткую характеристику главного героя романа «Преступление и наказание»"
        assert ss.is_candidate(q) == "work"
        assert ss.is_essay(q)
        assert "краткое содержание" in ss.work_query(q)
        p = ss.prompt(q, "найденный текст")
        assert "только как справка" in p and "сама" in p
        assert not ss.is_essay("Расскажи про погоду")
        assert "Если найденное не помогает" in ss.prompt("кто написал «Эхо»", "x")


if __name__ == "__main__":
    unittest.main()
