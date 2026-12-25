"""Первый раз — обычное устройство, повтор без ответа — устройство приветствия."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine


class LoudTests(unittest.TestCase):
    def setUp(self):
        self.saved = engine.HISTORY_FILE, engine.LEARN, engine.DEV_MAIN, engine.DEV_GREET
        engine.HISTORY_FILE, engine.LEARN = Path(tempfile.mkdtemp()) / "h.jsonl", False
        engine.DEV_MAIN, engine.DEV_GREET = "Наушники", "Колонки"
        while not engine.speech_q.empty():
            engine.speech_q.get_nowait()

    def tearDown(self):
        engine.HISTORY_FILE, engine.LEARN, engine.DEV_MAIN, engine.DEV_GREET = self.saved
        while not engine.speech_q.empty():
            engine.speech_q.get_nowait()

    def devices(self, gen):
        chat = lambda **kw: iter([{"message": {"content": "Эй, ты тут? Как дела?"}}])
        with patch.object(engine.ollama, "chat", chat):
            list(gen)
        out = []
        while not engine.speech_q.empty():
            out.append(engine.speech_q.get_nowait()[1])
        return set(out)

    def test_escalation_goes_to_greeting_device(self):
        b = engine.Bina()
        self.assertEqual(self.devices(b.initiate({"kind": "lonely", "hours": 4})), {"Наушники"})
        self.assertEqual(self.devices(b.initiate({"kind": "lonely", "followup": True})), {"Колонки"})
        self.assertEqual(self.devices(b.handle("да тут я")), {"Наушники"})  # ответил — снова обычное
        self.assertEqual(self.devices(b.initiate({"kind": "back", "away_min": 30})), {"Наушники"})


if __name__ == "__main__":
    unittest.main()
