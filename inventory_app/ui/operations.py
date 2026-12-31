"""Transactional entry points for the local UI; no Excel access."""
from contextlib import contextmanager
from .photos import UNCHANGED, change_photo
from datetime import date
from pathlib import Path
import sqlite3

from inventory_app.core.database import get_active_season_id
from inventory_app.orders.order_service_db import process_orders
from inventory_app.manual_changes.supply_service import process_one_new_supply
from inventory_app.products.product_creation_db import (
    initialize_new_products_in_current_season, validate_new_products, insert_products_into_db,
)


@contextmanager
def write_transaction(path, season_id):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError('Файл базы данных не найден')
    conn = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA foreign_keys = ON')
        conn.execute('BEGIN IMMEDIATE')
        if get_active_season_id(conn) != season_id:
            raise ValueError('Операция доступна только в текущем активном сезоне')
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def integer(value, label, minimum=1):
    if isinstance(value, bool) or value is None:
        raise ValueError(f'{label}: введите целое число')
    try:
        result = int(value)
        if isinstance(value, str):
            if str(result) != value.strip():
                raise ValueError()
        elif result != value:
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f'{label}: введите целое число') from None
    if not minimum <= result <= 2_147_483_647:
        raise ValueError(f'{label}: допустимо от {minimum} до 2 147 483 647')
    return result


def checked_text(value, label, required=True):
    text = (value or '').strip()
    if required and not text:
        raise ValueError(f'{label}: заполните поле')
    if len(text) > 250:
        raise ValueError(f'{label}: не более 250 символов')
    return text


def operation_date(conn, season_id, raw):
    try:
        parsed = date.fromisoformat(raw)
    except (ValueError, TypeError):
        raise ValueError('Укажите корректную дату') from None
    start = conn.execute('SELECT start_date FROM seasons WHERE id = ?', (season_id,)).fetchone()[0]
    # The Excel version stores dates in ISO format.
    if parsed < date.fromisoformat(start):
        raise ValueError('Дата операции не может быть раньше начала сезона')
    return parsed.isoformat()


def add_product(path, season_id, name, size, price, photo=UNCHANGED):
    name = checked_text(name, 'Название')
    size = checked_text(size, 'Размер', required=False)
    price = integer(price, 'Цена', minimum=0)
    groups = [{'products': [{'name': name, 'size': size, 'price': price}], 'new_ids': []}]
    with write_transaction(path, season_id) as conn:
        validate_new_products(conn, groups)
        insert_products_into_db(conn, groups)
        initialize_new_products_in_current_season(conn, groups)
        pid = groups[0]['new_ids'][0]
        change_photo(conn, path, pid, photo)
        return pid


def validate_items(conn, lines, *, sale):
    if not lines:
        raise ValueError('Добавьте хотя бы одну позицию')
    seen = set()
    result = []
    for line in lines:
        pid = integer(line['product_id'], 'ID товара')
        quantity = integer(line['quantity'], 'Количество')
        if pid in seen:
            raise ValueError('Один товар указан несколько раз')
        seen.add(pid)
        product = conn.execute('SELECT id, name, size, price, active FROM products WHERE id = ?', (pid,)).fetchone()
        if product is None:
            raise ValueError(f'Товар #{pid} не найден')
        if sale and not product['active']:
            raise ValueError(f'Товар #{pid} неактивен')
        if sale and line.get('price') is not None and line['price'] != product['price']:
            raise ValueError(f'Цена товара #{pid} изменилась. Откройте заказ заново.')
        result.append({'product_id': pid, 'quantity': quantity})
    return result


def add_supply(path, season_id, when, lines):
    with write_transaction(path, season_id) as conn:
        when = operation_date(conn, season_id, when)
        items = validate_items(conn, lines, sale=False)
        result = process_one_new_supply(conn, season_id, {'header': 'Поставка из приложения', 'date': when, 'items': items})
        return result['supply_batch_id']


def add_order(path, season_id, client, telegram, when, lines):
    client = checked_text(client, 'Имя клиента')
    telegram = checked_text(telegram, 'Telegram', required=False)
    with write_transaction(path, season_id) as conn:
        when = operation_date(conn, season_id, when)
        items = validate_items(conn, lines, sale=True)
        ids, info = process_orders(conn, [{'client_fio': client, 'tg_user': telegram,
                                            'date': when, 'items': items}])
        return ids[0], info[0]['total_summ']
