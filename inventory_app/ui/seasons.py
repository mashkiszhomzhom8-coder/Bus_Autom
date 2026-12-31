"""Close a season atomically; preserve its original catalog and Excel report."""
from datetime import date
import hashlib
import json
from .operations import write_transaction
from .queries import inventory_snapshot
from .excel_export import render_season
from .photos import photo_data
from .backups import create_backup


def snapshot_json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False)


def closing_token(data):
    """Detect any change to the preview, not just net stock."""
    return hashlib.sha256(snapshot_json(data).encode()).hexdigest()


def closing_errors(data, today):
    errors = []
    if data['season']['status'] != 'active':
        errors.append('Сезон уже закрыт')
    try:
        start = date.fromisoformat(data['season']['start_date'])
        if start > today:
            errors.append('Дата начала сезона ещё не наступила')
        for key in ('orders', 'supplies', 'inventory', 'movements'):
            if any(not start <= date.fromisoformat(row['date']) <= today for row in data[key]):
                errors.append('В сезоне есть операции вне допустимого периода')
                break
    except (ValueError, TypeError):
        errors.append('Некорректная дата сезона или операции')
    mismatches = [p['id'] for p in data['products'] if p['calculated_stock'] != p['current_stock']]
    if mismatches:
        errors.append('Учётные остатки не совпадают с наличием. Проверьте товары: '
                      + ', '.join(map(str, mismatches[:20])))
    return errors


def close_season(path, season_id, expected_stock, *, expected_token=None):
    """Archive and open the next season in one transaction on the selected database."""
    today = date.today()
    close_date = today.isoformat()
    with write_transaction(path, season_id) as conn:
        data = inventory_snapshot(conn, season_id)
        current = {p['id']: p['current_stock'] for p in data['products']}
        if current != expected_stock or (expected_token is not None and closing_token(data) != expected_token):
            raise ValueError('Данные сезона изменились. Обновите страницу и повторите.')
        errors = closing_errors(data, today)
        if errors:
            raise ValueError('\n'.join(errors))

        # BEGIN IMMEDIATE already excludes other writers; copy the committed
        # state through a separate read connection before changing anything.
        create_backup(path, 'before-season')

        # Keep a historical read model and the exact report (including photos).
        # The source records remain in their normal relational tables.
        data['season'].update(status='closed', end_date=close_date)
        data['archive_mode'] = 'snapshot'
        report = render_season(data, lambda photo: photo_data(path, photo))
        conn.execute("""CREATE TABLE IF NOT EXISTS season_archives (
            season_id INTEGER PRIMARY KEY REFERENCES seasons(id),
            snapshot TEXT NOT NULL,
            excel_report BLOB NOT NULL
        )""")
        conn.execute('INSERT INTO season_archives(season_id,snapshot,excel_report) VALUES(?,?,?)',
                     (season_id, snapshot_json(data), report))
        conn.execute("UPDATE seasons SET status='closed', end_date=? WHERE id=?", (close_date, season_id))
        # Old NOT NULL schemas represented an open end date by a placeholder.
        # Avoid rebuilding the parent table (and committing outside this transaction).
        legacy = any(r['name'] == 'end_date' and r['notnull']
                     for r in conn.execute('PRAGMA table_info(seasons)'))
        new_id = conn.execute(
            "INSERT INTO seasons(start_date,end_date,excel_file,status) VALUES(?,?,NULL,'active')",
            (close_date, '' if legacy else None)).lastrowid
        conn.executemany(
            'INSERT INTO season_opening_stock(season_id,product_id,opening_stock) VALUES(?,?,?)',
            [(new_id, pid, stock) for pid, stock in current.items()])
        if current:
            if 'kind' not in {r['name'] for r in conn.execute('PRAGMA table_info(inventory_check)')}:
                conn.execute("ALTER TABLE inventory_check ADD COLUMN kind TEXT NOT NULL DEFAULT 'legacy'")
            check_id = conn.execute(
                "INSERT INTO inventory_check(season_id,date,kind) VALUES(?,?,'opening')",
                (new_id,close_date)).lastrowid
            conn.executemany(
                'INSERT INTO inventory_items(inventory_check_id,product_id,expected_remain,actual_remain,difference) VALUES(?,?,?,?,0)',
                [(check_id,pid,stock,stock) for pid,stock in current.items()])
        return new_id
