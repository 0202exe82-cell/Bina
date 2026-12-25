"""Открытие программ, сайтов и файлов; удаление чатов с выбором, помнить ли переписку."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import opener


class ParseTests(unittest.TestCase):
    def test_requests(self):
        self.assertEqual(opener.parse_request("Открой хром"), "хром")
        self.assertEqual(opener.parse_request("пожалуйста, запусти стим!"), None)  # запятая после «пожалуйста»
        self.assertEqual(opener.parse_request("пожалуйста запусти стим!"), "стим")
        self.assertEqual(opener.parse_request("Бина, открой github.com"), "github.com")
        self.assertIsNone(opener.parse_request("Почему небо голубое?"))
        self.assertIsNone(opener.parse_request("Как открыть файл в Python?"))


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.menu = self.tmp / "menu"
        (self.menu / "Steam").mkdir(parents=True)
        (self.menu / "Steam" / "Steam.lnk").write_bytes(b"x")
        (self.menu / "KiCad 8.0.lnk").write_bytes(b"x")
        (self.menu / "Uninstall Steam.lnk").write_bytes(b"x")
        self.docs = self.tmp / "docs"
        self.docs.mkdir()
        (self.docs / "Отчёт по практике.docx").write_bytes(b"x")
        (self.docs / "отчёт setup.exe").write_bytes(b"x")
        self.p = [patch.object(opener, "shortcut_dirs", lambda: [self.menu]),
                  patch("bina_tools.allowed_roots", lambda: [self.docs])]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def test_builtin_command(self):
        kind, target, say = opener.resolve("хром")
        self.assertEqual((kind, target), ("app", "chrome"))

    def test_own_commands_have_priority(self):
        cmds = [{"phrases": ["телегу"], "action": "app", "target": "C:/T/Telegram.exe", "say": "Открываю Телеграм"}]
        self.assertEqual(opener.resolve("телегу", cmds)[1], "C:/T/Telegram.exe")

    def test_shortcuts_by_russian_name(self):
        self.assertEqual(Path(opener.resolve("стим")[1]).name, "Steam.lnk")
        self.assertEqual(Path(opener.resolve("кикад")[1]).name, "KiCad 8.0.lnk")

    def test_site(self):
        self.assertEqual(opener.resolve("github.com")[:2], ("url", "https://github.com"))
        self.assertEqual(opener.resolve("https://ya.ru/x")[1], "https://ya.ru/x")

    def test_file_search_skips_executables(self):
        kind, target, _ = opener.resolve("отчет")
        self.assertEqual((kind, Path(target).name), ("file", "Отчёт по практике.docx"))

    def test_nothing_found(self):
        self.assertEqual(opener.resolve("несуществующаяпрограммаxyz"), [])

    def test_executable_by_path_refused(self):
        with self.assertRaises(opener.OpenError):
            opener.resolve(str(self.docs / "отчёт setup.exe"))
        with self.assertRaises(opener.OpenError):
            opener.open_target("file", str(self.docs / "отчёт setup.exe"))
        with self.assertRaises(opener.OpenError):
            opener.open_target("url", "javascript:alert(1)")


class EngineOpenTests(unittest.TestCase):
    def setUp(self):
        self.saved = engine.HISTORY_FILE
        engine.HISTORY_FILE = Path(tempfile.mkdtemp()) / "h.jsonl"
        self.opened = []
        self.patches = [patch.object(opener, "_launch", self.opened.append),
                        patch.object(opener.webbrowser, "open", self.opened.append),
                        patch.object(engine, "say", lambda *a, **k: None),
                        patch.object(opener, "shortcut_dirs", lambda: [])]
        for x in self.patches:
            x.start()

    def tearDown(self):
        for x in self.patches:
            x.stop()
        engine.HISTORY_FILE = self.saved

    def test_plain_phrase_opens_without_model(self):
        called = []
        with patch.object(engine.ollama, "chat", lambda **kw: called.append(kw)):
            events = list(engine.Bina().handle("Открой ютуб"))
        self.assertEqual(self.opened, ["https://www.youtube.com"])
        self.assertIn("Открываю Ютуб.", [e["v"] for e in events])
        self.assertEqual(called, [])

    def test_unknown_plain_phrase_goes_to_model(self):
        chat = lambda **kw: iter([{"message": {"content": "Секрет в рассеянии света."}}])
        with patch.object(engine.ollama, "chat", chat), patch("bina_tools.allowed_roots", lambda: []):
            events = list(engine.Bina().handle("Открой мне тайну неба"))
        self.assertEqual(self.opened, [])
        self.assertTrue(any(e["t"] == "token" for e in events))

    def test_explicit_command_and_permission(self):
        b = engine.Bina()
        self.assertEqual(b.run_command("/открой", "калькулятор"), "Открываю калькулятор.")
        self.assertEqual(self.opened, ["calc"])
        with patch("bina_tools.allowed_roots", lambda: []):
            self.assertIn("не нашла", b.run_command("/открой", "несуществующаяпрограммаxyz"))
        denied = {"tools": {"system.open": {"enabled": False, "permission": "open"}}}
        with patch.object(engine.bts_dispatcher, "PERMISSIONS_FILE") as cfg:
            cfg.exists.return_value = True
            cfg.read_text.return_value = json.dumps(denied)
            self.assertIn("запрещён", b.run_command("/открой", "калькулятор"))

class DeleteChatTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.saved = (engine.HISTORY_FILE, engine.HIDDEN_FILE, engine.SAVED_DIR, engine.TOPIC_FILE)
        engine.HISTORY_FILE, engine.HIDDEN_FILE = tmp / "h.jsonl", tmp / "hidden.json"
        engine.SAVED_DIR, engine.TOPIC_FILE = tmp / "saved_chats", tmp / "topic.json"
        rows = [{"ts": "2026-10-24T18:00:00", "session": "A", "role": "user", "text": "Усилитель на OPA2134"},
                {"ts": "2026-10-24T18:00:05", "session": "A", "role": "assistant", "text": "Хороший выбор."},
                {"ts": "2026-10-25T20:00:00", "session": "B", "role": "user", "text": "Паяльная станция"}]
        engine.write_history(rows)

    def tearDown(self):
        engine.HISTORY_FILE, engine.HIDDEN_FILE, engine.SAVED_DIR, engine.TOPIC_FILE = self.saved

    def ids(self):
        return [s["id"] for s in engine.list_sessions()]

    def test_hide_keeps_history_for_memory(self):
        res = engine.delete_session("A", keep_memory=True, export=False)
        self.assertEqual(self.ids(), ["B"])
        self.assertEqual(len(engine.read_history()), 3)  # /найди и /вспомни по-прежнему видят переписку
        self.assertIn("помнит", res["note"])

    def test_erase_with_export(self):
        engine.save_json(engine.TOPIC_FILE, {"session": "A", "topic": "усилитель"})
        res = engine.delete_session("A", keep_memory=False, export=True)
        self.assertEqual(self.ids(), ["B"])
        self.assertEqual([r["session"] for r in engine.read_history()], ["B"])
        self.assertFalse(engine.TOPIC_FILE.exists())
        text = Path(res["file"]).read_text(encoding="utf-8")
        self.assertIn("Усилитель на OPA2134", text)
        self.assertIn("Хороший выбор.", text)
        self.assertTrue(Path(res["file"]).name.startswith("2026-10-24 18-00"))

    def test_unknown_chat(self):
        self.assertIn("нет сообщений", engine.delete_session("Z", True, False)["note"])


if __name__ == "__main__":
    unittest.main()
