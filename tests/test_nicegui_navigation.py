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
