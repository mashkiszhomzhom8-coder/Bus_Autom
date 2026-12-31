"""Local NiceGUI inventory dashboard."""
from pathlib import Path
from datetime import date
import sqlite3

from nicegui import ui, app, run, context
from nicegui.elements.dialog import Dialog
from .live_sync import DatabaseWatcher
from .backups import backup_root, list_backups, create_backup
from fastapi import HTTPException
from fastapi.responses import FileResponse
from .forms import product_form, transaction_form, confirm_status
from .record_changes import set_product_active, set_order_active, set_supply_active
from .excel_export import export_season
from .inventory_form import inventory_form
from .seasons import close_season, closing_token, closing_errors
from .photos import photo_data, photo_url, resolve_photo
from .queries import PROJECT_ROOT, read_database, season_list, inventory_snapshot, summary_grid

PAGES = {
    'Главная': 'dashboard', 'Товары': 'inventory_2', 'Сводный учёт': 'table_chart',
    'Заказы': 'shopping_cart', 'Поставки': 'local_shipping', 'Инвентаризация': 'fact_check',
    'Сезоны': 'calendar_month', 'Отчёты': 'bar_chart', 'Настройки': 'settings',
}

CSS = """
body {
    --surface:#fffdf6; --canvas:#e6e5e0; --sidebar:#f2f1eb; --ink:#292b29;
    --muted:#777870; --line:#deded5; --hover:#f1eee1; --accent:#f4d66f;
    --selected:#30322e; --selected-ink:#fffdf6; --danger:#a42e32; --danger-bg:#fbe9e5;
    background:radial-gradient(ellipse at 98% 0%, #fff0b9 0%, transparent 52%), var(--canvas);
    color:var(--ink); font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Arial,sans-serif;
    min-height:100vh; letter-spacing:-.015em;
}
body.body--dark {
    --surface:#464843; --canvas:#373a38; --sidebar:#41433f; --ink:#f2f0e9;
    --muted:#c0c0b6; --line:#62645c; --hover:#50534b; --accent:#e7ca70;
    --selected:#e7ca70; --selected-ink:#30322e; --danger:#ffb7a9; --danger-bg:#634a46;
    background:radial-gradient(ellipse at 98% 0%, #575548 0%, transparent 60%), var(--canvas);
    color:var(--ink);
}
.q-layout,.q-page-container,.q-page {background:transparent!important;}
.nicegui-content {padding:26px 30px!important; gap:20px;}
.q-header {background:var(--sidebar)!important;color:var(--ink)!important;border-bottom:1px solid var(--line);min-height:74px;}
.q-drawer {background:var(--sidebar)!important;color:var(--ink)!important;border-right:1px solid var(--line);}
.q-drawer .q-btn {text-transform:none;color:var(--ink);}
.brand-mark {background:var(--accent); color:#30322e; padding:9px; border-radius:15px;}
.nav-button {border-radius:24px!important;padding:8px 14px!important;font-weight:500;}
.nav-selected {background:var(--selected)!important;color:var(--selected-ink)!important;}
.q-card {background:var(--surface)!important;color:var(--ink);border:1px solid var(--line);
    box-shadow:0 6px 20px #20231c08!important;border-radius:26px!important;}
.q-table__container {background:var(--surface)!important;color:var(--ink);box-shadow:none!important;border-radius:16px;}
.q-table thead th {background:var(--hover);font-size:12px;font-weight:600;color:var(--muted);}
.q-table tbody td {border-color:var(--line)!important;font-size:14px;}
.q-table tbody tr:hover {background:var(--hover);}
.q-field--outlined .q-field__control {border-radius:15px;}
.q-field--outlined .q-field__control:before {border-color:var(--line);}
.q-btn {letter-spacing:0;text-transform:none;}
.muted {color:var(--muted)!important;}
.page-title {font-size:34px;line-height:1.15;font-weight:500;letter-spacing:-.045em;}
.eyebrow {color:var(--muted);font-size:13px;font-weight:500;}
.action-button {background:var(--accent)!important;color:#30322e!important;border-radius:22px!important;padding:7px 17px!important;font-weight:600;}
.mode-badge {border:1px solid var(--line)!important;background:var(--surface)!important;color:var(--muted)!important;border-radius:20px;padding:7px 12px;}
.metric-icon {color:var(--ink);background:var(--hover);border-radius:50%;padding:9px;}
.metric-value {font-size:34px;font-weight:500;letter-spacing:-.05em;line-height:1.15;}
.metric-accent {background:var(--accent)!important;color:#30322e!important;}
.metric-accent .muted {color:#56503d!important;}
.metric-accent .metric-icon {background:#fff7d3;color:#30322e;}
.form-card {width:min(480px,95vw);padding:24px!important;gap:14px;}
.wide-form {width:min(700px,95vw)!important;max-width:95vw!important;}
.form-title {font-size:24px;font-weight:500;letter-spacing:-.035em;}
.form-error {color:var(--danger);white-space:pre-line;}
.cart-list {max-height:34vh;overflow-y:auto;}
.cart-row {background:var(--hover);border-radius:15px;padding:10px;}
.inventory-edit-cell {background:#fff3bf!important;color:#292b29!important;}
.negative-stock {color:var(--danger)!important;font-weight:700;background:var(--danger-bg)!important;}
.catalog-table .q-table__middle {max-height:65vh;overflow:auto;}
.catalog-table thead tr th {position:sticky;top:0;z-index:1;}
.summary-grid {--ag-background-color:var(--surface);--ag-foreground-color:var(--ink);
    --ag-header-background-color:var(--hover);--ag-header-foreground-color:var(--muted);
    --ag-border-color:var(--line);--ag-row-hover-color:var(--hover);}
@media(max-width:900px){.nicegui-content{padding:16px!important;}.page-title{font-size:27px;}}
"""


