from io import BytesIO
import pytest
from openpyxl import load_workbook
from inventory_app.ui.demo import create_demo
from inventory_app.ui.operations import add_supply, add_order, write_transaction
from inventory_app.ui.record_changes import (
    edit_product, set_product_active, edit_order, set_order_active, edit_supply, set_supply_active,
)
from inventory_app.ui.queries import read_database, inventory_snapshot, summary_grid
from inventory_app.ui.excel_export import export_season


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'demo.db'
    create_demo(path)
    return path


def snapshot(db):
    with read_database(db) as conn:
        return inventory_snapshot(conn, 2)


def stock(db, pid=1):
    return next(p['stock'] for p in snapshot(db)['products'] if p['id'] == pid)


def test_product_edit_delete_restore(db):
    edit_product(db, 2, 1, 'Новый костюм', '46', 4000)
    assert stock(db) == 18
    set_product_active(db, 2, 1, False)
    assert stock(db) == 18
    set_product_active(db, 2, 1, True)
    with read_database(db) as conn:
        p = conn.execute('SELECT * FROM products WHERE id=1').fetchone()
        assert (p['name'], p['price'], p['active']) == ('Новый костюм',4000,1)
        assert conn.execute("SELECT COUNT(*) FROM change_log WHERE product_id=1").fetchone()[0] == 4
        assert conn.execute('SELECT price_at_moment FROM order_items WHERE order_id=1 AND product_id=1').fetchone()[0] == 2400


def test_order_edit_cancel_restore(db):
    edit_product(db, 2, 1, 'Костюм спортивный', '46', 4000)
    oid, total = edit_order(db, 2, 1, 'Изменённый клиент', '@test', '2026-12-29',
                            [{'product_id':1,'quantity':4,'price':2400}, {'product_id':3,'quantity':1,'price':3200}])
    assert (oid,total) == (1,12800)
    assert stock(db) == 16
    set_order_active(db, 2, 1, False)
    assert stock(db) == 20
    assert 'order_1' not in {c['field'] for c in summary_grid(snapshot(db))[0]}
    with pytest.raises(ValueError):
        set_order_active(db, 2, 1, False)
    set_order_active(db, 2, 1, True)
    assert stock(db) == 16
    with read_database(db) as conn:
        assert conn.execute("SELECT SUM(quantity) FROM prod_movement WHERE source='order' AND source_id=1 AND product_id=1").fetchone()[0] == -4
    assert all(p['stock']==p['calculated_stock'] for p in snapshot(db)['products'])


def test_supply_edit_delete_restore_old_schema(db):
    before = stock(db)
    edit_supply(db, 2, 1, '2026-12-06', [{'product_id':1,'quantity':20}, {'product_id':2,'quantity':8}])
    assert stock(db) == before + 5
    set_supply_active(db, 2, 1, False)
    assert stock(db) == before - 15
    assert not any(c['field'].startswith('supply_') for c in summary_grid(snapshot(db))[0])
    set_supply_active(db, 2, 1, True)
    assert stock(db) == before + 5
    assert all(p['stock']==p['calculated_stock'] for p in snapshot(db)['products'])
    with read_database(db) as conn:
        assert conn.execute("SELECT SUM(quantity) FROM prod_movement WHERE source='supply_batch' AND source_id=1 AND product_id=1").fetchone()[0] == 20


def test_archive_and_invalid_are_atomic(db):
    before = db.read_bytes()
    with pytest.raises(ValueError):
        set_order_active(db, 1, 1, False)
    with pytest.raises(ValueError):
        set_supply_active(db, 1, 1, False)
    with pytest.raises(ValueError):
        edit_product(db, 2, 1, 'Костюм спортивный','48',1)
    with pytest.raises(ValueError):
        edit_order(db, 2, 1, 'Клиент','', '2026-12-29',[{'product_id':1,'quantity':1},{'product_id':999,'quantity':1}])
    with pytest.raises(ValueError):
        edit_supply(db, 2, 1, '2026-12-29',[{'product_id':1,'quantity':-1}])
    assert db.read_bytes() == before


def test_export_legacy_columns_and_no_mutation(db):
    set_order_active(db, 2, 1, False)
    add_supply(db, 2, '2026-12-29',[{'product_id':1,'quantity':2}])
    edit_product(db, 2, 1, '=unsafe', '46', 2400)
    before = db.read_bytes()
    book = load_workbook(BytesIO(export_season(db, 2)))
    sheet = book['Шаблон прайса']
    assert [sheet.cell(1,i).value for i in range(1,9)] == ['ID','Описание','Опт. ЦЕНА','Фото','Размеры','Поступление исход','Остатки исход','Наличие']
    assert sheet['I1'].value == 'Поступление_#2_2026-12-29'
    assert sheet['U1'].value.startswith('Заказ #2.')
    row = next(r for r in range(2,sheet.max_row+1) if sheet.cell(r,1).value == 1)
    assert sheet.cell(row,2).data_type == 's'
    assert sheet.cell(row,6).value == 15
    assert sheet.cell(row,7).value == 12
    assert sheet.cell(row,8).value == stock(db)
    assert 'Сводный учёт' in book.sheetnames
    assert db.read_bytes() == before
    legacy = load_workbook(BytesIO(export_season(db,1)))
    assert any("Старый архив" in str(cell.value) for cell in legacy["О выгрузке"]["A"])
    assert db.read_bytes() == before


def test_export_large_supply_zone_does_not_overwrite(db):
    for _ in range(15):
        add_supply(db, 2, '2026-12-29',[{'product_id':1,'quantity':1}])
    sheet = load_workbook(BytesIO(export_season(db,2))).active
    assert sheet['W1'].value.startswith('Поступление_#16_')
    assert sheet['X1'].value.startswith('Заказ #1.')
