"""Read-only queries for the local inventory interface."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import json

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def read_database(path):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Файл базы данных не найден: {path}")
    conn = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA query_only = ON')
        conn.execute('BEGIN')
        yield conn
    finally:
        conn.close()


def rows(conn, sql, params=()):
    return [dict(row) for row in conn.execute(sql, params)]


def season_list(conn):
    return rows(conn, 'SELECT id, start_date, end_date, status FROM seasons ORDER BY start_date DESC, id DESC')


def inventory_snapshot(conn, season_id):
    season = conn.execute('SELECT * FROM seasons WHERE id = ?', (season_id,)).fetchone()
    if season is None:
        raise ValueError('Сезон не найден')
    active = season['status'] == 'active'
    if not active and conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='season_archives'").fetchone():
        archive = conn.execute('SELECT snapshot FROM season_archives WHERE season_id=?', (season_id,)).fetchone()
        if archive is not None:
            return json.loads(archive['snapshot'])
    columns = {row['name'] for row in conn.execute('PRAGMA table_info(products)')}
    photo = 'p.photo_path' if 'photo_path' in columns else 'NULL'
    products = rows(conn, f"""
        SELECT p.id, p.name, p.size, p.price, p.active, p.current_stock,
               {photo} AS photo_path, o.opening_stock
        FROM products p
        LEFT JOIN season_opening_stock o ON o.product_id = p.id AND o.season_id = ?
        ORDER BY p.name COLLATE NOCASE, p.id
    """, (season_id,))
    orders = rows(conn, 'SELECT id, client_fio, tg_user, date, total_sum, active FROM orders WHERE season_id = ? ORDER BY date, id', (season_id,))
    order_items = rows(conn, """
        SELECT i.order_id, i.product_id, i.quantity, i.price_at_moment, p.name, p.size
        FROM order_items i JOIN orders o ON o.id = i.order_id
        JOIN products p ON p.id = i.product_id WHERE o.season_id = ? ORDER BY i.id
    """, (season_id,))
    supply_status = 'active' if 'active' in {r['name'] for r in conn.execute('PRAGMA table_info(supply_batch)')} else '1 AS active'
    supplies = rows(conn, f'SELECT id, date, {supply_status} FROM supply_batch WHERE season_id = ? ORDER BY date, id', (season_id,))
    supply_items = rows(conn, """
        SELECT i.supply_batch_id, i.product_id, i.quantity, i.price_at_moment, p.name, p.size
        FROM supply_items i JOIN supply_batch b ON b.id = i.supply_batch_id
        JOIN products p ON p.id = i.product_id WHERE b.season_id = ? ORDER BY i.id
    """, (season_id,))
    check_kind = "c.kind" if "kind" in {r["name"] for r in conn.execute("PRAGMA table_info(inventory_check)")} else "'legacy'"
    inventory = rows(conn, f"""
        SELECT c.id, c.date, {check_kind} AS kind, i.product_id, p.name, p.size, i.expected_remain,
               i.actual_remain, i.difference
        FROM inventory_check c JOIN inventory_items i ON i.inventory_check_id = c.id
        JOIN products p ON p.id = i.product_id WHERE c.season_id = ? ORDER BY c.id DESC, p.id
    """, (season_id,))
    movements = rows(conn, """
        SELECT m.id, m.date, m.product_id, p.name, p.size, m.type, m.quantity, m.source_id
        FROM prod_movement m JOIN products p ON p.id = m.product_id
        WHERE m.season_id = ? ORDER BY m.id DESC
    """, (season_id,))
    # Use active orders and latest supply items, not the known inconsistent
    # cancellation movement log. Inventory differences include zero initial checks.
    active_orders = {o['id'] for o in orders if o['active']}
    involved = {i['product_id'] for i in order_items + supply_items + inventory + movements}
    def add_by(source, field):
        result = {}
        for item in source:
            pid = item['product_id']
            result[pid] = result.get(pid, 0) + item[field]
        return result
    active_supplies = {s['id'] for s in supplies if s['active']}
    incoming = add_by([i for i in supply_items if i['supply_batch_id'] in active_supplies], 'quantity')
    sold = add_by([i for i in order_items if i['order_id'] in active_orders], 'quantity')
    adjustments = add_by(inventory, 'difference')
    products = [p for p in products if active or p['opening_stock'] is not None or p['id'] in involved]
    for p in products:
        pid = p['id']
        p['supplied'] = incoming.get(pid, 0)
        p['sold'] = sold.get(pid, 0)
        p['adjustment'] = adjustments.get(pid, 0)
        opening = p['opening_stock']
        p['calculated_stock'] = None if opening is None else opening + p['supplied'] - p['sold'] + p['adjustment']
        p['stock'] = p['current_stock'] if active else p['calculated_stock']
        p['status'] = 'Активен' if p['active'] else 'Неактивен'
    return dict(season=dict(season), archive_mode=None if active else 'legacy', products=products, orders=orders, order_items=order_items,
                supplies=supplies, supply_items=supply_items, inventory=inventory, movements=movements)


def summary_grid(data):
    cols = [
        {'field': 'id', 'headerName': 'ID', 'pinned': 'left', 'width': 80},
        {'field': 'name', 'headerName': 'Товар', 'pinned': 'left', 'width': 240},
        {'field': 'size', 'headerName': 'Размер', 'width': 95},
        {'field': 'price', 'headerName': 'Цена, ₽', 'width': 110},
        {'field': 'opening_stock', 'headerName': 'Нач. остаток', 'width': 140},
        {'field': 'adjustment', 'headerName': 'Корректировка', 'width': 145},
        {'field': 'supplied', 'headerName': 'Поступило', 'width': 120},
        {'field': 'stock', 'headerName': 'Наличие', 'width': 105,
         'cellClassRules': {'negative-stock': 'x < 0'}},
    ]
    row_data = [dict(p) for p in data['products']]
    by_id = {p['id']: p for p in row_data}
    for supply in data['supplies']:
        if not supply['active']:
            continue
        field = f"supply_{supply['id']}"
        cols.append({'field': field, 'headerName': f"Поставка №{supply['id']} • {supply['date']}", 'width': 180})
        for item in data['supply_items']:
            if item['supply_batch_id'] == supply['id'] and item['product_id'] in by_id:
                p = by_id[item['product_id']]
                p[field] = p.get(field, 0) + item['quantity']
    for order in data['orders']:
        if not order['active']:
            continue
        field = f"order_{order['id']}"
        cols.append({'field': field, 'headerName': f"Заказ №{order['id']} • {order['client_fio']}", 'width': 210})
        for item in data['order_items']:
            if item['order_id'] == order['id'] and item['product_id'] in by_id:
                p = by_id[item['product_id']]
                p[field] = p.get(field, 0) + item['quantity']
    return cols, row_data
