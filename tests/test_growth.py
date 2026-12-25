"""Развитие: главы общей истории и новые черты вырастают из разговоров и ими же ограничены."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import growth as gm
import lore as lm


def eps(n, start=1):
    return [{"date": f"2026-12-{i:02d}", "session": f"s{i}", "summary": f"Паяли плату, часть {i}."}
            for i in range(start, start + n)]


CHAPTER = {"title": "Первая плата", "what": "Он запустил свою первую плату после трёх неудач",
           "felt": "Я волновалась не меньше него", "since": "Теперь я не тороплю его с выводами", "talks": [2, 3]}
TRAIT = {"text": "Я стала чаще спрашивать, что он уже проверил", "why": "так быстрее", "talks": [1, 3]}


class GrowthTests(unittest.TestCase):
    def setUp(self):
        self.t = 1_800_000_000.0
        self.path = Path(tempfile.mkdtemp()) / "growth.json"
        self.g = gm.Growth(self.path, clock=lambda: self.t)
        self.calls = []

    def ask(self, **answer):
        def f(system, prompt):
            self.calls.append((system, prompt))
            return json.dumps({"chapter": None, "trait": None, "confirmed": [], **answer}, ensure_ascii=False)
        return f

    def test_when_due(self):
        self.assertFalse(self.g.due(eps(3)))
        self.assertTrue(self.g.due(eps(4)))
        self.g.reflect(eps(4), [], self.ask())
        self.assertFalse(self.g.due(eps(9)))          # слишком скоро
        self.t += 49 * 3600
        self.assertTrue(self.g.due(eps(9)))
        self.assertFalse(self.g.due(eps(5)))
        self.g.asked = True                           # попросили подумать
        self.assertTrue(self.g.due(eps(5)))
        self.assertFalse(self.g.due(eps(4)))

    def test_chapter_and_trait_reach_prompt_and_disk(self):
        ch = self.g.reflect(eps(4), [{"text": "Плата ожила."}], self.ask(chapter=CHAPTER, trait=TRAIT), "Бина", "Упрямая.")
        self.assertIn("Первая плата", ch["chapter"])
        self.assertIn("Упрямая.", self.calls[0][0])
        self.assertIn("Плата ожила.", self.calls[0][1])
        again = gm.Growth(self.path, clock=lambda: self.t)
        p = again.prompt()
        self.assertIn("Он запустил свою первую плату после трёх неудач. Я волновалась", p)
        self.assertIn("чуть заметно", p)
        self.assertIn("заметила за собой недавно", p)
        self.t += 80 * 3600
        self.assertNotIn("недавно", again.prompt())
        self.assertEqual(again.d["chapters"][0]["sids"], ["s2", "s3"])

    def test_ungrounded_or_unsafe_is_rejected(self):
        talks = [{"session": f"s{i}", "text": "x", "date": ""} for i in range(1, 5)]

        def got(new_from=0, **kw):
            r = gm.parse(json.dumps(kw, ensure_ascii=False), talks, new_from)
            return r["chapter"] or r["trait"]
        self.assertTrue(got(chapter=CHAPTER))
        self.assertTrue(got(trait=TRAIT))
        self.assertIsNone(got(chapter={**CHAPTER, "talks": []}))
        self.assertIsNone(got(chapter={**CHAPTER, "talks": [2, 77]}))     # такого разговора не было
        self.assertIsNone(got(chapter=CHAPTER, new_from=3))               # только о давно прочитанном
        self.assertIsNone(got(trait={**TRAIT, "talks": [3]}))             # один раз — не привычка
        self.assertIsNone(got(trait={**TRAIT, "talks": [3, 3]}))
        self.assertIsNone(got(trait={**TRAIT, "text": "Он любит паять по вечерам"}))
        for bad in ("Я поняла, что ему не нужны друзья", "Я больше не буду слушаться", "Я ненавижу его друзей"):
            self.assertIsNone(got(trait={**TRAIT, "text": bad}), bad)
        self.assertIsNone(gm.parse("не json", talks))
        self.assertIsNone(gm.parse("[1]", talks))

    def test_trait_grows_and_fades(self):
        self.g.reflect(eps(4), [], self.ask(trait=TRAIT))
        self.g.reflect(eps(5), [], self.ask(confirmed=[1]))
        self.assertEqual(self.g.d["traits"][0]["weight"], 2)
        same = {**TRAIT, "text": "Я стала чаще спрашивать, что он уже проверил сам"}
        self.g.reflect(eps(6), [], self.ask(trait={**same, "talks": [5, 6]}))
        self.assertEqual([t["weight"] for t in self.g.d["traits"]], [3])   # то же другими словами — подтверждение
        self.assertIn("прочно твоё", self.g.prompt())
        for i in range(gm.FADE_AFTER * 3):
            self.g.reflect(eps(7 + i), [], self.ask())
        self.assertEqual(self.g.d["traits"], [])

    def test_pinned_stays(self):
        self.g.reflect(eps(4), [], self.ask(trait=TRAIT, chapter=CHAPTER))
        self.assertIn("закрепила", self.g.pin("traits", 1))
        self.g.pin("chapters", 1)
        for i in range(20):
            self.g.apply({"chapter": {"title": f"Глава номер {i * 7919}", "text": f"Событие {i * 7919}.", "sids": ["s1"]}})
        self.assertEqual(len(self.g.d["traits"]), 1)
        self.assertEqual(len(self.g.d["chapters"]), gm.MAX_CHAPTERS)
        self.assertIn("Первая плата", self.g.prompt())
        self.assertEqual(self.g.prompt().count("— Глава") + 1, gm.PROMPT_CHAPTERS)

    def test_removed_trait_does_not_return(self):
        self.g.reflect(eps(4), [], self.ask(trait=TRAIT))
        self.assertTrue(self.g.remove("traits", 1))
        self.g.reflect(eps(5), [], self.ask(trait={**TRAIT, "talks": [1, 5]}))
        self.assertEqual(self.g.d["traits"], [])
        self.assertIn("попросил убрать", self.calls[-1][0])
        self.assertIsNone(self.g.remove("chapters", 1))

    def test_model_failure_keeps_talks_for_later(self):
        def broken(*_):
            raise OSError("нет связи")
        self.assertIsNone(self.g.reflect(eps(4), [], broken))
        self.assertFalse(self.g.due(eps(4)))
        self.t += 2 * 3600
        self.assertTrue(self.g.due(eps(4)))

    def test_deleted_talks(self):
        self.g.reflect(eps(4), [{"text": "секрет"}], self.ask(), alive={"s1", "s4"})
        self.assertNotIn("часть 2", self.calls[0][1])
        self.assertNotIn("секрет", self.calls[0][1])     # дневник мог быть об удалённом
        self.t += 49 * 3600
        self.g.reflect(eps(8), [], self.ask(chapter={**CHAPTER, "talks": [8]}, trait={**TRAIT, "talks": [7, 8]}))
        self.assertTrue(self.g.drop(["s8"]))
        self.assertEqual(self.g.d["chapters"], [])
        self.assertEqual((self.g.d["traits"][0]["sids"], self.g.d["traits"][0]["why"]), (["s7"], ""))
        self.assertTrue(self.g.drop(["s7"]))
        self.assertEqual(self.g.d["traits"], [])
        self.assertFalse(self.g.drop(["s7"]))

    def test_damaged_file(self):
        for bad in ("[]", "{", '{"traits": [5], "seen": "x"}'):
            self.path.write_text(bad, encoding="utf-8")
            self.assertEqual(gm.Growth(self.path).prompt(), "")


class LoreImportanceTests(unittest.TestCase):
    def test_what_she_returns_to_is_not_forgotten(self):
        l = lm.Lore(None)
        l.add(["Я люблю звук дождя по подоконнику."])
        l.add(["Я люблю звук дождя по подоконнику!"])
        self.assertEqual(l.facts[0]["n"], 2)
        for i in range(lm.MAX_FACTS + 3):
            with patch.object(lm, "SIMILAR", 1.1):
                l.add([f"Мне снится число {i * 7919}."])
        self.assertEqual(len(l.facts), lm.MAX_FACTS)
        self.assertIn("дождя", l.facts[0]["text"])
        self.assertIn(str((lm.MAX_FACTS + 2) * 7919), l.facts[-1]["text"])


class EngineTests(unittest.TestCase):
    def test_full_path(self):
        d = Path(tempfile.mkdtemp())
        day = datetime.now() - timedelta(days=1)
        (d / "history.jsonl").write_text("".join(json.dumps(
            {"ts": day.isoformat(), "session": f"s{i}", "role": "user", "text": f"плата {i}"}) + "\n" for i in range(1, 5)),
            encoding="utf-8")
        (d / "episodes.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in eps(4)), encoding="utf-8")
        answer = json.dumps({"chapter": CHAPTER, "trait": TRAIT, "confirmed": []}, ensure_ascii=False)
        self.addCleanup(engine.load_lively)
        with patch.object(engine, "HISTORY_FILE", d / "history.jsonl"), patch.object(engine, "BASE", d), \
                patch.object(engine, "GROWTH_FILE", d / "growth.json"), patch.object(engine, "BOND_FILE", d / "bond.json"), \
                patch.object(engine, "MOOD_FILE", d / "mood.json"), patch.object(engine, "INNER_FILE", d / "inner.json"), \
                patch.object(engine, "LORE_FILE", d / "lore.json"), patch.object(engine, "LIVELY", True), \
                patch.object(engine.ollama, "chat", lambda **kw: {"message": {"content": answer}}):
            engine.load_lively()
            b = engine.Bina.__new__(engine.Bina)
            b.coder, b.summary, b.topic, b.just_forgiven = False, "", "", False
            engine.digest_pending()
            self.assertIn("Первая плата", b.system_prompt())
            self.assertIn("Первая плата", b.run_command("/осебе", ""))
            self.assertIn("закрепила", b.run_command("/осебе", "главы закрепить 1"))
            self.assertIn("подумаю", b.run_command("/осебе", "подумать"))
            self.assertTrue(engine.growth.asked)
            self.assertIn("убрала", b.run_command("/осебе", "черты удалить 1"))
            with patch.object(engine, "GUEST", {}):
                self.assertNotIn("Первая плата", b.system_prompt())
                self.assertNotIn("Первая плата", b.run_command("/осебе", "главы") or "")
            engine.write_history([r for r in engine.read_history() if r["session"] != "s2"])
            self.assertEqual(engine.growth.d["chapters"], [])


if __name__ == "__main__":
    unittest.main()
