import sqlite3
import tempfile
import unittest
from pathlib import Path
from inventory_app.ui.demo import create_demo
from inventory_app.ui.queries import read_database, season_list, inventory_snapshot, summary_grid


class TestReadOnly(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'demo.db'
        create_demo(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_missing_does_not_create_file(self):
        missing = self.path.with_name('missing.db')
        with self.assertRaises(FileNotFoundError):
            with read_database(missing):
                pass
        self.assertFalse(missing.exists())

    def test_read_only(self):
        before = self.path.read_bytes()
        with read_database(self.path) as conn:
            self.assertEqual(len(season_list(conn)), 2)
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute('DELETE FROM products')
        self.assertEqual(self.path.read_bytes(), before)

    def test_active_and_archive(self):
        with read_database(self.path) as conn:
            seasons = season_list(conn)
            current = inventory_snapshot(conn, seasons[0]['id'])
            archived = inventory_snapshot(conn, seasons[1]['id'])
        current_by_id = {p['id']: p for p in current['products']}
        self.assertEqual(current_by_id[1]['stock'], 18)
        self.assertEqual(current_by_id[4]['stock'], -2)
        self.assertEqual(len(current['orders']), 3)
        self.assertEqual(len(archived['orders']), 0)
        self.assertEqual(archived['products'][0]['stock'], archived['products'][0]['opening_stock'])
        cols, data = summary_grid(current)
        self.assertEqual(sum(c['field'].startswith('order_') for c in cols), 3)
        self.assertEqual(len(data), 6)
