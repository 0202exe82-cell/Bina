"""Бина правит свой код: карта, поиск функций, правки «было → стало», проверка, применение, откат."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import _stubs  # noqa: E402,F401
import selfcode  # noqa: E402

ENGINE = '''"""Движок для проверки."""
GREETING = (
    "Привет"
    " и пока"
)


def hello(name):
    """Поздороваться."""
    return "Привет, " + name


class Bina:
    """Сама Бина."""

    def run_command(self, cmd, arg):
        if cmd == "/помощь":
            return "помощь"
        if cmd == "/время":
            return "12:00"
        return None
'''

GOOD_REPLY = '''Добавляю команду /дата.

engine.py
<<<<<<< SEARCH
        if cmd == "/время":
            return "12:00"
=======
        if cmd == "/время":
            return "12:00"
        if cmd == "/дата":
            return "сегодня"
>>>>>>> REPLACE
'''


def make_root() -> Path:
    root = Path(tempfile.mkdtemp(prefix="bina_selfcode_"))
    (root / "engine.py").write_text(ENGINE, encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_x.py").write_text("", encoding="utf-8")
    (root / "util.py").write_text('"""Мелочи."""\n\ndef add(a, b):\n    return a + b\n', encoding="utf-8")
    return root


class Fake:
    """Модель по сценарию: ответы выдаются по очереди, запросы запоминаются."""

    def __init__(self, replies, picks=None):
        self.replies = list(replies)
        self.picks = list(picks or [json.dumps({"files": ["engine.py"], "words": ["время"]}),
                                    json.dumps({"symbols": ["engine.py:Bina.run_command"]})])
        self.prompts = []

    def ask(self, system, prompt):
        self.prompts.append(prompt)
        return self.replies.pop(0)

    def ask_json(self, system, prompt):
        self.prompts.append(prompt)
        return self.picks.pop(0) if self.picks else "{}"


def workshop(fake, tests=None, root=None):
    root = root or make_root()
    calls = []

    def run(folder):
        calls.append(sorted(p.name for p in folder.iterdir()))
        return tests(folder) if tests else {"ok": True, "summary": "Ran 1 test: всё прошло", "fails": [], "tail": ""}
    ws = selfcode.Workshop(fake.ask, fake.ask_json, budget=lambda: 8000, root=root,
                           data=Path(tempfile.mkdtemp(prefix="bina_selfdata_")), tests=run)
    ws.calls = calls
    return ws


class MapTests(unittest.TestCase):
    def setUp(self):
        self.root = make_root()

    def test_map_lists_modules_without_tests(self):
        m = selfcode.code_map(self.root)
        self.assertIn("engine.py", m)
        self.assertIn("Движок для проверки", m)
        self.assertNotIn("test_x", m)

    def test_symbols_include_methods_and_constants(self):
        names = [s["name"] for s in selfcode.symbols(self.root, "engine.py")]
        self.assertEqual(names, ["GREETING", "hello", "Bina", "Bina.run_command"])

    def test_index_marks_hits(self):
        idx = selfcode.file_index(self.root, "engine.py", ["12:00"])
        self.assertIn("* engine.py:Bina.run_command", idx)
        self.assertIn("  engine.py:hello", idx)

    def test_read_symbol(self):
        f = selfcode.read_symbol(self.root, "engine.py:hello", 5000)
        self.assertTrue(f["text"].startswith("def hello"))
        self.assertIsNone(selfcode.read_symbol(self.root, "../etc/passwd", 5000))
        self.assertIsNone(selfcode.read_symbol(self.root, "engine.py:nope", 5000))

    def test_long_symbol_is_cut_around_words(self):
        body = "def big():\n" + "".join(f"    x{i} = {i}\n" for i in range(400)) + "    target = 1\n"
        (self.root / "big.py").write_text(body, encoding="utf-8")
        f = selfcode.read_symbol(self.root, "big.py:big", 800, ["target"])
        self.assertTrue(f["cut"])
        self.assertIn("target = 1", f["text"])
        self.assertLess(len(f["text"]), 1200)


class BlockTests(unittest.TestCase):
    def setUp(self):
        self.root = make_root()

    def test_parse(self):
        b = selfcode.parse_blocks(GOOD_REPLY)
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0]["file"], "engine.py")
        self.assertIn('"/дата"', b[0]["replace"])

    def test_parse_with_fences_and_label(self):
        reply = "Файл: `util.py`\n```python\n<<<<<<< SEARCH\n    return a + b\n=======\n    return b + a\n>>>>>>> REPLACE\n```"
        b = selfcode.parse_blocks(reply)
        self.assertEqual(b[0]["file"], "util.py")

    def test_exact_and_indent_tolerant(self):
        text = "def f():\n    a = 1\n    b = 2\n"
        new, err = selfcode.apply_block(text, "    a = 1\n", "    a = 10\n")
        self.assertIsNone(err)
        self.assertIn("a = 10", new)
        new, err = selfcode.apply_block(text, "a = 1\nb = 2\n", "a = 1\nb = 3\n")   # модель потеряла отступ
        self.assertIsNone(err)
        self.assertIn("    b = 3", new)

    def test_ambiguous_and_missing(self):
        text = "x = 1\nx = 1\n"
        self.assertIn("несколько раз", selfcode.apply_block(text, "x = 1\n", "x = 2\n")[1])
        self.assertIn("не нашла", selfcode.apply_block(text, "y = 1\n", "y = 2\n")[1])

    def test_protected_files(self):
        for rel in ("tests/test_x.py", "selfcode.py", "paths.py", "_claude/update_all.py", "../evil.py",
                    "settings.json", "bts_permissions.json"):
            self.assertIsNotNone(selfcode.editable(self.root, rel), rel)
        self.assertIsNone(selfcode.editable(self.root, "engine.py"))
        self.assertIsNone(selfcode.editable(self.root, "avatar_shell/main.js"))

    def test_build_changes_catches_syntax_errors(self):
        blocks = [{"file": "util.py", "search": "    return a + b\n", "replace": "    return (a + b\n"}]
        _, new, errors = selfcode.build_changes(self.root, blocks)
        self.assertTrue(any("синтаксическая" in e for e in errors))

    def test_new_file(self):
        blocks = [{"file": "extra.py", "search": "", "replace": "X = 1\n"}]
        orig, new, errors = selfcode.build_changes(self.root, blocks)
        self.assertEqual(errors, [])
        self.assertIsNone(orig["extra.py"])
        self.assertEqual(new["extra.py"], "X = 1\n")

    def test_crlf_kept(self):
        p = self.root / "win.py"
        p.write_bytes(b"a = 1\r\nb = 2\r\n")
        selfcode._write(p, selfcode._read(p).replace("b = 2", "b = 3"))
        self.assertEqual(p.read_bytes(), b"a = 1\r\nb = 3\r\n")


class WorkshopTests(unittest.TestCase):
    def test_prepare_apply_undo(self):
        ws = workshop(Fake([GOOD_REPLY]))
        root = ws.root
        res = ws.prepare("добавь команду /дата")
        self.assertTrue(res["ok"], res)
        self.assertIn('+        if cmd == "/дата":', res["diff"])
        self.assertNotIn("/дата", (root / "engine.py").read_text(encoding="utf-8"))   # до «да» файлы не тронуты
        self.assertIn("engine.py", ws.calls[0])          # тесты шли в копии проекта
        self.assertIn("Добавляю команду", res["patch"]["note"])
        out = ws.apply()
        self.assertIn("правка внесена", out)
        self.assertIn('"/дата"', (root / "engine.py").read_text(encoding="utf-8"))
        self.assertIn("добавь команду /дата", ws.history())
        self.assertIn("откатила", ws.undo())
        self.assertEqual((root / "engine.py").read_text(encoding="utf-8"), ENGINE)
        self.assertEqual(ws.undo(), "[нечего откатывать]")

    def test_retry_after_bad_search(self):
        bad = "engine.py\n<<<<<<< SEARCH\n        if cmd == '/нет':\n=======\n        pass\n>>>>>>> REPLACE\n"
        fake = Fake([bad, GOOD_REPLY])
        ws = workshop(fake)
        res = ws.prepare("добавь команду /дата")
        self.assertTrue(res["ok"])
        self.assertIn("Прошлая попытка не подошла", fake.prompts[-1])

    def test_gives_up_after_attempts(self):
        ws = workshop(Fake(["не знаю", "всё ещё не знаю"]))
        res = ws.prepare("сделай что-нибудь")
        self.assertFalse(res["ok"])
        self.assertIsNone(ws.patch)

    def test_failed_tests_block_the_patch(self):
        def failing(folder):
            changed = "/дата" in (folder / "engine.py").read_text(encoding="utf-8")
            return ({"ok": False, "summary": "FAILED", "fails": ["FAIL: test_a"], "tail": "boom"} if changed else
                    {"ok": True, "summary": "ok", "fails": [], "tail": ""})
        ws = workshop(Fake([GOOD_REPLY, GOOD_REPLY]), tests=failing)
        res = ws.prepare("добавь команду /дата")
        self.assertFalse(res["ok"])
        self.assertIn("тесты не прошли", res["text"])

    def test_tests_broken_before_do_not_block(self):
        always = lambda folder: {"ok": False, "summary": "FAILED", "fails": ["FAIL: old"], "tail": ""}  # noqa: E731
        ws = workshop(Fake([GOOD_REPLY]), tests=always)
        res = ws.prepare("добавь команду /дата")
        self.assertTrue(res["ok"])
        self.assertIn("падали и до правки", res["patch"]["tests"]["summary"])

    def test_need_reads_more_code(self):
        need = "Мне нужна функция hello.\nNEED: engine.py:hello"
        reply = ("engine.py\n<<<<<<< SEARCH\n    return \"Привет, \" + name\n=======\n"
                 "    return \"Здравствуй, \" + name\n>>>>>>> REPLACE\n")
        fake = Fake([need, reply])
        ws = workshop(fake)
        res = ws.prepare("поменяй приветствие")
        self.assertTrue(res["ok"], res)
        self.assertIn("def hello", fake.prompts[-1])

    def test_apply_refuses_if_file_changed(self):
        ws = workshop(Fake([GOOD_REPLY]))
        ws.prepare("добавь команду /дата")
        (ws.root / "engine.py").write_text(ENGINE + "\n# правка руками\n", encoding="utf-8")
        self.assertIn("изменился", ws.apply())
        self.assertNotIn("/дата", (ws.root / "engine.py").read_text(encoding="utf-8"))

    def test_protected_edit_is_refused(self):
        bad = "tests/test_x.py\n<<<<<<< SEARCH\n\n=======\nX = 1\n>>>>>>> REPLACE\n"
        ws = workshop(Fake([bad, bad]))
        res = ws.prepare("поправь тесты")
        self.assertFalse(res["ok"])
        self.assertEqual((ws.root / "tests" / "test_x.py").read_text(encoding="utf-8"), "")

    def test_discard(self):
        ws = workshop(Fake([GOOD_REPLY]))
        ws.prepare("добавь команду /дата")
        self.assertIn("отброшена", ws.discard())
        self.assertIn("нет подготовленной", ws.apply())

    def test_explain(self):
        fake = Fake(["Команды разбирает Bina.run_command."])
        ws = workshop(fake)
        self.assertIn("run_command", ws.explain("как ты разбираешь команды"))
        self.assertIn('if cmd == "/время"', fake.prompts[-1])


class EngineCommandTests(unittest.TestCase):
    def test_map_command_and_patch_flow(self):
        import engine
        old = engine.WORKSHOP
        engine.WORKSHOP = workshop(Fake([GOOD_REPLY]))
        try:
            b = engine.Bina()
            evs = list(b.handle("/карта"))
            self.assertIn("engine.py", evs[0]["v"])
            evs = list(b.handle("/правка добавь команду /дата"))
            kinds = [e["t"] for e in evs]
            self.assertIn("token", kinds)
            self.assertTrue(any("```diff" in e["v"] for e in evs if e["t"] == "token"))
            self.assertIn("/применить", evs[-1]["v"])
            evs = list(b.handle("/применить"))
            self.assertTrue(any("правка внесена" in e.get("v", "") for e in evs))
            self.assertIn("перезапустишь", evs[-1]["v"])   # из исходников пересобирать нечего
            evs = list(b.handle("/откат"))
            self.assertTrue(any("откатила" in e.get("v", "") for e in evs))
        finally:
            engine.WORKSHOP = old


if __name__ == "__main__":
    unittest.main()
