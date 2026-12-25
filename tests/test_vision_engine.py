"""Зрение в Бине: команды /фото, /документ, /модель-зрения, обычные фразы «посмотри на экран»."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import sandbox
import vision

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def _img(path):
    Image.new("RGB", (64, 48), (30, 120, 200)).save(path)
    return str(path)


DOC_ANSWER = ('{"title": "Счётчики", "text": "", "tables": [{"title": "", "rows": '
              '[["Счётчик", "Показание"], ["Вода", "00123"], ["Свет", "4521,5"]]}], "unclear": []}')


@unittest.skipIf(Image is None, "нет pillow")
class VisionEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bina_ve_"))
        self.photo = _img(self.tmp / "фото.png")
        self.calls = []
        self.said = []
        self.bina = engine.Bina()
        answers = self.answers = {"text": "На картинке синий прямоугольник."}

        def chat(**kw):
            self.calls.append(kw)
            return {"message": {"content": answers["text"]}}

        self.patches = [patch.object(engine.ollama, "chat", chat),
                        patch.object(engine, "say", lambda t, *a, **k: self.said.append(t)),
                        patch.object(engine, "save_settings", lambda: None),
                        patch.object(engine, "log", lambda *a, **k: None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        sandbox.off()
        engine.MODEL_VISION = ""
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cmd(self, text):
        return list(self.bina.handle(text))

    @staticmethod
    def tokens(events):
        return "".join(e["v"] for e in events if e["t"] == "token")

    @staticmethod
    def notes(events):
        return [e["v"] for e in events if e["t"] == "note"]

    # --- картинка, прикреплённая файлом (скрепка / перетаскивание) ---
    def test_attached_image_questions_go_to_vision(self):
        data = Path(self.photo).read_bytes()
        note_text, chip = self.bina.attach_file("фото.png", data)
        self.assertEqual(chip, "фото.png")
        self.assertIn("загружена", note_text)
        ev = self.run_cmd("какого она цвета?")
        self.assertIn("синий прямоугольник", self.tokens(ev))
        msg = self.calls[-1]["messages"][-1]
        self.assertEqual(msg["content"], "какого она цвета?")
        self.assertEqual(msg["images"][0][:2], b"\xff\xd8")
        self.run_cmd("а ещё что видно?")  # картинка остаётся прикреплённой
        self.assertEqual(len(self.calls), 2)

    def test_photo_command_prefers_attached_image(self):
        self.bina.attach_file("a.png", Path(self.photo).read_bytes())
        with patch.object(engine, "vision_grab", side_effect=AssertionError("буфер не нужен")):
            ev = self.run_cmd("/фото что тут?")
        self.assertIn("синий", self.tokens(ev))

    def test_photo_command_explicit_source_still_works(self):
        self.bina.attach_file("a.png", Path(self.photo).read_bytes())
        with patch.object(engine, "vision_grab", lambda src: b"\xff\xd8x") as g:
            self.run_cmd("/фото экран что открыто?")

    def test_document_from_attached_image(self):
        self.answers["text"] = DOC_ANSWER
        self.bina.attach_file("счётчики.png", Path(self.photo).read_bytes())
        ev = self.run_cmd("/документ")
        self.assertTrue(any("Вода" in n for n in self.notes(ev)))

    def test_close_removes_image_and_other_file_replaces_it(self):
        self.bina.attach_file("a.png", Path(self.photo).read_bytes())
        self.run_cmd("/закрыть")
        self.assertIsNone(self.bina.image)
        self.bina.attach_file("a.png", Path(self.photo).read_bytes())
        self.bina.attach_file("t.txt", "привет".encode())
        self.assertIsNone(self.bina.image)

    def test_broken_image_is_reported(self):
        note_text, chip = self.bina.attach_file("битая.png", b"not an image")
        self.assertIsNone(chip)
        self.assertIn("не удалось", note_text)

    # --- /фото ---
    def test_photo_file_with_question(self):
        ev = self.run_cmd(f'/фото "{self.photo}" какого цвета?')
        self.assertIn("синий прямоугольник", self.tokens(ev))
        msg = self.calls[-1]["messages"][-1]
        self.assertEqual(msg["content"], "какого цвета?")
        self.assertEqual(len(msg["images"]), 1)
        self.assertTrue(msg["images"][0][:2] == b"\xff\xd8")   # JPEG
        self.assertTrue(self.said)

    def test_photo_without_question_uses_description_prompt(self):
        self.run_cmd(f'/фото "{self.photo}"')
        self.assertIn("Опиши", self.calls[-1]["messages"][-1]["content"])

    def test_vision_model_is_used_and_ctx_kept(self):
        engine.MODEL_VISION = "qwen2.5vl:7b"
        self.run_cmd(f'/фото "{self.photo}"')
        self.assertEqual(self.calls[-1]["model"], "qwen2.5vl:7b")
        self.assertEqual(self.calls[-1]["options"]["num_ctx"], engine.NUM_CTX)  # иначе Ollama перегрузит модель

    def test_thinking_model_gets_think_false(self):
        engine.MODEL_VISION = "qwen3.5:35b-a3b"
        self.run_cmd(f'/фото "{self.photo}"')
        self.assertIs(self.calls[-1].get("think"), False)

    def test_missing_file_is_readable_error(self):
        ev = self.run_cmd('/фото "D:\\нет\\такого.png"')
        self.assertTrue(any("не получилось посмотреть" in n for n in self.notes(ev)))
        self.assertEqual(self.calls, [])

    def test_text_only_model_error_gives_advice(self):
        def bad(**kw):
            raise RuntimeError("model does not support images")
        with patch.object(engine.ollama, "chat", bad):
            ev = self.run_cmd(f'/фото "{self.photo}"')
        self.assertTrue(any("/модель-зрения" in n for n in self.notes(ev)))

    def test_followup_knows_the_description(self):
        self.run_cmd(f'/фото "{self.photo}"')
        self.assertIn("синий прямоугольник", self.bina.history[-1]["content"])

    def test_natural_phrase_screen(self):
        with patch.object(vision, "grab_screen", lambda: vision.prepare(self.photo)):
            ev = self.run_cmd("посмотри на экран")
        self.assertIn("синий прямоугольник", self.tokens(ev))

    def test_natural_phrase_not_in_coder_mode(self):
        self.bina.coder = True
        grabbed = []
        with patch.object(vision, "grab_screen", lambda: grabbed.append(1) or b""), \
             patch.object(engine, "stream_reply", lambda *a, **k: iter(["ок"])):
            try:
                self.run_cmd("посмотри на экран")
            except Exception:
                pass  # дальше обычный путь ответа модели, он здесь не важен
        self.assertEqual(grabbed, [])

    # --- /документ ---
    def test_document_needs_confirmation_then_saves_xlsx(self):
        import openpyxl
        sandbox.configure(str(self.tmp / "disk" / "Bina"))
        self.answers["text"] = DOC_ANSWER
        ev = self.run_cmd(f'/документ "{self.photo}"')
        shown = "\n".join(self.notes(ev))
        self.assertIn("00123", shown)
        self.assertIn("/подтверди", shown)
        self.assertEqual(list((sandbox.root() / "out").rglob("*.xlsx")), [])   # до подтверждения ничего не записано
        ev = self.run_cmd("/подтверди")
        files = list((sandbox.root() / "out" / "Документы").glob("*.xlsx"))
        self.assertEqual(len(files), 1)
        ws = openpyxl.load_workbook(files[0]).worksheets[0]
        self.assertEqual(ws["B2"].value, "00123")
        self.assertEqual(ws["B3"].value, 4521.5)
        self.assertTrue(any("сохранила" in n for n in self.notes(ev)))

    def test_document_other_message_cancels_save(self):
        sandbox.configure(str(self.tmp / "disk" / "Bina"))
        self.answers["text"] = DOC_ANSWER
        self.run_cmd(f'/документ "{self.photo}"')
        self.answers["text"] = "привет"
        with patch.object(engine, "stream_reply", lambda *a, **k: iter(["ок"])):
            self.run_cmd("не надо")
        self.run_cmd("/подтверди")
        self.assertEqual(list((sandbox.root() / "out").rglob("*.xlsx")), [])

    def test_document_without_sandbox_does_not_save(self):
        self.answers["text"] = DOC_ANSWER
        ev = self.run_cmd(f'/документ "{self.photo}"')
        self.assertTrue(any("песочница не настроена" in n for n in self.notes(ev)))
        self.assertIsNone(self.bina.pending)

    def test_document_text_only_saves_txt(self):
        sandbox.configure(str(self.tmp / "disk" / "Bina"))
        self.answers["text"] = '{"title": "Записка", "text": "Купить хлеб", "tables": [], "unclear": []}'
        self.run_cmd(f'/документ "{self.photo}"')
        self.run_cmd("/подтверди")
        files = list((sandbox.root() / "out" / "Документы").glob("*.txt"))
        self.assertEqual(files[0].read_text(encoding="utf-8"), "Купить хлеб")

    # --- /модель-зрения ---
    def test_vision_model_command(self):
        self.assertIn("qwen2.5vl", self.bina.run_command("/модель-зрения", "qwen2.5vl:7b"))
        self.assertEqual(engine.MODEL_VISION, "qwen2.5vl:7b")
        self.bina.run_command("/модель-зрения", "авто")
        self.assertEqual(engine.MODEL_VISION, "")

    def test_help_lists_new_commands(self):
        for c in ("/фото", "/документ", "/модель-зрения"):
            self.assertIn(c, engine.HELP)


if __name__ == "__main__":
    unittest.main()
