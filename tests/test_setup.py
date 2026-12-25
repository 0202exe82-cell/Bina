"""Совет по модели для этого компьютера и первый запуск без модели."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import hardware


class RecommendTests(unittest.TestCase):
    def test_choices(self):
        self.assertEqual(hardware.recommend(ram=32, vram=8)["model"], "qwen3:8b")
        self.assertEqual(hardware.recommend(ram=16, vram=0)["model"], "qwen3:4b")  # ноутбук без видеокарты
        self.assertEqual(hardware.recommend(ram=8, vram=0)["model"], "qwen3:1.7b")
        self.assertEqual(hardware.recommend(ram=8, vram=6)["model"], "qwen3:4b")
        r = hardware.recommend(ram=16, vram=0)
        self.assertEqual((r["size_gb"], r["ram"], r["vram"]), (2.5, 16, 0))


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.saved = dict(engine.MODELS), engine.SETTINGS_FILE
        engine.SETTINGS_FILE = Path(tempfile.mkdtemp()) / "s.json"

    def tearDown(self):
        engine.MODELS.clear()
        engine.MODELS.update(self.saved[0])
        engine.SETTINGS_FILE = self.saved[1]

    def test_status(self):
        with patch.object(engine, "installed_models", lambda: ["qwen3:8b"]):
            self.assertEqual(engine.setup_status(), {"state": "ok"})
        with patch.object(engine, "installed_models", lambda: []), \
             patch.object(engine.ollama, "list", side_effect=ConnectionError("нет")):
            self.assertEqual(engine.setup_status(), {"state": "no_ollama"})
        with patch.object(engine, "installed_models", lambda: []), \
             patch.object(engine.ollama, "list", lambda: {"models": []}), \
             patch.object(hardware, "ram_gb", lambda: 16.0), patch.object(hardware, "vram_gb", lambda: 0.0):
            st = engine.setup_status()
        self.assertEqual((st["state"], st["model"]), ("no_model", "qwen3:4b"))

    def test_pull_sets_model(self):
        stream = [{"status": "pulling manifest"}, {"status": "downloading", "total": 100, "completed": 50},
                  {"status": "downloading", "total": 100, "completed": 100}, {"status": "success"}]
        chunks = stream
        with patch.object(engine.ollama, "pull", create=True, new=lambda name, stream=True: iter(chunks)), \
             patch.object(engine, "installed_models", lambda: ["qwen3:4b"]), \
             patch.object(engine, "warm_model", lambda *a: None):
            events = list(engine.pull_model("qwen3:4b"))
        self.assertEqual(events[-1], {"t": "done", "model": "qwen3:4b"})
        self.assertIn({"t": "progress", "status": "downloading", "pct": 50}, events)
        self.assertEqual(engine.MODELS, {"ru": "qwen3:4b", "coder": "qwen3:4b"})
        self.assertEqual(json.loads(engine.SETTINGS_FILE.read_text(encoding="utf-8"))["model_ru"], "qwen3:4b")
        self.assertEqual(list(engine.pull_model("rm -rf /; x")), [{"t": "error", "v": "некорректное имя модели"}])


if __name__ == "__main__":
    unittest.main()
