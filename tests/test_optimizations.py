"""Проверки оптимизаций: кэш архива, обрезка истории, единый num_ctx, режим JSON, Silero из кэша, лимит загрузки."""
import asyncio
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401  (заглушки до импорта engine)
import engine


class HistoryCacheTests(unittest.TestCase):
    def setUp(self):
        self.saved = engine.HISTORY_FILE
        engine.HISTORY_FILE = Path(tempfile.mkdtemp()) / "history.jsonl"

    def tearDown(self):
        engine.HISTORY_FILE = self.saved

    def test_log_appends_without_rereading(self):
        engine.log("s1", "user", "привет")
        self.assertEqual(len(engine.read_history()), 1)
        with patch.object(Path, "read_text", side_effect=AssertionError("файл не должен перечитываться")):
            engine.log("s1", "assistant", "здравствуй")
            rows = engine.read_history()
        self.assertEqual([r["text"] for r in rows], ["привет", "здравствуй"])

    def test_external_change_invalidates_cache(self):
        engine.log("s1", "user", "раз")
        engine.read_history()
        row = {"ts": "2026-01-01T00:00:00", "session": "s2", "role": "user", "text": "извне"}
        with engine.HISTORY_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.assertEqual(engine.read_history()[-1]["text"], "извне")

    def test_broken_rows_are_skipped_and_copy_is_returned(self):
        engine.HISTORY_FILE.write_text('не json\n{"text": "без полей"}\n'
                                       '{"ts": "t", "session": "s", "role": "user", "text": "ок"}\n', encoding="utf-8")
        rows = engine.read_history()
        self.assertEqual([r["text"] for r in rows], ["ок"])
        rows.clear()
        self.assertEqual(len(engine.read_history()), 1)

    def test_write_and_clear(self):
        engine.log("s", "user", "a")
        engine.log("s", "user", "b")
        engine.write_history(engine.read_history()[:-1])
        self.assertEqual([r["text"] for r in engine.read_history()], ["a"])
        engine.HISTORY_FILE.unlink()
        self.assertEqual(engine.read_history(), [])


class TrimHistoryTests(unittest.TestCase):
    def make(self, n, size=10):
        b = engine.Bina()
        b.history = [{"role": "user" if i % 2 == 0 else "assistant", "content": "x" * size} for i in range(n)]
        return b

    def test_no_trim_below_limit_keeps_prefix_stable(self):
        b = self.make(engine.MAX_HISTORY - 1)
        first = b.history[0]
        b.trim_history()
        self.assertIs(b.history[0], first)

    def test_trim_in_block_and_start_with_user(self):
        b = self.make(engine.MAX_HISTORY + 1)
        last = b.history[-1]
        b.trim_history()
        self.assertLessEqual(len(b.history), engine.HISTORY_KEEP)
        self.assertEqual(b.history[0]["role"], "user")
        self.assertIs(b.history[-1], last)

    def test_trim_by_size_never_drops_current_message(self):
        b = self.make(5, size=engine.MAX_HISTORY_CHARS)
        b.trim_history()
        self.assertEqual(len(b.history), 1)
        self.assertEqual(b.history[0]["role"], "user")


class ModelCallTests(unittest.TestCase):
    def test_ask_once_uses_chat_context_size_and_json_mode(self):
        calls = []

        def fake(**kw):
            calls.append(kw)
            return {"message": {"content": "{}"}}
        with patch.object(engine.ollama, "chat", fake):
            engine.ask_once("s", "p")
            engine.ask_json("s", "p")
        self.assertEqual(calls[0]["options"]["num_ctx"], engine.NUM_CTX)
        self.assertNotIn("format", calls[0])
        self.assertEqual(calls[1]["format"], "json")

    def test_warm_model_uses_same_context(self):
        calls = []
        with patch.object(engine.ollama, "chat", lambda **kw: calls.append(kw)):
            engine.warm_model("m:1")
            for _ in range(100):
                if calls:
                    break
                import time
                time.sleep(0.01)
        self.assertEqual(calls[0]["model"], "m:1")
        self.assertEqual(calls[0]["options"]["num_ctx"], engine.NUM_CTX)

