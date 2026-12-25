"""Сохранность данных: запись без обрывков, копии за неделю, восстановление, удалённое не остаётся в копиях."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _stubs  # noqa: F401
import engine
import lore
import reminders
import storage


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def copy(self, name, day):
        return self.d / "backups" / day / name

    def test_failed_write_keeps_previous_version(self):
        p = self.d / "mood.json"
        storage.save_text(p, "старое")
        with patch("storage.os.fsync", side_effect=OSError("диск полон")), self.assertRaises(OSError):
            storage.save_text(p, "новое")
        self.assertEqual(p.read_text(encoding="utf-8"), "старое")
        self.assertEqual([x.name for x in self.d.iterdir()], ["mood.json"])

    def test_replace_retries_then_writes_directly(self):
        p = self.d / "mood.json"
        real, calls = storage.os.replace, []

        def busy(a, b):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError
            real(a, b)
        with patch("storage.os.replace", busy), patch("storage.time.sleep"):
            storage.save_text(p, "а")
        self.assertEqual(len(calls), 3)
        with patch("storage.os.replace", side_effect=PermissionError), patch("storage.time.sleep"):
            storage.save_text(p, "б")
        self.assertEqual(p.read_text(encoding="utf-8"), "б")
        self.assertEqual(len(list(self.d.iterdir())), 1)

    def test_broken_state_is_restored_from_last_good_copy(self):
        p = self.d / "bond.json"
        for day, text in (("2026-12-01", '{"v": 1}'), ("2026-12-02", '{"v": 2}'), ("2026-12-03", '{"v":')):
            self.copy("bond.json", day).parent.mkdir(parents=True)
            self.copy("bond.json", day).write_text(text, encoding="utf-8")
        p.write_bytes(b"\x00\x00\x00")
        notes = storage.restore(self.d)
        self.assertEqual(json.loads(p.read_text(encoding="utf-8")), {"v": 2})
        self.assertEqual((self.d / "bond.json.bad").read_bytes(), b"\x00\x00\x00")
        self.assertIn("2026-12-02", notes[0])

    def test_hand_edited_and_good_files_are_not_replaced(self):
        storage.save_text(self.d / "character.json", '{"v": 1}')
        storage.save_text(self.d / "bond.json", '{"v": 1}')
        storage.backup(self.d)
        (self.d / "character.json").write_text("{опечатка", encoding="utf-8")
        storage.save_text(self.d / "bond.json", '{"v": 5}')
        self.assertEqual(storage.restore(self.d), [])
        self.assertEqual((self.d / "character.json").read_text(encoding="utf-8"), "{опечатка")

    def test_backup_once_a_day_and_keeps_week(self):
        storage.save_text(self.d / "memory.txt", "факт\n")
        for i in range(1, 11):
            self.assertEqual(storage.backup(self.d, f"2026-12-{i:02d}"), 1)
            self.assertEqual(storage.backup(self.d, f"2026-12-{i:02d}"), 0)
        self.assertEqual([x.name for x in storage._days(self.d)], [f"2026-12-{i:02d}" for i in range(10, 3, -1)])


class ForgetTests(unittest.TestCase):
    """«Это нельзя отменить» должно быть правдой и для копий."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        for name in ("HISTORY_FILE", "MEMORY_FILE", "TOPIC_FILE", "HIDDEN_FILE"):
            p = patch.object(engine, name, self.d / getattr(engine, name).name)
            p.start()
            self.addCleanup(p.stop)

    def copies(self):
        return "".join(p.read_text(encoding="utf-8") for p in (self.d / "backups").rglob("*") if p.is_file())

    def test_deleted_chat_and_fact(self):
        engine.log("a", "user", "секрет про отпуск")
        engine.log("b", "user", "обычная реплика")
        engine.write_facts(["живёт в Твери", "любит чай"])
        storage.backup(self.d, "2020-01-01")
        storage.backup(self.d)
        engine.delete_session("a", keep_memory=False, export=False)
        engine.write_facts(["любит чай"])
        text = self.copies()
        self.assertNotIn("секрет", text)
        self.assertNotIn("Твери", text)
        self.assertEqual(text.count("обычная реплика"), 2)
        self.assertEqual(text.count("любит чай"), 2)

    def test_clear_all(self):
        engine.log("a", "user", "секрет")
        storage.backup(self.d)
        b = engine.Bina()
        b.run_command("/очистить", "")
        b.pending()
        self.assertNotIn("секрет", self.copies())

    def test_reminder_and_her_story(self):
        r = reminders.Reminders(self.d / "reminders.json")
        story = lore.Lore(self.d / "self_story.json")
        story.facts = [{"text": "секрет"}, {"text": "остаётся"}]
        story._save()
        r.items = [{"id": 1, "text": "секрет", "ts": 1}]
        r.save()
        storage.backup(self.d)
        self.assertIn("секрет", self.copies())
        story.remove(1)
        r.remove(1)
        self.assertNotIn("секрет", self.copies())
        self.assertIn("остаётся", self.copies())

    def test_torn_last_line_does_not_swallow_next_message(self):
        engine.log("a", "user", "первая")
        with engine.HISTORY_FILE.open("ab") as f:
            f.write('{"ts": "2026", "text": "обор'.encode()[:-1])
        engine.log("a", "user", "вторая")
        self.assertEqual([r["text"] for r in engine.read_history()], ["первая", "вторая"])


if __name__ == "__main__":
    unittest.main()