def fmt_money(value):
    return f'{value:,.0f}'.replace(',', ' ') + ' ₽'


def grid_table(records, fields, *, row_key='id', detail=None, pagination=15, search_state=None, search_key=None):
    columns = [{'name': field, 'label': label, 'field': field, 'sortable': True,
                'align': 'left'} for field, label in fields]
    with ui.column().classes('w-full gap-2'):
        search = ui.input(placeholder='Поиск по таблице', value=search_state.get(search_key, '') if search_state is not None else '').props('outlined dense clearable').classes('w-full max-w-sm')
        table = ui.table(columns=columns, rows=records, row_key=row_key, pagination=pagination,
                         selection='single' if detail else None).classes('w-full')
        search.bind_value_to(table, 'filter')
        if search_state is not None:
            search.on_value_change(lambda e: search_state.__setitem__(search_key, e.value or ''))
        if detail:
            def selected(e):
                if not e.selection:
                    return
                key = e.selection[0].get(row_key)
                record = next((r for r in table.rows if r[row_key] == key), None)
                table.selected = []
                table.update()
                if record:
                    detail(record)
            table.on_select(selected)
        return table


def item_dialog(title, entries, fields, actions=None):
    with ui.dialog() as dialog, ui.card().classes('w-full max-w-3xl'):
        ui.label(title).classes('text-xl font-semibold')
        grid_table(entries, fields, row_key='line_id')
        if actions:
            actions(dialog)
        ui.button('Закрыть', on_click=dialog.close).props('flat').classes('self-end')
    dialog.open()


