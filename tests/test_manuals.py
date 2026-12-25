"""Руководства: чтение файлов, поиск по словам, порядок «сначала руководства, потом интернет»."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import knowledge as kn
import manuals as mn

FILLET = ("Скругление ребра. Чтобы скруглить ребро детали, вызовите команду Скругление на панели Элементы "
          "тела, укажите ребро и задайте радиус скругления. Нажмите Создать объект.")
CHAMFER = "Фаска. Команда Фаска строит фаску на ребре: задайте длину и угол фаски, укажите ребро."


class StemTests(unittest.TestCase):
    def test_stem_and_programs(self):
        self.assertEqual(mn.stem("скругление"), mn.stem("скругления"))
        self.assertIn(mn.stem("скруглить"), mn.tokens("скруглить"))
        self.assertEqual(mn.program_in("как в Компасе сделать фаску"), "Компас")
        self.assertEqual(mn.program_in("в блендере"), "Blender")
        self.assertEqual(mn.program_in("visual studio code настройки"), "VS Code")
        self.assertEqual(mn.program_of_exe("Code.exe"), "VS Code")
        self.assertTrue(mn.wants_manual("где в блендере модификаторы?"))
        self.assertFalse(mn.wants_manual("люблю блендер"))


def base(d):
    """Общий указатель с папкой руководств: Компас и Blender."""
    root = d / "Руководства"
    mn.ensure_folders(root)
    kb = kn.Knowledge(d, log=lambda *a: None, manual_dir=root, auto_kompas=False)
    (root / "Компас" / "детали.txt").write_text(FILLET + "\n\n" + CHAMFER, encoding="utf-8")
    return kb


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.kb = base(self.d)
        self.root = self.kb.manual_dir
        (self.root / "Blender" / "intro.html").write_bytes(
            "<html><head><meta charset='windows-1251'><title>Модификаторы</title></head><body><p>Модификатор "
            "Bevel скругляет рёбра меша.</p><script>x()</script></body></html>".encode("cp1251"))

    def test_search_by_program(self):
        self.kb.update()
        self.assertTrue(self.kb.has_manuals())
        hits = self.kb.search("как в компасе скруглить ребро детали", prog="Компас")
        self.assertTrue(hits and "Скругление" in hits[0]["text"])
        self.assertEqual(self.kb.search("как в компасе сделать отверстие с резьбой", prog="Компас"), [])
        hb = self.kb.search("модификатор bevel", prog="Blender")
        self.assertIn("Bevel", hb[0]["text"])
        self.assertNotIn("x()", hb[0]["text"])
        self.assertEqual(self.kb.search("модификатор bevel", prog="Компас"), [])

    def test_not_mixed_into_ordinary_talk(self):
        self.kb.update()
        self.assertEqual(self.kb.search("скругление ребра детали радиус", auto=True), [])

    def test_folder_cannot_be_added_twice(self):
        with self.assertRaises(kn.KnowledgeError):
            self.kb.add(str(self.root))

    def test_zip_help(self):
        import zipfile
        with zipfile.ZipFile(self.root / "Компас" / "KOMPAS_ru-RU.zip", "w") as z:
            menu = "<p>Главная | Поиск | Содержание справки КОМПАС</p>"
            z.writestr("a/fillet.htm", f"<html><title>Скругление</title><body>{menu}<p>{FILLET}</p></body></html>")
            z.writestr("a/hole.htm", f"<html><title>Отверстие</title><body>{menu}<p>Команда Отверстие с резьбой "
                                     "создаёт резьбовое отверстие в детали.</p></body></html>")
            z.writestr("img/x.png", b"\x89PNG")
        self.kb.update()
        hit = self.kb.search("как сделать резьбовое отверстие", prog="Компас")
        self.assertIn("резьбовое отверстие", hit[0]["text"])
        self.assertTrue(hit[0]["path"].endswith("KOMPAS_ru-RU.zip"))

    def test_miss_log(self):
        mn.note_miss(self.root, "как сделать резьбу?", "Компас")
        self.assertIn("[Компас]  как сделать резьбу?", (self.root / mn.MISSES).read_text(encoding="utf-8"))


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.kb = base(self.d)
        self.kb.update()
        self.sent = []

    def run_handle(self, text):
        b = engine.Bina()
        with patch.object(engine, "KB", self.kb), \
                patch.object(engine, "stream_reply", lambda model, msgs: (self.sent.append(msgs), iter(["Ок."]))[1]), \
                patch.object(engine, "web_search", lambda q: ("ctx", "src")), \
                patch.object(engine, "deep_search", lambda q: ("ctx", "src")), \
                patch.object(engine, "route_search", lambda t: "компас резьба"), \
                patch.object(engine, "say", lambda *a, **k: None):
            return list(b.handle(text))

    def test_found_in_manual_no_internet(self):
        ev = self.run_handle("Подскажи, как в Компасе скруглить ребро детали?")
        notes = " ".join(e.get("v", "") for e in ev if e.get("t") == "note")
        self.assertIn("нашла в руководствах по Компас", notes)
        self.assertNotIn("Ищу в интернете", notes)
        self.assertIn("Выдержки из руководств по Компас", self.sent[-1][-1]["content"])

    def test_miss_goes_online_and_is_logged(self):
        ev = self.run_handle("Подскажи, как в Компасе сделать резьбу на отверстии?")
        notes = " ".join(e.get("v", "") for e in ev if e.get("t") == "note")
        self.assertIn("В руководствах по Компас не нашла", notes)
        self.assertIn("Ищу в интернете", notes)
        self.assertIn("ответа нет", self.sent[-1][-1]["content"])
        self.assertIn("резьбу", (self.kb.manual_dir / mn.MISSES).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
