"""Проверки зрения: подготовка картинок, разбор документов, таблицы.
Запуск: py -m unittest discover -s tests -v"""
import io
import tempfile
import unittest
from pathlib import Path

import _stubs  # noqa: F401
import vision

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def _png(path: Path, size=(200, 100), color=(200, 30, 30)):
    Image.new("RGB", size, color).save(path)
    return path


@unittest.skipIf(Image is None, "нет pillow")
class PrepareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bina_vis_"))

    def test_downscale_and_jpeg(self):
        p = _png(self.tmp / "big.png", (4000, 2000))
        data = vision.prepare(p)
        img = Image.open(io.BytesIO(data))
        self.assertEqual(img.format, "JPEG")
        self.assertEqual(max(img.size), vision.MAX_SIDE)

    def test_small_not_upscaled(self):
        p = _png(self.tmp / "s.png", (300, 200))
        self.assertEqual(Image.open(io.BytesIO(vision.prepare(p))).size, (300, 200))

    def test_transparent_png_gets_white_background(self):
        p = self.tmp / "t.png"
        Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(p)
        px = Image.open(io.BytesIO(vision.prepare(p))).getpixel((10, 10))
        self.assertTrue(all(v > 240 for v in px))

    def test_errors_are_readable(self):
        with self.assertRaises(vision.VisionError):
            vision.prepare(self.tmp / "нет.png")
        txt = self.tmp / "a.txt"
        txt.write_text("x")
        with self.assertRaises(vision.VisionError):
            vision.prepare(txt)
        bad = self.tmp / "bad.png"
        bad.write_bytes(b"not an image")
        with self.assertRaises(vision.VisionError):
            vision.prepare(bad)

    def test_frame_difference(self):
        a = vision.prepare(_png(self.tmp / "a.png", color=(10, 10, 10)))
        b = vision.prepare(_png(self.tmp / "b.png", color=(10, 10, 10)))
        c = vision.prepare(_png(self.tmp / "c.png", color=(240, 240, 240)))
        self.assertLess(vision.frame_difference(a, b), 1)
        self.assertGreater(vision.frame_difference(a, c), 100)
        self.assertEqual(vision.frame_difference(None, a), 255.0)


class AskTests(unittest.TestCase):
    def test_sends_image_and_cleans_think(self):
        seen = {}

        def chat(**kw):
            seen.update(kw)
            return {"message": {"content": "<think>рассуждаю</think>Кошка на диване."}}

        out = vision.ask(b"jpg", "Что тут?", "m", chat)
        self.assertEqual(out, "Кошка на диване.")
        self.assertEqual(seen["messages"][-1]["images"], [b"jpg"])
        self.assertFalse(seen["stream"])

    def test_extra_options_passed(self):
        seen = {}
        vision.ask(b"x", "?", "m", lambda **kw: seen.update(kw) or {"message": {"content": "ок"}}, extra={"think": False})
        self.assertIs(seen["think"], False)

    def test_model_without_vision_gives_advice(self):
        def chat(**kw):
            raise RuntimeError("this model does not support images")

        with self.assertRaises(vision.VisionError) as cm:
            vision.ask(b"x", "?", "text-only", chat)
        self.assertIn("не умеет работать с картинками", str(cm.exception))

    def test_empty_answer_is_error(self):
        with self.assertRaises(vision.VisionError):
            vision.ask(b"x", "?", "m", lambda **kw: {"message": {"content": "  "}})


class DocumentTests(unittest.TestCase):
    JSON = ('Вот результат:\n```json\n{"title": "Счётчики", "text": "Октябрь", '
            '"tables": [{"title": "Показания", "rows": [["Счётчик", "Значение"], ["Вода", "00123"], '
            '["Свет", "4521,5"], ["Газ", null]]}], "unclear": ["подпись внизу"]}\n```')

    def test_parse_json_in_code_block(self):
        d = vision.parse_document(self.JSON)
        self.assertEqual(d["title"], "Счётчики")
        self.assertEqual(d["tables"][0]["rows"][1], ["Вода", "00123"])
        self.assertEqual(d["tables"][0]["rows"][3], ["Газ", ""])
        self.assertEqual(d["unclear"], ["подпись внизу"])

    def test_fallback_markdown_table(self):
        d = vision.parse_document("| a | b |\n|---|---|\n| 1 | 2 |\n\nконец")
        self.assertEqual(d["tables"][0]["rows"], [["a", "b"], ["1", "2"]])

    def test_plain_text_fallback(self):
        d = vision.parse_document("просто текст без таблиц")
        self.assertEqual(d["text"], "просто текст без таблиц")
        self.assertEqual(d["tables"], [])

    def test_leading_zeros_stay_text(self):
        self.assertEqual(vision.cell_value("00123"), "00123")
        self.assertEqual(vision.cell_value("007"), "007")
        self.assertEqual(vision.cell_value("0"), 0)
        self.assertEqual(vision.cell_value("0,5"), 0.5)
        self.assertEqual(vision.cell_value("4521,5"), 4521.5)
        self.assertEqual(vision.cell_value("-12"), -12)
        self.assertEqual(vision.cell_value("12 кВт"), "12 кВт")

    def test_xlsx_roundtrip(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("нет openpyxl")
        d = vision.parse_document(self.JSON)
        wb = openpyxl.load_workbook(io.BytesIO(vision.build_xlsx(d)))
        ws = wb["Показания"]
        self.assertEqual(ws["B2"].value, "00123")
        self.assertEqual(ws["B3"].value, 4521.5)
        self.assertIn("Текст", wb.sheetnames)

    def test_summary_mentions_unclear(self):
        s = vision.summary_text(vision.parse_document(self.JSON))
        self.assertIn("Таблица 1", s)
        self.assertIn("подпись внизу", s)

    def test_safe_name(self):
        self.assertEqual(vision.safe_name('a/b:c*?"d'), "a b c d")
        self.assertEqual(vision.safe_name("", "x"), "x")


if __name__ == "__main__":
    unittest.main()


class CommandParseTests(unittest.TestCase):
    def test_split_source(self):
        s = vision.split_source
        self.assertEqual(s(""), ("clipboard", ""))
        self.assertEqual(s("экран что открыто?"), ("screen", "что открыто?"))
        self.assertEqual(s('"C:\\фото\\a b.jpg" что это?'), ("C:\\фото\\a b.jpg", "что это?"))
        self.assertEqual(s("D:\\x.PNG"), ("D:\\x.PNG", ""))
        self.assertEqual(s("D:\\мои фото\\x.jpg сколько людей"), ("D:\\мои фото\\x.jpg", "сколько людей"))
        self.assertEqual(s("кто на снимке"), ("clipboard", "кто на снимке"))

    def test_parse_request(self):
        p = vision.parse_request
        self.assertEqual(p("посмотри на экран"), ("screen", ""))
        self.assertEqual(p("что у меня на экране?"), ("screen", ""))
        self.assertIsNone(p("посмотри в камеру"))
        self.assertEqual(p("что на этой картинке?"), ("clipboard", ""))
        self.assertIsNone(p("/фото экран"))
        self.assertIsNone(p("расскажи про экран телефона и как его выбрать для ребёнка в подарок"))
        self.assertIsNone(p("как дела"))
