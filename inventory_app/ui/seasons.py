"""Close a season in SQLite without touching Excel or changing stock."""
from datetime import date
from .operations import write_transaction
from .queries import inventory_snapshot


def close_season(path, season_id, expected_stock):
    """Atomically archive the selected season and open the next one.

    expected_stock is the server-side snapshot shown before confirmation.
    Negative balances and inactive products are carried forward unchanged.
    """
    today = date.today().isoformat()
    with write_transaction(path, season_id) as conn:
        data = inventory_snapshot(conn, season_id)
        if data['season']['start_date'] > today:
            raise ValueError('Дата начала сезона ещё не наступила')
        current = {p['id']: p['current_stock'] for p in data['products']}
        if current != expected_stock:
            raise ValueError('Каталог или остатки изменились. Обновите страницу и повторите.')
        mismatches = [p['id'] for p in data['products']
                      if p['calculated_stock'] != p['current_stock']]
        if mismatches:
            raise ValueError('Учётные остатки не совпадают с наличием. Проверьте товары: '
                             + ', '.join(map(str, mismatches[:20])))
        if any(row['date'] > today for key in ('orders', 'supplies', 'inventory', 'movements')
               for row in data[key]):
            raise ValueError('В сезоне есть операции с будущей датой')
        if any(r['name'] == 'end_date' and r['notnull']
               for r in conn.execute('PRAGMA table_info(seasons)')):
            raise ValueError('Старая схема базы: требуется миграция поля seasons.end_date')
        conn.execute("UPDATE seasons SET status='closed', end_date=? WHERE id=?", (today, season_id))
        new_id = conn.execute(
            "INSERT INTO seasons(start_date,end_date,excel_file,status) VALUES(?,NULL,NULL,'active')",
            (today,)).lastrowid
        conn.executemany(
            'INSERT INTO season_opening_stock(season_id,product_id,opening_stock) VALUES(?,?,?)',
            [(new_id, pid, stock) for pid, stock in current.items()])
        # Preserve the legacy opening record, but distinguish it from a physical count.
        if current:
            if 'kind' not in {r['name'] for r in conn.execute('PRAGMA table_info(inventory_check)')}:
                conn.execute("ALTER TABLE inventory_check ADD COLUMN kind TEXT NOT NULL DEFAULT 'legacy'")
            check_id = conn.execute(
                "INSERT INTO inventory_check(season_id,date,kind) VALUES(?,?,'opening')",
                (new_id,today)).lastrowid
            conn.executemany(
                'INSERT INTO inventory_items(inventory_check_id,product_id,expected_remain,actual_remain,difference) VALUES(?,?,?,?,0)',
                [(check_id,pid,stock,stock) for pid,stock in current.items()])
        return new_id
