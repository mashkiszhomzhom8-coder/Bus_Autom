"""Presentation-only styles sampled from the user's former Excel price template."""
from copy import copy
from itertools import groupby
import json
from pathlib import Path
from math import ceil
from base64 import b64decode
from io import BytesIO
from openpyxl.comments import Comment
from openpyxl.styles import Font, Fill, Border, Alignment, PatternFill
from openpyxl.drawing.image import Image
from openpyxl.utils import get_column_letter
from openpyxl.xml.functions import fromstring


def template_styles():
    data = json.loads(Path(__file__).with_name('legacy_price_styles.json').read_text())
    for name in ('header', 'body'):
        for style in data[name]:
            for key, cls in [('font', Font), ('fill', Fill), ('border', Border), ('alignment', Alignment)]:
                style[key] = cls.from_tree(fromstring(style[key]))
    return data


def apply_style(cell, style):
    for key, value in style.items():
        setattr(cell, key, copy(value))


def group_ranges(products, key):
    start = 2
    for _, values in groupby(products, key):
        group = list(values)
        end = start + len(group) - 1
        yield start, end, group
        start = end + 1


def merge_if_multiple(sheet, column, start, end):
    if start < end:
        sheet.merge_cells(start_row=start, start_column=column, end_row=end, end_column=column)


def style_price_sheet(sheet, products, order_start, orders, photo_loader):
    styles = template_styles()
    last_col = max(order_start + len(orders)-1, order_start-1)
    sheet.row_dimensions[1].height = styles['header_height']
    sheet.sheet_format.defaultRowHeight = styles['base_height']
    for col in range(1, last_col+1):
        header_style = styles['header'][col-1] if col <= 8 else styles['header'][8 if col < order_start else 9]
        apply_style(sheet.cell(1,col), header_style)
        width = styles['widths'][col-1] if col <= 8 else styles['supply_width'] if col < order_start else styles['order_width']
        sheet.column_dimensions[get_column_letter(col)].width = width
    for row, product in enumerate(products, 2):
        for col in range(1, last_col+1):
            cell = sheet.cell(row,col)
            apply_style(cell, styles['body'][min(col-1,8)])
        # Keep individual size entries readable even when they are long.
        sheet.row_dimensions[row].height = max(styles['base_height'], 15 * ceil(max(1, len(str(product['size'] or ''))) / 10))
        if not product['active']:
            sheet.cell(row,1).comment = Comment('Неактивный товар (сохранён для истории)', 'BusAutom')
        if product['stock'] is not None and product['stock'] < 0:
            sheet.cell(row,8).fill = PatternFill('solid', fgColor='FCE4DE')
            sheet.cell(row,8).font = Font(color='A42E32', bold=True)
    # Name, price tier, and photo use the same vertical merging pattern as the old price.
    for top, bottom, group in group_ranges(products, lambda p:(p['name'],p['active'])):
        merge_if_multiple(sheet, 2, top, bottom)
        # B is intentionally narrow in the original; extend row heights for long names.
        needed = min(390 * len(group), 15 * ceil(max(1,len(group[0]['name']))/9)+8)
        height = sum(sheet.row_dimensions[r].height for r in range(top,bottom+1))
        if needed > height:
            for r in range(top,bottom+1):
                sheet.row_dimensions[r].height = min(409, sheet.row_dimensions[r].height+(needed-height)/len(group))
        start=top
        for _, items in groupby(group,lambda p:p['price']):
            end=start+len(list(items))-1
            merge_if_multiple(sheet,3,start,end)
            start=end+1
        start=top
        for path, items in groupby(group,lambda p:p.get('photo_path')):
            subset=list(items)
            end=start+len(subset)-1
            merge_if_multiple(sheet,4,start,end)
            if path and photo_loader:
                try:
                    photo=photo_loader(path)
                    if photo:
                        img=Image(BytesIO(b64decode(photo.split(',',1)[1])))
                        # A single real photo is inserted per matching block, not per size.
                        scale=min(260/img.width,190/img.height,1.0)
                        img.width*=scale
                        img.height*=scale
                        needed=img.height*0.75+8
                        height=sum(sheet.row_dimensions[r].height for r in range(start,end+1))
                        if height<needed:
                            for r in range(start,end+1):
                                sheet.row_dimensions[r].height+= (needed-height)/len(subset)
                        sheet.add_image(img,f'D{start}')
                except (ValueError,OSError,ImportError):
                    sheet.cell(start,4).comment=Comment('Фото не удалось вставить','BusAutom')
            start=end+1
    # Freezing the header and keeping each ID/size as its own row improves usability.
    sheet.freeze_panes='F2'
