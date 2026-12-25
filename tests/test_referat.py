"""Рефераты и доклады: план, главы, Word-файлы, фоновая работа и команды Бины."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _stubs  # noqa: E402,F401
import paths  # noqa: E402
import referat  # noqa: E402

PLAN = {"цель": "Изучить тему.", "задачи": ["Разобрать", "Описать"], "объект": "Объект.", "предмет": "Предмет.",
        "ключевые_слова": ["история", "люди"],
        "главы": [{"название": "Начало", "пункты": ["Первый", "Второй"]},
                  {"название": "Итоги", "пункты": ["Третий"]}]}


class FakeModel:
    def __init__(self, delay=0.0):
        self.calls = []
        self.delay = delay

    def __call__(self, system, prompt, fmt="", temperature=0.4):
        self.calls.append(prompt)
        time.sleep(self.delay)
        if fmt == "json":
            return json.dumps(PLAN, ensure_ascii=False)
        return "## Заголовок\nПервый абзац **текста**.\nВторой абзац текста."


class ReferatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bina_ref_"))
        self.old_data, paths.DATA = paths.DATA, self.tmp
        self.model = FakeModel()
        self.old_ask, referat.ASK = referat.ASK, self.model
        (self.tmp / "referat_profile.json").write_text(json.dumps(
            {"фио": "Иванов Иван Иванович", "класс": "9-А", "школа": "Школа № 1", "папка": str(self.tmp / "out")},
            ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        paths.DATA = self.old_data
        referat.ASK = self.old_ask

    def test_plan_and_chapters_are_separate_requests(self):
        plan = referat.make_plan("Тема", 2, progress=lambda m: None)
        self.assertEqual(len(plan["главы"]), 2)
        body = referat.write_chapter("Тема", plan, plan["главы"][0], 2, progress=lambda m: None)
        self.assertEqual([b[0] for b in body], ["Первый", "Второй"])
        self.assertNotIn("##", body[0][1])          # markdown вычищен
        self.assertNotIn("**", body[0][1])
        self.assertNotIn("Первый абзац", self.model.calls[-1])   # прошлые пункты в запрос не попадают

    def test_bad_plan_raises(self):
        referat.ASK = lambda *a, **k: "{}"
        with self.assertRaises(RuntimeError):
            referat.make_plan("Тема", 2, progress=lambda m: None)

    def test_doklad_uses_profile(self):
        plan = PLAN
        chapters = [[("Первый", "Абзац один.\nАбзац два.")], [("Третий", "Абзац три.")]]
        text = referat.make_doklad("Тема", plan, referat.load_profile(), chapters, progress=lambda m: None)
        self.assertTrue(text.startswith("Добрый день, меня зовут Иванов Иван. Я ученик 9-А класса Школа № 1."))
        self.assertTrue(text.endswith("доклад окончен."))
        empty = referat.make_doklad("Тема", plan, dict(referat.PROFILE_DEFAULT), chapters, progress=lambda m: None)
        self.assertTrue(empty.startswith("Добрый день. Вашему вниманию"))

    def test_profile_set_and_show(self):
        self.assertIn("руководитель", referat.set_profile("руководитель", "Петрова А. П."))
        self.assertEqual(referat.load_profile()["руководитель"], "Петрова А. П.")
        self.assertIn("нет", referat.set_profile("пароль", "123"))
        self.assertIn("число", referat.set_profile("главы", "сто"))
        self.assertIn("Петрова", referat.profile_text())

    @unittest.skipUnless(referat.docx_available(), "нет python-docx")
    def test_generate_writes_word_files_without_overwriting(self):
        res = referat.generate("История школы", "оба", progress=lambda m: None)
        self.assertTrue(res["реферат"].exists())
        self.assertTrue(res["доклад"].exists())
        self.assertIn("2 главы", res["итог"])
        self.assertEqual(referat.chapters_word(5), "5 глав")
        self.assertEqual(referat.chapters_word(21), "21 глава")
        from docx import Document
        text = "\n".join(p.text for p in Document(res["реферат"]).paragraphs)
        self.assertIn("ИСТОРИЯ ШКОЛЫ", text)
        self.assertIn("ГЛАВА 1. НАЧАЛО", text)
        self.assertIn("Иванов Иван Иванович", text)
        again = referat.generate("История школы", "доклад", progress=lambda m: None)
        self.assertNotEqual(again["доклад"], res["доклад"])     # прошлый файл не перезаписан
        self.assertNotIn("реферат", again)

    def test_job_runs_in_background_and_can_stop(self):
        referat.ASK = FakeModel(delay=0.05)
        done, notes = [], []
        job = referat.Job("Тема", "оба", notes.append, done.append).start()
        time.sleep(0.12)
        self.assertTrue(job.running)
        self.assertIn("Тема", job.status())
        job.stop.set()
        job.thread.join(5)
        self.assertFalse(job.running)
        self.assertEqual(done[0]["error"], "остановлено")
        self.assertFalse(any(n.startswith("  ") for n in notes))   # пункты в окно не шлются

    def test_safe_name(self):
        self.assertEqual(referat.safe('Что? "Где": когда/как'), "Что Где когдакак")
        self.assertEqual(referat.safe("..."), "без названия")


class EngineReferatTests(unittest.TestCase):
    def setUp(self):
        import engine
        self.engine = engine
        self.started = []
        test = self

        class FakeJob:
            def __init__(self, topic, жанр, notify, done):
                test.started.append((topic, жанр))
                self.topic, self.stage, self.running = topic, "план", True
                self.stop = threading.Event()

            def start(self):
                return self

            def status(self):
                return f"пишу «{self.topic}»"
        self.p1 = patch.object(engine.referat, "Job", FakeJob)
        self.p2 = patch.object(engine.referat, "docx_available", lambda: True)
        self.p1.start()
        self.p2.start()
        engine.REFERAT_JOB = None

    def tearDown(self):
        self.p1.stop()
        self.p2.stop()
        self.engine.REFERAT_JOB = None

    def test_phrases(self):
        m = self.engine.REFERAT_ASK.match
        self.assertEqual(m("напиши реферат на тему «Крымская война»").group(2), "Крымская война")
        self.assertEqual(m("Бина, сделай мне доклад про вулканы").group(1), "доклад")
        self.assertIsNotNone(m("подготовь реферат и доклад о Таврическом университете"))
        self.assertIsNone(m("я вчера писал реферат про вулканы"))
        self.assertIsNone(m("как написать реферат"))

    def test_natural_request_starts_job_without_model(self):
        b = self.engine.Bina()
        evs = list(b.handle("напиши реферат на тему История Симферополя"))
        self.assertEqual(self.started, [("История Симферополя", "оба")])
        self.assertIn("в фоне", evs[-1]["v"])
        self.assertEqual(b.history, [])           # в разговор реферат не попадает

    def test_commands(self):
        b = self.engine.Bina()
        self.assertIn("в фоне", b.run_command("/доклад", "Вулканы"))
        self.assertEqual(self.started[-1], ("Вулканы", "доклад"))
        self.assertIn("уже", b.run_command("/реферат", "Другая тема"))      # второй сразу нельзя
        self.assertIn("пишу «Вулканы»", b.run_command("/реферат", ""))
        self.assertIn("останавливаю", b.run_command("/реферат", "стоп"))
        self.assertTrue(self.engine.REFERAT_JOB.stop.is_set())

    def test_done_logs_only_a_short_line(self):
        rows = []
        tmp = Path(tempfile.mkdtemp())
        with patch.object(self.engine, "log", lambda s, r, t: rows.append(t)), \
                patch.object(self.engine, "say", lambda *a, **k: None), \
                patch.object(self.engine, "NOTIFY", lambda evs: rows.append(evs)):
            self.engine.referat_done({"topic": "Вулканы", "error": "", "minutes": 12.0,
                                      "result": {"реферат": tmp / "Рефераты" / "РЕФЕРАТ Вулканы.docx",
                                                 "доклад": tmp / "Рефераты" / "ДОКЛАД Вулканы.docx",
                                                 "итог": "5 глав, примерно 3000 слов."}})
        self.assertEqual(rows[-1], "Реферат и доклад готовы: «Вулканы» (" + str(tmp / "Рефераты") + ").")
        self.assertEqual(rows[0][0]["t"], "token")
        self.assertIn("ДОКЛАД Вулканы.docx", rows[0][1]["v"])

    def test_system_prompt_mentions_background_work(self):
        b = self.engine.Bina()
        b.run_command("/реферат", "Вулканы")
        self.assertIn("пишешь реферат на тему «Вулканы»", b.system_prompt())


if __name__ == "__main__":
    unittest.main()
