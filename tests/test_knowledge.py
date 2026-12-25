"""База знаний: чтение файлов, обновление указателя, точность источников, гость, Нова и сборка для друга."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import knowledge as kn

CONTRACT = ("Договор поставки. Срок поставки датчиков составляет 14 календарных дней с момента оплаты.\n\n"
            "Гарантия на датчики действует два года.")


def has(name):
    return importlib.util.find_spec(name) is not None


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name).resolve()
        env = patch.dict(os.environ)  # в Windows временная папка лежит в AppData, а её база не принимает
        env.start()
        self.addCleanup(env.stop)
        for var in ("APPDATA", "LOCALAPPDATA"):
            os.environ.pop(var, None)
        self.docs, self.data = self.d / "docs", self.d / "data"
        self.docs.mkdir()
        self.data.mkdir()
        self.kb = kn.Knowledge(self.data, log=lambda *a: None)

    def put(self, name, text):
        p = self.docs / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def fill(self):
        self.put("договор.txt", CONTRACT)
        self.put("notes/станция.md", "# Метеостанция\nПлата ESP32.\n\n## Питание\nПитание станции — 5 вольт от USB.\n")
        self.kb.add(str(self.docs))
        self.kb.update()


class IndexTests(Base):
    def test_search_with_places(self):
        self.fill()
        h = self.kb.search("какие сроки поставки датчика?")[0]
        self.assertEqual((h["file"], h["place"]), ("договор.txt", "строки 1–3"))
        h = self.kb.search("питание станции")[0]
        self.assertIn("раздел «Питание», строки 4–5", h["place"])
        self.assertEqual(self.kb.search("рецепт яблочного пирога"), [])
        self.assertEqual(self.kb.search('"" OR * NEAR('), [])

    def test_incremental(self):
        self.fill()
        self.assertEqual(self.kb.update()["read"], 0)
        p = self.put("договор.txt", "Срок поставки датчиков теперь 30 дней, а не как раньше.")
        os.utime(p, ns=(10**18, 10**18))
        self.assertEqual(self.kb.update()["read"], 1)
        hits = self.kb.search("срок поставки датчиков")
        self.assertEqual(len(hits), 1)
        self.assertIn("30 дней", hits[0]["text"])
        p.unlink()
        self.assertEqual(self.kb.update()["removed"], 1)
        self.assertEqual(self.kb.search("срок поставки датчиков"), [])
        self.assertEqual(kn.Knowledge(self.data).folders, [str(self.docs)])

    def test_folder_offline_keeps_index(self):
        self.fill()
        self.docs.rename(self.d / "away")
        self.assertEqual(self.kb.update()["removed"], 0)
        self.assertTrue(self.kb.search("срок поставки датчиков"))
        self.assertIn("недоступна", self.kb.status())

    def test_busy_file_keeps_old_text_and_is_retried(self):
        self.fill()
        os.utime(self.put("договор.txt", CONTRACT + " Новое."), ns=(10**18, 10**18))
        with patch.object(kn, "read_file", side_effect=PermissionError):
            self.kb.update()
        self.assertTrue(self.kb.search("срок поставки датчиков"))
        self.assertIn("занят", self.kb.status())
        self.assertEqual(self.kb.update()["read"], 1)
        self.assertNotIn("занят", self.kb.status())

    def test_remove_and_nested(self):
        self.fill()
        with self.assertRaises(kn.KnowledgeError):
            self.kb.add(str(self.docs / "notes"))
        self.kb.remove("1")
        self.assertEqual(self.kb.search("срок поставки датчиков"), [])
        self.assertTrue((self.docs / "договор.txt").exists())
        self.kb.add(str(self.docs / "notes"))
        self.kb.update()
        self.kb.add(str(self.docs))  # родитель поглощает вложенную папку, уже прочитанное не теряется
        self.assertEqual(self.kb.folders, [str(self.docs)])
        self.assertEqual(self.kb.update()["read"], 1)

    def test_removed_while_reading(self):
        self.put("a.txt", CONTRACT)
        self.kb.add(str(self.docs))
        real = kn.read_file

        def read(path, *a):
            self.kb.remove("1")
            return real(path, *a)
        with patch.object(kn, "read_file", read):
            self.kb.update()
        with kn.closing(self.kb._connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0], 0)

    def test_forbidden_folders_and_own_data(self):
        for bad in ("", "docs", str(Path(self.d.anchor)), str(Path.home()), str(self.data), str(self.d / "нет")):
            with self.assertRaises(kn.KnowledgeError, msg=bad):
                self.kb.add(bad)
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.d)}), self.assertRaises(kn.KnowledgeError):
            self.kb.add(str(self.docs))
        (self.data / "memory.txt").write_text("тайный факт хозяина", encoding="utf-8")
        self.put("a.txt", CONTRACT)
        self.kb.add(str(self.d))  # папка, внутри которой лежат данные Бины
        self.kb.update()
        self.assertEqual(self.kb.search("тайный факт хозяина"), [])
        self.assertTrue(self.kb.search("срок поставки датчиков"))

    def test_corrupt_index_is_rebuilt(self):
        self.fill()
        self.kb.db_path.write_bytes(b"garbage" * 500)
        self.assertEqual(self.kb.search("срок поставки датчиков"), [])
        self.kb.update()
        self.assertTrue(self.kb.search("срок поставки датчиков"))

    def test_background(self):
        self.put("a.txt", CONTRACT)
        self.kb.add(str(self.docs))
        got, ev = [], kn.threading.Event()
        self.assertTrue(self.kb.start(done=lambda r: (got.append(r), ev.set())))
        self.assertTrue(ev.wait(10))
        self.assertEqual(got[0]["read"], 1)
        self.assertFalse(self.kb.building)

    def test_long_text_loses_nothing(self):
        words = [f"слово{i}" for i in range(3000)]
        got = " ".join(t for _, _, t in kn._pieces([(1, " ".join(words))]))
        self.assertTrue(set(words) <= set(got.split()))
        self.assertTrue(all(len(t) <= kn.CHUNK + kn.OVERLAP + 1 for _, _, t in kn._pieces([(1, " ".join(words))])))


class FormatTests(Base):
    def read(self, p):
        return kn.read_file(p)

    def test_csv_repeats_headers(self):
        chunks, _ = self.read(self.put("склад.csv", "Деталь;Остаток\nESP32;12\n\nBME280;3\n"))
        self.assertEqual(chunks, [("строки 1–4", "Деталь | Остаток\nДеталь: ESP32; Остаток: 12\nДеталь: BME280; Остаток: 3")])

    def test_broken(self):
        self.assertIn("не прочитан", self.read(self.put("a.docx", "это не docx"))[1])
        self.assertEqual(self.read(self.put("b.txt", " \n"))[1], "нет текста")

    @unittest.skipUnless(has("openpyxl"), "нет openpyxl")
    def test_xlsx(self):
        from openpyxl import Workbook
        wb = Workbook()
        wb.active.title = "Склад"
        for r in (["Деталь", "Остаток"], ["ESP32", 12]):
            wb.active.append(r)
        wb.save(self.docs / "a.xlsx")
        chunks, _ = self.read(self.docs / "a.xlsx")
        self.assertEqual(chunks[0][0], "лист «Склад», строки 1–2")
        self.assertIn("Остаток: 12", chunks[0][1])

    @unittest.skipUnless(has("docx"), "нет python-docx")
    def test_docx(self):
        import docx
        d = docx.Document()
        d.add_heading("Оплата", 1)
        d.add_paragraph("Аванс тридцать процентов.")
        d.save(str(self.docs / "a.docx"))
        self.assertIn("раздел «Оплата»", self.read(self.docs / "a.docx")[0][0][0])

    @unittest.skipUnless(has("pypdf") and has("reportlab"), "нет reportlab")
    def test_pdf_page_and_scan(self):
        from reportlab.pdfgen import canvas
        c = canvas.Canvas(str(self.docs / "a.pdf"))
        c.showPage()
        c.drawString(50, 700, "Delivery takes fourteen days")
        c.save()
        chunks, problem = self.read(self.docs / "a.pdf")
        self.assertEqual(chunks[0][0], "стр. 2")
        self.assertIn("1 из 2", problem)


class CiteTests(unittest.TestCase):
    hits = [{"file": "a.txt", "place": "строка 1", "path": os.path.join("d", "a.txt"), "text": "x"},
            {"file": "b.pdf", "place": "стр. 7", "path": os.path.join("d", "b.pdf"), "text": "y"}]

    def test_only_real_sources(self):
        text, used = kn.cite("Срок 14 дней [2]. Гарантия [1, 9] есть [7].\n```\na[5]\n```", self.hits)
        self.assertEqual(text, "Срок 14 дней [2]. Гарантия [1] есть.\n```\na[5]\n```")
        self.assertEqual(used, [1, 2])
        self.assertIn("[2] b.pdf, стр. 7 — d", kn.sources([2], self.hits))
        self.assertEqual(engine.clean("Срок 14 дней [2]."), "Срок 14 дней.")

    def test_when_asked(self):
        for t in ("что в моей базе знаний о датчиках?", "найди в моих документах срок поставки",
                  "Судя по базе знаний, какой срок?", "покажи, что есть в моей базе про ESP"):
            self.assertTrue(kn.asked(t), t)
        for t in ("как создать таблицу в базе данных?", "в моей базе данных ошибка, что делать?",
                  "навёл порядок в моих документах", "какая база у танка?"):
            self.assertEqual(kn.asked(t), "", t)
        self.assertFalse(kn.fits_auto("как тебя зовут?"))


class EngineTests(Base):
    def setUp(self):
        super().setUp()
        self.fill()
        self.sent, self.logged = [], []

    def ask(self, text, reply="Срок — 14 дней [1]. Ещё [8].", bina=None):
        b = bina or engine.Bina()
        with patch.object(engine, "KB", self.kb), \
                patch.object(engine, "stream_reply", lambda m, msgs: (self.sent.append(msgs), iter([reply]))[1]), \
                patch.object(engine, "log", lambda *a, **k: self.logged.append((a[1], a[2], k))), \
                patch.object(engine, "web_search", lambda q: ("ctx", "src")), \
                patch.object(engine, "deep_search", lambda q, *a: ("ctx", "src")), \
                patch.object(engine, "route_search", lambda t: "запрос"), \
                patch.object(engine, "say", lambda *a, **k: None):
            ev = list(b.handle(text))
        self.b = b
        return ev, " ".join(str(e.get("v", "")) for e in ev)

    def test_answer_with_sources(self):
        for q in ("/база какой срок поставки датчиков?", "Что в моей базе знаний о сроке поставки датчиков?",
                  "Какой срок поставки датчиков?"):
            self.sent, self.logged = [], []
            _, out = self.ask(q)
            self.assertIn("Источники:\n[1] договор.txt, строки 1–3", out)
            self.assertNotIn("Ищу в интернете", out)
            self.assertIn("14 календарных дней", self.sent[-1][-1]["content"])
            self.assertEqual(self.b.history[-1]["content"], "Срок — 14 дней. Ещё.")
            self.assertIn("Источники", self.logged[-1][1])

    def test_nothing_found_skips_model(self):
        _, out = self.ask("/база рецепт яблочного пирога")
        self.assertIn("ничего не нашла", out)
        self.assertEqual(self.sent, [])

    def test_no_marks_warns(self):
        _, out = self.ask("/база срок поставки датчиков", "Две недели.")
        self.assertIn("нет ссылок на документы", out)
        self.assertNotIn("Источники:", out)

    def test_ordinary_talk_untouched(self):
        for q in ("Привет, как дела?", "Как тебя зовут?", "Спасибо за датчики"):
            _, out = self.ask(q, "Ага.")
            self.assertNotIn("базе знаний", out)
        self.kb.set_auto(False)
        _, out = self.ask("Какой срок поставки датчиков?", "Не знаю.")
        self.assertNotIn("базе знаний", out)

    def test_guest_sees_nothing(self):
        with patch.object(engine, "GUEST", {"lively": True, "learn": True, "initiative": True}):
            _, out = self.ask("/база срок поставки датчиков", "Не знаю.")
            self.assertIn("недоступно", out)
            _, out = self.ask("Что в моей базе знаний о сроке поставки датчиков?", "Не знаю.")
        self.assertNotIn("Источники", out)
        self.assertNotIn("14 календарных", json.dumps(self.sent, ensure_ascii=False))

    def test_commands(self):
        b = engine.Bina()
        with patch.object(engine, "KB", self.kb), patch.object(engine, "notify", lambda ev: None):
            self.assertIn("файлов 2", b.run_command("/база", ""))
            self.assertIn("договор.txt", b.run_command("/база", "найти срок поставки"))
            self.assertIn("не найдена", b.run_command("/база", "добавить " + str(self.d / "нет")))
            self.assertIsNone(b.run_command("/база", "обновить прошивку как?"))
            self.assertIn("убрала", b.run_command("/база", "убрать 1"))
            self.assertIn("пока нет ваших папок", b.run_command("/база", "срок"))

    def test_rules_mention_base_only_when_used(self):
        with patch.object(engine, "GUEST", None):
            with patch.object(engine.KB, "folders", []):
                self.assertNotIn("/база", engine.rules())
            with patch.object(engine.KB, "folders", ["x"]):
                self.assertIn("/база", engine.rules())
        with patch.object(engine, "GUEST", {}), patch.object(engine.KB, "folders", ["x"]):
            self.assertNotIn("/база", engine.rules())


if __name__ == "__main__":
    unittest.main()
