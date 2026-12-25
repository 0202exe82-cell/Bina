"""Проверки bina.py: настройки через API, защита от второго экземпляра, журнал без консоли.
Если fastapi/uvicorn не установлены, они заменяются простыми заглушками."""
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401


def _stub_web():
    if "fastapi" in sys.modules:
        return
    try:
        import fastapi  # noqa: F401
        import uvicorn  # noqa: F401
        return
    except ImportError:
        pass

    class FastAPI:
        def _route(self, *a, **k):
            return lambda f: f
        get = post = _route

    fa = types.ModuleType("fastapi")
    fa.FastAPI, fa.Request = FastAPI, object
    resp = types.ModuleType("fastapi.responses")
    resp.HTMLResponse = resp.StreamingResponse = lambda *a, **k: None
    sys.modules.update({"fastapi": fa, "fastapi.responses": resp, "uvicorn": types.ModuleType("uvicorn")})
    try:
        import starlette.concurrency  # noqa: F401
    except ImportError:
        conc = types.ModuleType("starlette.concurrency")
        conc.run_in_threadpool = None
        sys.modules.update({"starlette": types.ModuleType("starlette"), "starlette.concurrency": conc})
    try:
        import pydantic  # noqa: F401
    except ImportError:
        pyd = types.ModuleType("pydantic")

        class BaseModel:
            def __init__(self, **kw):
                for k, v in type(self).__dict__.items():
                    if not k.startswith("_") and not callable(v):
                        setattr(self, k, kw.get(k, v))
        pyd.BaseModel = BaseModel
        sys.modules["pydantic"] = pyd


_stub_web()
import bina  # noqa: E402
import engine  # noqa: E402


class AppTests(unittest.TestCase):
    def test_second_instance_is_detected(self):
        with patch.object(bina, "INSTANCE_PORT", 0):
            first = bina.single_instance()
        port = first.getsockname()[1]
        try:
            with patch.object(bina, "INSTANCE_PORT", port):
                self.assertIsNone(bina.single_instance())
        finally:
            first.close()

    def test_log_file_used_without_console(self):
        log = Path(tempfile.mkdtemp()) / "bina.log"
        old = sys.stdout, sys.stderr
        try:
            with patch.object(bina, "LOG_FILE", log):
                sys.stdout = None
                bina.setup_log(force=False)
                print("проверка")
                sys.stdout.flush()
        finally:
            if sys.stdout not in (None, old[0]):
                sys.stdout.close()
            sys.stdout, sys.stderr = old
        self.assertIn("проверка", log.read_text(encoding="utf-8"))
        console = io.StringIO()
        with patch.object(sys, "stdout", console):
            bina.setup_log(force=False)  # консоль есть: ничего не меняем
            self.assertIs(sys.stdout, console)

    def test_settings_endpoint_learn_and_autostart(self):
        saved = engine.SETTINGS_FILE, engine.LEARN
        engine.SETTINGS_FILE = Path(tempfile.mkdtemp()) / "settings.json"
        bina.bina = engine.Bina()
        calls = []
        try:
            with patch.object(engine, "installed_models", lambda: []), \
                 patch.object(engine, "output_devices", lambda: []), \
                 patch.object(engine, "warm_model", lambda *a: None), \
                 patch.object(bina.autostart, "is_supported", lambda: True), \
                 patch.object(bina.autostart, "is_enabled", lambda: False), \
                 patch.object(bina.autostart, "set_enabled", calls.append):
                out = bina.set_settings(bina.Settings(learn=False, autostart=True))
            self.assertFalse(engine.LEARN)
            self.assertEqual(calls, [True])
            self.assertEqual(out["error"], "")
            with patch.object(engine, "installed_models", lambda: []), \
                 patch.object(engine, "output_devices", lambda: []), \
                 patch.object(bina.autostart, "is_supported", lambda: True), \
                 patch.object(bina.autostart, "is_enabled", lambda: False), \
                 patch.object(bina.autostart, "set_enabled",
                              side_effect=bina.autostart.AutostartError("нет доступа")):
                out = bina.set_settings(bina.Settings(autostart=True))
            self.assertIn("нет доступа", out["error"])
        finally:
            engine.SETTINGS_FILE, engine.LEARN = saved


if __name__ == "__main__":
    unittest.main()


class EngineApiTests(unittest.TestCase):
    def test_bina_uses_only_existing_engine_functions(self):
        """Регрессия: при переписывании engine.py пропала wait_ollama, и автозапуск падал с AttributeError."""
        import ast
        src = (Path(__file__).resolve().parents[1] / "bina.py").read_text(encoding="utf-8")
        used = {n.attr for n in ast.walk(ast.parse(src))
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "engine"}
        missing = sorted(a for a in used if not hasattr(engine, a))
        self.assertEqual(missing, [])

    def test_wait_ollama_retries_until_ready(self):
        calls = []

        def lst():
            calls.append(1)
            if len(calls) < 3:
                raise ConnectionError("ещё не запущена")
            return {"models": []}
        with patch.object(engine.ollama, "list", lst, create=True), patch("time.sleep", lambda s: None):
            self.assertTrue(engine.wait_ollama(60))
        self.assertEqual(len(calls), 3)
        with patch.object(engine.ollama, "list", side_effect=ConnectionError, create=True), \
             patch("time.sleep", lambda s: None), patch("time.monotonic", side_effect=[0, 0, 100]):
            self.assertFalse(engine.wait_ollama(60))
