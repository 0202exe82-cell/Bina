"""Проверки самообучения памяти и автозапуска (реестр Windows подменён заглушкой)."""
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401  (заглушки до импорта engine)
import autostart
import engine
import learning


class SelectionTests(unittest.TestCase):
    def test_only_personal_messages_are_checked(self):
        for text in ("Я учусь на инженера", "у меня есть кот Барсик", "Не называй меня по имени",
                     "Отвечай, пожалуйста, короче", "I work as a nurse", "забудь, что я люблю шахматы"):
            self.assertTrue(learning.worth_checking(text), text)
        for text in ("Сколько весит Луна?", "/память", "ок", "What is the capital of France?"):
            self.assertFalse(learning.worth_checking(text), text)


class ParseTests(unittest.TestCase):
    def test_valid_and_garbage(self):
        ch = learning.parse('{"add": ["Учится на инженера", 5, ""], "update": [{"n": 2, "text": "Живёт в Казани"}, '
                            '{"n": "3", "text": "x"}, {"n": true, "text": "y"}], "remove": [4, "5", false]}')
        self.assertEqual(ch, {"add": ["Учится на инженера"], "update": [(2, "Живёт в Казани")], "remove": [4]})
        self.assertEqual(learning.parse("не json"), {"add": [], "update": [], "remove": []})
        self.assertEqual(learning.parse('Вот: {"add": ["Любит чай"]} готово')["add"], ["Любит чай"])
        self.assertEqual(learning.parse('["список"]')["add"], [])

    def test_sensitive_and_long_facts_are_dropped(self):
        ch = learning.parse(json.dumps({"add": ["Номер карты 4276 1234 5678 9012", "Пароль от почты qwerty",
                                                "Телефон +7 912 345-67-89", "x" * 300, "Любит джаз"]}))
        self.assertEqual(ch["add"], ["Любит джаз"])


class ApplyTests(unittest.TestCase):
    facts = ["Учится на инженера", "Любит шахматы", "Живёт в Москве"]

    def test_add_skips_duplicates_and_is_limited(self):
        new, log = learning.apply(self.facts, {"add": ["учится на инженера.", "Любит шахматы и го",
                                                       "Любит альпинизм", "Любит баскетбол", "Любит волейбол",
                                                       "Любит гандбол"], "update": [], "remove": []},
                                  "я люблю альпинизм, баскетбол, волейбол и гандбол")
        self.assertEqual(new[:3], self.facts)
        self.assertNotIn("учится на инженера.", new)
        self.assertEqual(len([k for k, _ in log if k == "+"]), learning.MAX_ADD)

    def test_update_replaces_fact(self):
        new, log = learning.apply(self.facts, {"add": [], "update": [(3, "Переехал в Казань")], "remove": []},
                                  "я переехал в Казань")
        self.assertEqual(new[2], "Переехал в Казань")
        self.assertEqual(log, [("~", "Переехал в Казань")])

    def test_remove_only_on_explicit_request(self):
        new, log = learning.apply(self.facts, {"add": [], "update": [], "remove": [2]}, "я сегодня устал")
        self.assertEqual(new, self.facts)
        self.assertEqual(log, [])
        new, log = learning.apply(self.facts, {"add": [], "update": [], "remove": [2, 2, 9]},
                                  "забудь, что я люблю шахматы")
        self.assertEqual(new, ["Учится на инженера", "Живёт в Москве"])
        self.assertEqual(log, [("-", "Любит шахматы")])

    def test_only_shown_facts_can_change(self):
        many = [f"Факт номер {i}" for i in range(1, learning.MAX_SHOWN + 11)]
        new, log = learning.apply(many, {"add": [], "update": [(1, "Изменено")], "remove": [2]}, "забудь")
        self.assertEqual(new, many)
        self.assertIn(f"{learning.MAX_SHOWN + 10}. Факт", learning.build_messages("я", many)[-1]["content"])
        self.assertNotIn("\n1. Факт номер 1\n", learning.build_messages("я", many)[-1]["content"])

    def test_invented_or_copied_facts_are_rejected(self):
        new, log = learning.apply(self.facts, {"add": ["Просит отвечать короче"], "update": [(1, "Работает поваром")],
                                               "remove": []}, "Мне грустно, день не задался.")
        self.assertEqual((new, log), (self.facts, []))
        self.assertTrue(learning.grounded("Зовут Саша", "Меня зовут Саша"))
        self.assertTrue(learning.grounded("Просит отвечать короче", "Отвечай, пожалуйста, покороче"))
        self.assertTrue(learning.grounded("Учится на инженера", "I study engineering"))

    def test_transient_facts_are_rejected(self):
        ch = learning.parse('{"add": ["Грустно", "Думает, что завтра будет дождь", "Любит дождь"]}')
        self.assertEqual(ch["add"], ["Любит дождь"])

    def test_describe_points_to_forget_command(self):
        new, log = learning.apply(self.facts, {"add": ["Любит джаз"], "update": [], "remove": []}, "я люблю джаз")
        self.assertEqual(learning.describe(log, new), "[запомнила: Любит джаз (/забудь 4)]")
        self.assertEqual(learning.describe([], new), "")


