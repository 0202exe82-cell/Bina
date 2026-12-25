"""Заглушки тяжёлых библиотек (torch, sounddevice, ollama), чтобы тестировать engine без GPU и Ollama."""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Данные тестов — во временной папке: иначе тесты перезаписывали настоящий settings.json рядом с исходниками.
import atexit  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402

import paths  # noqa: E402
import os  # noqa: E402

os.environ["BINA_NO_BACKGROUND_MODEL"] = "1"  # без фоновых запросов к модели (названия чатов): тесты считают вызовы

if "engine" not in sys.modules:
    _TEST_DATA = Path(tempfile.mkdtemp(prefix="bina_tests_"))
    paths.DATA = _TEST_DATA
    atexit.register(shutil.rmtree, _TEST_DATA, ignore_errors=True)


class _Arr:
    def numpy(self):
        return self


for _name in ("torch", "sounddevice", "ollama"):
    sys.modules.setdefault(_name, types.ModuleType(_name))
if not hasattr(sys.modules["torch"], "hub"):
    sys.modules["torch"].hub = types.SimpleNamespace(
        load=lambda **k: (types.SimpleNamespace(apply_tts=lambda **kw: _Arr()), ""))
if not hasattr(sys.modules["ollama"], "chat"):
    sys.modules["ollama"].chat = lambda **k: iter(())
