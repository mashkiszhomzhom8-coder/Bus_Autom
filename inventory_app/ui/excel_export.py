"""Generate a read-only Excel report with the former price-list column layout."""
from io import BytesIO
from base64 import b64decode
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.comments import Comment
from openpyxl.drawing.image import Image
from openpyxl.utils import get_column_letter
from .queries import read_database, inventory_snapshot, summary_grid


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
    if data['season']['status'] != 'active':
        raise ValueError('Выгрузка доступна для текущего активного сезона')
    _, products = summary_grid(data)
    supplies = sorted((s for s in data['supplies'] if s['active']), key=lambda s: s['id'])
    orders = sorted((o for o in data['orders'] if o['active']), key=lambda o: o['id'])
    book = Workbook()
    sheet = book.active
    sheet.title = 'Шаблон прайса'
    headers = ['ID', 'Описание', 'Опт. цена', 'Фото', 'Размеры', 'Поступление исход', 'Остатки', 'Наличие']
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
    last_remain = {}
    for entry in data['inventory']:  # sorted by newest check ID first
        last_remain.setdefault(entry['product_id'], entry['actual_remain'])
    for row, product in enumerate(products, 2):
        pid = product['id']
        first = product.get(f"supply_{supplies[0]['id']}") if supplies else None
        values = [pid, product['name'], product['price'], None, product['size'], first,
                  last_remain.get(pid, product['opening_stock']), product['stock']]
        for col, value in enumerate(values, 1):
            text_cell(sheet, row, col, value)
        for col, supply in enumerate(supplies[1:], 9):
            text_cell(sheet, row, col, product.get(f"supply_{supply['id']}"))
        for col, order in enumerate(orders, order_start):
            text_cell(sheet, row, col, product.get(f"order_{order['id']}"))
        if not product['active']:
            for cell in sheet[row]:
                cell.font = Font(color='777777')
            sheet.cell(row, 1).comment = Comment('Неактивный товар (сохранён для истории)', 'BusAutom')
        if product['stock'] is not None and product['stock'] < 0:
            sheet.cell(row, 8).fill = PatternFill('solid', fgColor='FCE4DE')
            sheet.cell(row, 8).font = Font(color='A42E32', bold=True)
        if photo_loader and product['photo_path']:
            photo = photo_loader(product['photo_path'])
            if photo:
                try:
                    image = Image(BytesIO(b64decode(photo.split(',', 1)[1])))
                    scale = min(72 / image.width, 72 / image.height)
                    image.width *= scale
                    image.height *= scale
                    sheet.add_image(image, f'D{row}')
                    sheet.row_dimensions[row].height = 58
                except (ValueError, OSError, ImportError):
                    sheet.cell(row, 4).comment = Comment('Фото не удалось вставить', 'BusAutom')
    decorate(sheet, [10, 34, 15, 15, 13, 19, 14, 14] + [23]*(order_start-9) + [32]*len(orders))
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
    for row, value in enumerate([f"Сезон №{season_id}: {data['season']['start_date']}", 'Отчёт, не файл для обратной синхронизации.',
                                 'Отменённые заказы и поставки исключены. Неактивные товары сохранены для истории.',
                                 'G — последний фактический остаток, H — текущее наличие из БД.',
                                 'F — первая проведённая поставка по ID; при переполнении зоны I:T заказы сдвигаются вправо.'], 1):
        text_cell(info, row, 1, value)
    info.column_dimensions['A'].width = 110
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
