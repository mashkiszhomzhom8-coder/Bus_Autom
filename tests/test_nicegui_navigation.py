"""Simulate server-side NiceGUI interactions without a browser."""
from pathlib import Path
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
            user.find(ui.button, content=page).click()
            await user.should_see(ui.label, content=page)
            await user.should_not_see('Не удалось прочитать данные')
    assert db.read_bytes() == before