class EngineLearningTests(unittest.TestCase):
    def setUp(self):
        self.saved = (engine.MEMORY_FILE, engine.HISTORY_FILE, engine.PROFILE_FILE, engine.SETTINGS_FILE,
                      engine.LEARN, dict(engine.PERSONAL))
        tmp = Path(tempfile.mkdtemp())
        engine.MEMORY_FILE, engine.HISTORY_FILE = tmp / "memory.txt", tmp / "history.jsonl"
        engine.PROFILE_FILE, engine.SETTINGS_FILE = tmp / "profile.txt", tmp / "settings.json"
        engine.LEARN = True
        for k in engine.PERSONAL:
            engine.PERSONAL[k] = ""
        self.calls = []

    def tearDown(self):
        (engine.MEMORY_FILE, engine.HISTORY_FILE, engine.PROFILE_FILE, engine.SETTINGS_FILE,
         engine.LEARN, personal) = self.saved
        engine.PERSONAL.update(personal)

    def fake_chat(self, learned):
        def chat(**kw):
            self.calls.append(kw)
            if kw.get("stream"):
                return iter([{"message": {"content": "Здорово, инженер — это интересно."}}])
            return {"message": {"content": json.dumps(learned, ensure_ascii=False)}}
        return chat

    def run_handle(self, b, text, learned):
        with patch.object(engine, "say", lambda *a, **k: None), \
             patch.object(engine.ollama, "chat", self.fake_chat(learned)):
            return list(b.handle(text))

    def test_fact_is_learned_and_announced(self):
        b = engine.Bina()
        events = self.run_handle(b, "Я учусь на инженера", {"add": ["Учится на инженера"]})
        self.assertEqual(engine.read_facts(), ["Учится на инженера"])
        self.assertIn("[запомнила: Учится на инженера (/забудь 1)]", [e["v"] for e in events if e["t"] == "note"])
        chat_call, learn_call = self.calls
        self.assertEqual(learn_call["format"], "json")
        self.assertEqual(learn_call["options"]["num_ctx"], engine.NUM_CTX)
        # отдельный короткий запрос: инструкция, примеры, затем сама реплика
        self.assertEqual(learn_call["messages"][0]["content"], learning.SYSTEM)
        self.assertIn("«Я учусь на инженера»", learn_call["messages"][-1]["content"])
        self.assertEqual(len(learn_call["messages"]), 2 + 2 * len(learning.EXAMPLES))
        self.assertIn("Учится на инженера", b.system_prompt())  # уже со следующего ответа

    def test_no_model_call_for_impersonal_messages_commands_or_when_off(self):
        b = engine.Bina()
        self.run_handle(b, "Сколько весит Луна?", {"add": ["x"]})
        self.assertEqual(len(self.calls), 1)
        self.calls.clear()
        engine.LEARN = False
        self.run_handle(b, "Я учусь на инженера", {"add": ["x"]})
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(engine.read_facts(), [])
        self.calls.clear()
        engine.LEARN = True
        self.run_handle(b, "/вспомни я шахматы", {"add": ["x"]})
        self.assertEqual([c for c in self.calls if c.get("format") == "json"], [])

    def test_model_error_does_not_break_reply(self):
        b = engine.Bina()

        def chat(**kw):
            if kw.get("stream"):
                return iter([{"message": {"content": "Понятно."}}])
            raise RuntimeError("ollama down")
        with patch.object(engine, "say", lambda *a, **k: None), patch.object(engine.ollama, "chat", chat):
            events = list(b.handle("Я учусь на инженера"))
        self.assertEqual("".join(e["v"] for e in events if e["t"] == "token"), "Понятно.")

    def test_command_and_setting(self):
        b = engine.Bina()
        self.assertIn("выкл", b.run_command("/обучение", "выкл"))
        self.assertFalse(engine.LEARN)
        engine.load_settings()
        self.assertFalse(engine.LEARN)
        engine.set_settings(learn=True)
        self.assertTrue(engine.LEARN)


class FakeWinreg(types.ModuleType):
    HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ = "HKCU", 2, 1

    def __init__(self):
        super().__init__("winreg")
        self.store = {}

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, root, path, *a):
        return self._Key()

    CreateKeyEx = OpenKey

    def QueryValueEx(self, key, name):
        if name not in self.store:
            raise FileNotFoundError(name)
        return self.store[name], self.REG_SZ

    def SetValueEx(self, key, name, _, kind, value):
        self.store[name] = value

    def DeleteValue(self, key, name):
        if name not in self.store:
            raise FileNotFoundError(name)
        del self.store[name]


class AutostartTests(unittest.TestCase):
    def test_enable_disable_on_windows(self):
        reg = FakeWinreg()
        with patch.dict(sys.modules, {"winreg": reg}), patch.object(autostart.sys, "platform", "win32"):
            self.assertFalse(autostart.is_enabled())
            autostart.enable()
            cmd = reg.store["Bina"]
            self.assertIn("bina.py", cmd)
            self.assertTrue(cmd.endswith(autostart.FLAG))
            self.assertEqual(autostart.status_text(), "вкл")
            reg.store["Bina"] = '"C:\\old\\python.exe" "C:\\old\\bina.py" --autostart'
            self.assertIn("устарел", autostart.status_text())
            autostart.disable()
            autostart.disable()  # повторно — без ошибки
            self.assertEqual(autostart.status_text(), "выкл")

    def test_unsupported_platform(self):
        with patch.object(autostart.sys, "platform", "linux"):
            self.assertFalse(autostart.is_supported())
            self.assertFalse(autostart.is_enabled())
            with self.assertRaises(autostart.AutostartError):
                autostart.enable()
            b = engine.Bina()
            self.assertIn("только в Windows", b.run_command("/автозапуск", "вкл"))

    def test_prefers_pythonw(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "python.exe").write_bytes(b"")
        with patch.object(autostart.sys, "executable", str(tmp / "python.exe")):
            self.assertEqual(autostart.interpreter().name, "python.exe")
            (tmp / "pythonw.exe").write_bytes(b"")
            self.assertEqual(autostart.interpreter().name, "pythonw.exe")


if __name__ == "__main__":
    unittest.main()
