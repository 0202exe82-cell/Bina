"""Чувства, манера ответа, состояние собеседника, длина ответа, своя жизнь, названия чатов (behavior.py)."""
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import behavior as bh
import engine


class Clock:
    def __init__(self, t=1_796_800_000.0):
        self.t = t

    def __call__(self):
        return self.t


class EmotionTests(unittest.TestCase):
    def setUp(self):
        self.c = Clock()
        self.e = bh.Emotions(None, clock=self.c)

    def test_news_makes_curious_and_decays(self):
        self.e.on_user("Представляешь, я собрал плату!")
        self.assertIn("curiosity", self.e.top())
        self.assertIn("он рассказал о новом", self.e.line())
        self.c.t += 10 * 3600
        self.assertEqual(self.e.top(), [])

    def test_repeats_bore_and_irritate(self):
        for _ in range(4):
            self.e.on_user("открой хром")
        self.assertGreater(self.e.v["boredom"], 0.5)
        self.assertGreater(self.e.v["irritation"], 0.2)

    def test_long_session_tires(self):
        self.e.on_user("привет")
        for i in range(6):
            self.c.t += 1800
            self.e.on_user(f"а расскажи ещё {'ещё ' * i}, как ты думаешь, почему так вышло номер {'x' * i}?")
        self.assertIn("tiredness", self.e.top())
        self.c.t += 3 * 3600
        self.e.on_user("я вернулся")
        self.assertLess(self.e.v["tiredness"], 0.2)

    def test_interest_topic(self):
        self.e.on_user("давай поговорим про метеостанцию", ["метеостанция и погода"])
        self.assertIn("тебе самой интересно", self.e.line())


class FormTests(unittest.TestCase):
    def test_tired_answers_shorter(self):
        e = bh.Emotions(None)
        e.v["tiredness"] = 1.0
        rng = random.Random(1)
        forms = [bh.choose_form(e, 0.2, rng) for _ in range(300)]
        self.assertGreater(forms.count("short"), forms.count("joke") * 3)

    def test_hint_avoids_recent_openings(self):
        h = bh.style_hint("ask_back", ["Ну ты даёшь", "О как здорово"])
        self.assertIn("встречный вопрос", h)
        self.assertIn("«Ну ты даёшь»", h)
        self.assertIn("«Конечно»", h)

    def test_tasks_are_not_conversational(self):
        self.assertTrue(bh.is_conversational("как прошёл твой день?"))
        for t in ("напиши функцию сортировки", "/память", "составь анализ стихотворения", "x" * 300):
            self.assertFalse(bh.is_conversational(t), t)


class LifeTests(unittest.TestCase):
    def test_tick_only_when_away_and_rarely(self):
        c = Clock()
        life = bh.Life(Path(tempfile.mkdtemp()) / "life.json", clock=c)
        ask = lambda p: "перечитала руководство KiCad про заливку полигонов"
        self.assertEqual(life.tick(c.t - 600, ask, "Бина", [], ""), "")  # он только что был тут
        self.assertIn("KiCad", life.tick(c.t - 2 * 3600, ask, "Бина", ["KiCad"], ""))
        c.t += 3600
        self.assertEqual(life.tick(c.t - 5 * 3600, ask, "Бина", [], ""), "")  # не чаще раза в 3 часа
        self.assertIn("сегодня", life.prompt())


class TitleTests(unittest.TestCase):
    def test_title_from_meaningful_messages(self):
        t = bh.Titles(Path(tempfile.mkdtemp()) / "titles.json")
        asked = []
        ask = lambda p: asked.append(p) or "«Анализ стиха»."
        self.assertEqual(t.make("s1", ["привет!", "как дела?"], ask), "")  # только приветствия — рано
        self.assertEqual(t.make("s1", ["привет!", "составь анализ стихотворения Эхо"], ask), "Анализ стиха")
        self.assertEqual(t.make("s1", ["привет!", "составь анализ стихотворения Эхо", "а кто его автор"], ask), "")
        self.assertIn("Анализ стиха", t.get("s1"))
        self.assertEqual(len(asked), 1)

    def test_clean(self):
        self.assertEqual(bh.clean_title("Название: плата ЦАП"), "Плата ЦАП")
        self.assertEqual(bh.clean_title("это слишком длинное название для чата"), "")