class SileroCacheTests(unittest.TestCase):
    def test_finds_cached_package_in_both_layouts(self):
        hub = Path(tempfile.mkdtemp())
        with patch.object(engine.torch, "hub", types.SimpleNamespace(get_dir=lambda: str(hub)), create=True):
            self.assertIsNone(engine._silero_cached_package())
            old = hub / "snakers4_silero-models_master" / "model"
            old.mkdir(parents=True)
            (old / "v4_ru.pt").write_bytes(b"x")
            self.assertEqual(engine._silero_cached_package(), old / "v4_ru.pt")
            new = hub / "snakers4_silero-models_master" / "src" / "silero" / "model"
            new.mkdir(parents=True)
            (new / "v4_ru.pt").write_bytes(b"x")
            self.assertEqual(engine._silero_cached_package(), new / "v4_ru.pt")


class DocAndTableTests(unittest.TestCase):
    def test_doc_context_uses_precomputed_chunks(self):
        b = engine.Bina()
        text = "\n".join(["Вступление."] + [f"Раздел {i}: " + "вода " * 60 for i in range(40)]
                         + ["Ёлочные игрушки хранятся на чердаке."])
        b.attach_file("a.txt", text.encode("utf-8"))
        self.assertEqual(len(b.doc["norm"]), len(b.doc["chunks"]))
        self.assertIn("чердаке", b.doc_context("Где хранятся елочные игрушки?"))

    def test_table_search_caches_rows(self):
        table = {"name": "t", "sheets": {"л": [["Имя", "Город"], ["Анна", "Москва"], ["Пётр", "Тверь"]]}}
        self.assertIn("строка 3", engine.table_search(table, "петр"))
        self.assertIn("_norm", table)
        self.assertIn("строка 2", engine.table_search(table, "Город: москва"))
        self.assertEqual(engine.table_search(table, "Возраст: 5"), "[ничего не найдено]")


class UploadLimitTests(unittest.TestCase):
    """read_limited проверяется на поддельном запросе: fastapi для этого не нужен."""

    @staticmethod
    def load_reader():
        import ast
        src = (Path(__file__).resolve().parents[1] / "bina.py").read_text(encoding="utf-8")
        fn = next(n for n in ast.parse(src).body if isinstance(n, ast.AsyncFunctionDef) and n.name == "read_limited")
        ns = {"MAX_UPLOAD": 10}
        exec(compile(ast.Module([fn], []), "bina.py", "exec"), ns)
        return ns["read_limited"]

    @staticmethod
    def request(chunks, length=None):
        async def stream():
            for c in chunks:
                stream.read += 1
                yield c
        stream.read = 0
        headers = {"content-length": str(length)} if length is not None else {}
        return types.SimpleNamespace(headers=headers, stream=stream), stream

    def test_small_body_is_read(self):
        req, _ = self.request([b"abc", b"de"])
        self.assertEqual(asyncio.run(self.load_reader()(req, 10)), b"abcde")

    def test_stops_reading_after_limit(self):
        req, st = self.request([b"x" * 6, b"x" * 6, b"x" * 6, b"x" * 6])
        self.assertIsNone(asyncio.run(self.load_reader()(req, 10)))
        self.assertEqual(st.read, 2)

    def test_content_length_rejected_without_reading(self):
        req, st = self.request([b"x"], length=999)
        self.assertIsNone(asyncio.run(self.load_reader()(req, 10)))
        self.assertEqual(st.read, 0)


if __name__ == "__main__":
    unittest.main()


class OllamaProxyTests(unittest.TestCase):
    def test_local_ollama_bypasses_system_proxy(self):
        made = []

        class FakeClient:
            def __init__(self, **kw):
                made.append(kw)

            def chat(self, **kw):
                return "direct"
            list = generate = chat
        fake = types.SimpleNamespace(Client=FakeClient, chat=lambda **kw: "proxied")
        with patch.object(engine, "ollama", fake):
            engine._ollama_direct()
            self.assertEqual(engine.ollama.chat(), "direct")
        self.assertEqual(made, [{"trust_env": False}])


