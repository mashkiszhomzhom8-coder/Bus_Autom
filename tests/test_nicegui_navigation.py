"""Simulate server-side NiceGUI interactions without a browser."""
from pathlib import Path
import asyncio
import pytest
from nicegui import ui
from nicegui.testing.user_simulation import user_simulation
from inventory_app.ui.demo import create_demo
from inventory_app.ui.layout import PAGES


@pytest.mark.asyncio
async def test_navigation(tmp_path, monkeypatch):
    db = tmp_path / 'demo.db'
    create_demo(db)
    monkeypatch.setenv('BUSAUTOM_TEST_DB', str(db))
    before = db.read_bytes()
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')
        assert any(r['name'] == 'Костюм спортивный' for t in user.find(ui.table).elements for r in t.rows)
        for page in PAGES:
            user.find(marker='nav-' + page.replace(' ', '-')).click()
            await user.should_see(ui.label, content=page)
            await user.should_not_see('Не удалось прочитать данные')
    assert db.read_bytes() == before


@pytest.mark.asyncio
async def test_manual_forms(tmp_path, monkeypatch):
    from inventory_app.ui.queries import read_database, inventory_snapshot
    db = tmp_path / 'demo.db'
    create_demo(db)
    monkeypatch.setenv('BUSAUTOM_TEST_DB', str(db))
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')
        user.find(marker='create-Товары').click()
        await user.should_see('Новый товар')
        with user.client:
            next(iter(user.find(marker='product-name').elements)).value = 'Шлем тест'
            next(iter(user.find(marker='product-size').elements)).value = 'L'
            next(iter(user.find(marker='product-price').elements)).value = 900
        user.find(marker='save-operation').click()
        await user.should_not_see(marker='product-name')
        user.find(marker='nav-Поставки').click()
        await user.should_see(marker='create-Поставки')
        user.find(marker='create-Поставки').click()
        await user.should_see('Новая поставка')
        with user.client:
            next(iter(user.find(marker='line-product').elements)).value = 7
            next(iter(user.find(marker='line-quantity').elements)).value = 5
        user.find(marker='add-line').click()
        await asyncio.sleep(.1)
        user.find(marker='save-operation').click()
        await user.should_not_see(marker='line-product')
        user.find(marker='nav-Заказы').click()
        await user.should_see(marker='create-Заказы')
        user.find(marker='create-Заказы').click()
        await user.should_see('Новый заказ')
        with user.client:
            next(iter(user.find(marker='order-client').elements)).value = 'Тест'
            next(iter(user.find(marker='line-product').elements)).value = 7
            next(iter(user.find(marker='line-quantity').elements)).value = 2
        user.find(marker='add-line').click()
        await asyncio.sleep(.1)
        user.find(marker='save-operation').click()
        await user.should_not_see(marker='line-product')
    with read_database(db) as conn:
        p = next(p for p in inventory_snapshot(conn, 2)['products'] if p['id'] == 7)
        assert p['stock'] == 3



@pytest.mark.asyncio
async def test_theme_and_archive(tmp_path, monkeypatch):
    from nicegui.elements.dark_mode import DarkMode
    db = tmp_path / 'demo.db'
    create_demo(db)
    monkeypatch.setenv('BUSAUTOM_TEST_DB', str(db))
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')
        user.find(marker='theme-switch').click()
        await asyncio.sleep(.1)
        assert next(iter(user.find(DarkMode).elements)).value is True
        with user.client:
            next(iter(user.find(marker='season-select').elements)).value = 1
        await asyncio.sleep(.1)
        assert not next(iter(user.find(marker='create-Товары').elements)).enabled
        user.find(marker='theme-switch').click()
        await asyncio.sleep(.1)
        assert next(iter(user.find(DarkMode).elements)).value is False


@pytest.mark.asyncio
async def test_real_db_readonly(tmp_path, monkeypatch):
    db = tmp_path / 'demo.db'
    create_demo(db)
    before = db.read_bytes()
    monkeypatch.setenv('BUSAUTOM_TEST_DB', str(db))
    monkeypatch.setenv('BUSAUTOM_TEST_READONLY', '1')
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')
        assert not next(iter(user.find(marker='create-Товары').elements)).enabled
        user.find(marker='nav-Заказы').click()
        await user.should_see(marker='create-Заказы')
        assert not next(iter(user.find(marker='create-Заказы').elements)).enabled
    assert db.read_bytes() == before


