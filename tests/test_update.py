"""Обновление: непрошедшие тесты останавливают сборку, неудачная замена программы откатывается."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _stubs  # noqa: F401
import build_exe
import engine
import rebuild


def load_updater(folder: Path):
    path = Path(build_exe.__file__).resolve().parent / "_claude" / "update_all.py"
    spec = importlib.util.spec_from_file_location("update_all_test", path)
    mod = importlib.util.module_from_spec(spec)
    cwd, sys_path = os.getcwd(), list(sys.path)
    try:
        spec.loader.exec_module(mod)
    finally:
        os.chdir(cwd)
        sys.path[:] = sys_path
    mod.HERE, mod.LOG = folder, folder / "update.log"
    return mod


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.u = load_updater(self.d)
        self.done = []
        for name in ("probe", "build", "own_app", "cache_probe", "cleanup"):
            setattr(self.u, name, lambda name=name: self.done.append(name))

    def run_main(self, code):
        with patch.object(self.u.subprocess, "run", return_value=SimpleNamespace(stdout="", stderr="x", returncode=code)), \
             patch("builtins.print"):
            return self.u.main()

    def test_failed_tests_stop_everything(self):
        (self.d / "update.done").write_text("1", encoding="utf-8")
        self.assertEqual(self.run_main(1), 1)
        self.assertEqual(self.done, [])
        self.assertFalse((self.d / "update.done").exists())
        self.assertNotIn("ГОТОВО", (self.d / "update.log").read_text(encoding="utf-8"))

    def test_failed_build_leaves_app_alone(self):
        def broken():
            raise RuntimeError("PyInstaller")
        self.u.build = broken
        self.assertEqual(self.run_main(0), 1)
        self.assertEqual(self.done, ["probe"])

    def test_success(self):
        self.assertEqual(self.run_main(0), 0)
        self.assertEqual(self.done, ["probe", "build", "own_app", "cache_probe", "cleanup"])
        self.assertTrue((self.d / "update.done").exists())


class InstallRollbackTests(unittest.TestCase):
    def test_old_program_returns_if_copy_fails(self):
        d = Path(tempfile.mkdtemp())
        dist, app = d / "dist", d / "app"
        for root, text in ((dist, b"new"), (app, b"old")):
            (root / "_internal").mkdir(parents=True)
            (root / "_internal" / "x.dll").write_bytes(text)
            (root / "Bina.exe").write_bytes(text)
        with patch.object(build_exe.shutil, "copy2", side_effect=OSError("нет места")), patch("builtins.print"), \
             self.assertRaises(OSError):
            build_exe.install_app(dist, app)
        self.assertEqual((app / "Bina.exe").read_bytes(), b"old")
        self.assertEqual((app / "_internal" / "x.dll").read_bytes(), b"old")
        with patch("builtins.print"):
            build_exe.install_app(dist, app)
        self.assertEqual((app / "_internal" / "x.dll").read_bytes(), b"new")
        self.assertEqual(sorted(p.name for p in app.iterdir() if p.suffix != ".md"), ["Bina.exe", "_internal"])


def make_app(root: Path, text: bytes):
    (root / "_internal").mkdir(parents=True)
    (root / "_internal" / "x.dll").write_bytes(text)
    (root / "Bina.exe").write_bytes(text)


class KeepOldTests(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.dist, self.app = d / "dist", d / "app"
        make_app(self.dist, b"new")
        make_app(self.app, b"old")
        (self.app / "memory.txt").write_text("моё", encoding="utf-8")
        with patch("builtins.print"):
            build_exe.install_app(self.dist, self.app, keep_old=True)

    def test_restore(self):
        self.assertEqual((self.app / "Bina.exe").read_bytes(), b"new")
        self.assertTrue(build_exe.restore_old(self.app))
        self.assertEqual((self.app / "Bina.exe").read_bytes(), b"old")
        self.assertEqual((self.app / "_internal" / "x.dll").read_bytes(), b"old")
        self.assertEqual((self.app / "memory.txt").read_text(encoding="utf-8"), "моё")
        self.assertFalse(build_exe.restore_old(self.app))

    def test_drop(self):
        build_exe.drop_old(self.app)
        self.assertFalse(list(self.app.glob("*.old")))
        self.assertEqual((self.app / "Bina.exe").read_bytes(), b"new")


class SelfUpdateTests(unittest.TestCase):
    """Пересборка из самой Бины: шаги подменены, проверяется порядок и что запускается в итоге."""
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.u = load_updater(self.d)
        self.u.RESULT = self.d / "update_result.json"
        self.u.CLOSE_WAIT = self.u.START_WAIT = 0.05
        self.u.time = SimpleNamespace(time=self.u.time.time, sleep=lambda s: None)
        self.done = []
        for name in ("tests", "build", "own_app", "restore"):
            setattr(self.u, name, lambda name=name, **k: self.done.append(name))
        self.u.running = lambda pid: False
        self.exit, self.reads = None, True
        self.u.start_app = self.start

    def start(self, exe, first=False):
        self.done.append("новая" if first else "запуск")
        if first and self.reads:
            self.said = rebuild_take(self.u.RESULT)
        return SimpleNamespace(poll=lambda: self.exit)

    def run_it(self):
        with patch("builtins.print"), patch.object(build_exe, "drop_old", lambda: self.done.append("убрать старую")):
            return self.u.self_update(1, self.d / "Bina.exe")

    def test_success(self):
        self.assertEqual(self.run_it(), 0)
        self.assertEqual(self.done, ["tests", "build", "own_app", "новая", "убрать старую"])
        self.assertIn("успешно", self.said)

    def test_failed_step_starts_old_version(self):
        def bad(**k):
            raise SystemExit("нет")
        for name, why in (("tests", "тесты не прошли"), ("build", "сборка"), ("own_app", "заменить")):
            self.setUp()
            setattr(self.u, name, bad)
            self.assertEqual(self.run_it(), 1)
            self.assertEqual(self.done[-1], "запуск")
            self.assertNotIn("новая", self.done)
            self.assertIn(why, self.u.RESULT.read_text(encoding="utf-8"))

    def test_new_version_crashes(self):
        self.exit, self.reads = 1, False
        self.assertEqual(self.run_it(), 1)
        self.assertEqual(self.done[-3:], ["новая", "restore", "запуск"])
        self.assertIn("вернула прежнюю", self.u.RESULT.read_text(encoding="utf-8"))

    def test_bina_did_not_close(self):
        self.u.running = lambda pid: True
        self.assertEqual(self.run_it(), 1)
        self.assertEqual(self.done, [])


def rebuild_take(result: Path) -> str:
    with patch.object(rebuild, "RESULT", Path(result.name)):
        return rebuild.take_result(result.parent)


class RebuildTests(unittest.TestCase):
    def test_problem(self):
        d = Path(tempfile.mkdtemp())
        self.assertIn("из исходников", rebuild.problem(d))
        with patch.object(rebuild.paths, "FROZEN", True), patch.object(rebuild.sys, "platform", "win32"), \
                patch.object(rebuild.sys, "executable", str(d / "BinaApp" / "Bina.exe")), \
                patch.object(rebuild.selfcode, "python_cmd", lambda: ["py"]):
            self.assertIn("не нашла скрипт", rebuild.problem(d))
            (d / "_claude").mkdir()
            (d / rebuild.SCRIPT).write_text("", encoding="utf-8")
            self.assertEqual(rebuild.problem(d), "")
            with patch.object(rebuild.sys, "executable", str(d / "другая" / "Bina.exe")):
                self.assertIn("из другой папки", rebuild.problem(d))

    def test_result_is_told_once(self):
        d = Path(tempfile.mkdtemp())
        (d / "_claude").mkdir()
        self.assertEqual(rebuild.take_result(d), "")
        (d / rebuild.RESULT).write_text('{"text": "[готово]"}', encoding="utf-8")
        self.assertEqual(rebuild.take_result(d), "[готово]")
        self.assertEqual(rebuild.take_result(d), "")

    def test_applied(self):
        exe = Path(tempfile.mkdtemp()) / "Bina.exe"
        exe.write_bytes(b"")
        self.assertTrue(rebuild.applied("20200101-120000", exe))
        self.assertFalse(rebuild.applied("20990101-120000", exe))
        self.assertIsNone(rebuild.applied("20200101-120000"))

    def test_starts_only_after_confirmation(self):
        b, calls = engine.Bina(), []
        with patch.object(rebuild, "problem", lambda root: ""), patch.object(rebuild, "launch", calls.append), \
                patch.object(engine, "QUIT", lambda: calls.append("выход")):
            out = list(b.handle("/обновить"))
            self.assertIn("/подтверди", out[-1]["v"])
            self.assertEqual(calls, [])
            list(b.handle("/отмена"))
            list(b.handle("/подтверди"))
            self.assertEqual(calls, [])
            list(b.handle("/обновить"))
            list(b.handle("/подтверди"))
        self.assertEqual(calls[-1], "выход")
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
