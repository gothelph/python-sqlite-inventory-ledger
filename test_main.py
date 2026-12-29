import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from main import add_item, connect, history, list_items, move


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "stock.db"
        self.db = connect(self.path)
        self.addCleanup(self.db.close)
        add_item(self.db, "BOOK", "Notebook")

    def test_movements_and_persistence(self):
        move(self.db, "BOOK", 10, "delivery")
        move(self.db, "BOOK", -3, "used")
        self.assertEqual(list_items(self.db)[0]["stock"], 7)
        self.assertEqual([row["delta"] for row in history(self.db, "BOOK")], [-3, 10])
        other = connect(self.path)
        try:
            self.assertEqual(list_items(other)[0]["stock"], 7)
        finally:
            other.close()

    def test_failed_issue_is_atomic(self):
        move(self.db, "BOOK", 2, "delivery")
        with self.assertRaises(ValueError):
            move(self.db, "BOOK", -3, "too much")
        self.assertEqual(list_items(self.db)[0]["stock"], 2)
        self.assertEqual(len(history(self.db, "BOOK")), 1)

    def test_validation_and_duplicates(self):
        with self.assertRaises(sqlite3.IntegrityError):
            add_item(self.db, "BOOK", "Duplicate")
        for sku, delta, reason in [("missing", 1, "ok"), ("../bad", 1, "ok"), ("BOOK", 0, "ok"), ("BOOK", 1, "")]:
            with self.assertRaises(ValueError):
                move(self.db, sku, delta, reason)

    def test_concurrent_issues(self):
        move(self.db, "BOOK", 1, "only one")
        def issue(_):
            db = connect(self.path)
            try:
                try:
                    move(db, "BOOK", -1, "parallel")
                    return "ok"
                except ValueError:
                    return "empty"
            finally:
                db.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(issue, range(2))), ["ok", "empty"])
        self.assertEqual(list_items(self.db)[0]["stock"], 0)


if __name__ == "__main__":
    unittest.main()