class EngineTests(unittest.TestCase):
    def test_conversation_hint_has_manner(self):
        sent = []
        b = engine.Bina()
        with patch.object(engine, "SMART_SEARCH", False), patch.object(engine, "LIVELY", True), \
             patch.object(engine, "stream_reply", lambda m, msgs: sent.append(msgs) or iter(["Ага, бывает."])), \
             patch.object(engine, "say", lambda *a, **k: None), patch.object(engine, "log", lambda *a, **k: None):
            list(b.handle("сегодня весь день шёл снег"))
            list(b.handle("напиши функцию сортировки на питоне"))
        self.assertIn("[Манера этого ответа:", sent[0][-1]["content"])
        self.assertIn("«Ага бывает»", sent[1][-1]["content"]) if "Манера" in sent[1][-1]["content"] else None
        self.assertNotIn("[Манера этого ответа:", sent[1][-1]["content"])
        self.assertEqual(list(b.openings)[-1], "Ага бывает")


class RitualTests(unittest.TestCase):
    def test_once_a_day_one_at_a_time(self):
        from datetime import datetime
        c = Clock(datetime(2026, 12, 18, 8, 30).timestamp())  # пятница, утро, до НГ 14 дней
        r = bh.Rituals(Path(tempfile.mkdtemp()) / "r.json", clock=c)
        first = r.take()
        self.assertIn("До Нового года 14", first)
        self.assertIn("чёрный чай", r.take())
        self.assertEqual(r.take(), "")  # всё, что подходит утром, уже было
        c.t = datetime(2026, 12, 18, 16, 0).timestamp()
        self.assertIn("пятничное", r.take())
        c.t = datetime(2026, 12, 19, 9, 0).timestamp()
        self.assertIn("До Нового года 13", r.take())  # новый день — снова

    def test_first_snow_once_a_season(self):
        from datetime import datetime
        c = Clock(datetime(2026, 11, 20, 14, 0).timestamp())
        r = bh.Rituals(None, clock=c)
        snap = {"forecast": {"current": {"weather_code": 73}}}
        self.assertIn("первый снег", r.take(snap))
        c.t += 86400
        self.assertNotIn("первый снег", r.take(snap))


class JokeTests(unittest.TestCase):
    """Повторы шуток."""

    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "jokes.json"
        self.c = Clock(1_000_000)
        self.j = bh.Jokes(self.path, clock=self.c)

    def test_old_jokes_are_shown_only_when_joking(self):
        self.j.add("Паяльник опять победил тебя по очкам.", "ну как там", "s1", joke=True)
        self.assertIn("Паяльник опять победил", self.j.hint("joke"))
        self.assertEqual(self.j.hint("plain"), "")
        self.assertIn("Паяльник опять победил", bh.Jokes(self.path).hint("joke"))  # помнит после перезапуска

    def test_laugh_marks_previous_reply(self):
        self.j.add("Компилятор на тебя обиделся.", "ну как там", "s1")
        self.assertEqual(self.j.hint("joke"), "")
        self.j.on_user("ахах", "s1")
        self.assertIn("Компилятор", self.j.hint("joke"))

    def test_laugh_in_other_chat_or_later_does_not_count(self):
        self.j.add("Компилятор на тебя обиделся.", "ну как там", "s1")
        self.j.on_user("ахах", "s2")
        self.j.add("Компилятор на тебя обиделся.", "ну как там", "s1")
        self.c.t += 3600
        self.j.on_user("ахах", "s1")
        self.assertEqual(self.j.hint("joke"), "")

    def test_favourite_word_in_any_case_form(self):
        for t in ("Завари чай.", "Без чая тут не обойтись.", "Сядь с чаем и подумай."):
            self.assertEqual(self.j.motifs(), [])
            self.j.add(t, "ну вот", "s1")
        self.assertEqual(self.j.motifs(), ["чай"])
        self.assertIn("«чай»", self.j.hint("plain"))
        self.assertEqual(self.j.motifs("а какой чай взять?"), [])  # он сам заговорил о чае

    def test_his_own_topic_is_not_a_repeat(self):
        for _ in range(5):
            self.j.add("Мультиметр у тебя хороший, просто сейчас спокойно.", "купил мультиметр", "s1")
        self.assertEqual(self.j.motifs(), [])

    def test_deleted_chat_is_forgotten_and_file_can_be_broken(self):
        self.j.add("Шутка из первого чата.", "а", "s1", joke=True)
        self.j.add("Шутка из второго чата.", "а", "s2", joke=True)
        self.assertTrue(self.j.drop({"s1"}))
        self.assertFalse(self.j.drop({"s1"}))
        self.assertNotIn("первого", self.path.read_text(encoding="utf-8"))
        self.assertIn("второго", self.j.hint("joke"))
        for bad in ("{", "5", '[1, {"words": 3}]'):
            self.path.write_text(bad, encoding="utf-8")
            self.assertEqual(bh.Jokes(self.path).items, [])

    def test_engine_remembers_and_warns(self):
        sent = []
        b = engine.Bina()
        with patch.object(engine, "SMART_SEARCH", False), patch.object(engine, "LIVELY", True), \
             patch.object(engine, "JOKES", bh.Jokes(self.path)), \
             patch.object(bh, "choose_form", lambda *a, **k: "joke"), \
             patch.object(engine, "stream_reply", lambda m, msgs: sent.append(msgs) or iter(["Снеговик подал на тебя жалобу."])), \
             patch.object(engine, "say", lambda *a, **k: None), patch.object(engine, "log", lambda *a, **k: None):
            list(b.handle("сегодня весь день шёл снег"))
            list(b.handle("и вчера тоже шёл"))
            list(b.handle("мне сегодня грустно"))
            self.assertEqual(len(engine.JOKES.items), 2)  # на грусть не шутит и шуткой не считает
            engine.forget_jokes({engine.SESSION})
            self.assertEqual(engine.JOKES.items, [])
        self.assertNotIn("Снеговик", sent[0][-1]["content"])
        self.assertIn("Снеговик подал", sent[1][-1]["content"])
        self.assertNotIn("Снеговик", sent[2][-1]["content"])


