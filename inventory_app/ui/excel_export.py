"""Generate a read-only Excel report with the former price-list column layout."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.comments import Comment
from openpyxl.utils import get_column_letter
from .queries import read_database, inventory_snapshot, summary_grid
from .legacy_excel_style import style_price_sheet


def text_cell(sheet, row, col, value):
    cell = sheet.cell(row, col, value)
    # Catalog/customer text must not be interpreted as Excel formulas.
    if isinstance(value, str):
        cell.data_type = 's'
    return cell


def decorate(sheet, widths):
    sheet.freeze_panes = 'F2'
    sheet.auto_filter.ref = sheet.dimensions
    sheet.row_dimensions[1].height = 44
    for cell in sheet[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='41443E')
        cell.alignment = Alignment(wrap_text=True, vertical='center')
    for col, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(col)].width = width


def export_season(path, season_id, photo_loader=None):
    with read_database(path) as conn:
        data = inventory_snapshot(conn, season_id)
        if data['archive_mode'] == 'snapshot':
            return conn.execute('SELECT excel_report FROM season_archives WHERE season_id=?', (season_id,)).fetchone()[0]
    return render_season(data, photo_loader)


def render_season(data, photo_loader=None):
    season_id = data['season']['id']
    _, products = summary_grid(data)
    supplies = sorted((s for s in data['supplies'] if s['active']), key=lambda s: s['id'])
    orders = sorted((o for o in data['orders'] if o['active']), key=lambda o: o['id'])
    book = Workbook()
    sheet = book.active
    sheet.title = 'Шаблон прайса'
    headers = ['ID', 'Описание', 'Опт. ЦЕНА', 'Фото', 'Размеры', 'Поступление исход', 'Остатки исход', 'Наличие']
    for col, label in enumerate(headers, 1):
        text_cell(sheet, 1, col, label)
    if supplies:
        sheet['F1'].comment = Comment(f"Поставка #{supplies[0]['id']}, {supplies[0]['date']}", 'BusAutom')
    # The old template reserves I:T for supplies; expand if needed, never overwrite.
    order_start = max(21, 9 + max(0, len(supplies)-1))
    for col, supply in enumerate(supplies[1:], 9):
        text_cell(sheet, 1, col, f"Поступление_#{supply['id']}_{supply['date']}")
    for col, order in enumerate(orders, order_start):
        text_cell(sheet, 1, col, f"Заказ #{order['id']}. {order['client_fio']}, {order['tg_user'] or ''}, {order['date']}")
    for row, product in enumerate(products, 2):
        pid = product['id']
        first = product.get(f"supply_{supplies[0]['id']}") if supplies else 0
        values = [pid, product['name'], product['price'], None, product['size'], first,
                  None if product['opening_stock'] is None else product['opening_stock']+product['adjustment'], product['stock']]
        for col, value in enumerate(values, 1):
            text_cell(sheet, row, col, value)
        for col, supply in enumerate(supplies[1:], 9):
            text_cell(sheet, row, col, product.get(f"supply_{supply['id']}"))
        for col, order in enumerate(orders, order_start):
            text_cell(sheet, row, col, product.get(f"order_{order['id']}"))
    style_price_sheet(sheet, products, order_start, orders, photo_loader)
    # Extra sheet retains the opening balance and adjustment columns visible in NiceGUI.
    summary = book.create_sheet('Сводный учёт')
    fields = ['id','name','size','price','opening_stock','adjustment','supplied','sold','stock','status']
    for col, title in enumerate(['ID','Товар','Размер','Цена','Нач. остаток','Корректировка','Поступило','Продано','Наличие','Статус'],1):
        text_cell(summary, 1, col, title)
    for row, p in enumerate(products, 2):
        for col, field in enumerate(fields, 1):
            text_cell(summary, row, col, p[field])
    decorate(summary, [10,34,14,14,18,18,16,16,16,18])
    info = book.create_sheet('О выгрузке')
    for row, value in enumerate([f"Сезон №{season_id}: {data['season']['start_date']} — {data['season']['end_date'] or 'сейчас'}", 'Отчёт, не файл для обратной синхронизации.',
                                 'Отменённые заказы и поставки исключены. Неактивные товары сохранены для истории.',
                                 'G — стартовый остаток с накопленными корректировками, H — наличие за выбранный сезон.',
                                 'Архив закрытия: зафиксированные данные.' if data['archive_mode'] == 'snapshot' else
                                 'Старый архив: остатки восстановлены по операциям, атрибуты каталога текущие.' if data['archive_mode'] == 'legacy' else
                                 'Текущий сезон.',
                                 'F — первая проведённая поставка по ID; при переполнении зоны I:T заказы сдвигаются вправо.'], 1):
        text_cell(info, row, 1, value)
    info.column_dimensions['A'].width = 110
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
