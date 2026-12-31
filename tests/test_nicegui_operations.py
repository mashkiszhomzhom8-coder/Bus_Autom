import sqlite3

import pytest

from inventory_app.ui.demo import create_demo
from inventory_app.ui.operations import add_product, add_supply, add_order, write_transaction
from inventory_app.ui.queries import read_database, inventory_snapshot


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'demo.db'
    create_demo(path)
    return path


def test_product_supply_order(db):
    pid = add_product(db, 2, 'Шлем', 'L', 900)
    sid = add_supply(db, 2, '2026-12-29', [{'product_id': pid, 'quantity': 5}])
    oid, total = add_order(db, 2, 'Новый клиент', '@client', '2026-12-30',
                           [{'product_id': pid, 'quantity': 7, 'price': 900}])
    assert total == 6300
    with read_database(db) as conn:
        data = inventory_snapshot(conn, 2)
        p = next(p for p in data['products'] if p['id'] == pid)
        assert (p['opening_stock'], p['supplied'], p['sold'], p['stock']) == (0, 5, 7, -2)
        assert p['calculated_stock'] == -2
        assert any(i['product_id'] == pid and i['difference'] == 0 for i in data['inventory'])
        assert any(s['id'] == sid for s in data['supplies'])
        assert any(o['id'] == oid and o['total_sum'] == 6300 for o in data['orders'])
        assert sorted(m['quantity'] for m in data['movements'] if m['product_id'] == pid) == [-7, 5]


def test_rejected_operations_leave_database_unchanged(db):
    before = db.read_bytes()
    with pytest.raises(ValueError):
        add_product(db, 2, 'Костюм спортивный', '46', 100)
    with pytest.raises(ValueError):
        add_product(db, 1, 'Новый', '', 100)
    with pytest.raises(ValueError):
        add_supply(db, 2, '2026-12-28', [{'product_id': 1, 'quantity': 2}, {'product_id': 999, 'quantity': 1}])
    with pytest.raises(ValueError):
        add_supply(db, 2, '2026-11-28', [{'product_id': 1, 'quantity': 2}])
    for quantity in (0, -1, 1.5, None):
        with pytest.raises(ValueError):
            add_order(db, 2, 'Клиент', '', '2026-12-30', [{'product_id': 1, 'quantity': quantity}])
    with pytest.raises(ValueError):
        add_order(db, 2, 'Клиент', '', '2026-12-30', [{'product_id': 1, 'quantity': 2, 'price': 1}])
    with pytest.raises(ValueError):
        add_order(db, 2, '', '', '2026-12-30', [])
    assert db.read_bytes() == before


def test_rollback_after_actual_write(db):
    before = db.read_bytes()
    with pytest.raises(RuntimeError):
        with write_transaction(db, 2) as conn:
            conn.execute('UPDATE products SET current_stock = 999')
            raise RuntimeError('test rollback')
    assert db.read_bytes() == before


def test_missing_db_is_not_created(tmp_path):
    missing = tmp_path / 'missing.db'
    with pytest.raises(FileNotFoundError):
        add_product(missing, 2, 'Шлем', 'L', 900)
    assert not missing.exists()


def test_supply_reactivates_inactive_product(db):
    with sqlite3.connect(db) as conn:
        conn.execute('UPDATE products SET active=0 WHERE id=1')
    with pytest.raises(ValueError):
        add_order(db, 2, 'Клиент', '', '2026-12-30', [{'product_id': 1, 'quantity': 1}])
    add_supply(db, 2, '2026-12-30', [{'product_id': 1, 'quantity': 1}])
    with read_database(db) as conn:
        assert conn.execute('SELECT active FROM products WHERE id=1').fetchone()[0] == 1
