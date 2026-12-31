"""Explicit demo database: fictional data in a temporary directory only."""
from pathlib import Path
from inventory_app.core.database import connect_db, create_tables
from inventory_app.orders.order_service_db import process_orders
from inventory_app.manual_changes.supply_service import process_one_new_supply


def create_demo(path):
    path = Path(path)
    if path.exists():
        raise FileExistsError(path)
    conn = connect_db(path)
    try:
        create_tables(conn)
        archived = conn.execute("INSERT INTO seasons(start_date,end_date,status) VALUES('2026-09-01','2026-12-01','closed')").lastrowid
        season = conn.execute("INSERT INTO seasons(start_date,status) VALUES('2026-12-01','active')").lastrowid
        items = [('Костюм спортивный', '46', 2400, 12), ('Костюм спортивный', '48', 2400, 10),
                 ('Куртка утеплённая', 'M', 3200, 5), ('Термобельё', 'L', 1500, 3),
                 ('Толстовка', 'XL', 1800, 4), ('Перчатки', 'M', 650, 6)]
        ids = []
        for name, size, price, opening in items:
            pid = conn.execute('INSERT INTO products(name,size,price,current_stock) VALUES(?,?,?,?)', (name,size,price,opening)).lastrowid
            ids.append(pid)
            for sid in (archived, season):
                conn.execute('INSERT INTO season_opening_stock(season_id, product_id, opening_stock) VALUES(?,?,?)', (sid,pid,opening))
        check = conn.execute("INSERT INTO inventory_check(season_id,date) VALUES(?,'2026-12-01')",(season,)).lastrowid
        for pid, item in zip(ids, items):
            conn.execute('INSERT INTO inventory_items(inventory_check_id,product_id,expected_remain,actual_remain,difference) VALUES(?,?,?,?,0)',(check,pid,item[3],item[3]))
        process_one_new_supply(conn, season, {'header':'Поступление','date':'2026-12-05','supply_batch_id':None,'items':[{'product_id':pid,'quantity':q} for pid,q in zip(ids,[15,8,7,0,2,4])]})
        for name, order in [('Демо-клиент 1', [(0,2),(1,1),(3,2)]), ('Демо-клиент 2', [(0,4),(2,2),(3,3)]), ('Демо-клиент 3', [(0,3),(4,6),(5,4)])]:
            process_orders(conn,[{'client_fio':name,'tg_user':'','date':'2026-12-28','items':[{'prod_name':items[i][0],'size':items[i][1],'quantity':q} for i,q in order]}])
        conn.commit()
    finally:
        conn.close()
