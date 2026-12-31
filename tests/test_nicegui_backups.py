from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import sqlite3

import pytest
from PIL import Image

from inventory_app.ui.backups import create_backup, list_backups, automatic_due, LIMITS
from inventory_app.ui.demo import create_demo
from inventory_app.ui.record_changes import edit_product
from inventory_app.ui.photos import photo_data
from inventory_app.ui.queries import read_database, inventory_snapshot
from inventory_app.ui.seasons import close_season, closing_token


def test_backup_wal_photos_and_restore(tmp_path, monkeypatch):
    db = tmp_path / 'work.db'
    create_demo(db)
    img = BytesIO()
    Image.new('RGB', (12, 12), 'red').save(img, 'PNG')
    edit_product(db, 2, 1, 'Photo', 'M', 100, img.getvalue())
    writer = sqlite3.connect(db)
    try:
        assert writer.execute('PRAGMA journal_mode=WAL').fetchone()[0] == 'wal'
        writer.execute('UPDATE products SET price=123 WHERE id=1')
        writer.commit()
        writer.execute('UPDATE products SET price=456 WHERE id=1')
        copy = create_backup(db, 'automatic') / 'inventory.db'
        writer.rollback()
    finally:
        writer.close()
    with read_database(copy) as conn:
        item = conn.execute('SELECT price,photo_path FROM products WHERE id=1').fetchone()
        assert item['price'] == 123
        assert photo_data(copy, item['photo_path']) == photo_data(db, item['photo_path'])
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert not automatic_due(db)
    assert automatic_due(db, now=datetime.now(timezone.utc)+timedelta(days=2))
    monkeypatch.setitem(LIMITS, 'automatic', 2)
    manual = create_backup(db, 'manual')
    create_backup(db, 'automatic')
    create_backup(db, 'automatic')
    assert not copy.exists()
    assert manual.exists()
    assert len(list_backups(db)) == 3


def test_season_backup_before_mutation_and_failure(tmp_path, monkeypatch):
    db = tmp_path / 'work.db'
    create_demo(db)
    with read_database(db) as conn:
        data = inventory_snapshot(conn, 2)
    expected = {p['id']:p['stock'] for p in data['products']}
    def fail(*args):
        raise OSError('disk full')
    with monkeypatch.context() as patch:
        patch.setattr('inventory_app.ui.seasons.create_backup',fail)
        with pytest.raises(OSError):
            close_season(db, 2, expected, expected_token=closing_token(data))
    with read_database(db) as conn:
        assert inventory_snapshot(conn, 2) == data
    assert close_season(db, 2, expected, expected_token=closing_token(data)) == 3
    backup = list_backups(db)[0]
    assert backup['kind'] == 'before-season'
    with read_database(backup['folder'] / 'inventory.db') as conn:
        assert inventory_snapshot(conn, 2) == data
        assert conn.execute('SELECT count(*) FROM seasons').fetchone()[0] == 2


@pytest.mark.asyncio
async def test_manual_backup_button(tmp_path, monkeypatch):
    from nicegui.testing.user_simulation import user_simulation
    db = tmp_path / 'demo.db'
    create_demo(db)
    monkeypatch.setenv('BUSAUTOM_TEST_DB', str(db))
    async with user_simulation(main_file=Path(__file__).with_name('nicegui_test_app.py')) as user:
        await user.open('/')
        user.find(marker='nav-Настройки').click()
        await user.should_see(marker='manual-backup')
        user.find(marker='manual-backup').click()
        await user.should_see(marker='backup-table', retries=50)
        assert next(iter(user.find(marker='backup-table').elements)).rows[0]['kind'] == 'Ручная'
    assert list_backups(db)[0]['kind'] == 'manual'
