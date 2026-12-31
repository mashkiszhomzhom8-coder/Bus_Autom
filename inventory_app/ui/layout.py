"""Local NiceGUI dashboard. No business mutations in iteration one."""
from pathlib import Path
import base64
import mimetypes
import sqlite3

from nicegui import ui
from .queries import PROJECT_ROOT, read_database, season_list, inventory_snapshot, summary_grid

PAGES = {
    'Главная': 'dashboard', 'Товары': 'inventory_2', 'Сводный учёт': 'table_chart',
    'Заказы': 'shopping_cart', 'Поставки': 'local_shipping', 'Инвентаризация': 'fact_check',
    'Сезоны': 'calendar_month', 'Отчёты': 'bar_chart', 'Настройки': 'settings',
}

CSS = """
body { background:#f3f5f8; color:#203247; font-family:Inter,Arial,sans-serif; }
.nicegui-content { padding: 24px 28px !important; }
.q-drawer { background:#152a40 !important; color:white; }
.q-drawer .q-btn { text-transform:none; }
.q-table thead th { background:#edf2f7; font-weight:600; color:#4b6176; }
.q-table tbody tr:hover { background:#f1f6fc; }
.q-card { border:1px solid #e0e6ee; box-shadow:0 2px 6px #17314b08; border-radius:12px; }
.negative-stock { color:#b42318; font-weight:700; background:#fff0ee; }
"""


def fmt_money(value):
    return f'{value:,.0f}'.replace(',', ' ') + ' ₽'


def photo_data(path):
    if not path:
        return None
    root = (PROJECT_ROOT / 'assets' / 'products').resolve()
    # Existing paths may be relative to the project or the photo directory.
    candidate = (PROJECT_ROOT / path).resolve()
    if not candidate.is_relative_to(root):
        candidate = (root / path).resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        return None
    mime = mimetypes.guess_type(candidate)[0]
    if mime not in ('image/png', 'image/jpeg', 'image/webp', 'image/gif'):
        return None
    try:
        if candidate.stat().st_size > 5_000_000:
            return None
        return f'data:{mime};base64,' + base64.b64encode(candidate.read_bytes()).decode()
    except OSError:
        return None


def grid_table(records, fields, *, row_key='id', detail=None):
    columns = [{'name': field, 'label': label, 'field': field, 'sortable': True,
                'align': 'left'} for field, label in fields]
    with ui.column().classes('w-full gap-2'):
        search = ui.input(placeholder='Поиск по таблице').props('outlined dense clearable').classes('w-full max-w-sm')
        table = ui.table(columns=columns, rows=records, row_key=row_key, pagination=15,
                         selection='single' if detail else None).classes('w-full')
        search.bind_value_to(table, 'filter')
        if detail:
            table.on_select(lambda e: detail(e.selection[0]) if e.selection else None)
        return table


def item_dialog(title, entries, fields):
    with ui.dialog() as dialog, ui.card().classes('w-full max-w-3xl'):
        ui.label(title).classes('text-xl font-semibold')
        grid_table(entries, fields, row_key='line_id')
        ui.button('Закрыть', on_click=dialog.close).props('flat').classes('self-end')
    dialog.open()


