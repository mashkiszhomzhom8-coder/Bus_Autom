"""Physical stock counts in the active season."""
from datetime import date
from .operations import write_transaction, integer, operation_date
from inventory_app.manual_changes.remain_service import (
    create_inventory_check, insert_inventory_items, update_prod_curr_st, insert_prod_movements,
)


def conduct_inventory(path, season_id, counts, expected, *, full=False):
    """Apply a physical count, comparing against the server-side starting stock.

    Blank/unsubmitted rows do not change stock. Zero is a valid explicit count.
    The entire operation is rolled back if an item changed after opening the draft.
    """
    if not counts:
        raise ValueError('Укажите фактическое количество хотя бы одного товара')
    normalized = {}
    for raw_id, value in counts.items():
        pid = integer(raw_id,'ID товара')
        if pid in normalized:
            raise ValueError('Повторяющийся ID товара')
        normalized[pid] = integer(value,'Фактическое количество',minimum=0)
    with write_transaction(path,season_id) as conn:
        operation_date(conn,season_id,date.today().isoformat())
        current = {r['id']:r['current_stock'] for r in conn.execute('SELECT id,current_stock FROM products')}
        if full and set(normalized)!=set(current):
            raise ValueError('Полная инвентаризация требует фактического количества всех товаров. Каталог мог измениться.')
        changes=[]
        for pid,actual in normalized.items():
            if pid not in current or pid not in expected:
                raise ValueError(f'Товар №{pid} отсутствует в исходном списке')
            if current[pid]!=expected[pid]:
                raise ValueError(f'Наличие товара №{pid} изменилось с момента открытия. Откройте новую проверку.')
            before=current[pid]
            changes.append(dict(product_id=pid,expected_remain=before,actual_remain=actual,difference=actual-before))
        if 'kind' not in {r['name'] for r in conn.execute('PRAGMA table_info(inventory_check)')}:
            conn.execute("ALTER TABLE inventory_check ADD COLUMN kind TEXT NOT NULL DEFAULT 'legacy'")
        check_id=create_inventory_check(conn,season_id)
        conn.execute("UPDATE inventory_check SET kind=? WHERE id=?",('full' if full else 'partial',check_id))
        insert_inventory_items(conn,check_id,changes)
        adjustments=[r for r in changes if r['difference']]
        update_prod_curr_st(conn,adjustments)
        insert_prod_movements(conn,adjustments,season_id,check_id)
        return check_id, len(changes), len(adjustments)
