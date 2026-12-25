"""Умный поиск: когда искать, что искать, чтение страниц, путь в engine."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import smart_search as ss


class UnitTests(unittest.TestCase):
    def test_candidates(self):
        self.assertEqual(ss.is_candidate("Поищи, какой припой лучше для SMD"), "explicit")
        self.assertEqual(ss.is_candidate("Как настроить заливку земли в KiCad 8?"), "check")
        self.assertEqual(ss.is_candidate("ESP32 не прошивается, ошибка Failed to connect"), "check")
        self.assertEqual(ss.is_candidate("Почему небо голубое?"), "check")  # решит модель
        for t in ("привет", "спасибо!", "как дела?", "ладно", "мне сегодня грустно"):
            self.assertEqual(ss.is_candidate(t), "", t)

    def test_works_are_searched_right_away(self):
        for t in ("составь краткий анализ стихотворения Эхо", "О чём рассказ «Муму»?", "кто написал Мцыри",
                  "перескажи кратко содержание романа Обломов"):
            self.assertEqual(ss.is_candidate(t), "work", t)
        self.assertEqual(ss.work_query("составь краткий анализ стихотворения Эхо"), "анализ стихотворения Эхо текст")
        self.assertEqual(ss.is_candidate("что думаешь про «Интерстеллар»"), "check")

    def test_explicit_query(self):
        self.assertEqual(ss.explicit_query("Поищи, какой припой лучше для SMD"), "какой припой лучше для SMD")
        self.assertEqual(ss.explicit_query("загугли распиновку ESP32-C3 Super Mini"), "распиновку ESP32-C3 Super Mini")

    def test_parse_router(self):
        self.assertEqual(ss.parse_router("ПОИСК: KiCad 8 заливка земли"), "KiCad 8 заливка земли")
        self.assertEqual(ss.parse_router("поиск - «RTX 4060 тесты»\nпотому что…"), "RTX 4060 тесты")
        for a in ("НЕТ", "Нет, не нужен", "", "Думаю, поиск не нужен"):
            self.assertEqual(ss.parse_router(a), "", a)
        system, prompt = ss.router_messages("Как прошить ESP?")
        self.assertIn("Сообщение: Как прошить ESP?\nОтвет:", prompt)

    def test_page_text_and_best_parts(self):
        raw = ("<html><head><style>x{}</style><script>var a=1</script></head><body><nav>Меню сайта</nav>"
               "<p>Совсем посторонний абзац про погоду и котиков, который не относится к вопросу никак вообще.</p>"
               "<p>Чтобы сделать заливку земли в KiCad, выберите инструмент зоны, укажите цепь GND и слой.</p>"
               "<p>Для двух сторон создайте зону на F.Cu и B.Cu, затем нажмите B, чтобы перезалить зоны KiCad.</p>"
               "</body></html>")
        text = ss.page_text(raw)
        self.assertNotIn("var a", text)
        self.assertNotIn("Меню", text)
        best = ss.best_parts(text, "KiCad заливка земли две стороны", limit=200)
        self.assertIn("заливку земли в KiCad", best)
        self.assertNotIn("котиков", best)


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.SMART_SEARCH, engine.LEARN, engine.HISTORY_FILE)
        engine.HISTORY_FILE = Path(tempfile.mkdtemp()) / "h.jsonl"
        engine.SMART_SEARCH, engine.LEARN = True, False
        self.router_answer = "ПОИСК: KiCad 8 заливка земли две стороны"
        self.calls, self.searched = [], []

    def tearDown(self):
        engine.SMART_SEARCH, engine.LEARN, engine.HISTORY_FILE = self.saved

    def chat(self, **kw):
        msgs = kw["messages"]
        if msgs[0]["content"] == ss.ROUTER_SYSTEM:
            self.calls.append("router")
            return {"message": {"content": self.router_answer}}
        self.calls.append(msgs[-1]["content"])
        return iter([{"message": {"content": "Готово."}}])

    def run_q(self, q, coder=False):
        def deep(query):
            self.searched.append(("deep", query))
            return "[1] Заливка зон в KiCad 8: F.Cu и B.Cu", "Источники:\n[1] KiCad — https://docs.kicad.org"
        def plain(query):
            self.searched.append(("plain", query))
            return "[1] Погода: +5", "Источники: [1]"
        b = engine.Bina()
        b.coder = coder
        with patch.object(engine.ollama, "chat", self.chat), patch.object(engine, "say", lambda *a, **k: None), \
             patch.object(engine, "deep_search", deep), patch.object(engine, "web_search", plain):
            events = list(b.handle(q))
        return [e["v"] for e in events if e["t"] == "note"]

    def test_help_question_searches_via_router(self):
        notes = self.run_q("Как в KiCad 8 сделать заливку земли на обеих сторонах?")
        self.assertEqual(self.calls[0], "router")
        self.assertEqual(self.searched, [("deep", "KiCad 8 заливка земли две стороны")])
        self.assertIn("🌐 Ищу в интернете: KiCad 8 заливка земли две стороны…", notes)
        self.assertIn("Что нашлось в интернете", self.calls[1])
        self.assertIn("F.Cu и B.Cu", self.calls[1])

    def test_router_says_no(self):
        self.router_answer = "НЕТ"
        self.run_q("Почему небо голубое?")
        self.assertEqual(self.calls[0], "router")
        self.assertEqual(self.searched, [])
        self.assertNotIn("Что нашлось", self.calls[1])

    def test_chat_does_not_ask_router(self):
        self.run_q("привет, как дела?")
        self.assertNotIn("router", self.calls)
        self.assertEqual(self.searched, [])

    def test_explicit_skips_router_even_in_coder_mode(self):
        self.run_q("поищи распиновку ESP32-C3 Super Mini", coder=True)
        self.assertNotIn("router", self.calls)
        self.assertEqual(self.searched, [("deep", "распиновку ESP32-C3 Super Mini")])
        self.calls.clear()
        self.searched.clear()
        self.run_q("Как исправить ошибку компиляции?", coder=True)  # в /coder без явной просьбы — без поиска
        self.assertEqual(self.searched, [])

    def test_fresh_questions_and_off_switch(self):
        self.run_q("Какая погода в Москве?")
        self.assertEqual(self.searched, [("plain", "Какая погода в Москве?")])
        engine.SMART_SEARCH = False
        self.searched.clear()
        self.run_q("Как в KiCad 8 сделать заливку земли?")
        self.assertEqual(self.searched, [])


if __name__ == "__main__":
    unittest.main()
