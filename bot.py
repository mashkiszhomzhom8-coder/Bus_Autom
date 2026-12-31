"""Run the Telegram order bot on the same computer as NiceGUI."""
import argparse
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from inventory_app.ui.local_settings import resolve_database
from inventory_app.telegram_bot.telegram import Bot, Telegram, TelegramError


def load_config():
    file=Path(__file__).with_name('.env')
    if file.exists():
        for line in file.read_text(encoding='utf-8').splitlines():
            if line.strip() and not line.lstrip().startswith('#') and '=' in line:
                key,value=line.split('=',1)
                if key.strip() in {'TELEGRAM_BOT_TOKEN','TELEGRAM_OWNER_ID','OPENAI_API_KEY','OPENAI_MODEL','BOT_DAILY_LIMIT'}:
                    os.environ.setdefault(key.strip(),value.strip().strip('"\''))


def main():
    parser=argparse.ArgumentParser(description='BusAutom Telegram-бот')
    parser.add_argument('--db',type=Path,help='Рабочая база; по умолчанию та же, что в NiceGUI')
    parser.add_argument('--identify',action='store_true',help='Только определить Telegram ID, без обращений к базе')
    parser.add_argument('--demo',action='store_true',help='Безопасная временная тестовая база')
    args=parser.parse_args()
    if args.demo and (args.identify or args.db):
        parser.error('--demo нельзя сочетать с --identify или --db.')
    load_config()
    logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s')
    token=os.environ.get('TELEGRAM_BOT_TOKEN','')
    if not token:
        parser.error('Укажите TELEGRAM_BOT_TOKEN в .env.')
    temp=None
    try:
        owner=None if args.identify else int(os.environ.get('TELEGRAM_OWNER_ID','0'))
        limit=int(os.environ.get('BOT_DAILY_LIMIT','100'))
        if not args.identify and owner<=0:
            raise ValueError('Укажите TELEGRAM_OWNER_ID; для определения ID используйте --identify.')
        if not 1<=limit<=1000:
            raise ValueError('BOT_DAILY_LIMIT должен быть в диапазоне 1–1000.')
        if args.demo:
            from inventory_app.ui.demo import create_demo
            temp=TemporaryDirectory(prefix='busautom-bot-demo-')
            path=Path(temp.name)/'demo.db'
            create_demo(path)
        else:
            path=None if args.identify else resolve_database(args.db)
        api=Telegram(token)
        info=api.call('getMe')
        print(f"Бот @{info['username']} · "+('режим определения ID' if args.identify else f'БД: {path}'),flush=True)
        Bot(api,path,owner,os.environ.get('OPENAI_API_KEY') or None,
            os.environ.get('OPENAI_MODEL') or 'gpt-6-luna',limit).poll()
    except (ValueError,OSError,TelegramError) as exc:
        parser.error(str(exc))
    except KeyboardInterrupt:
        print('Бот остановлен.')
    finally:
        if temp is not None:
            temp.cleanup()


if __name__=='__main__':
    main()
