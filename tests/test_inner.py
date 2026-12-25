import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import inner  # noqa: E402

DAY = 86400


class InnerTest(unittest.TestCase):
    def setUp(self):
        self.t = [1_800_000_000.0]
        self.path = Path(tempfile.mkdtemp()) / "inner.json"
        self.inn = inner.Inner(self.path, clock=lambda: self.t[0])

    def answer(self, **kw):
        base = {"projects": [], "goals_done": [], "new_goals": [], "interests": [], "opinions": []}
        base.update(kw)
        return json.dumps(base, ensure_ascii=False)

    def test_projects_merge_and_log(self):
        self.inn.digest("…", lambda s, p: self.answer(projects=[
            {"name": "Плата ЦАП", "done": "развели питание", "next": "трассировка USB", "status": "active"}]))
        self.t[0] += DAY
        self.inn.digest("…", lambda s, p: self.answer(projects=[
            {"name": "плата ЦАП", "done": "закончили трассировку USB", "next": "заказать платы", "status": "active"}]))
        ps = self.inn.projects()
        self.assertEqual(len(ps), 1)
        self.assertEqual([e["text"] for e in ps[0]["log"]], ["развели питание", "закончили трассировку USB"])
        self.assertEqual(ps[0]["next"], "заказать платы")
        pr = self.inn.prompt()
        self.assertIn("Плата ЦАП", pr)
        self.assertIn("заказать платы", pr)
        # сохраняется между запусками
        again = inner.Inner(self.path, clock=lambda: self.t[0])
        self.assertEqual(again.projects()[0]["name"], "Плата ЦАП")

    def test_stale_project_paused_and_done_hidden(self):
        self.inn.apply({"projects": [{"name": "Метеостанция", "done": "выбрали датчик", "next": "", "status": "active"}]})
        self.t[0] += (inner.PROJECT_STALE_DAYS + 1) * DAY
        self.assertEqual(self.inn.projects()[0]["status"], "paused")
        self.assertIn("отложен", self.inn.prompt())
        self.assertEqual(self.inn.set_status(1, "done"), "Метеостанция")
        self.assertNotIn("Метеостанция", self.inn.prompt())
        self.assertIn("готов", self.inn.listing("projects"))

    def test_goals_open_close_expire(self):
        self.inn.apply({"new_goals": ["узнать, заработал ли ЦАП"]})
        self.inn.apply({"new_goals": ["Узнать, заработал ли ЦАП"]})          # дубль не добавляется
        self.assertEqual(len(self.inn.goals()), 1)
        self.assertIn("заработал ли ЦАП", self.inn.notes_for_model())
        ch = self.inn.apply({"goals_done": [1], "new_goals": ["уговорить его отдохнуть в выходные"]})
        self.assertEqual(ch["goals_done"], ["узнать, заработал ли ЦАП"])
        self.assertEqual([g["text"] for g in self.inn.goals()], ["уговорить его отдохнуть в выходные"])
        self.t[0] += (inner.GOAL_TTL_DAYS + 1) * DAY
        self.assertEqual(self.inn.goals(), [])

    def test_interests_and_opinions(self):
        for i in range(7):
            self.inn.apply({"interests": [{"topic": f"тема номер {i}", "why": ""}]})
        self.assertEqual(len(self.inn.d["interests"]), inner.MAX_INTERESTS)
        self.assertEqual(self.inn.d["interests"][-1]["topic"], "тема номер 6")
        self.inn.apply({"opinions": [{"about": "Blender и Компас", "opinion": "Для органики Blender удобнее."}]})
        self.inn.apply({"opinions": [{"about": "Blender и Компас", "opinion": "Пожалуй, Компас точнее для деталей."}]})
        self.assertEqual(len(self.inn.d["opinions"]), 1)                    # передумала — заменилось
        self.assertIn("Компас точнее", self.inn.prompt())
        self.assertEqual(self.inn.remove("opinions", 1), "Пожалуй, Компас точнее для деталей.")
        self.assertIn("ни о чём", self.inn.listing("opinions"))

    def test_bad_answers(self):
        self.assertIsNone(self.inn.digest("…", lambda s, p: "не json"))
        self.assertIsNone(self.inn.digest("…", lambda s, p: 1 / 0))
        res = inner.parse('ответ: {"projects": [{"name": "x"}, "строка", {"name": "Принтер", "status": "что-то"}], '
                          '"goals_done": ["2", "ab"], "new_goals": ["коротко", "узнать, как прошёл экзамен"], '
                          '"opinions": [{"about": "чай", "opinion": "чёрный лучше зелёного"}]}')
        self.assertEqual([p["name"] for p in res["projects"]], ["Принтер"])
        self.assertEqual(res["projects"][0]["status"], "active")
        self.assertEqual(res["goals_done"], [2])
        self.assertEqual(res["new_goals"], [])          # «коротко» слишком короткая, а берётся только первая
        self.assertEqual(len(res["opinions"]), 1)
        self.assertEqual(self.inn.prompt(), "")


if __name__ == "__main__":
    unittest.main()
