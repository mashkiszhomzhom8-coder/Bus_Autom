"""Reversible changes to the active season, without Excel or xlwings."""
from datetime import date
from .photos import UNCHANGED, change_photo

from inventory_app.manual_changes.products_service import update_product_attributes
from inventory_app.manual_changes.supply_service import (
    process_one_existing_supply, update_products_after_supply_change,
    insert_supply_change_movements,
)
from .operations import write_transaction, checked_text, integer, operation_date, validate_items


def require_row(conn, table, record_id, season_id=None):
    # Table names are fixed by callers, not user input.
    record_id = integer(record_id, 'ID')
    sql = f'SELECT * FROM {table} WHERE id = ?'
    params = [record_id]
    if season_id is not None:
        sql += ' AND season_id = ?'
        params.append(season_id)
    row = conn.execute(sql, params).fetchone()
    if row is None:
        raise ValueError('Запись не найдена в активном сезоне')
    return row


def require_active(row):
    if not row['active']:
        raise ValueError('Сначала восстановите запись')


def check_product_key(conn, product_id, name, size):
    if conn.execute("SELECT id FROM products WHERE name = ? AND COALESCE(size,'') = ? AND id != ? AND active=1",
                    (name, size, product_id)).fetchone():
        raise ValueError('Активный товар с таким названием и размером уже существует')


def edit_product(path, season_id, product_id, name, size, price, photo=UNCHANGED):
    name = checked_text(name, 'Название')
    size = checked_text(size, 'Размер', required=False)
    price = integer(price, 'Цена', minimum=0)
    with write_transaction(path, season_id) as conn:
        row = require_row(conn, 'products', product_id)
        # An inactive item may be prepared (price/photo) before restoring it.
        check_product_key(conn, product_id, name, size)
        update_product_attributes(conn, [{'id': product_id, 'name': name, 'size': size, 'price': price}])
        change_photo(conn, path, product_id, photo)


def set_product_active(path, season_id, product_id, active):
    with write_transaction(path, season_id) as conn:
        row = require_row(conn, 'products', product_id)
        if bool(row['active']) == active:
            raise ValueError('Статус товара уже изменён')
        if active:
            check_product_key(conn, product_id, row['name'], row['size'] or '')
        conn.execute('UPDATE products SET active=? WHERE id=?', (int(active), product_id))
        conn.execute('INSERT INTO change_log(date,product_id,field,old_value,new_value) VALUES(?,?,?,?,?)',
                     (date.today().isoformat(), product_id, 'active', str(row['active']), str(int(active))))


def order_lines(conn, order_id):
    return conn.execute('SELECT product_id,quantity,price_at_moment FROM order_items WHERE order_id=?',
                        (order_id,)).fetchall()


def quantities(items):
    result = {}
    for item in items:
        pid = item['product_id']
        result[pid] = result.get(pid, 0) + item['quantity']
    return result


def order_delta(conn, season_id, order_id, changes):
    for pid, delta in changes.items():
        if not delta:
            continue
        conn.execute('UPDATE products SET current_stock=current_stock+? WHERE id=?', (delta, pid))
        conn.execute('INSERT INTO prod_movement(season_id,product_id,date,type,quantity,source,source_id) VALUES(?,?,?,?,?,?,?)',
                     (season_id, pid, date.today().isoformat(), 'продажа' if delta < 0 else 'отмена_заказа', delta, 'order', order_id))


def set_order_active(path, season_id, order_id, active):
    with write_transaction(path, season_id) as conn:
        row = require_row(conn, 'orders', order_id, season_id)
        if bool(row['active']) == active:
            raise ValueError('Статус заказа уже изменён')
        items = order_lines(conn, order_id)
        if not items:
            raise ValueError('В заказе нет позиций')
        order_delta(conn, season_id, order_id, {pid: -q if active else q for pid, q in quantities(items).items()})
        conn.execute('UPDATE orders SET active=? WHERE id=?', (int(active), order_id))


