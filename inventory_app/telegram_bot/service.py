"""Persistent drafts and exactly-once owner approval in the inventory transaction."""
from contextlib import contextmanager, closing
from datetime import date
import json
import sqlite3
from pathlib import Path

from inventory_app.core.database import get_active_season_id
from inventory_app.orders.order_service_db import process_orders
from inventory_app.ui.operations import operation_date, validate_items
from .matching import retrieve, validate_lines


@contextmanager
def transaction(path):
    path = Path(path).resolve()
    with closing(sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=5)) as conn:
        conn.row_factory=sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def initialize(path):
    with transaction(path) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS telegram_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            client_name TEXT NOT NULL, username TEXT NOT NULL, raw_text TEXT NOT NULL,
            season_id INTEGER NOT NULL REFERENCES seasons(id), lines TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('draft','pending','approved','rejected','cancelled')),
            order_id INTEGER UNIQUE REFERENCES orders(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(chat_id,message_id))""")


def unpack(row):
    if row is None:
        raise ValueError('Заявка не найдена.')
    data=dict(row)
    data['lines']=json.loads(data['lines'])
    return data


def _get(conn, rid):
    return unpack(conn.execute('SELECT * FROM telegram_requests WHERE id=?',(rid,)).fetchone())


def get(path, rid):
    with transaction(path) as conn:
        return _get(conn,rid)


def find_message(path, chat_id, message_id):
    with transaction(path) as conn:
        row=conn.execute('SELECT * FROM telegram_requests WHERE chat_id=? AND message_id=?',(chat_id,message_id)).fetchone()
        return unpack(row) if row else None


def create_draft(path, chat_id, message_id, name, username, text, lines, rows):
    prepared=[]
    for line in validate_lines(lines):
        choices=retrieve(rows,line['query'],line['size'])
        if not choices:
            raise ValueError(f'Не нашёл «{line["query"]}» размер {line["size"] or "не указан"}. Уточните название, бренд и размер и отправьте заказ заново.')
        prepared.append(dict(line,choices=choices,selected=None))
    with transaction(path) as conn:
        existing=conn.execute('SELECT * FROM telegram_requests WHERE chat_id=? AND message_id=?',(chat_id,message_id)).fetchone()
        if existing:
            return unpack(existing)
        season=get_active_season_id(conn)
        rid=conn.execute('''INSERT INTO telegram_requests(chat_id,message_id,client_name,username,raw_text,season_id,lines,status)
                           VALUES(?,?,?,?,?,?,?,\'draft\')''',
                         (chat_id,message_id,name[:250],username[:250],text,season,json.dumps(prepared,ensure_ascii=False))).lastrowid
        return _get(conn,rid)


def select(path,rid,chat_id,index,pid):
    with transaction(path) as conn:
        draft=_get(conn,rid)
        if draft['chat_id']!=chat_id or draft['status']!='draft':
            raise ValueError('Эта кнопка больше недоступна.')
        next_index=next((i for i,l in enumerate(draft['lines']) if l['selected'] is None),None)
        if next_index!=index:
            return draft
        line=draft['lines'][index]
        candidate=next((p for p in line['choices'] if p['id']==pid),None)
        if candidate is None:
            raise ValueError('Выберите предложенную позицию.')
        line['selected']=candidate
        conn.execute('UPDATE telegram_requests SET lines=? WHERE id=?',(json.dumps(draft['lines'],ensure_ascii=False),rid))
        return draft


def submit(path,rid,chat_id):
    with transaction(path) as conn:
        request=_get(conn,rid)
        if request['chat_id']!=chat_id:
            raise ValueError('Заявка недоступна.')
        if request['status']=='pending':
            return request
        if request['status']!='draft' or any(l['selected'] is None for l in request['lines']):
            raise ValueError('Сначала выберите все товары.')
        if request['season_id']!=get_active_season_id(conn):
            raise ValueError('Сезон изменился. Отправьте заказ заново.')
        conn.execute("UPDATE telegram_requests SET status='pending' WHERE id=?",(rid,))
        request['status']='pending'
        return request


def cancel(path,rid,chat_id):
    with transaction(path) as conn:
        request=_get(conn,rid)
        if request['chat_id']!=chat_id or request['status'] not in ('draft','pending'):
            raise ValueError('Заявку уже нельзя отменить.')
        conn.execute("UPDATE telegram_requests SET status='cancelled' WHERE id=?",(rid,))


def pending(path):
    with transaction(path) as conn:
        return [unpack(r) for r in conn.execute("SELECT * FROM telegram_requests WHERE status='pending' ORDER BY id LIMIT 30")]


def decide(path,rid,actor,owner,approve):
    if actor!=owner:
        raise ValueError('Подтверждать заявки может только владелец.')
    with transaction(path) as conn:
        request=_get(conn,rid)
        if request['status']!='pending':
            return request, False
        if not approve:
            conn.execute("UPDATE telegram_requests SET status='rejected' WHERE id=?",(rid,))
            request['status']='rejected'
            return request, True
        if request['season_id']!=get_active_season_id(conn):
            raise ValueError('Сезон изменился. Отклоните заявку и попросите клиента повторить заказ.')
        combined={}
        for line in request['lines']:
            selected=line['selected']
            pid=selected['id']
            product=conn.execute('SELECT name,size,price,active FROM products WHERE id=?',(pid,)).fetchone()
            if product is None or not product['active'] or any(product[k]!=selected[k] for k in ('name','size','price')):
                raise ValueError(f'Товар №{pid} изменился. Отклоните заявку и попросите повторить заказ.')
            entry=combined.setdefault(pid,dict(product_id=pid,quantity=0,price=selected['price']))
            entry['quantity']+=line['quantity']
        items=validate_items(conn,list(combined.values()),sale=True)
        when=operation_date(conn,request['season_id'],date.today().isoformat())
        ids,info=process_orders(conn,[dict(client_fio=request['client_name'],tg_user=request['username'],date=when,items=items)])
        conn.execute("UPDATE telegram_requests SET status='approved',order_id=? WHERE id=?",(ids[0],rid))
        request.update(status='approved',order_id=ids[0])
        return request, True


def my_requests(path,chat_id):
    with transaction(path) as conn:
        return [unpack(r) for r in conn.execute(
            'SELECT * FROM telegram_requests WHERE chat_id=? ORDER BY id DESC LIMIT 10',(chat_id,))]


def claim_parse(path,chat_id,message_id,daily_limit=100):
    """Persist a budget reservation before any paid API call."""
    with transaction(path) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS telegram_parse_usage (
                        chat_id INTEGER, message_id INTEGER, day TEXT NOT NULL,
                        PRIMARY KEY(chat_id,message_id))""")
        if conn.execute('SELECT 1 FROM telegram_parse_usage WHERE chat_id=? AND message_id=?',(chat_id,message_id)).fetchone():
            raise ValueError('Это сообщение уже обрабатывалось. Если заказ не появился, отправьте его заново.')
        total=conn.execute("SELECT COUNT(*) FROM telegram_parse_usage WHERE day=date('now')").fetchone()[0]
        per_user=conn.execute("SELECT COUNT(*) FROM telegram_parse_usage WHERE day=date('now') AND chat_id=?",(chat_id,)).fetchone()[0]
        if total>=daily_limit or per_user>=15:
            raise ValueError('Дневной лимит ИИ-разбора исчерпан. Обратитесь к владельцу.')
        conn.execute("INSERT INTO telegram_parse_usage VALUES(?,?,date('now'))",(chat_id,message_id))
