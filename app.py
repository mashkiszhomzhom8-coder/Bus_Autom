"""Launch BusAutom locally. Write access requires explicit opt-in."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from inventory_app.ui.local_settings import resolve_database


def main():
    parser = argparse.ArgumentParser(description='BusAutom NiceGUI — учёт товаров')
    parser.add_argument('--db', type=Path, help='Выбрать и запомнить рабочую базу')
    parser.add_argument('--demo', action='store_true', help='Временная база с демонстрационными данными')
    parser.add_argument('--write', action='store_true', help='Разрешить запись в выбранную базу')
    parser.add_argument('--port', type=int, default=8080)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    from nicegui import ui, app, run
    from inventory_app.ui.layout import register
    temp = None
    try:
        if args.demo:
            from inventory_app.ui.demo import create_demo
            temp = TemporaryDirectory(prefix='busautom-demo-')
            args.db = Path(temp.name) / 'demo.db'
            create_demo(args.db)
        else:
            try:
                args.db = resolve_database(args.db)
            except (OSError, ValueError) as exc:
                parser.error(str(exc))
        print(f"BusAutom: база {args.db}", flush=True)
        from inventory_app.ui.backups import create_backup, automatic_due
        backup_status = {'error': None}

        def automatic_backup(*, only_due=False):
            try:
                if only_due and not automatic_due(args.db):
                    return
                create_backup(args.db, 'automatic')
                backup_status['error'] = None
            except Exception as exc:
                backup_status['error'] = str(exc)
                print(f'Ошибка резервного копирования: {exc}', flush=True)

        async def scheduled_backup():
            await run.io_bound(automatic_backup, only_due=True)

        # The background job belongs to the server, not each browser tab.
        if args.write or args.demo:
            automatic_backup()
            app.timer(3600, scheduled_backup, immediate=False)
        register(args.db, demo=args.demo, writable=args.write, backup_status=backup_status)
        ui.run(host='127.0.0.1', port=args.port, title='BusAutom', reload=False, show=not args.no_browser)
    finally:
        if temp is not None:
            temp.cleanup()


if __name__ in ('__main__', '__mp_main__'):
    main()
