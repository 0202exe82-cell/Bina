"""Гостевой режим: ничего не запоминает и не рассказывает гостю о хозяине."""
import unittest
from unittest.mock import patch

import _stubs  # noqa: F401
import engine


class GuestTests(unittest.TestCase):
    def tearDown(self):
        if engine.GUEST is not None:
            with patch.object(engine, "save_settings", lambda: None):
                engine.guest_off(engine.Bina())

    def test_nothing_is_logged_or_learned(self):
        b = engine.Bina()
        lively, learn = engine.LIVELY, engine.LEARN
        with patch.object(engine, "save_settings", lambda: None):
            self.assertIn("ничего не запоминаю", b.run_command("/гость", ""))
        written = []
        with patch.object(engine.HISTORY_FILE.__class__, "open", side_effect=AssertionError("писать нельзя")):
            engine.log(engine.SESSION, "user", "секрет")
        self.assertFalse(engine.LIVELY)
        self.assertFalse(engine.LEARN)
        self.assertIn("недоступно", b.run_command("/память", ""))
        prompt = b.system_prompt()
        self.assertIn("говорит гость", prompt)
        self.assertNotIn("Сведения о пользователе", prompt)
        b.history.append({"role": "user", "content": "я гость"})
        with patch.object(engine, "save_settings", lambda: None):
            self.assertIn("забыт", b.run_command("/гость", "выкл"))
        self.assertEqual(b.history, [])
        self.assertEqual((engine.LIVELY, engine.LEARN), (lively, learn))

    def test_owner_commands_are_closed(self):
        b = engine.Bina()
        with patch.object(engine, "save_settings", lambda: None):
            engine.guest_on(b)
        for cmd in ("/дневник", "/планы", "/проекты", "/осебе", "/состояние", "/обида", "/база", "/напоминания",
                    "/история", "/вспомни", "/найди", "/экспорт"):
            events = list(b.handle(cmd + " что-нибудь"))
            self.assertIn("недоступно", " ".join(str(e.get("v", "")) for e in events), cmd)

    def test_settings_saved_with_owner_values(self):
        saved = {}
        b = engine.Bina()
        lively = engine.LIVELY
        with patch.object(engine, "save_json", lambda path, data: saved.update(data)):
            engine.guest_on(b)
            engine.save_settings()
        self.assertEqual(saved["lively"], lively)
