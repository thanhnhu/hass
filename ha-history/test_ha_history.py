import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from unittest.mock import patch

loader = SourceFileLoader("ha_history", str(Path(__file__).with_name("ha-history")))
ha_history = module_from_spec(spec_from_loader("ha_history", loader))
loader.exec_module(ha_history)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.disk, self.ram = self.folder / "disk.db", self.folder / "ram.db"
        for name, value in (("DISK", self.disk), ("RAM", self.ram), ("MARK", self.folder / "mark")):
            patcher = patch.object(ha_history, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def record(self, path, rows):
        """Ghi như Home Assistant: chế độ WAL, kết nối còn mở."""
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        db.execute("pragma journal_mode=wal")
        db.execute("create table if not exists states (value)")
        db.executemany("insert into states values (?)", [("x" * 100,)] * rows)
        db.commit()
        return db

    def rows(self, path):
        """Chỉ đọc đúng file này, bỏ qua -wal: phải tự nó đủ dữ liệu."""
        with closing(sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)) as db:
            return db.execute("select count(*) from states").fetchone()[0]

    def test_history_survives_a_reboot(self):
        self.record(self.disk, 10).close()
        ha_history.load()
        running = self.record(self.ram, 5)
        ha_history.save()
        self.assertEqual(self.rows(self.disk), 15)
        self.assertEqual([item.name for item in self.folder.glob("disk.db*")], ["disk.db"])
        self.record(self.ram, 7)
        running.close()
        ha_history.save()
        for item in self.folder.glob("ram.db*"):
            item.unlink()
        (self.folder / "mark").unlink()
        ha_history.load()
        self.assertEqual(self.rows(self.ram), 22)

    def test_first_start_without_history(self):
        ha_history.load()
        ha_history.save()
        self.assertFalse(self.disk.exists())
        self.record(self.ram, 3)
        ha_history.save()
        self.assertEqual(self.rows(self.disk), 3)

    def test_load_does_not_replace_newer_history_in_ram(self):
        self.record(self.disk, 10).close()
        ha_history.load()
        self.record(self.ram, 5).close()
        ha_history.load()
        self.assertEqual(self.rows(self.ram), 15)

    def test_load_after_a_power_cut_while_the_disk_copy_was_in_use(self):
        used = self.record(self.folder / "used.db", 10)
        for suffix in ("", "-wal"):
            shutil.copy(f"{self.folder}/used.db{suffix}", f"{self.disk}{suffix}")
        used.close()
        self.assertTrue(Path(f"{self.disk}-wal").stat().st_size)
        ha_history.load()
        self.assertEqual((self.rows(self.ram), self.rows(self.disk)), (10, 10))
        ha_history.save()

    def test_save_refuses_when_nothing_was_loaded(self):
        self.record(self.disk, 10).close()
        self.record(self.ram, 1)
        with self.assertRaises(SystemExit):
            ha_history.save()
        self.assertEqual(self.rows(self.disk), 10)

    def test_save_refuses_when_the_disk_copy_is_used_directly(self):
        self.record(self.disk, 10).close()
        ha_history.load()
        direct = self.record(self.disk, 5)
        with self.assertRaises(SystemExit):
            ha_history.save()
        direct.close()
        with self.assertRaises(SystemExit):
            ha_history.save()
        self.assertEqual(self.rows(self.disk), 15)

    def test_reading_the_disk_copy_does_not_block_saving(self):
        self.record(self.disk, 10).close()
        ha_history.load()
        self.record(self.ram, 5)
        ha_history.save()
        with closing(sqlite3.connect(f"file:{self.disk}?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("select count(*) from states").fetchone()[0], 15)
        ha_history.save()

    def test_damaged_disk_copy_is_left_alone(self):
        self.disk.write_bytes(b"not a database" * 1000)
        with self.assertRaises(sqlite3.DatabaseError):
            ha_history.load()
        self.record(self.ram, 1)
        with self.assertRaises(SystemExit):
            ha_history.save()
        self.assertEqual(self.disk.read_bytes(), b"not a database" * 1000)

    def test_old_copy_is_kept_when_history_shrinks_a_lot(self):
        self.record(self.disk, 5000).close()
        ha_history.load()
        for item in self.folder.glob("ram.db*"):
            item.unlink()
        self.record(self.ram, 5)
        ha_history.save()
        kept = list(self.folder.glob("disk.db.2*"))
        self.assertEqual((self.rows(self.disk), [self.rows(item) for item in kept]), (5, [5000]))


if __name__ == "__main__":
    unittest.main()