def register(db_path, demo=False):
    @ui.page('/')
    def index():
        ui.colors(primary='#365b82', secondary='#5d7591', accent='#267e75', positive='#20845e', negative='#b42318')
        ui.add_css(CSS)
        state = {'page': 'Товары', 'season': None}
        try:
            with read_database(db_path) as conn:
                seasons = season_list(conn)
            error = None
        except (sqlite3.Error, OSError, ValueError) as exc:
            seasons, error = [], str(exc)
        labels = {s['id']: f"Сезон №{s['id']} • {s['start_date']} — {s['end_date'] or 'сейчас'}"
                  + (' · активный' if s['status']=='active' else ' · архив') for s in seasons}
        state['season'] = next((s['id'] for s in seasons if s['status']=='active'), seasons[0]['id'] if seasons else None)

        def set_page(name):
            state['page'] = name
            nav.refresh()
            content.refresh()

        def set_season(e):
            state['season'] = e.value
            content.refresh()

        with ui.left_drawer(value=True, fixed=True).props('width=232').classes('p-4'):
            with ui.row().classes('items-center gap-3 mb-8'):
                ui.icon('inventory_2', size='32px').classes('text-blue-200')
                with ui.column().classes('gap-0'):
                    ui.label('BusAutom').classes('text-xl font-bold')
                    ui.label('Товарный учёт').classes('text-xs text-blue-200')

            @ui.refreshable
            def nav():
                with ui.column().classes('w-full gap-1'):
                    for name, icon in PAGES.items():
                        btn = ui.button(name, icon=icon, on_click=lambda n=name: set_page(n)).props('no-caps align=left unelevated').classes('w-full justify-start rounded-lg py-2')
                        if name == state['page']:
                            btn.classes('bg-blue-9 text-white')
                        else:
                            btn.props('flat color=white')
            nav()
            ui.space()
            ui.label('BusAutom 2.0').classes('text-xs text-blue-200')

        with ui.header().classes('bg-white text-slate-800 border-b items-center px-6 gap-4'):
            ui.label('Управление складом').classes('font-semibold text-lg')
            ui.space()
            if labels:
                ui.select(labels, value=state['season'], on_change=set_season).props('outlined dense options-dense').classes('w-80')
            ui.button(icon='refresh', on_click=lambda: content.refresh()).props('flat round').tooltip('Обновить данные')

        @ui.refreshable
        def content():
            with ui.row().classes('w-full items-center justify-between mb-1'):
                ui.label(state['page']).classes('text-3xl font-semibold')
                ui.badge('Демонстрационные данные' if demo else 'Только просмотр').props('outline color=primary')
            if error or state['season'] is None:
                with ui.card().classes('w-full p-5'):
                    ui.label('Данные недоступны').classes('text-xl font-semibold')
                    ui.label(error or 'В базе данных нет сезонов.')
                    ui.label('Укажите существующий файл через --db или запустите python app.py --demo.').classes('text-sm text-slate-500')
                return
            try:
                with read_database(db_path) as conn:
                    data = inventory_snapshot(conn, state['season'])
            except (sqlite3.Error, OSError, ValueError) as exc:
                ui.label(f'Не удалось прочитать данные: {exc}').classes('text-red-700')
                return
            active = data['season']['status']=='active'
            if not active:
                ui.label('Архив: остатки рассчитаны по данным сезона; названия, цены каталога и статусы товаров — текущие.').classes('text-sm text-amber-800')
            page = state['page']
            products = data['products']
            orders = data['orders']
            valid_orders = [o for o in orders if o['active']]
            if page == 'Главная':
                with ui.grid(columns=4).classes('w-full gap-4'):
                    for label, value, icon in [
                        ('Товарных позиций',len(products),'inventory_2'),
                        ('Проведённых заказов',len(valid_orders),'shopping_cart'),
                        ('Сумма заказов',fmt_money(sum(o['total_sum'] for o in valid_orders)),'payments'),
                        ('Отрицательное наличие',sum(p['stock'] is not None and p['stock'] < 0 for p in products),'warning_amber')]:
                        with ui.card().classes('p-5 gap-2'):
                            ui.icon(icon,size='28px').classes('text-blue-8')
                            ui.label(label).classes('text-sm text-slate-500')
                            ui.label(str(value)).classes('text-2xl font-semibold')
                with ui.card().classes('w-full p-4'):
                    ui.label('Последние заказы').classes('text-lg font-semibold')
                    order_table(data, orders[-10:][::-1])
            elif page == 'Товары':
                status = ui.select(['Все','Активные','Неактивные'], value='Все', label='Статус').props('outlined dense').classes('w-48')
                with ui.card().classes('w-full p-4'):
                    records = [dict(p, photo=photo_data(p['photo_path'])) for p in products]
                    def product_detail(p):
                        with ui.dialog() as dialog, ui.card().classes('w-96'):
                            if p.get('photo'):
                                ui.image(p['photo']).classes('w-40 h-40 self-center').props('fit=contain')
                            ui.label(p['name']).classes('text-xl font-semibold')
                            ui.label(f"ID {p['id']} · Размер {p['size'] or '—'}")
                            for label, value in [('Цена',fmt_money(p['price'])),('Стартовый остаток',p['opening_stock']),
                                                 ('Поступило',p['supplied']),('Продано',p['sold']),('Корректировка',p['adjustment']),('Наличие',p['stock'])]:
                                with ui.row().classes('w-full justify-between'):
                                    ui.label(label).classes('text-slate-500')
                                    ui.label(str(value) if value is not None else '—').classes('font-semibold')
                            ui.button('Закрыть', on_click=dialog.close).props('flat').classes('self-end')
                        dialog.open()
                    table = grid_table(records,[('photo','Фото'),('id','ID'),('name','Наименование'),('size','Размер'),('price','Цена, ₽'),('stock','Наличие'),('status','Статус')],detail=product_detail)
                    table.add_slot('body-cell-photo','''<q-td :props="props"><q-img v-if="props.row.photo" :src="props.row.photo" fit="contain" style="width:48px;height:48px" /><q-icon v-else name="image_not_supported" size="24px" color="grey-5" /></q-td>''')
                    table.add_slot('body-cell-stock','''<q-td :props="props"><span :class="props.value < 0 ? 'text-red-8 text-weight-bold' : 'text-weight-medium'">{{ props.value ?? '—' }}</span></q-td>''')
                    def filter_status(e):
                        table.rows = [p for p in records if e.value=='Все' or bool(p['active'])==(e.value=='Активные')]
                        table.selected = []
                        table.update()
                    status.on_value_change(filter_status)
                    ui.label('Выберите строку, чтобы открыть карточку товара. Фото появятся после их переноса из Excel.').classes('text-xs text-slate-500')
            elif page == 'Сводный учёт':
                with ui.card().classes('w-full p-4 gap-3'):
                    cols, records = summary_grid(data)
                    cols.insert(0, {'field':'photo_html','headerName':'Фото','pinned':'left','width':74,'sortable':False,'filter':False})
                    for record in records:
                        image = photo_data(record['photo_path'])
                        record['photo_html'] = f'<img src="{image}" alt="Фото" style="height:40px;width:40px;object-fit:contain">' if image else '—'
                    ui.label('Учёт товаров и операций за выбранный сезон').classes('text-sm text-slate-600')
                    search = ui.input(placeholder='Поиск по сводному учёту').props('outlined dense clearable').classes('w-full max-w-sm')
                    ag = ui.aggrid({'columnDefs':cols,'rowData':records,'defaultColDef':{'sortable':True,'resizable':True,'filter':True,'editable':False},
                                    'animateRows':False,'rowHeight':48}, html_columns=[0]).classes('w-full h-[560px]')
                    search.on_value_change(lambda e: ag.run_grid_method('setGridOption','quickFilterText',e.value or ''))
                    ui.label('Заказы показаны только проведённые. Прокрутите вправо для просмотра всех операций.').classes('text-xs text-slate-500')
            elif page == 'Заказы':
                with ui.card().classes('w-full p-4'):
                    order_table(data, orders[::-1])
            elif page == 'Поставки':
                def supply_detail(row):
                    items = [dict(i,line_id=n) for n,i in enumerate(data['supply_items']) if i['supply_batch_id']==row['id']]
                    item_dialog(f"Поставка №{row['id']}", items,[('name','Товар'),('size','Размер'),('quantity','Количество'),('price_at_moment','Цена, ₽')])
                records = [dict(s,quantity=sum(i['quantity'] for i in data['supply_items'] if i['supply_batch_id']==s['id'])) for s in data['supplies']]
                with ui.card().classes('w-full p-4'):
                    grid_table(records,[('id','Номер'),('date','Дата'),('quantity','Единиц товара')],detail=supply_detail)
            elif page == 'Инвентаризация':
                with ui.card().classes('w-full p-4'):
                    ui.label('История проверок (поля прежнего Excel-учёта)').classes('text-lg font-medium')
                    grid_table([dict(i,line_id=n) for n,i in enumerate(data['inventory'])],
                               [('id','Проверка'),('date','Дата'),('name','Товар'),('size','Размер'),('expected_remain','Было'),('actual_remain','Стало'),('difference','Разница')],row_key='line_id')
            elif page == 'Сезоны':
                with ui.card().classes('w-full p-4'):
                    grid_table([dict(s,status_label='Активный' if s['status']=='active' else 'Закрыт') for s in seasons],
                               [('id','Номер'),('start_date','Начало'),('end_date','Окончание'),('status_label','Статус')],
                               detail=lambda s: ui.notify('Выберите сезон в верхнем списке для просмотра'))
            elif page == 'Отчёты':
                with ui.card().classes('w-full p-4'):
                    ui.label('Журнал движений товара').classes('text-lg font-semibold')
                    ui.label('Исторический журнал отображается без исправления данных. Выгрузка в Excel — следующий этап.').classes('text-sm text-slate-500')
                    grid_table(data['movements'],[('id','ID'),('date','Дата'),('name','Товар'),('size','Размер'),('type','Операция'),('quantity','Количество'),('source_id','Источник')])
            else:
                with ui.card().classes('w-full p-5 gap-4'):
                    ui.label('Хранилище').classes('text-xl font-semibold')
                    ui.label(str(Path(db_path).resolve())).classes('break-all text-sm')
                    ui.label('Подключение: SQLite, только чтение')
                    ui.separator()
                    ui.label('Резервное копирование и интеграция Telegram').classes('font-medium')
                    ui.label('Будут подключены после согласования интерфейса.').classes('text-sm text-slate-500')

        content()


def order_table(data, orders):
    def order_detail(row):
        items = [dict(i,line_id=n) for n,i in enumerate(data['order_items']) if i['order_id']==row['id']]
        item_dialog(f"Заказ №{row['id']} — {row['client_fio']}",items,
                    [('name','Товар'),('size','Размер'),('quantity','Количество'),('price_at_moment','Цена, ₽')])
    records=[dict(o,status='Проведён' if o['active'] else 'Отменён') for o in orders]
    return grid_table(records,[('id','Номер'),('client_fio','Клиент'),('date','Дата'),('total_sum','Сумма, ₽'),('status','Статус')],detail=order_detail)
