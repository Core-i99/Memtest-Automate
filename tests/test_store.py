import sqlite3
import tempfile
import unittest
from pathlib import Path

from memtest.store import SCHEMA, Store


class StoreTests(unittest.TestCase):
    def test_database_without_descriptions_is_upgraded(self):
        with tempfile.TemporaryDirectory() as directory:
            db = sqlite3.connect(Path(directory) / 'memtest.db')
            db.executescript(SCHEMA.replace("    description TEXT NOT NULL DEFAULT '',\n", '')
                                   .replace('    shut_down INTEGER NOT NULL DEFAULT 0,\n', ''))
            db.execute("INSERT INTO tests (label, status, started_at) VALUES ('old', 'passed', 1)")
            db.commit()
            db.close()
            for _ in range(2):
                store = Store(directory)
                [test] = store.tests()
                self.assertEqual((test['label'], test['description'], test['shut_down']), ('old', '', 0))
                store.close()


if __name__ == '__main__':
    unittest.main()
