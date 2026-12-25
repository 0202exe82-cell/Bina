"""Проверки режима Bina.exe: пути к ресурсам и данным, автозапуск сборки, обновление папки BinaApp."""
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import autostart
import build_exe
import paths


class FrozenPathsTests(unittest.TestCase):
    def reload_frozen(self, exe_dir: Path, meipass: Path):
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "_MEIPASS", str(meipass), create=True), \
             patch.object(sys, "executable", str(exe_dir / "Bina.exe")):
            return importlib.reload(paths)

    def tearDown(self):
        importlib.reload(paths)

    def test_source_mode_uses_project_folder(self):
        root = Path(paths.__file__).resolve().parent
        self.assertFalse(paths.FROZEN)
        self.assertEqual(paths.DATA, root)
        self.assertEqual(paths.RES, root)

    def test_frozen_mode_data_beside_exe_resources_inside(self):
        app = Path(tempfile.mkdtemp())
        internal = app / "_internal"
        internal.mkdir()
        (internal / "bts_permissions.json").write_text("{}", encoding="utf-8")
        p = self.reload_frozen(app, internal)
        self.assertTrue(p.FROZEN)
        self.assertEqual(p.DATA, app.resolve())
        self.assertEqual(p.RES, internal.resolve())
        self.assertEqual(p.config("bts_permissions.json"), internal.resolve() / "bts_permissions.json")
        (app / "bts_permissions.json").write_text("{}", encoding="utf-8")
        self.assertEqual(p.config("bts_permissions.json"), app.resolve() / "bts_permissions.json")

    def test_frozen_mode_falls_back_to_localappdata(self):
        app, local = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        with patch.dict("os.environ", {"LOCALAPPDATA": str(local)}), \
             patch.object(Path, "write_text", side_effect=PermissionError("только чтение")):
            p = self.reload_frozen(app, app)
        self.assertEqual(p.DATA, local / "Bina")


class FrozenAutostartTests(unittest.TestCase):
    def test_exe_registers_itself(self):
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(autostart.sys, "executable", r"C:\Apps\BinaApp\Bina.exe"):
            cmd = autostart.command()
        self.assertTrue(cmd.endswith('Bina.exe" --autostart'))
        self.assertNotIn("bina.py", cmd)


class BuildScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dist = self.tmp / "dist"
        (self.dist / "_internal" / "torch").mkdir(parents=True)
        (self.dist / "Bina.exe").write_bytes(b"new")
        (self.dist / "_internal" / "torch" / "lib.dll").write_bytes(b"new")
        self.app = self.tmp / "BinaApp"

    def test_rebuild_replaces_program_but_keeps_data(self):
        (self.app / "_internal").mkdir(parents=True)
        (self.app / "_internal" / "old.dll").write_bytes(b"old")
        (self.app / "Bina.exe").write_bytes(b"old")
        (self.app / "history.jsonl").write_text("моя история", encoding="utf-8")
        build_exe.install_app(self.dist, self.app)
        self.assertEqual((self.app / "Bina.exe").read_bytes(), b"new")
        self.assertFalse((self.app / "_internal" / "old.dll").exists())
        self.assertTrue((self.app / "_internal" / "torch" / "lib.dll").exists())
        self.assertEqual((self.app / "history.jsonl").read_text(encoding="utf-8"), "моя история")

    def test_old_built_in_story_is_kept(self):
        inner = self.app / "_internal"
        inner.mkdir(parents=True)
        (inner / "story_bina.json").write_text('{"life": "личная"}', encoding="utf-8")
        self.assertTrue(build_exe.keep_story(self.app))
        self.assertIn("личная", (self.app / "story.json").read_text(encoding="utf-8"))
        (inner / "story_bina.json").write_text('{"life": "другая"}', encoding="utf-8")
        self.assertFalse(build_exe.keep_story(self.app))  # свою не перезаписывает
        (self.app / "story.json").unlink()
        (inner / "story_bina.json").write_text('{"base": true, "life": "нейтральная"}', encoding="utf-8")
        self.assertFalse(build_exe.keep_story(self.app))

    def test_migration_copies_only_missing_files(self):
        src = self.tmp / "src"
        src.mkdir()
        (src / "memory.txt").write_text("факт из исходников", encoding="utf-8")
        (src / "settings.json").write_text("{}", encoding="utf-8")
        self.app.mkdir()
        (self.app / "memory.txt").write_text("факт из exe", encoding="utf-8")
        copied = build_exe.migrate_data(src, self.app)
        self.assertEqual(copied, ["settings.json"])
        self.assertEqual((self.app / "memory.txt").read_text(encoding="utf-8"), "факт из exe")
        self.assertTrue((src / "settings.json").exists())  # копия, а не перенос

    def test_spec_bundles_every_runtime_resource(self):
        root = Path(build_exe.__file__).resolve().parent
        spec = (root / "bina.spec").read_text(encoding="utf-8")
        for name in ("index.html", "bts_permissions.json", "bina_tools_roots.txt", "bina.ico"):
            self.assertIn(f'"{name}"', spec)
            self.assertTrue((root / name).exists(), name)
        self.assertIn("console=False", spec)


if __name__ == "__main__":
    unittest.main()
