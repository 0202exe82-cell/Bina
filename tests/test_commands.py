"""Команды после чистки: старые подсказывают замену, объединённые показывают всё, старые настройки не мешают."""
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import behavior
import engine
import inner


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.b = engine.Bina()

    def test_old_commands_point_to_new(self):
        for cmd in engine.OLD_COMMANDS:
            out = self.b.run_command(cmd, "")
            self.assertTrue(out and out.startswith("["), cmd)
            for new in re.findall(r"/[а-я-]+", out):
                self.assertNotIn(new, engine.OLD_COMMANDS)
                self.assertIn(new, engine.HELP)

    def test_state_shows_everything(self):
        with patch.object(engine, "LIVELY", True):
            out = self.b.run_command("/состояние", "")
        self.assertIn("Доверие:", out)
        self.assertIn("Отношение к вам:", out)
        self.assertGreaterEqual(out.count("\n\n"), 3)

    def test_about_self_removes_goal(self):
        notes = inner.Inner(None) if hasattr(inner, "Inner") else engine.inner_notes
        with patch.object(notes, "remove", lambda kind, n: f"{kind}-{n}"), patch.object(engine, "inner_notes", notes):
            self.assertEqual(self.b.run_command("/осебе", "цели удалить 2"), "[убрала: goals-2]")
        self.assertIn("рассказывала о себе", self.b.run_command("/осебе", ""))

    def test_own_talk_avoids_old_jokes(self):
        jokes, sent = behavior.Jokes(None), []
        jokes.add("Сканворд сам себя не решит.", "пошути", "s", joke=True)

        def chat(**kw):
            sent.append(kw["messages"])
            return iter([{"message": {"content": "Как дела?"}}])
        with patch.object(engine, "JOKES", jokes), patch.object(engine, "LIVELY", True), \
                patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a, **k: None), \
                patch.object(engine, "log", lambda *a, **k: None):
            list(self.b.initiate({"kind": "lonely", "hours": 4}))
        self.assertIn("Сканворд", sent[-1][-1]["content"])
        self.assertEqual(len(jokes.items), 2)

    def test_settings_of_previous_version(self):
        f = Path(tempfile.mkdtemp()) / "settings.json"
        f.write_text(json.dumps({"lang": "en", "autosearch": True, "camera": {"on": True}, "model_en": "x",
                                 "peek_exclude": ["game.exe"]}), encoding="utf-8")
        old = engine.PEEK_EXCLUDE
        try:
            with patch.object(engine, "SETTINGS_FILE", f):
                engine.load_settings()
                self.assertEqual(engine.PEEK_EXCLUDE, ["game.exe"])
                engine.save_settings()
            self.assertNotIn("lang", engine.get_settings())
        finally:
            engine.PEEK_EXCLUDE = old


if __name__ == "__main__":
    unittest.main()
