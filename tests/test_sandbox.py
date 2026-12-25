"""Проверки песочницы — границы записи. Запуск: py -m unittest discover -s tests -v"""
import os
import tempfile
import unittest
from pathlib import Path

import _stubs  # noqa: F401  (добавляет папку проекта в путь поиска модулей)
import sandbox


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bina_sb_"))
        self.root = self.tmp / "disk" / "Bina"
        sandbox.configure(str(self.root))
        self.root = sandbox.root()

    def tearDown(self):
        sandbox.off()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- разметка ----------

    def test_layout_created(self):
        for name in sandbox.LAYOUT:
            self.assertTrue((self.root / name).is_dir(), name)
        self.assertTrue((self.root / "README.txt").exists())

    def test_ensure_layout_is_idempotent(self):
        self.assertEqual(sandbox.ensure_layout(), [])

    # ---------- выключенная песочница ----------

    def test_disabled_blocks_writes(self):
        sandbox.off()
        self.assertFalse(sandbox.enabled())
        with self.assertRaises(sandbox.SandboxError):
            sandbox.area("out", "x.txt")
        self.assertIn("не настроена", sandbox.info())

    def test_bad_path_in_settings_does_not_crash(self):
        sandbox.load("не-полный-путь")
        self.assertFalse(sandbox.enabled())

    def test_load_missing_drive_disables(self):
        sandbox.load(str(self.tmp / "нет-такого-диска" / "Bina"))
        self.assertFalse(sandbox.enabled())

    def test_load_existing_root_enables(self):
        sandbox.load(str(self.root))
        self.assertEqual(sandbox.root(), self.root)

    def test_load_empty_disables(self):
        sandbox.load("")
        self.assertIsNone(sandbox.root())

    # ---------- корень ----------

    def test_relative_root_rejected(self):
        with self.assertRaises(sandbox.SandboxError):
            sandbox.configure("Bina")

    def test_drive_root_rejected(self):
        with self.assertRaises(sandbox.SandboxError):
            sandbox.configure(os.path.abspath(os.sep))

    def test_home_rejected(self):
        with self.assertRaises(sandbox.SandboxError):
            sandbox.configure(str(Path.home()))

    def test_root_containing_program_rejected(self):
        import paths
        with self.assertRaises(sandbox.SandboxError):
            sandbox.configure(str(Path(paths.DATA).parent))

    # ---------- запись внутри ----------

    def test_write_inside_ok(self):
        p = sandbox.write_text(sandbox.area("out", "отчёт.txt"), "привет")
        self.assertEqual(p.read_text(encoding="utf-8"), "привет")

    def test_write_leaves_no_temp_file(self):
        sandbox.write_text(sandbox.area("out", "a.txt"), "1")
        self.assertEqual(list((self.root / "out").glob("*.part*")), [])

    def test_write_bytes_and_read_back(self):
        p = sandbox.write_bytes(sandbox.area("in", "фото.jpg"), b"\xff\xd8\xff")
        self.assertEqual(p.read_bytes(), b"\xff\xd8\xff")

    def test_unknown_area_rejected(self):
        with self.assertRaises(sandbox.SandboxError):
            sandbox.area("нет-такой-папки", "x")

    # ---------- попытки выйти за корень ----------

    def test_dotdot_blocked(self):
        for rel in ("..", "../..", "../секрет.txt", "out/../../секрет.txt"):
            with self.subTest(rel=rel), self.assertRaises(sandbox.PathOutside):
                sandbox.resolve_write(self.root / rel)

    def test_absolute_outside_blocked(self):
        with self.assertRaises(sandbox.PathOutside):
            sandbox.resolve_write(self.tmp / "секрет.txt")

    def test_sibling_with_same_prefix_is_outside(self):
        """D:/Bina_old не должен считаться частью D:/Bina."""
        sibling = Path(str(self.root) + "_old") / "x.txt"
        with self.assertRaises(sandbox.PathOutside):
            sandbox.resolve_write(sibling)

    @unittest.skipIf(os.name == "nt", "симлинки требуют прав администратора")
    def test_symlink_escape_blocked(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        link = self.root / "out" / "наружу"
        link.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(sandbox.PathOutside):
            sandbox.resolve_write(link / "x.txt")

    def test_reserved_device_names_blocked(self):
        for name in ("NUL", "com1.txt", "LPT3"):
            with self.subTest(name=name), self.assertRaises(sandbox.SandboxError):
                sandbox.resolve_write(self.root / "out" / name)

    def test_alternate_data_stream_blocked(self):
        with self.assertRaises(sandbox.SandboxError):
            sandbox.resolve_write(self.root / "out" / "файл.txt:скрытое")

    # ---------- чтение ----------

    def test_read_inside_allowed(self):
        p = sandbox.write_text(sandbox.area("out", "b.txt"), "да")
        self.assertEqual(sandbox.read_text(p), "да")

    def test_read_outside_blocked(self):
        f = self.tmp / "секрет.txt"
        f.write_text("нельзя", encoding="utf-8")
        with self.assertRaises(sandbox.PathOutside):
            sandbox.read_text(f)

    def test_read_program_folder_allowed(self):
        import paths
        f = Path(paths.DATA) / "проверка.txt"
        f.write_text("ок", encoding="utf-8")
        try:
            self.assertEqual(sandbox.read_text(f), "ок")
        finally:
            f.unlink(missing_ok=True)

    # ---------- место на диске ----------

    def test_low_free_space_blocks_write(self):
        saved = sandbox.MIN_FREE_MB
        sandbox.MIN_FREE_MB = 10 ** 9
        try:
            with self.assertRaises(sandbox.SandboxError):
                sandbox.area("out", "x.txt")
        finally:
            sandbox.MIN_FREE_MB = saved

    # ---------- tmp ----------

    def test_clean_tmp_removes_old_keeps_new(self):
        old = sandbox.area("tmp", "старый.txt")
        new = sandbox.area("tmp", "новый.txt")
        old.write_text("x", encoding="utf-8")
        new.write_text("x", encoding="utf-8")
        os.utime(old, (0, 0))
        self.assertEqual(sandbox.clean_tmp(older_than_hours=1), 1)
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_tmp_path_is_inside_sandbox(self):
        self.assertTrue(str(sandbox.tmp_path(".txt")).startswith(str(self.root)))

    # ---------- журнал ----------

    def test_log_is_jsonl_with_unicode(self):
        sandbox.log("файлы.поиск", {"путь": "D:/Bina/in/фото.jpg"}, "ok")
        import json
        last = sandbox.log_path().read_text(encoding="utf-8").strip().splitlines()[-1]
        self.assertTrue(json.loads(last)["args"]["путь"].endswith("фото.jpg"))

    def test_log_limit_and_broken_lines(self):
        for i in range(5):
            sandbox.log("t", {"i": i}, "ok")
        with sandbox.log_path().open("a", encoding="utf-8") as f:
            f.write("это не json\n")
        self.assertEqual(len(sandbox.read_log()), 5)
        self.assertEqual(len(sandbox.read_log(limit=2)), 2)

    def test_log_without_sandbox_is_silent(self):
        sandbox.off()
        sandbox.log("t", {}, "ok")  # не должно падать
        self.assertEqual(sandbox.read_log(), [])

    # ---------- сведения ----------

    def test_info_lists_layout(self):
        text = sandbox.info()
        self.assertIn(str(self.root), text)
        for name in sandbox.LAYOUT:
            self.assertIn(name, text)


if __name__ == "__main__":
    unittest.main()
