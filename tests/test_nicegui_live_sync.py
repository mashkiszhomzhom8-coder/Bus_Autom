from datetime import date
from pathlib import Path
import asyncio
import sqlite3

import pytest
from nicegui import ui
from nicegui.testing.user_simulation import user_simulation

from inventory_app.ui.demo import create_demo
from inventory_app.ui.live_sync import DatabaseWatcher
from inventory_app.ui.local_settings import resolve_database
from inventory_app.ui.operations import add_order
from inventory_app.ui.queries import read_database, inventory_snapshot
from inventory_app.ui.seasons import close_season, closing_token


def test_select_remember_and_never_create_wrong_database(tmp_path):
    settings = tmp_path / '.busautom-local.json'
    imported = tmp_path / 'real_catalog' / 'real_catalog.db'
    imported.parent.mkdir()
    original = tmp_path / 'inventory.db'
    create_demo(imported)
    create_demo(original)
    kwargs = dict(root=tmp_path, settings_path=settings)
    assert resolve_database(**kwargs) == imported
    assert resolve_database(original, **kwargs) == original
    assert resolve_database(**kwargs) == original
    missing = tmp_path / 'missing.db'
    with pytest.raises(ValueError):
        resolve_database(missing, **kwargs)
    assert not missing.exists()
    assert resolve_database(**kwargs) == original
    invalid = tmp_path / 'unrelated.db'
    with sqlite3.connect(invalid) as conn:
        conn.execute('CREATE TABLE other (id INTEGER)')
    with pytest.raises(ValueError):
        resolve_database(invalid, **kwargs)
    original.unlink()
    with pytest.raises(ValueError):
        resolve_database(**kwargs)  # not silently fall back to imported catalog


@pytest.mark.parametrize('journal', ['DELETE', 'WAL'])
def test_watcher_detects_only_committed_changes(tmp_path, journal):
    db = tmp_path / 'test.db'
    create_demo(db)
    writer = sqlite3.connect(db)
    writer.execute(f'PRAGMA journal_mode={journal}')
    watcher = DatabaseWatcher(db)
    try:
        version = watcher.version()
        writer.execute('UPDATE products SET price=12 WHERE id=1')
        assert watcher.version() == version
        writer.rollback()
        assert watcher.version() == version
        writer.execute('UPDATE products SET price=13 WHERE id=1')
        writer.commit()
        assert watcher.version() != version
        assert watcher.version() == watcher.version()
        assert not watcher.conn.in_transaction
    finally:
        watcher.close()
        writer.close()
    assert watcher.conn is None


async def eventually(predicate, timeout=7):
    for _ in range(int(timeout / .1)):
        if predicate():
            return
        await asyncio.sleep(.1)
    assert predicate()


@pytest.mark.asyncio
async def test_external_order_refresh_and_preserve_form(tmp_path, monkeypatch):
    db = tmp_path / 'demo.db'
    create_demo(db)
    monkeypatch.setenv('BUSAUTOM_TEST_DB', str(db))
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')
        def stock():
            table = next(iter(user.find(marker='catalog-table').elements))
            return next(p['stock'] for p in table.rows if p['id'] == 1)
        initial = stock()
        add_order(db, 2, 'Внешний заказ', '', date.today().isoformat(), [{'product_id':1,'quantity':2}])
        await eventually(lambda: stock() == initial - 2)
        user.find(marker='create-Товары').click()
        await user.should_see(marker='product-name')
        with user.client:
            field = next(iter(user.find(marker='product-name').elements))
            field.value = 'Незавершённый ввод'
        add_order(db, 2, 'Внешний заказ 2', '', date.today().isoformat(), [{'product_id':1,'quantity':1}])
        await eventually(lambda: 'после закрытия' in next(iter(user.find(marker='sync-status').elements)).text)
        assert not field.is_deleted
        assert field.value == 'Незавершённый ввод'
        assert stock() == initial - 2
        user.find(marker='cancel-product').click()
        await eventually(lambda: stock() == initial - 3)
        user.find(marker='nav-Заказы').click()
        await user.should_see(marker='create-Заказы')
        assert any(row['client_fio'] == 'Внешний заказ 2' for t in user.find(ui.table).elements for row in t.rows)


@pytest.mark.asyncio
async def test_external_close_follows_active_and_preserves_archive_selection(tmp_path, monkeypatch):
    db = tmp_path / 'demo.db'
    create_demo(db)
    monkeypatch.setenv('BUSAUTOM_TEST_DB', str(db))
    def close_current(season):
        with read_database(db) as conn:
            data = inventory_snapshot(conn, season)
        return close_season(db, season, {p['id']:p['stock'] for p in data['products']}, expected_token=closing_token(data))
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')
        selector = next(iter(user.find(marker='season-select').elements))
        assert selector.value == 2
        assert close_current(2) == 3
        await eventually(lambda: selector.value == 3)
        with user.client:
            selector.value = 2
        assert close_current(3) == 4
        await eventually(lambda: 4 in selector.options)
        assert selector.value == 2
        assert not next(iter(user.find(marker='create-Товары').elements)).enabled
