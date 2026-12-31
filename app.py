"""Launch BusAutom locally. No write access to the selected inventory database."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from inventory_app.core.database import DEFAULT_DB_PATH


def main():
    parser = argparse.ArgumentParser(description='BusAutom NiceGUI — просмотр данных')
    parser.add_argument('--db', type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument('--demo', action='store_true', help='Временная база с демонстрационными данными')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    from nicegui import ui
    from inventory_app.ui.layout import register
    temp = None
    try:
        if args.demo:
            from inventory_app.ui.demo import create_demo
            temp = TemporaryDirectory(prefix='busautom-demo-')
            args.db = Path(temp.name) / 'demo.db'
            create_demo(args.db)
        register(args.db, demo=args.demo)
        ui.run(host='127.0.0.1', port=args.port, title='BusAutom', reload=False, show=not args.no_browser)
    finally:
        if temp is not None:
            temp.cleanup()


if __name__ in ('__main__', '__mp_main__'):
    main()