class HumanToneTests(unittest.TestCase):
    """Состояние собеседника и длина ответа."""

    def test_state_is_seen_in_plain_words(self):
        cases = {
            "sad": ("Мне сегодня грустно", "устал", "Я очень устал сегодня", "меня отчитали при всех", "ужасный день был",
                    "Блин, вымотался", "мне так тяжело сейчас", "сил больше нет", "I'm so tired"),
            "hurry": ("быстро: сколько бит в байте?", "Срочно, как перезапустить службу?", "я опаздываю, где мой файл",
                      "ответь в двух словах, что такое ШИМ"),
            "glad": ("Оно заработало!", "Ура, каникулы", "я сдал экзамен!", "наконец-то получилось"),
            "danger": ("я не хочу жить", "не хочу больше жить"),
        }
        for state, texts in cases.items():
            for t in texts:
                self.assertEqual(bh.user_state(t), state, t)

    def test_state_is_not_invented(self):
        for t in ("привет", "ты устала?", "Устала?", "я не устал", "мне не грустно", "мне плохо видно схему", "не срочно, но глянь",
                  "у тебя получилось?", "не получилось", "мне тяжело понять эту тему", "почему датчик быстро греется?",
                  "когда умер Пушкин?", "почему не заработало?", "друг устал ждать", "/план срочно", ""):
            self.assertEqual(bh.user_state(t), "", t)

    def test_size_follows_message(self):
        for t in ("привет", "Привет, Бина!", "спасибо большое", "Спокойной ночи"):
            self.assertEqual(bh.reply_size(t), "small", t)
        for t in ("да", "давай", "расскажи", "Почему небо голубое?", "спасибо, а какой датчик взять?"):
            self.assertEqual(bh.reply_size(t), "normal", t)
        for t in ("Объясни, как работает ШИМ", "стоит ли менять работу?", "а" * 230):
            self.assertEqual(bh.reply_size(t), "deep", t)

    def test_form_agrees_with_size(self):
        rng, e = random.Random(1), bh.Emotions(None)
        self.assertFalse({bh.choose_form(e, .5, rng, "small") for _ in range(300)} & {"aside", "disagree", "think"})
        self.assertFalse({bh.choose_form(e, .5, rng, "deep") for _ in range(300)} & {"short", "ask_back"})

    def ask(self, text, **patches):
        sent = []
        ps = {"LIVELY": True, "LEARN": False, "SMART_SEARCH": False, **patches}
        with patch.multiple(engine, say=lambda *a, **k: None, log=lambda *a, **k: None,
                            stream_reply=lambda m, msgs: sent.append(msgs) or iter(["Ага."]), **ps):
            list(engine.Bina().handle(text))
        return sent[0][0]["content"], sent[0][-1]["content"]

    def test_no_joke_or_own_mood_when_he_is_sad(self):
        with patch.object(engine.behavior, "choose_form", side_effect=AssertionError("случайная манера не нужна")):
            _, hint = self.ask("мне сегодня грустно")
        self.assertIn("Без шуток", hint)
        self.assertNotIn("Что ты сейчас чувствуешь", hint)

    def test_danger_works_without_lively(self):
        self.assertIn("112", self.ask("я не хочу жить", LIVELY=False)[1])

    def test_examples_only_for_default_persona(self):
        self.assertIn("Несколько примеров", self.ask("привет")[0])
        with patch.dict(engine.PERSONAL, {"persona_ru": "Ты строгий учитель."}):
            self.assertNotIn("Несколько примеров", self.ask("привет")[0])
        self.assertNotIn("Несколько примеров", engine.get_personal()["default_persona_ru"])