def register(db_path, demo=False, writable=False, backup_status=None):
    writable = writable or demo
    backup_status = backup_status if backup_status is not None else {'error': None}

    @app.get('/product-photos/{name:path}')
    def product_photo(name: str):
        result = resolve_photo(db_path, name)
        if result is None:
            raise HTTPException(status_code=404)
        path, mime = result
        return FileResponse(path, media_type=mime)

    @ui.page('/')
    def index():
        ui.colors(primary='#a88630', secondary='#77796e', accent='#f4d66f', dark='#464843', dark_page='#373a38', positive='#59845d', negative='#b54a3c')
        dark = ui.dark_mode(False)
        ui.add_css(CSS)
        state = {'page': 'Товары', 'season': None, 'catalog_status': 'Все', 'catalog_page_size': 0, 'searches': {}}
        client = context.client
        watcher = DatabaseWatcher(db_path)
        client.on_delete(watcher.close)
        try:
            seen_version = watcher.version()
        except (OSError, sqlite3.Error):
            seen_version = None
        view_loaded = False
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
            if state['season'] != e.value:
                state['season'] = e.value
                content.refresh()

        def refresh_seasons(selected=None, *, follow_active=False):
            nonlocal error
            was_active = any(row['id'] == state['season'] and row['status'] == 'active' for row in seasons)
            with read_database(db_path) as conn:
                seasons[:] = season_list(conn)
            error = None
            if follow_active and was_active:
                selected = next((row['id'] for row in seasons if row['status'] == 'active'), None)
            labels.clear()
            labels.update({s['id']: f"Сезон №{s['id']} • {s['start_date']} — {s['end_date'] or 'сейчас'}"
                           + (' · активный' if s['status']=='active' else ' · архив') for s in seasons})
            state['season'] = selected if selected in labels else state['season']
            if state['season'] not in labels:
                state['season'] = next((s['id'] for s in seasons if s['status']=='active'), None)
            season_select.set_options(labels, value=state['season'])
            content.refresh()

        def refresh_page():
            try:
                refresh_seasons()
            except (OSError, sqlite3.Error, ValueError) as exc:
                ui.notify(f'Ошибка обновления: {exc}', type='negative')

        with ui.left_drawer(value=True, fixed=True).props('width=232').classes('p-4'):
            with ui.row().classes('items-center gap-3 mb-8'):
                ui.icon('inventory_2', size='32px').classes('brand-mark')
                with ui.column().classes('gap-0'):
                    ui.label('BusAutom').classes('text-xl font-bold')
                    ui.label('Товарный учёт').classes('text-xs muted')

            @ui.refreshable
            def nav():
                with ui.column().classes('w-full gap-1'):
                    for name, icon in PAGES.items():
                        btn = ui.button(name, icon=icon, on_click=lambda n=name: set_page(n)).props('no-caps align=left unelevated').classes('w-full justify-start nav-button').mark('nav-' + name.replace(' ', '-'))
                        if name == state['page']:
                            btn.classes('nav-selected')
                        else:
                            btn.props('flat').classes('nav-button')
            nav()
            ui.space()
            ui.label('BusAutom 2.0').classes('text-xs muted')

        with ui.header().classes('items-center px-6 gap-4'):
            ui.label('Управление складом').classes('font-semibold text-lg')
            ui.space()
            season_select = ui.select(labels, value=state['season'], on_change=set_season).mark('season-select').props('outlined dense options-dense').classes('w-80')
            ui.switch('Тёмная тема', value=False, on_change=lambda e: dark.enable() if e.value else dark.disable()).mark('theme-switch').props('color=amber-7').classes('text-sm')
            sync_status = ui.label('Автообновление').classes('text-xs muted').mark('sync-status')
            ui.button(icon='refresh', on_click=refresh_page).props('flat round').tooltip('Обновить данные')

        @ui.refreshable
        def content():
            nonlocal view_loaded
            view_loaded = False
            with ui.row().classes('w-full items-center justify-between mb-1'):
                with ui.column().classes('gap-1'):
                    ui.label('BusAutom / Управление складом').classes('eyebrow')
                    ui.label(state['page']).classes('page-title')
                ui.badge('Демонстрационные данные' if demo else ('Редактирование' if writable else 'Только просмотр')).classes('mode-badge')
            if error or state['season'] is None:
                view_loaded = error is None
                with ui.card().classes('w-full p-5'):
                    ui.label('Данные недоступны').classes('text-xl font-semibold')
                    ui.label(error or 'В базе данных нет сезонов.')
                    ui.label('Укажите существующий файл через --db или запустите python app.py --demo.').classes('text-sm muted')
                return
            try:
                with read_database(db_path) as conn:
                    data = inventory_snapshot(conn, state['season'])
            except (sqlite3.Error, OSError, ValueError) as exc:
                ui.label(f'Не удалось прочитать данные: {exc}').classes('form-error')
                return
            view_loaded = True
            active = data['season']['status']=='active'
            if not active:
                ui.label('Архив: зафиксированы данные на момент закрытия.' if data['archive_mode']=='snapshot' else
                         'Старый архив: остатки рассчитаны по операциям; названия, цены и статусы товаров — текущие.').classes('text-sm muted')
            season_id = data['season']['id']
            can_edit = writable and active
            page = state['page']
            products = data['products']
            orders = data['orders']
            valid_orders = [o for o in orders if o['active']]
            def record_actions(dialog, kind, record, items=()):
                if not can_edit:
                    return
                is_active = bool(record['active'])
                def edit():
                    dialog.close()
                    if kind == 'товар':
                        product_form(db_path, season_id, content.refresh, record=record)
                    else:
                        transaction_form(db_path, season_id, products, content.refresh, sale=kind == 'заказ',
                                         start_date=data['season']['start_date'], record=record, items=items)
                def change_status():
                    dialog.close()
                    restoring = not is_active
                    action = {'товар':set_product_active,'заказ':set_order_active,'поставка':set_supply_active}[kind]
                    messages = {
                        'товар': 'Наличие не изменится. История сохранится.',
                        'заказ': 'Остатки будут повторно списаны.' if restoring else 'Товары вернутся в наличие. История заказа сохранится.',
                        'поставка': 'Товары снова поступят на склад.' if restoring else 'Количество поставки вычтется из наличия. Возможны отрицательные остатки.',
                    }
                    confirm_status(('Восстановить' if restoring else 'Удалить') + f' · №{record["id"]}',
                                   messages[kind],
                                   lambda: action(db_path, season_id, record['id'], restoring), content.refresh)
                with ui.row().classes('w-full justify-end gap-2'):
                    if is_active or kind == 'товар':
                        ui.button('Редактировать', icon='edit', on_click=edit).mark('edit-record').props('flat')
                    ui.button('Удалить' if is_active else 'Восстановить', icon='delete_outline' if is_active else 'restore',
                              on_click=change_status).mark('toggle-record').props('outline no-caps')
            def actions(names):
                with ui.row().classes('w-full justify-end items-center gap-2'):
                    for name in names:
                        def open_form(kind=name):
                            if kind == 'Товары':
                                product_form(db_path, state['season'], content.refresh)
                            else:
                                transaction_form(db_path, state['season'], products, content.refresh,
                                                 sale=kind == 'Заказы', start_date=data['season']['start_date'])
                        label = {'Товары':'Добавить товар', 'Заказы':'Новый заказ', 'Поставки':'Добавить поставку'}[name]
                        button = ui.button(label, icon='add', on_click=open_form).props('unelevated no-caps').classes('action-button').mark('create-' + name)
                        button.set_enabled(writable and active)
                        if not writable or not active:
                            button.tooltip('Доступно в активном сезоне при запуске с --write или --demo')
            if page == 'Главная':
                actions(['Товары','Поставки','Заказы'])
                with ui.grid().classes('w-full gap-4 grid-cols-2 xl:grid-cols-4'):
                    for label, value, icon in [
                        ('Товарных позиций',len(products),'inventory_2'),
                        ('Проведённых заказов',len(valid_orders),'shopping_cart'),
                        ('Сумма заказов',fmt_money(sum(o['total_sum'] for o in valid_orders)),'payments'),
                        ('Отрицательное наличие',sum(p['stock'] is not None and p['stock'] < 0 for p in products),'warning_amber')]:
                        with ui.card().classes('p-5 gap-3' + (' metric-accent' if label == 'Сумма заказов' else '')):
                            with ui.row().classes('w-full items-center justify-between'):
                                ui.label(label).classes('text-sm muted')
                                ui.icon(icon,size='20px').classes('metric-icon')
                            ui.label(str(value)).classes('metric-value')
                with ui.card().classes('w-full p-4'):
                    ui.label('Последние заказы').classes('text-lg font-semibold')
                    order_table(data, orders[-10:][::-1], record_actions, search_state=state['searches'], search_key=page)
            elif page == 'Товары':
                actions(['Товары'])
                with ui.row().classes('w-full items-center gap-4'):
                    status = ui.select(['Все','Активные','Неактивные'], value=state['catalog_status'], label='Статус').props('outlined dense').classes('w-48')
                    count = ui.label(f'В каталоге: {len(products)} из {len(products)} позиций').mark('catalog-count').classes('muted')
                    page_size = ui.select({0:'Все (прокрутка)',25:'25 строк',50:'50 строк',100:'100 строк'}, value=state['catalog_page_size'], label='Показывать').props('outlined dense').classes('w-48')
                with ui.card().classes('w-full p-4'):
                    records = [dict(p, photo=photo_url(db_path, p['photo_path'])) for p in products]
                    def product_detail(p):
                        with ui.dialog() as dialog, ui.card().classes('w-96'):
                            if p.get('photo'):
                                ui.image(p['photo']).classes('w-40 h-40 self-center').props('fit=contain')
                            ui.label(p['name']).classes('text-xl font-semibold')
                            ui.label(f"ID {p['id']} · Размер {p['size'] or '—'}")
                            for label, value in [('Цена',fmt_money(p['price'])),('Стартовый остаток',p['opening_stock']),
                                                 ('Поступило',p['supplied']),('Продано',p['sold']),('Корректировка',p['adjustment']),('Наличие',p['stock'])]:
                                with ui.row().classes('w-full justify-between'):
                                    ui.label(label).classes('muted')
                                    ui.label(str(value) if value is not None else '—').classes('font-semibold')
                            record_actions(dialog, 'товар', p)
                            ui.button('Закрыть', on_click=dialog.close).props('flat').classes('self-end')
                        dialog.open()
                    table = grid_table(records,[('photo','Фото'),('id','ID'),('name','Наименование'),('size','Размер'),('price','Цена, ₽'),('stock','Наличие'),('status','Статус')],detail=product_detail,pagination=state['catalog_page_size'],search_state=state['searches'],search_key=page).classes('catalog-table').mark('catalog-table')
                    table.props('virtual-scroll :rows-per-page-options="[0,25,50,100]"')
                    def set_page_size(e):
                        state['catalog_page_size'] = e.value
                        table.pagination = {'page':1,'rowsPerPage':e.value}
                        table.update()
                    page_size.on_value_change(set_page_size)
                    table.add_slot('body-cell-photo','''<q-td :props="props"><q-img v-if="props.row.photo" :src="props.row.photo" fit="contain" style="width:48px;height:48px" /><q-icon v-else name="image_not_supported" size="24px" color="grey-5" /></q-td>''')
                    table.add_slot('body-cell-stock','''<q-td :props="props"><span :class="props.value < 0 ? 'negative-stock' : 'text-weight-medium'">{{ props.value ?? '—' }}</span></q-td>''')
                    def filter_status(value):
                        state['catalog_status'] = value
                        table.rows = [p for p in records if value=='Все' or bool(p['active'])==(value=='Активные')]
                        table.selected = []
                        count.set_text(f'В каталоге: {len(table.rows)} из {len(records)} позиций')
                        table.update()
                    status.on_value_change(lambda e: filter_status(e.value))
                    filter_status(state['catalog_status'])
                    ui.label('Отметьте строку, чтобы открыть карточку товара и действия. Фото можно загрузить или заменить в карточке товара.').classes('text-xs muted')
            elif page == 'Сводный учёт':
                with ui.card().classes('w-full p-4 gap-3'):
                    def download():
                        try:
                            result = export_season(db_path, season_id, lambda path: photo_data(db_path, path))
                            ui.download(result, filename=f'BusAutom_season_{season_id}.xlsx')
                        except Exception as exc:
                            ui.notify(f'Ошибка выгрузки: {exc}', type='negative')
                    button = ui.button('Выгрузить Excel', icon='download', on_click=download).mark('export-season').classes('action-button')
                    cols, records = summary_grid(data)
                    cols.insert(0, {'field':'photo_html','headerName':'Фото','pinned':'left','width':74,'sortable':False,'filter':False})
                    for record in records:
                        image = photo_url(db_path, record['photo_path'])
                        record['photo_html'] = f'<img src="{image}" alt="Фото" style="height:40px;width:40px;object-fit:contain">' if image else '—'
                    ui.label('Учёт товаров и операций за выбранный сезон').classes('text-sm muted')
                    search = ui.input(placeholder='Поиск по сводному учёту', value=state['searches'].get(page, '')).props('outlined dense clearable').classes('w-full max-w-sm')
                    ag = ui.aggrid({'columnDefs':cols,'rowData':records,'defaultColDef':{'sortable':True,'resizable':True,'filter':True,'editable':False},
                                    'animateRows':False,'rowHeight':48,'quickFilterText':state['searches'].get(page, '')}, html_columns=[0]).classes('w-full h-[560px] summary-grid')
                    def set_summary_search(e):
                        state['searches'][page] = e.value or ''
                        return ag.run_grid_method('setGridOption','quickFilterText',e.value or '')
                    search.on_value_change(set_summary_search)
                    ui.label('Заказы и поставки показаны только проведённые. Прокрутите вправо для просмотра всех операций.').classes('text-xs muted')
            elif page == 'Заказы':
                actions(['Заказы'])
                ui.label('Отметьте строку заказа, чтобы открыть его карточку и действия.').classes('muted text-sm')
                with ui.card().classes('w-full p-4'):
                    order_table(data, orders[::-1], record_actions, search_state=state['searches'], search_key=page)
            elif page == 'Поставки':
                actions(['Поставки'])
                ui.label('Отметьте строку поставки, чтобы открыть её карточку и действия.').classes('muted text-sm')
                def supply_detail(row):
                    items = [dict(i,line_id=n) for n,i in enumerate(data['supply_items']) if i['supply_batch_id']==row['id']]
                    item_dialog(f"Поставка №{row['id']}", items,[('name','Товар'),('size','Размер'),('quantity','Количество'),('price_at_moment','Цена, ₽')], actions=lambda d: record_actions(d,'поставка',row,items))
                records = [dict(s,status='Проведена' if s['active'] else 'Отменена',quantity=sum(i['quantity'] for i in data['supply_items'] if i['supply_batch_id']==s['id'])) for s in data['supplies']]
                with ui.card().classes('w-full p-4'):
                    grid_table(records,[('id','Номер'),('date','Дата'),('quantity','Единиц товара'),('status','Статус')],detail=supply_detail,search_state=state['searches'],search_key=page)
            elif page == 'Инвентаризация':
                with ui.row().classes('w-full justify-between items-center'):
                    ui.label('Физический пересчёт наличия и история проверок').classes('muted')
                    button=ui.button('Новая инвентаризация',icon='fact_check',
                                     on_click=lambda:inventory_form(db_path,season_id,products,content.refresh)).mark('new-inventory').classes('action-button')
                    button.set_enabled(can_edit and bool(products))
                checks={}
                for item in data['inventory']:
                    check=checks.setdefault(item['id'],dict(id=item['id'],date=item['date'],
                          kind={'full':'Полная','partial':'Частичная','legacy':'Исходный / старый учёт','opening':'Перенос остатков (не пересчёт)'}.get(item['kind'],'Исходный / старый учёт'),
                          count=0,adjusted=0,plus=0,minus=0))
                    check['count']+=1
                    check['adjusted']+=bool(item['difference'])
                    check['plus']+=max(0,item['difference'])
                    check['minus']+=min(0,item['difference'])
                def check_detail(check):
                    entries=[dict(i,line_id=n) for n,i in enumerate(data['inventory']) if i['id']==check['id']]
                    item_dialog(f"Инвентаризация №{check['id']} • {check['kind']}",entries,
                                [('product_id','ID'),('name','Товар'),('size','Размер'),('expected_remain','Было'),
                                 ('actual_remain','Стало'),('difference','Разница')])
                with ui.card().classes('w-full p-4'):
                    ui.label('История проверок').classes('text-lg font-medium')
                    grid_table(list(checks.values()), [('id','Проверка'),('date','Дата'),('kind','Тип'),
                               ('count','Проверено'),('adjusted','Расхождений'),('plus','Излишек'),('minus','Недостача')], detail=check_detail,search_state=state['searches'],search_key=page)
            elif page == 'Сезоны':
                def confirm_close():
                    try:
                        with read_database(db_path) as conn:
                            preview = inventory_snapshot(conn, season_id)
                        expected = {p['id']: p['stock'] for p in preview['products']}
                        token = closing_token(preview)
                        errors = closing_errors(preview, date.today())
                    except Exception as exc:
                        ui.notify(str(exc), type='negative')
                        return
                    negative = [p for p in preview['products'] if p['stock'] is not None and p['stock'] < 0]
                    with ui.dialog().props('persistent') as dialog, ui.card().classes('form-card wide-form'):
                        ui.label(f'Закрыть сезон №{season_id}?').classes('form-title')
                        ui.label(f"Дата закрытия и начала нового сезона: {date.today().isoformat()}").classes('muted')
                        ui.label('Перед закрытием будет создана резервная копия. Все остатки будут перенесены в новый сезон. Заказы, поставки, история и Excel-отчёт останутся в архиве.')
                        ui.label(f"Позиций: {len(expected)} · заказов: {sum(o['active'] for o in preview['orders'])} · поставок: {sum(s['active'] for s in preview['supplies'])}")
                        if negative:
                            ui.label(f'Отрицательных остатков: {len(negative)}. Они перенесутся без изменений.').classes('form-error')
                            grid_table(negative, [('id','ID'),('name','Товар'),('size','Размер'),('stock','Наличие')])
                        if errors:
                            ui.label('Закрытие недоступно:\n'+'\n'.join(errors)).classes('form-error')
                        ui.label('Отменить закрытие через интерфейс нельзя.').classes('muted')
                        ack = ui.checkbox('Подтверждаю закрытие и перенос текущих остатков').mark('close-season-ack')
                        failure = ui.label('').classes('form-error')
                        saving = False
                        def dismiss():
                            dialog.close()
                            dialog.delete()
                        async def submit():
                            nonlocal saving
                            if saving or not ack.value or errors:
                                return
                            saving = True
                            button.disable()
                            ack.disable()
                            cancel.disable()
                            try:
                                new_id = await run.io_bound(close_season, db_path, season_id, expected, expected_token=token)
                            except Exception as exc:
                                failure.set_text(str(exc))
                                cancel.enable()
                                return
                            dismiss()
                            try:
                                refresh_seasons(new_id)
                            except Exception as exc:
                                ui.notify(f'Сезон закрыт. Обновите страницу для нового сезона: {exc}', type='warning')
                                return
                            ui.notify(f'Сезон закрыт. Открыт сезон №{new_id}', type='positive')
                        with ui.row().classes('w-full justify-end'):
                            cancel = ui.button('Отмена', on_click=dismiss).props('flat').mark('cancel-close-season')
                            button = ui.button('Закрыть и открыть новый', on_click=submit).classes('action-button').mark('confirm-close-season')
                            button.disable()
                            ack.on_value_change(lambda e: button.set_enabled(bool(e.value) and not errors and not saving))
                    dialog.open()
                with ui.row().classes('w-full justify-between items-center'):
                    ui.label('Архив сезонов и перенос остатков').classes('muted')
                    ui.button('Закрыть сезон', icon='event_available', on_click=confirm_close).classes('action-button').mark('close-season').set_enabled(can_edit)
                with ui.card().classes('w-full p-4'):
                    grid_table([dict(s,status_label='Активный' if s['status']=='active' else 'Закрыт') for s in seasons],
                               [('id','Номер'),('start_date','Начало'),('end_date','Окончание'),('status_label','Статус')],
                               detail=lambda s: refresh_seasons(s['id']),search_state=state['searches'],search_key=page)
            elif page == 'Отчёты':
                with ui.card().classes('w-full p-4'):
                    ui.label('Журнал движений товара').classes('text-lg font-semibold')
                    ui.label('Исторический журнал отображается без исправления данных. Выгрузка доступна в разделе «Сводный учёт».').classes('text-sm muted')
                    grid_table(data['movements'],[('id','ID'),('date','Дата'),('name','Товар'),('size','Размер'),('type','Операция'),('quantity','Количество'),('source_id','Источник')],search_state=state['searches'],search_key=page)
            else:
                with ui.card().classes('w-full p-5 gap-4'):
                    ui.label('Хранилище').classes('text-xl font-semibold')
                    ui.label(str(Path(db_path).resolve())).classes('break-all text-sm')
                    ui.label('Подключение: SQLite, ' + ('чтение и запись' if writable else 'только чтение'))
                    ui.separator()
                    ui.label('Автообновление: проверка изменений SQLite каждые 2 секунды.').classes('text-sm')
                    ui.label('При открытой форме обновление откладывается до её закрытия.').classes('text-sm muted')
                    ui.separator()
                    ui.label('Резервные копии').classes('text-xl font-semibold')
                    ui.label(str(backup_root(db_path))).classes('text-sm break-all')
                    ui.label('При запуске, каждые 24 часа работы и перед закрытием сезона. 14 автоматических и 10 предсезонных копий; ручные не удаляются.').classes('text-sm muted')
                    if backup_status['error']:
                        ui.label('Ошибка последнего резервного копирования: ' + backup_status['error']).classes('form-error')
                    async def manual_backup():
                        button.disable()
                        try:
                            result = await run.io_bound(create_backup, db_path, 'manual')
                        except Exception as exc:
                            backup_status['error'] = str(exc)
                            ui.notify(f'Ошибка резервного копирования: {exc}', type='negative')
                        else:
                            backup_status['error'] = None
                            ui.notify(f'Копия создана: {result.name}', type='positive')
                        if not button.is_deleted:
                            content.refresh()
                    button = ui.button('Создать резервную копию', icon='backup', on_click=manual_backup).mark('manual-backup').classes('action-button')
                    button.set_enabled(writable)
                    try:
                        entries = list_backups(db_path)
                        if entries:
                            kinds = {'automatic':'Автоматическая','before-season':'Перед закрытием','manual':'Ручная'}
                            grid_table([dict(id=n, date=b['stamp'].astimezone().strftime('%d.%m.%Y %H:%M:%S'),
                                             kind=kinds[b['kind']], folder=b['folder'].name, photos=b['photos'],
                                             missing=len(b['missing_photos'])) for n,b in enumerate(entries)],
                                       [('date','Дата'),('kind','Тип'),('photos','Фото'),('missing','Не найдено фото'),('folder','Папка')]).mark('backup-table')
                        else:
                            ui.label('Резервных копий пока нет.').classes('muted')
                    except (OSError, KeyError) as exc:
                        ui.label(f'Не удалось прочитать список копий: {exc}').classes('form-error')
                    ui.label('Для восстановления скопируйте выбранную папку в новое место и запустите приложение с --db к её inventory.db.').classes('text-sm muted')

        content()

        def sync_tick():
            nonlocal seen_version
            try:
                version = watcher.version()
                if version == seen_version and view_loaded:
                    sync_status.set_text('Автообновление')
                    return
                # A refreshable rebuild deletes dialogs anchored inside it, so
                # postpone while any dialog in this tab is open.
                if any(isinstance(element, Dialog) and element.value for element in client.elements.values()):
                    sync_status.set_text('Есть изменения · после закрытия окна')
                    return
                refresh_seasons(follow_active=True)
                if view_loaded:
                    seen_version = version
                    sync_status.set_text('Автообновление')
                else:
                    sync_status.set_text('Не удалось обновить · повторим')
            except (OSError, sqlite3.Error, ValueError):
                sync_status.set_text('База недоступна · повторим')

        ui.timer(2.0, sync_tick, immediate=False).mark('live-sync-timer')


def order_table(data, orders, record_actions=None, *, search_state=None, search_key=None):
    def order_detail(row):
        items = [dict(i,line_id=n) for n,i in enumerate(data['order_items']) if i['order_id']==row['id']]
        item_dialog(f"Заказ №{row['id']} — {row['client_fio']}",items,
                    [('name','Товар'),('size','Размер'),('quantity','Количество'),('price_at_moment','Цена, ₽')], actions=(lambda d: record_actions(d,'заказ',row,items)) if record_actions else None)
    records=[dict(o,status='Проведён' if o['active'] else 'Отменён') for o in orders]
    return grid_table(records,[('id','Номер'),('client_fio','Клиент'),('date','Дата'),('total_sum','Сумма, ₽'),('status','Статус')],detail=order_detail,search_state=search_state,search_key=search_key)
