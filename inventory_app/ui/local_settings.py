"""Resolve a single local database without prompting on every launch."""
import json
from pathlib import Path
import sqlite3

from .queries import PROJECT_ROOT, read_database

SETTINGS_PATH = PROJECT_ROOT / '.busautom-local.json'


def resolve_database(explicit=None, *, root=PROJECT_ROOT, settings_path=SETTINGS_PATH):
    """Explicit selection, remembered path, imported catalog, then original DB."""
    if explicit is not None:
        path = Path(explicit).expanduser().resolve()
    elif settings_path.exists():
        try:
            path = Path(json.loads(settings_path.read_text(encoding='utf-8'))['database']).expanduser().resolve()
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ValueError(f'Некорректный файл настроек {settings_path}. Укажите --db заново.') from exc
    else:
        root = Path(root)
        paths = [root / 'real_catalog' / 'real_catalog.db', root / 'inventory.db']
        path = next((p for p in paths if p.is_file()), paths[0]).resolve()

    # Never create a blank file or silently fall back to another database.
    try:
        with read_database(path) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required = {'products', 'seasons', 'season_opening_stock', 'orders', 'order_items',
                        'supply_batch', 'supply_items', 'inventory_check', 'inventory_items', 'prod_movement'}
            if not required <= tables:
                raise ValueError('Файл не является базой BusAutom: отсутствуют необходимые таблицы.')
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise ValueError(f'Не удалось подключить рабочую базу {path}: {exc}. Укажите --db с верным путём.') from exc

    if explicit is not None:
        temporary = settings_path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'database': str(path)}, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(settings_path)
    return path
