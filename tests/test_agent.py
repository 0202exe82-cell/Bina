"""Дела по шагам: выбор шага, границы доступа, согласие, журнал и отмена."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import agent as am
import agent_io as io_
import engine
import smart_search
import vision


def step(name, /, note="", **args):
    return json.dumps({"step": name, "args": args, "note": note}, ensure_ascii=False)


def link(target, at):
    """Ссылка на папку. В Windows символьные ссылки требуют прав, а соединения (junction) доступны всем."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(at))
    else:
        os.symlink(target, at)


def done(text="Готово."):
    return json.dumps({"step": "done", "answer": text}, ensure_ascii=False)


SNAP = {"procs": [{"pid": 10, "name": "chrome", "mem": 3 * 2**30, "cpu": 20, "win": "Ютуб"},
                  {"pid": 11, "name": "chrome", "mem": 2**30, "cpu": 5, "win": ""},
                  {"pid": 12, "name": "explorer", "mem": 2**27, "cpu": 0, "win": "Проводник"},
                  {"pid": 13, "name": "helper", "mem": 2**27, "cpu": 0, "win": ""}],
        "total": 16 * 2**30, "free": 2**30, "busy": 12, "up": 50, "disks": [("C:", 5 * 2**30, 500 * 2**30)]}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp()))
        # временная папка Windows лежит в AppData, а туда Бине нельзя: на время теста AppData в другом месте
        env = patch.dict(os.environ, {n: str(self.tmp / "AppData") for n in ("APPDATA", "LOCALAPPDATA")})
        env.start()
        self.addCleanup(env.stop)
        self.down, self.docs, self.own, self.out = (self.tmp / n for n in ("Downloads", "Documents", "Downloads/Bina", "out"))
        for d in (self.down, self.docs, self.own):
            d.mkdir(parents=True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.binned = {}
        self.journal = io_.Journal(self.tmp / "agent.jsonl", self.trash, self.untrash)
        self.places = lambda: io_.Places([self.down, self.docs], own=(self.own,), out=self.out)
        self.seen, self.closed, self.snap = [], [], json.loads(json.dumps(SNAP))
        self.agent = am.Agent(self.places, self.ask, self.journal, self.save, xlsx=vision.build_xlsx,
                              web=lambda q, n: ([("Плата", "https://a.ru/1", "кратко"), ("Ещё", "https://b.ru/2", "x")],
                                                [("https://a.ru/1", "GPIO21 это SDA")]),
                              page=lambda u, about, n: "Подробно про " + u, snapshot=lambda: self.snap,
                              trash=self.trash, close=self.close)
        self.answers = []

    def trash(self, p):
        self.binned[str(p)] = self.bin / str(len(self.binned))
        os.rename(p, self.binned[str(p)])

    def untrash(self, p):
        os.rename(self.binned.pop(str(p)), p)

    def close(self, pid):
        self.closed.append(pid)
        self.snap["procs"] = [p for p in self.snap["procs"] if p["pid"] != pid]

    def save(self, name, suffix, data):
        self.out.mkdir(exist_ok=True)
        p = io_.free_name(self.out / (vision.safe_name(name) + suffix))
        p.write_bytes(data)
        return p

    def ask(self, system, prompt):
        self.seen.append(prompt)
        self.assertLess(len(system) + len(prompt), 12600)
        a = self.answers.pop(0)
        return a() if callable(a) else a

    def go(self, *answers, text="просьба", fn=None, task=None):
        self.answers = list(answers)
        task = task or am.Task(text)
        self.lines = list((fn or self.agent.run)(task))
        return task

    def put(self, *names):
        for n in names:
            (self.down / n).write_text("содержимое " + n, encoding="utf-8")


class RouteTests(unittest.TestCase):
    def test_requests(self):
        for t in ("Разбери загрузки по папкам", "Бина, можешь разложить файлы на рабочем столе?", "почему тормозит?",
                  "Почему комп так тормозит", "что грузит процессор?", "что закрыть, чтобы не тормозило?", "какие программы можно закрыть чтобы работало быстрее", "мой ноут сильно лагает",
                  "Найди в моих PDF распиновку ESP32 и сделай таблицу", "исследуй тему солнечных панелей",
                  "найди самые большие файлы", "собери информацию про LoRa и сохрани в файл", "сохрани это в файл",
                  "удали старые установщики из загрузок", "закрой программу Steam", "проверь нагрузку на пк",
                  "сравни ESP32 и STM32 и сделай файл excel"):
            self.assertTrue(am.wants(t), t)

    def test_not_requests(self):
        for t in ("Привет, как дела?", "как удалить файл в линуксе?", "почему тормозит поезд перед станцией?", "найди песню",
                  "что такое pdf?", "напиши скрипт, который переместит файлы", "расскажи про папки в Windows", "закрой хром",
                  "я сегодня разобрал шкаф", "сравни ESP32 и STM32", "мне надо удалить файлы, но лень", "/память",
                  "сделай таблицу умножения", "почему ты тормозишь?", "у меня в игре всё хорошо"):
            self.assertFalse(am.wants(t), t)
        self.assertTrue(am.wants("закрой хром", ("chrome",)))
        self.assertFalse(am.wants("закрой тему", ("chrome",)))

    def test_yes_no(self):
        for t in ("да", "Да, давай", "делай", "ок."):
            self.assertTrue(am.YES.match(t), t)
        for t in ("да, но без pdf", "давай лучше завтра", "нет", "даже не знаю", "да нет"):
            self.assertFalse(am.YES.match(t), t)
        self.assertTrue(am.NO.match("нет, не надо"))
        self.assertTrue(am.AMEND.match("да, но без pdf"))
        self.assertTrue(am.UNDO.match("верни всё как было"))
        self.assertTrue(am.JOURNAL.match("что ты сделала с файлами?"))


class PlacesTests(Base):
    def test_boundaries(self):
        pl = self.places()
        self.put("a.pdf", "мои пароли.txt")
        self.assertEqual(pl.show(pl.find("загрузки/a.pdf")), "Загрузки/a.pdf")
        self.assertEqual(pl.find("Downloads"), self.down)
        for bad in ("Загрузки/../../etc", "/etc/passwd", "Загрузки/Bina/history.jsonl", "Музыка/x", "", str(self.tmp)):
            with self.assertRaises(io_.AgentError, msg=bad):
                pl.find(bad)
        with self.assertRaises(io_.AgentError):
            pl.file("Загрузки/мои пароли.txt")

    def test_appdata_is_closed(self):
        (self.tmp / "AppData").mkdir()
        with self.assertRaisesRegex(io_.AgentError, "системные"):
            io_.Places([self.tmp]).find(str(self.tmp / "AppData/x.txt"))

    def test_symlink_does_not_escape(self):
        (self.tmp / "outside").mkdir()
        (self.tmp / "outside/hosts").write_text("1")
        link(self.tmp / "outside", self.down / "link")
        with self.assertRaises(io_.AgentError):
            self.places().find("Загрузки/link/hosts")
        self.assertFalse([p for p, _ in self.places().walk() if "link" in str(p)])


class LoopTests(Base):
    def test_reads_and_saves_table_with_sources(self):
        (self.docs / "esp.txt").write_text("Распиновка ESP32: SDA это GPIO21, SCL это GPIO22", encoding="utf-8")
        t = self.go(step("search", query="распиновка ESP32"),
                    step("save_table", name="Распиновка", columns=["Линия", "Вывод"], rows=[["SDA", "GPIO21"], ["SCL", "GPIO99"]]),
                    done("Сделала таблицу."))
        self.assertEqual(t.answer, "Сделала таблицу.")
        self.assertIn("GPIO22", self.seen[1])
        self.assertIn("gpio99", self.lines[1])
        self.assertNotIn("gpio21", self.lines[1])
        from openpyxl import load_workbook
        wb = load_workbook(self.out / "Распиновка.xlsx")
        self.assertEqual(wb.worksheets[0]["B2"].value, "GPIO21")
        self.assertIn("esp.txt", wb["Источники"]["A1"].value)

    def test_formula_in_cell_stays_text(self):
        self.go(step("save_table", name="т", rows=[["=1+1"]]), done())
        from openpyxl import load_workbook
        self.assertEqual(load_workbook(self.out / "т.xlsx").worksheets[0]["A1"].data_type, "s")

    def test_research(self):
        self.go(step("web", query="плата " * 60), step("page", n=2), step("page", n=9),
                step("save_text", name="Вывод", text="Главное."), step("save_text", name="Вывод", text="Второй."), done())
        text = (self.out / "Вывод.txt").read_text(encoding="utf-8-sig")
        self.assertIn("1. https://a.ru/1\n2. https://b.ru/2", text)
        self.assertTrue((self.out / "Вывод (2).txt").exists())
        self.assertIn("не вышло", self.lines[2].lower())

    def test_bad_answers_stop(self):
        t = self.go("ерунда", '{"step":"format_disk"}', '{"step":"done"}')
        self.assertIn("запуталась", t.answer)
        self.assertEqual(self.lines, [])

    def test_repeat_and_limit(self):
        n = iter(range(99))
        t = self.go(*[lambda: step("find", name=f"x{next(n)}")] * 12)
        self.assertIn("Шаги кончились", t.answer)
        self.assertIn("Шагов больше нет", self.seen[-1])
        t = self.go(step("pc"), step("pc"), done("Всё."))
        self.assertIn("этот шаг уже был", self.seen[-1])
        self.assertEqual(t.answer, "Всё.")

    def test_long_file_fits_and_has_parts(self):
        (self.docs / "big.txt").write_text("\n".join(f"строка {i} про насос" for i in range(4000)), encoding="utf-8")
        self.go(step("read", file="Документы/big.txt"), step("read", file="Документы/big.txt", part=2), done())
        self.assertIn("часть 2 из", self.lines[1])

    def test_stop(self):
        t = am.Task("x")

        def slow():
            self.assertTrue(self.agent.stop())
            import time
            time.sleep(1)
            return done("Не должна дойти")
        self.go(slow, task=t)
        self.assertIn("Остановилась", t.answer)
        self.assertFalse(self.agent.stop())


class ChangeTests(Base):
    def test_sort_needs_yes_and_undo_restores(self):
        self.put("a.pdf", "b.jpg", "c.jpg", "качается.crdownload", ".скрыт", "пароли.txt")
        (self.down / "Картинки").mkdir()
        (self.down / "Картинки/b.jpg").write_text("старая")
        t = self.go(step("sort", folder="Загрузки"))
        self.assertEqual(len(t.plan), 3)
        self.assertTrue((self.down / "a.pdf").exists())
        text = self.agent.plan_text(t)
        self.assertIn("b.jpg → b (2).jpg", text)
        self.go(done("Разложила."), fn=self.agent.execute, task=t)
        self.assertTrue((self.down / "Документы/a.pdf").exists())
        self.assertEqual((self.down / "Картинки/b.jpg").read_text(), "старая")
        self.assertTrue((self.down / "качается.crdownload").exists() and (self.down / "пароли.txt").exists())
        self.assertIn("переместила: Загрузки/Документы/a.pdf", self.journal.listing(self.places().show))
        self.assertIn("файлов: 3", self.journal.undo())
        self.assertTrue((self.down / "a.pdf").exists() and (self.down / "b.jpg").exists())
        self.assertFalse((self.down / "Документы").exists())
        self.assertTrue((self.down / "Картинки").exists())
        self.assertIn("(отменено)", self.journal.listing(self.places().show))
        self.assertIn("уже отменено", self.journal.undo(1))

    def test_amend(self):
        self.put("a.pdf", "b.jpg")
        t = self.go(step("sort", folder="Загрузки"))
        self.agent.amend(t, "да, но без pdf")
        self.go(step("sort", folder="Загрузки", skip=["pdf"]), task=t)
        self.assertEqual([o["src"].name for o in t.plan], ["b.jpg"])
        self.assertIn("без pdf", self.seen[-1])

    def test_changed_file_is_left_alone(self):
        self.put("a.exe", "b.exe")
        t = self.go(step("trash", files=["Загрузки/a.exe", "Загрузки/b.exe"]))
        self.assertIn("Загрузки/b.exe", self.agent.plan_text(t))
        (self.down / "a.exe").write_text("новое содержимое подлиннее прежнего", encoding="utf-8")
        self.go(done(), fn=self.agent.execute, task=t)
        self.assertTrue((self.down / "a.exe").exists())
        self.assertFalse((self.down / "b.exe").exists())
        self.assertIn("изменился", self.lines[0])
        self.journal.undo()
        self.assertTrue((self.down / "b.exe").exists())

    def test_folder_swapped_for_link(self):
        (self.down / "x").mkdir()
        (self.down / "x/a.txt").write_text("1")
        t = self.go(step("trash", files=["Загрузки/x/a.txt"]))
        outside = self.tmp / "outside"
        os.rename(self.down / "x", outside)
        link(outside, self.down / "x")
        self.go(done(), fn=self.agent.execute, task=t)
        self.assertTrue((outside / "a.txt").exists())

    def test_move_and_rename(self):
        self.put("a.pdf")
        t = self.go(step("move", files=["Загрузки/a.pdf"], to="Документы/Учёба/"))
        self.go(done(), fn=self.agent.execute, task=t)
        self.assertTrue((self.docs / "Учёба/a.pdf").exists())
        t = self.go(step("move", files=["Документы/Учёба/a.pdf"], to="отчёт"))
        self.assertEqual(t.plan[0]["dst"].name, "отчёт.pdf")
        t = self.go(step("move", files=["Документы/Учёба/a.pdf"], to="Загрузки/Bina/"), done())
        self.assertEqual(t.plan, [])

    def test_undo_keeps_edited_file(self):
        self.go(step("save_text", name="з", text="текст"), done())
        (self.out / "з.txt").write_text("я дописал сюда многое")
        self.assertIn("изменили", self.journal.undo())
        self.assertTrue((self.out / "з.txt").exists())

    def test_close(self):
        t = self.go(step("pc"), step("close", names=["хром"]))
        self.assertIn("Ютуб", self.agent.plan_text(t))
        self.assertEqual(self.closed, [])
        self.go(done(), fn=self.agent.execute, task=t)
        self.assertEqual(self.closed, [10])
        for name in ("explorer", "helper", "нет такой"):
            self.assertEqual(self.go(step("close", names=[name]), done()).plan, [])

    def test_own_model_is_not_blamed(self):
        r = io_.pc_report({"procs": [{"pid": 5, "name": "llama-server", "mem": 20 * 2**30, "cpu": 1, "win": ""}]})
        self.assertIn("моя языковая модель", r)

    def test_wrong_folder_gets_hint(self):
        self.put("прайс.txt")
        with self.assertRaisesRegex(io_.AgentError, "именем: Загрузки/прайс.txt"):
            self.places().file("Загрузки/Документы/прайс.txt")
        self.go(step("find", name="прайс", folder="Загрузки/Документы"), done())
        self.assertIn("нет такой папки", self.lines[0])

    def test_table_rows_as_dicts(self):
        got = []
        self.agent.xlsx = lambda spec: got.append(spec) or b"x"
        self.go(step("save_table", name="т", columns=["Товар", "Цена"], rows=[{"Цена": 5, "Товар": "а"}, {"Товар": "б"}]), done())
        self.go(step("save_table", name="т", columns=["А"], rows=[{"цена": 7}]), done())
        self.assertEqual(got[0]["tables"][0]["rows"], [["Товар", "Цена"], ["а", "5"], ["б", ""]])
        self.assertEqual(got[1]["tables"][0]["rows"], [["цена"], ["7"]])

    def test_pc_report(self):
        r = io_.pc_report(SNAP)
        self.assertIn("chrome: процессор 25 %, память 4.0 ГБ (можно закрыть)", r)
        self.assertIn("— мало", r)

    def test_recycle_bin_format(self):
        d = self.tmp / "S-1-5"
        d.mkdir()
        orig = self.down / "старый файл.exe"
        name = str(orig) + "\0"
        for i, when in enumerate((5, 9)):
            (d / f"$IAB{i}.exe").write_bytes((2).to_bytes(8, "little") + bytes(8) + when.to_bytes(8, "little")
                                             + len(name).to_bytes(4, "little") + name.encode("utf-16-le"))
            (d / f"$RAB{i}.exe").write_text(f"версия {i}")
        io_.from_trash(orig, [d])
        self.assertEqual(orig.read_text(), "версия 1")
        with self.assertRaises(io_.AgentError):
            io_.from_trash(orig, [d])


class EngineTests(Base):
    def setUp(self):
        super().setUp()
        for p in (patch.object(engine, "AGENT", self.agent), patch.object(engine, "say", lambda *a, **k: None),
                  patch.object(engine, "log", lambda *a: None), patch.object(engine, "GUEST", None),
                  patch.object(engine, "agent_places", self.places)):
            p.start()
            self.addCleanup(p.stop)
        self.b = engine.Bina()

    def say(self, text, *answers):
        self.answers = list(answers)
        return list(self.b.handle(text))

    def test_plan_then_yes_then_undo_by_words(self):
        self.put("a.pdf")
        ev = self.say("Разбери загрузки по папкам", step("sort", folder="Загрузки"))
        self.assertEqual(ev[-1]["kind"], "confirm")
        self.assertEqual([e["v"] for e in ev if e["t"] == "agent"], [True, False])
        ev = self.say("да", done("Разложила."))
        self.assertEqual(ev[-1], {"t": "token", "v": "Разложила."})
        self.assertTrue((self.down / "Документы/a.pdf").exists())
        self.say("верни всё как было")
        self.assertTrue((self.down / "a.pdf").exists())

    def test_no_and_other_message_cancel(self):
        self.put("a.pdf")
        self.say("Разбери загрузки по папкам", step("sort", folder="Загрузки"))
        self.assertIn("ничего не трогаю", self.say("нет")[-1]["v"])
        self.say("Разбери загрузки по папкам", step("sort", folder="Загрузки"))
        self.assertIn("отменён", self.say("/журнал")[0]["v"])
        self.assertIsNone(self.b.task)
        self.assertTrue((self.down / "a.pdf").exists())

    def test_false_claim_is_corrected(self):
        ev = self.say("/задача сохрани рецепт", done("Сохранила рецепт в файл."))
        self.assertIn("ничего не создавала", ev[-1]["v"])

    def test_guest(self):
        self.put("a.pdf")
        self.say("Разбери загрузки по папкам", step("sort", folder="Загрузки"))
        with patch.object(engine, "GUEST", {}):
            self.b.handle("да")
            self.assertIn("отменён", next(self.b.handle("/журнал"))["v"])
            self.assertIn("гостевом", self.say("/задача разбери загрузки")[-1]["v"])
            self.assertIn("гостевом", self.say("/журнал")[-1]["v"])
        self.assertTrue((self.down / "a.pdf").exists())

    def test_model_failure_is_reported(self):
        def fail():
            raise ConnectionError("нет связи")
        self.assertIn("нет связи", self.say("почему тормозит?", fail)[-1]["v"])

    def test_save_never_overwrites(self):
        with patch.object(engine, "agent_out", lambda: self.out):
            a, b = engine.agent_save("../../отчёт.txt", ".txt", b"1"), engine.agent_save("../../отчёт.txt", ".txt", b"2")
        self.assertEqual((a.parent, a.read_bytes(), b.name != a.name), (self.out, b"1", True))


class UrlTests(unittest.TestCase):
    def test_home_network_is_closed(self):
        for u in ("http://127.0.0.1:47613/api", "http://192.168.1.1/", "http://localhost/", "file:///etc/passwd", "http://[::1]/",
                  "http://router.local/", "http://169.254.169.254/"):
            self.assertFalse(smart_search.public_url(u), u)
        self.assertTrue(smart_search.public_url("https://1.1.1.1/"))
        with patch("socket.getaddrinfo", return_value=[(0, 0, 0, "", ("198.18.0.7", 0))]):
            self.assertTrue(smart_search.public_url("https://site.ru/"))


if __name__ == "__main__":
    unittest.main()
