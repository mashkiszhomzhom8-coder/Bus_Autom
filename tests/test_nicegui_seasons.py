import tempfile
import unittest
from pathlib import Path
from inventory_app.core.database import connect_db, create_tables
from inventory_app.ui.seasons import close_season
from inventory_app.ui.queries import inventory_snapshot


class SeasonClosingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.db'
        conn = connect_db(self.path)
        create_tables(conn)
        self.sid = conn.execute("INSERT INTO seasons(start_date,status) VALUES('2020-01-01','active')").lastrowid
        self.pid = conn.execute("INSERT INTO products(name,current_stock,active) VALUES('Test',-3,0)").lastrowid
        conn.execute('INSERT INTO season_opening_stock(season_id,product_id,opening_stock) VALUES(?,?,?)',(self.sid,self.pid,-3))
        conn.commit()
        conn.close()

    def test_close_and_carry_negative_inactive(self):
        new = close_season(self.path,self.sid,{self.pid:-3})
        conn = connect_db(self.path)
        try:
            old = inventory_snapshot(conn,self.sid)
            current = inventory_snapshot(conn,new)
            self.assertEqual(old['season']['status'],'closed')
            self.assertEqual(old['products'][0]['stock'],-3)
            self.assertEqual(current['products'][0]['opening_stock'],-3)
            self.assertEqual(current['products'][0]['stock'],-3)
            self.assertEqual(current['inventory'][0]['kind'],'opening')
            self.assertEqual(current['orders'],[])
            self.assertEqual(current['supplies'],[])
            self.assertEqual(current['movements'],[])
        finally:
            conn.close()

    def test_stale_preview_does_not_close(self):
        with self.assertRaises(ValueError):
            close_season(self.path,self.sid,{self.pid:1})
        conn = connect_db(self.path)
        try:
            self.assertEqual(conn.execute('SELECT status FROM seasons').fetchone()[0],'active')
            self.assertEqual(conn.execute('SELECT count(*) FROM seasons').fetchone()[0],1)
        finally:
            conn.close()

    def test_inconsistent_balance_does_not_close(self):
        conn = connect_db(self.path)
        conn.execute('UPDATE products SET current_stock=2')
        conn.commit()
        conn.close()
        with self.assertRaises(ValueError):
            close_season(self.path,self.sid,{self.pid:2})
