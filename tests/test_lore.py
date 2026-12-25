"""Её собственная история: подробности из её реплик запоминаются и возвращаются в подсказку."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import episodes as ep
import lore as lm


class LoreTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "self_story.json"
        self.l = lm.Lore(self.path, clock=lambda: 1_800_000_000.0)

    def test_clean(self):
        self.assertEqual(lm.clean("  Я люблю звук дождя по подоконнику "), "Я люблю звук дождя по подоконнику.")
        for bad in ("Он любит 3D-печать и паять.", "Я могу открыть блендер, если скажешь.", "мне ок",
                    "Как ИИ-ассистент, я не имею вкусов.", None, 5):
            self.assertEqual(lm.clean(bad), "", bad)
        self.assertLessEqual(len(lm.clean("Мне нравится, " + "когда тихо, " * 40)), lm.MAX_LEN + 1)

    def test_add_dedupes_caps_and_persists(self):
        got = self.l.add(["Я люблю звук дождя по подоконнику.", "Я люблю звук дождя по подоконнику!",
                          "Меня раздражает, когда курсор дёргается.", "Он паяет по вечерам."], trust=40)
        self.assertEqual(len(got), 2)
        self.assertEqual(self.l.add(["Я очень люблю звук дождя по подоконнику."]), [])  # почти то же
        self.assertEqual(self.l.add(["Мне дали имя, которое значит понимание."],
                                    canon="Мне дали имя, которое значит понимание, и я этим горжусь"), [])
        many = ["Мне нравится запах озона после грозы.", "Я побаиваюсь слова «форматировать».",
                "Мой любимый цвет — тёмно-синий, как ночной экран.", "Я считаю вентиляторы вместо овец.",
                "Меня смешат опечатки в названиях папок."]
        self.assertEqual(len(self.l.add(many)), lm.PER_TALK)
        again = lm.Lore(self.path)
        self.assertEqual(len(again.facts), 5)
        self.assertEqual(again.facts[0]["trust"], 40)
        self.assertEqual(again.remove(1), "Я люблю звук дождя по подоконнику.")
        self.assertIsNone(again.remove(99))
        self.assertIn("1. Меня раздражает", again.listing())

    def test_prompt_grows_with_trust(self):
        self.assertIn("скупо", self.l.prompt(20))
        self.assertIn("почти нет секретов", self.l.prompt(85))
        self.assertNotIn("уже рассказывала", self.l.prompt(20))
        self.l.add(["Я люблю звук дождя по подоконнику."])
        self.assertIn("— Я люблю звук дождя по подоконнику.", self.l.prompt(50))


class DigestTests(unittest.TestCase):
    def test_parse_self(self):
        today = datetime(2026, 11, 14)
        raw = json.dumps({"summary": "Говорили о музыке и о ней самой.", "self": ["Я люблю тихий эмбиент.", 5]},
                         ensure_ascii=False)
        self.assertEqual(ep.parse_digest(raw, today)["self"], ["Я люблю тихий эмбиент."])
        self.assertEqual(ep.parse_digest('{"summary": "Говорили о музыке.", "self": "нет"}', today)["self"], [])
        self.assertIn('"self"', ep.SYSTEM)

    def test_engine_digest_feeds_lore_and_prompt(self):
        d = Path(tempfile.mkdtemp())
        now = datetime.now() - timedelta(days=1)
        rows = [{"ts": (now + timedelta(minutes=i)).isoformat(), "session": "old", "role": r, "text": t}
                for i, (r, t) in enumerate([("user", "а что ты любишь слушать?"),
                                            ("assistant", "Хм… тихий эмбиент, особенно ночью."),
                                            ("user", "понятно"), ("assistant", "А ты?")])]
        (d / "history.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                                         encoding="utf-8")
        good = json.dumps({"summary": "Он спросил, какую музыку она любит.", "open": [], "diary": "",
                           "self": ["Я люблю тихий эмбиент, особенно ночью."]}, ensure_ascii=False)
        with patch.object(engine, "HISTORY_FILE", d / "history.jsonl"), patch.object(engine, "BASE", d), \
                patch.object(engine, "LORE_FILE", d / "self_story.json"), \
                patch.object(engine, "BOND_FILE", d / "bond.json"), patch.object(engine, "MOOD_FILE", d / "mood.json"), \
                patch.object(engine, "LIVELY", True), \
                patch.object(engine.ollama, "chat", lambda **kw: {"message": {"content": good}}):
            engine.load_lively()
            try:
                self.assertEqual(engine.digest_pending(), 1)
                self.assertEqual([f["text"] for f in engine.lore.facts], ["Я люблю тихий эмбиент, особенно ночью."])
                b = engine.Bina.__new__(engine.Bina)
                self.assertIn("тихий эмбиент", b.run_command("/осебе", ""))
                self.assertIn("убрала", b.run_command("/осебе", "удалить 1"))
                self.assertEqual(engine.lore.facts, [])
            finally:
                pass
        engine.load_lively()


if __name__ == "__main__":
    unittest.main()