class ResolveModelsTests(unittest.TestCase):
    def test_missing_model_falls_back_to_best_installed(self):
        saved = dict(engine.MODELS)
        try:
            engine.MODELS.update({"ru": "nope:1", "coder": "gone:1"})
            with patch.object(engine, "installed_models", lambda: ["llama3.1:8b", "qwen2.5-coder:7b", "qwen3:8b"]):
                engine.resolve_models()
            self.assertEqual(engine.MODELS, {"ru": "qwen3:8b", "coder": "qwen2.5-coder:7b"})
            engine.MODELS["ru"] = "nope:1"
            with patch.object(engine, "installed_models", lambda: []):
                engine.resolve_models()
            self.assertEqual(engine.MODELS["ru"], "nope:1")  # Ollama молчит — ничего не трогаем
        finally:
            engine.MODELS.clear()
            engine.MODELS.update(saved)


class TableQuestionTests(unittest.TestCase):
    def test_plain_question_gets_matching_rows(self):
        table = {"name": "t", "sheets": {"Склад": [["Название", "Количество"]] +
                                         [[f"Деталь {i}", str(i)] for i in range(100)] + [["Модуль ESP32", "12"]]}}
        ctx = engine.table_context(table, "Сколько модулей ESP32 на складе?")
        self.assertIn("Название=Модуль ESP32; Количество=12", ctx.splitlines()[0])
        small = {"name": "s", "sheets": {"Л": [["A"], ["x"], ["y"]]}}
        self.assertEqual(len(engine.table_context(small, "что тут?").splitlines()), 2)  # маленькая — целиком

    def test_handle_uses_table_rows(self):
        b = engine.Bina()
        b.table = {"name": "sklad.xlsx", "sheets": {"Склад": [["Название", "Количество"], ["Модуль ESP32", "12"]]}}
        sent = []
        chat = lambda **kw: (sent.append(kw["messages"][-1]["content"]), iter([{"message": {"content": "12."}}]))[1]
        with patch.object(engine.ollama, "chat", chat), patch.object(engine, "say", lambda *a, **k: None), \
             patch.object(engine, "log", lambda *a: None):
            list(b.handle("Сколько ESP32 на складе?"))
        self.assertIn("Модуль ESP32; Количество=12", sent[0])


class NumCtxSettingTests(unittest.TestCase):
    """Контекст меняется командой /контекст и в настройках, сохраняется и тянет за собой лимит истории."""

    def setUp(self):
        self.old = engine.NUM_CTX
        self.saved = []
        self.p1 = patch.object(engine, "save_settings", lambda: self.saved.append(engine.NUM_CTX))
        self.p2 = patch.object(engine, "warm_model", lambda *a, **k: None)
        self.p1.start(); self.p2.start()

    def tearDown(self):
        self.p1.stop(); self.p2.stop()
        engine.NUM_CTX = self.old

    def test_command_sets_and_saves(self):
        b = engine.Bina()
        out = b.run_command("/контекст", "4096")
        self.assertEqual(engine.NUM_CTX, 4096)
        self.assertEqual(self.saved, [4096])
        self.assertIn("4096", out)
        b.run_command("/контекст", "16к")
        self.assertEqual(engine.NUM_CTX, 16384)

    def test_bad_value_keeps_old(self):
        engine.NUM_CTX = 8192
        out = engine.Bina().run_command("/контекст", "99")
        self.assertEqual(engine.NUM_CTX, 8192)
        self.assertIn("1024", out)

    def test_words_do_not_change_context(self):
        engine.NUM_CTX = 8192
        self.assertIn("8192", engine.Bina().run_command("/контекст", "напоминания"))
        self.assertEqual(engine.NUM_CTX, 8192)

    def test_history_limit_follows_ctx(self):
        engine.NUM_CTX = 8192
        self.assertEqual(engine.history_chars(), engine.MAX_HISTORY_CHARS)
        engine.NUM_CTX = 4096
        self.assertEqual(engine.history_chars(), engine.MAX_HISTORY_CHARS // 2)
        engine.NUM_CTX = 2048
        self.assertEqual(engine.history_chars(), 3000)

    def test_settings_roundtrip(self):
        engine.set_settings(num_ctx=4096)
        self.assertEqual(engine.NUM_CTX, 4096)
