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


def test_full_cycle_with_archive_report(tmp_path):
    from io import BytesIO
    from PIL import Image
    from openpyxl import load_workbook
    from inventory_app.ui.demo import create_demo
    from inventory_app.ui.queries import read_database
    from inventory_app.ui.operations import add_order, add_supply, add_product
    from inventory_app.ui.inventory import conduct_inventory
    from inventory_app.ui.record_changes import edit_product, set_order_active, set_supply_active, set_product_active
    from inventory_app.ui.seasons import closing_token
    from inventory_app.ui.excel_export import export_season
    from datetime import date
    db = tmp_path / 'cycle.db'
    create_demo(db)
    img = BytesIO()
    Image.new('RGB',(16,16),'red').save(img,'PNG')
    edit_product(db,2,1,'До закрытия','46',2400,img.getvalue())
    set_product_active(db,2,2,False)
    set_order_active(db,2,2,False)
    set_supply_active(db,2,1,False)
    add_supply(db,2,date.today().isoformat(),[dict(product_id=1,quantity=3)])
    add_order(db,2,'Клиент','',date.today().isoformat(),[dict(product_id=1,quantity=1)])
    with read_database(db) as conn:
        before = inventory_snapshot(conn,2)
    conduct_inventory(db,2,{1:7},{1:next(p['stock'] for p in before['products'] if p['id']==1)})
    with read_database(db) as conn:
        before = inventory_snapshot(conn,2)
    expected={p['id']:p['stock'] for p in before['products']}
    new_id=close_season(db,2,expected,expected_token=closing_token(before))
    with read_database(db) as conn:
        archived = inventory_snapshot(conn,2)
        new = inventory_snapshot(conn,new_id)
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    assert archived['archive_mode']=='snapshot'
    assert archived['products']==before['products']
    for key in ('orders','supplies','inventory','movements','order_items','supply_items'):
        assert archived[key]==before[key]
    assert {p['id']:p['opening_stock'] for p in new['products']}==expected
    assert {p['id']:p['stock'] for p in new['products']}==expected
    assert not new['orders'] and not new['supplies'] and not new['movements']
    assert len(new['inventory'])==len(expected)
    assert all(r['kind']=='opening' and r['difference']==0 for r in new['inventory'])
    report=export_season(db,2)
    book=load_workbook(BytesIO(report))
    assert len(book.active._images)==1
    row=next(r for r in book.active.iter_rows(min_row=2) if r[0].value==1)
    assert row[7].value==7
    fresh=load_workbook(BytesIO(export_season(db,new_id))).active
    freshrow=next(r for r in fresh.iter_rows(min_row=2) if r[0].value==1)
    assert (freshrow[5].value,freshrow[6].value,freshrow[7].value)==(0,7,7)
    edit_product(db,new_id,1,'После закрытия','L',999,None)
    add_product(db,new_id,'Новый товар','S',123)
    add_supply(db,new_id,date.today().isoformat(),[dict(product_id=1,quantity=9)])
    with read_database(db) as conn:
        assert inventory_snapshot(conn,2)==archived
    assert export_season(db,2)==report
    import pytest
    with pytest.raises(ValueError):
        close_season(db,2,expected)
    import sqlite3
    with read_database(db) as conn:
        next_preview=inventory_snapshot(conn,new_id)
    next_id=close_season(db,new_id,{p['id']:p['stock'] for p in next_preview['products']})
    with read_database(db) as conn:
        assert conn.execute("SELECT id FROM seasons WHERE status='active'").fetchone()[0]==next_id
        assert conn.execute('SELECT count(*) FROM season_archives').fetchone()[0]==2


def test_token_catches_same_stock_changes(tmp_path):
    from inventory_app.ui.demo import create_demo
    from inventory_app.ui.queries import read_database
    from inventory_app.ui.record_changes import edit_product
    from inventory_app.ui.seasons import closing_token
    import pytest
    db=tmp_path/'demo.db'
    create_demo(db)
    with read_database(db) as conn:
        preview=inventory_snapshot(conn,2)
    edit_product(db,2,1,'Изменено','46',2400)
    before=db.read_bytes()
    with pytest.raises(ValueError,match='изменились'):
        close_season(db,2,{p['id']:p['stock'] for p in preview['products']},expected_token=closing_token(preview))
    assert db.read_bytes()==before


def test_transaction_rolls_back_after_archive_insert(tmp_path):
    from inventory_app.ui.demo import create_demo
    from inventory_app.ui.queries import read_database
    import pytest
    import sqlite3
    db=tmp_path/'demo.db'
    create_demo(db)
    conn=connect_db(db)
    conn.execute("""CREATE TRIGGER reject_new_season BEFORE INSERT ON seasons
                  BEGIN SELECT RAISE(ABORT,'forced failure'); END""")
    conn.commit()
    conn.close()
    with read_database(db) as conn:
        expected={p['id']:p['stock'] for p in inventory_snapshot(conn,2)['products']}
    before=db.read_bytes()
    with pytest.raises(sqlite3.IntegrityError,match='forced failure'):
        close_season(db,2,expected)
    assert db.read_bytes()==before
    with read_database(db) as conn:
        assert conn.execute("SELECT id FROM seasons WHERE status='active'").fetchone()[0]==2
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='season_archives'").fetchone()


def test_legacy_not_null_schema(tmp_path):
    from inventory_app.ui.queries import read_database
    db=tmp_path/'legacy.db'
    conn=connect_db(db)
    conn.execute("""CREATE TABLE seasons(id INTEGER PRIMARY KEY AUTOINCREMENT,
                  start_date TEXT NOT NULL, end_date TEXT NOT NULL, excel_file TEXT,
                  status TEXT NOT NULL CHECK(status IN ('active','closed')))""")
    create_tables(conn)
    sid=conn.execute("INSERT INTO seasons(start_date,end_date,status) VALUES('2020-01-01','','active')").lastrowid
    pid=conn.execute("INSERT INTO products(name,current_stock) VALUES('Пример',5)").lastrowid
    conn.execute('INSERT INTO season_opening_stock(season_id,product_id,opening_stock) VALUES(?,?,5)',(sid,pid))
    conn.commit()
    conn.close()
    next_id=close_season(db,sid,{pid:5})
    with read_database(db) as conn:
        assert conn.execute('SELECT status,end_date FROM seasons WHERE id=?',(next_id,)).fetchone()[:]==('active','')
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()


def test_reject_future_operation(tmp_path):
    from inventory_app.ui.demo import create_demo
    from inventory_app.ui.queries import read_database
    from inventory_app.ui.operations import add_order
    import pytest
    db=tmp_path/'future.db'
    create_demo(db)
    add_order(db,2,'Будущий','', '2099-01-01',[dict(product_id=1,quantity=1)])
    with read_database(db) as conn:
        expected={p['id']:p['stock'] for p in inventory_snapshot(conn,2)['products']}
    before=db.read_bytes()
    with pytest.raises(ValueError,match='периода'):
        close_season(db,2,expected)
    assert db.read_bytes()==before