@pytest.mark.asyncio
async def test_edit_cancel_restore_ui(tmp_path, monkeypatch):
    from inventory_app.ui.queries import read_database
    db = tmp_path / 'demo.db'
    create_demo(db)
    monkeypatch.setenv('BUSAUTOM_TEST_DB', str(db))
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')

        async def open_record(pid):
            table = next(t for t in user.find(ui.table).elements if any(r.get('id') == pid for r in t.rows))
            row = next(r for r in table.rows if r['id'] == pid)
            user.find(ui.table).trigger('selection', {'added':True,'rows':[row],'keys':[pid]})
            await user.should_see(marker='toggle-record')

        await open_record(1)
        user.find(marker='edit-record').click()
        await user.should_see(marker='product-price')
        with user.client:
            next(iter(user.find(marker='product-price').elements)).value = 4100
        user.find(marker='save-operation').click()
        await user.should_not_see(marker='product-price')
        await open_record(1)
        user.find(marker='toggle-record').click()
        await user.should_see(marker='confirm-status')
        user.find(marker='confirm-status').click()
        await user.should_not_see(marker='confirm-status')
        await open_record(1)
        await user.should_see(marker='edit-record')
        user.find(marker='toggle-record').click()
        await user.should_see(marker='confirm-status')
        user.find(marker='confirm-status').click()
        await user.should_not_see(marker='confirm-status')
        user.find(marker='nav-Заказы').click()
        await user.should_see(marker='create-Заказы')
        await open_record(1)
        user.find(marker='edit-record').click()
        await user.should_see(marker='order-client')
        with user.client:
            next(iter(user.find(marker='order-client').elements)).value = 'Обновлённый клиент'
        user.find(marker='save-operation').click()
        await user.should_not_see(marker='order-client')
        user.find(marker='nav-Поставки').click()
        await user.should_see(marker='create-Поставки')
        await open_record(1)
        user.find(marker='toggle-record').click()
        await user.should_see(marker='confirm-status')
        user.find(marker='confirm-status').click()
        await user.should_not_see(marker='confirm-status')
        user.find(marker='nav-Сводный-учёт').click()
        await user.should_see(marker='export-season')
        assert next(iter(user.find(marker='export-season').elements)).enabled
    with read_database(db) as conn:
        assert tuple(conn.execute('SELECT price,active FROM products WHERE id=1').fetchone()) == (4100,1)
        assert conn.execute('SELECT client_fio FROM orders WHERE id=1').fetchone()[0] == 'Обновлённый клиент'
        assert conn.execute('SELECT active FROM supply_batch WHERE id=1').fetchone()[0] == 0


@pytest.mark.asyncio
async def test_catalog_all_and_inventory_form(tmp_path, monkeypatch):
    from inventory_app.ui.operations import add_product
    from inventory_app.ui.queries import read_database
    db=tmp_path/'demo.db'
    create_demo(db)
    for n in range(30):
        add_product(db,2,f'Товар {n}','M',100)
    monkeypatch.setenv('BUSAUTOM_TEST_DB',str(db))
    # Simulate the edited client grid; the backend must still validate and write it.
    async def edited_data(self, **kwargs):
        return [dict(id=1,actual=0),dict(id=2,actual=12)]
    monkeypatch.setattr(ui.aggrid,'get_client_data',edited_data)
    async def stop_editing(self,*args,**kwargs):
        return None
    monkeypatch.setattr(ui.aggrid,'run_grid_method',stop_editing)
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')
        table=next(iter(user.find(marker='catalog-table').elements))
        assert len(table.rows)==36
        assert table.pagination['rowsPerPage']==0
        user.find(marker='nav-Инвентаризация').click()
        await user.should_see(marker='new-inventory')
        user.find(marker='new-inventory').click()
        await user.should_see(marker='inventory-grid')
        user.find(marker='inventory-preview').click()
        await user.should_see(marker='inventory-confirm')
        user.find(marker='inventory-confirm').click()
        await user.should_not_see(marker='inventory-confirm')
    with read_database(db) as conn:
        assert conn.execute('SELECT current_stock FROM products WHERE id=1').fetchone()[0]==0
        assert conn.execute('SELECT current_stock FROM products WHERE id=2').fetchone()[0]==12


@pytest.mark.asyncio
async def test_season_closing_ui(tmp_path, monkeypatch):
    from inventory_app.ui.queries import read_database, inventory_snapshot
    db=tmp_path/'demo.db'
    create_demo(db)
    monkeypatch.setenv('BUSAUTOM_TEST_DB',str(db))
    before=db.read_bytes()
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')
        user.find(marker='nav-Сезоны').click()
        await user.should_see(marker='close-season')
        user.find(marker='close-season').click()
        await user.should_see(marker='confirm-close-season')
        assert not next(iter(user.find(marker='confirm-close-season').elements)).enabled
        user.find(marker='cancel-close-season').click()
        await user.should_not_see(marker='confirm-close-season')
        assert db.read_bytes()==before
        user.find(marker='close-season').click()
        await user.should_see(marker='close-season-ack')
        user.find(marker='close-season-ack').click()
        await asyncio.sleep(.1)
        assert next(iter(user.find(marker='confirm-close-season').elements)).enabled
        user.find(marker='confirm-close-season').click()
        await user.should_not_see(marker='confirm-close-season', retries=50)
        select=next(iter(user.find(marker='season-select').elements))
        assert select.value==3
        with user.client:
            select.value=2
        await asyncio.sleep(.1)
        assert not next(iter(user.find(marker='close-season').elements)).enabled
        user.find(marker='nav-Сводный-учёт').click()
        await user.should_see(marker='export-season')
        assert next(iter(user.find(marker='export-season').elements)).enabled
    with read_database(db) as conn:
        assert inventory_snapshot(conn,2)['archive_mode']=='snapshot'
        assert inventory_snapshot(conn,3)['season']['status']=='active'