def edit_order(path, season_id, order_id, client, telegram, when, lines):
    client = checked_text(client, 'Имя клиента')
    telegram = checked_text(telegram, 'Telegram', required=False)
    if not lines:
        raise ValueError('Добавьте хотя бы одну позицию')
    with write_transaction(path, season_id) as conn:
        row = require_row(conn, 'orders', order_id, season_id)
        require_active(row)
        when = operation_date(conn, season_id, when)
        old = order_lines(conn, order_id)
        old_qty = quantities(old)
        old_prices = {}
        for item in old:
            pid = item['product_id']
            if pid in old_prices and old_prices[pid] != item['price_at_moment']:
                raise ValueError('В заказе разные исторические цены одного товара; исправьте отдельно')
            old_prices[pid] = item['price_at_moment']
        new = {}
        prices = {}
        for line in lines:
            pid = integer(line['product_id'], 'ID товара')
            qty = integer(line['quantity'], 'Количество')
            if pid in new:
                raise ValueError('Один товар указан несколько раз')
            product = require_row(conn, 'products', pid)
            if not product['active'] and qty > old_qty.get(pid, 0):
                raise ValueError(f'Товар #{pid} неактивен: нельзя увеличить количество')
            price = old_prices.get(pid, product['price'])
            if line.get('price') is not None and line['price'] != price:
                raise ValueError('Цена изменилась. Откройте заказ заново.')
            new[pid], prices[pid] = qty, price
        order_delta(conn, season_id, order_id, {pid: old_qty.get(pid, 0)-new.get(pid, 0) for pid in old_qty.keys() | new.keys()})
        conn.execute('DELETE FROM order_items WHERE order_id=?', (order_id,))
        conn.executemany('INSERT INTO order_items(order_id,product_id,quantity,price_at_moment) VALUES(?,?,?,?)',
                         [(order_id, pid, qty, prices[pid]) for pid, qty in new.items()])
        total = sum(qty * prices[pid] for pid, qty in new.items())
        conn.execute('UPDATE orders SET client_fio=?,tg_user=?,date=?,total_sum=? WHERE id=?',
                     (client, telegram, when, total, order_id))
        return order_id, total


def ensure_supply_status(conn):
    # Transactional and backward compatible with existing databases.
    if 'active' not in {r['name'] for r in conn.execute('PRAGMA table_info(supply_batch)')}:
        conn.execute('ALTER TABLE supply_batch ADD COLUMN active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))')


def edit_supply(path, season_id, supply_id, when, lines):
    with write_transaction(path, season_id) as conn:
        ensure_supply_status(conn)
        row = require_row(conn, 'supply_batch', supply_id, season_id)
        require_active(row)
        when = operation_date(conn, season_id, when)
        items = validate_items(conn, lines, sale=False)
        process_one_existing_supply(conn, season_id, {'supply_batch_id': supply_id, 'items': items})
        conn.execute('UPDATE supply_batch SET date=? WHERE id=?', (when, supply_id))
        return supply_id


def set_supply_active(path, season_id, supply_id, active):
    with write_transaction(path, season_id) as conn:
        ensure_supply_status(conn)
        row = require_row(conn, 'supply_batch', supply_id, season_id)
        if bool(row['active']) == active:
            raise ValueError('Статус поставки уже изменён')
        items = conn.execute('SELECT product_id,quantity FROM supply_items WHERE supply_batch_id=?', (supply_id,)).fetchall()
        changes = [{'product_id': i['product_id'], 'difference': i['quantity'] if active else -i['quantity']}
                   for i in items if i['quantity']]
        restore = [i['product_id'] for i in items if active and i['quantity'] > 0
                   and not require_row(conn, 'products', i['product_id'])['active']]
        update_products_after_supply_change(conn, changes, restore)
        insert_supply_change_movements(conn, season_id, {'supply_batch_id': supply_id}, changes)
        conn.execute('UPDATE supply_batch SET active=? WHERE id=?', (int(active), supply_id))
