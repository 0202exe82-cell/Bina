"""Защита качества ответов: иероглифы, род, краткое содержание длинного разговора, подсказки."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.saved = (dict(engine.PERSONAL), engine.HISTORY_FILE, engine.MEMORY_FILE, engine.LEARN)
        tmp = Path(tempfile.mkdtemp())
        engine.HISTORY_FILE, engine.MEMORY_FILE = tmp / "h.jsonl", tmp / "m.txt"
        engine.LEARN = False
        engine.PERSONAL["persona_ru"] = ""

    def tearDown(self):
        personal, engine.HISTORY_FILE, engine.MEMORY_FILE, engine.LEARN = self.saved
        engine.PERSONAL.update(personal)

    def test_cjk_is_cut_and_answer_continues(self):
        calls = []

        def chat(**kw):
            calls.append(kw)
            if len(calls) == 1:
                return iter([{"message": {"content": t}} for t in ["Ставь конденсатор ", "100 нФ 电解", "电容"]])
            return iter([{"message": {"content": "рядом с микросхемой."}}])
        spoken = []
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", spoken.append):
            text = "".join(engine.stream_reply("m", [{"role": "user", "content": "q"}]))
        self.assertEqual(text, "Ставь конденсатор 100 нФ рядом с микросхемой.")
        self.assertEqual(calls[1]["messages"][-1], {"role": "assistant", "content": "Ставь конденсатор 100 нФ "})
        self.assertFalse(any(engine.CJK.search(s) for s in spoken))

    def test_unrecoverable_cjk_is_trimmed_to_last_sentence(self):
        b = engine.Bina()
        def chat(**kw):  # каждый раз — снова иероглифы, в том числе в продолжении
            if kw["messages"][-1]["role"] == "assistant":
                return iter([{"message": {"content": "电"}}])
            return iter([{"message": {"content": "Лучше транзисторы. А операционные 电"}}])
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a, **k: None):
            events = list(b.handle("Что лучше?"))
        self.assertIn({"t": "replace", "v": "Лучше транзисторы."}, events)
        self.assertEqual(b.history[-1]["content"], "Лучше транзисторы.")

    def test_restart_instead_of_continuation_is_not_duplicated(self):
        calls = []

        def chat(**kw):
            calls.append(kw)
            if len(calls) == 1:
                return iter([{"message": {"content": t}} for t in ["Ставь конденсатор ", "рядом 电"]])
            return iter([{"message": {"content": t}} for t in ["Ставь конден", "сатор рядом", " с чипом."]])
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a: None):
            text = "".join(engine.stream_reply("m", [{"role": "user", "content": "q"}]))
        self.assertEqual(text, "Ставь конденсатор рядом с чипом.")

    def test_gender_fix_only_for_default_persona(self):
        self.assertEqual(engine.fix_gender("Понял! Я бы посоветовал OPA2134."), "Поняла! Я бы посоветовала OPA2134.")
        self.assertEqual(engine.fix_gender("Ты понял?"), "Ты понял?")
        self.assertEqual(engine.fix_gender("Он сказал: «Я не уверен». Я поняла."), "Он сказал: «Я не уверен». Я поняла.")
        self.assertEqual(engine.fix_gender("«Цитата». Понял!"), "«Цитата». Поняла!")
        engine.PERSONAL["persona_ru"] = "Ты капитан корабля."
        self.assertEqual(engine.fix_gender("Понял!"), "Понял!")
        engine.PERSONAL["persona_ru"] = ""

    def test_handle_sends_replace_event_and_stores_fixed_text(self):
        b = engine.Bina()
        chat = lambda **kw: iter([{"message": {"content": "Понял, начнём."}}])
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a, **k: None):
            events = list(b.handle("Давай начнём"))
        self.assertIn({"t": "replace", "v": "Поняла, начнём."}, events)
        self.assertEqual(b.history[-1]["content"], "Поняла, начнём.")

    def test_long_conversation_gets_summary(self):
        b = engine.Bina()
        b.history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"реплика {i}"}
                     for i in range(engine.MAX_HISTORY + 2)]
        with patch.object(engine, "ask_once", lambda system, prompt, fmt="": "Собирает усилитель на OPA2134."):
            b.compact_history()
        self.assertLessEqual(len(b.history), engine.HISTORY_KEEP)
        self.assertEqual(b.summary, "Собирает усилитель на OPA2134.")
        self.assertIn("Собирает усилитель на OPA2134.", b.system_prompt())
        b.new_chat()
        self.assertEqual(b.summary, "")

    def test_name_hidden_when_user_asked_not_to_use_it(self):
        engine.write_facts(["Зовут Саша", "Просит не называть его по имени", "Живёт в Казани"])
        engine.PERSONAL["user_name"] = "Саша"
        try:
            prompt = engine.Bina().system_prompt()
        finally:
            engine.PERSONAL["user_name"] = ""
        self.assertNotIn("Саша", prompt)
        self.assertIn("никогда не обращайся к нему по имени", prompt)
        self.assertIn("Живёт в Казани", prompt)

    def test_brevity_hint_unless_details_requested(self):
        self.assertIn("два-четыре предложения", engine.build_hint(5, False, True, "Почему небо голубое?"))
        self.assertNotIn("два-четыре предложения", engine.build_hint(5, False, True, "Напиши код на Python"))
        self.assertIn("уверена", engine.build_hint(5, False, True, "Посоветуй книгу по ЦОС"))


if __name__ == "__main__":
    unittest.main()


class SearchOffTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.LEARN, engine.HISTORY_FILE, engine.SETTINGS_FILE)
        self.smart = engine.SMART_SEARCH
        engine.SMART_SEARCH = False  # умный поиск выключен; включённый — в test_smart_search
        tmp = Path(tempfile.mkdtemp())
        engine.HISTORY_FILE, engine.SETTINGS_FILE = tmp / "h.jsonl", tmp / "s.json"
        engine.LEARN = False

    def tearDown(self):
        engine.LEARN, engine.HISTORY_FILE, engine.SETTINGS_FILE = self.saved
        engine.SMART_SEARCH = self.smart

    def run_q(self, q):
        sent = []
        chat = lambda **kw: (sent.append(kw["messages"][-1]["content"]), iter([{"message": {"content": "Ок."}}]))[1]
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a, **k: None), \
             patch.object(engine, "web_search", lambda q: ("[1] Погода: +5", "Источники: [1]")):
            events = list(engine.Bina().handle(q))
        return sent, [e["v"] for e in events if e["t"] == "note"]

    def test_off_suggests_search(self):
        sent, notes = self.run_q("Какая погода в Москве?")
        self.assertNotIn("🌐 Ищу в интернете: Какая погода в Москве?…", notes)
        self.assertIn("/поиск", sent[0])
