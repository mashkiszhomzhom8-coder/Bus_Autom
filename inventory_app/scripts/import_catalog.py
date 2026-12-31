"""Import a fresh local catalog from a supplier price list and the old product template.

The supplier list is authoritative for products and prices. The template supplies
IDs and more granular sizes only for unambiguous exact name/alias matches.
No historic stock, customer data or transactions are imported.
"""
import argparse
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import csv
import json
from pathlib import Path
import re
import warnings
from zipfile import ZipFile
from xml.etree import ElementTree as ET
import posixpath

from openpyxl import load_workbook
from inventory_app.core.database import connect_db, create_tables
from inventory_app.ui.photos import store_photo, ensure_photo_column


def clean(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return ' '.join(str(value).split())


def name_key(value):
    return re.sub(r'[^\w]+', ' ', clean(value).casefold().replace('ё','е')).strip()


def size_key(value):
    return clean(value).upper().translate(str.maketrans('МХС','MXC')).replace(' ', '')


def prices(value):
    try:
        if isinstance(value, bool) or value is None:
            return None
        number = Decimal(str(value).replace(',', '.'))
        if not number.is_finite() or number <= 0 or number > 2_147_483_647:
            return None
        return int(number.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError):
        return None


def merged_col(sheet, col):
    values = {r: sheet.cell(r, col).value for r in range(1, sheet.max_row+1)}
    for area in sheet.merged_cells.ranges:
        if area.min_col == area.max_col == col:
            for r in range(area.min_row, area.max_row+1):
                values[r] = sheet.cell(area.min_row, col).value
    return values


def template_rows(sheet):
    names, sizes, costs = (merged_col(sheet, col) for col in (2,5,3))
    result = defaultdict(list)
    ids = set()
    for r in range(2, sheet.max_row+1):
        try:
            pid = int(sheet.cell(r,1).value)
        except (ValueError, TypeError):
            continue
        if pid <= 0:
            continue
        ids.add(pid)
        name = clean(names[r])
        # Ignore template duplicates and use only a verified name match later.
        if not name or 'дубликат' in name.casefold():
            continue
        result[name_key(re.split(r'\bСостав\s*:', name, maxsplit=1, flags=re.I)[0])].append(
            {'id':pid,'name':name,'size':clean(sizes[r]),'price':prices(costs[r])})
    return result, ids


def candidate_sizes(size, matches):
    # A size range becomes separate rows only where the template proves the sizes.
    norm = size_key(size)
    m = re.fullmatch(r'(\d+)[-–](\d+)', norm)
    if m:
        lo, hi = map(int, m.groups())
        detailed = sorted({int(x['size']) for x in matches if x['size'].isdigit() and lo <= int(x['size']) <= hi})
        if detailed:
            return [str(n) for n in detailed]
    parts = [clean(x) for x in size.split(',')]
    if len(parts) > 1 and all(re.fullmatch(r'\d+|(?:[2-9]?X{0,3}[SL]|M)', size_key(x)) for x in parts):
        return list(dict.fromkeys(parts))
    return [size]


def embedded_emf_jpegs(path):
    """Recover the original JPEG embedded in some Excel EMF+ images.
    Other vector-only EMFs remain unsupported; do not guess their appearance.
    """
    ns = {'x':'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing',
          'a':'http://schemas.openxmlformats.org/drawingml/2006/main',
          'r':'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
    with ZipFile(path) as archive:
        for drawing in archive.namelist():
            if not re.fullmatch(r'xl/drawings/drawing\d+\.xml', drawing):
                continue
            relpath = posixpath.join(posixpath.dirname(drawing), '_rels', posixpath.basename(drawing)+'.rels')
            if relpath not in archive.namelist():
                continue
            rels = {r.attrib['Id']:r.attrib['Target'] for r in ET.fromstring(archive.read(relpath))
                    if r.attrib.get('TargetMode')!='External'}
            for anchor in ET.fromstring(archive.read(drawing)):
                row, col = anchor.find('x:from/x:row',ns),anchor.find('x:from/x:col',ns)
                if row is None or col is None or col.text != '2':
                    continue
                for blip in anchor.findall('.//a:blip',ns):
                    target=rels.get(blip.attrib.get('{'+ns['r']+'}embed'),'')
                    if not target.lower().endswith('.emf'):
                        continue
                    member=posixpath.normpath(posixpath.join(posixpath.dirname(drawing),target))
                    if not member.startswith('xl/media/') or member not in archive.namelist():
                        continue
                    raw=archive.read(member)
                    start=raw.find(b'\xff\xd8\xff')
                    end=raw.find(b'\xff\xd9',start+3) if start>=0 else -1
                    if start>=0 and end>start:
                        yield int(row.text)+1, raw[start:end+2]


def color_variants(name, size, template, rows, sizes, costs):
    """Repeated sizes with identical prices can be resolved by explicit template colours."""
    base=name_key(name)
    colors={'белый','синий','красный','черный','черная','белая','синяя','красная'}
    candidates=[x for key, items in template.items() if key.startswith(base+' ') and key[len(base)+1:] in colors
                for x in items if size_key(x['size'])==size_key(size)]
    repeated=[r for r in rows if size_key(sizes[r])==size_key(size)]
    if len(candidates)>1 and len(candidates)==len(repeated) and len({prices(costs[r]) for r in repeated})==1:
        return sorted(candidates,key=lambda x:x['id'])
    return []


def belt_variants(name, size, template):
    # Explicit colour list for the colour-belt family; only exact colour + embroidery + width.
    n=name_key(name)
    if not n.startswith('пояс цветной ') or ',' not in size:
        return []
    embroidery='без' if 'без вышив' in n else ('с' if 'с вышив' in n else None)
    if not embroidery or '4 см' not in n:
        return []
    output=[]
    for color in size.split(','):
        color=clean(color)
        prefix=name_key('пояс '+color+' '+embroidery)+' '
        matches=[x for k,items in template.items() if k.startswith(prefix)
                 for x in items if re.fullmatch(r'(?:240|260|280)[*хx]4',size_key(x['size']),re.I)]
        if matches:
            output.extend(matches)
        else:
            output.append({'id':None,'name':f'{name} — {color}','size':'240–280 см × 4 см','price':None})
    return output


def import_catalog(price_path, template_path, output, start_date=None):
    output = Path(output).resolve()
    if output.exists():
        raise FileExistsError(f'База уже существует: {output}')
    if output.parent.exists() and any(output.parent.iterdir()):
        raise ValueError('Укажите новую пустую папку для импорта')
    output.parent.mkdir(parents=True, exist_ok=True)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        price_wb = load_workbook(price_path, data_only=True)
        template_wb = load_workbook(template_path, data_only=True)
    sheet = price_wb.worksheets[0]
    template, template_ids = template_rows(template_wb['Шаблон прайса'])
    names, sizes, costs = (merged_col(sheet, col) for col in (2,4,7))
    category_rows = {a.min_row for a in sheet.merged_cells.ranges if a.min_col <= 2 and a.max_col >= 7}
    groups = {}
    anchor_group = None
    for r in range(2, sheet.max_row+1):
        if r in category_rows:
            anchor_group = None
            continue
        if sheet.cell(r,2).value:
            anchor_group = r
        if anchor_group is not None and names[r]:
            groups[r] = anchor_group
    photo_by_group = defaultdict(list)
    photo_by_row = defaultdict(list)
    warnings_list = [str(x.message) for x in caught]
    for image in sheet._images:
        anchor = getattr(image.anchor, '_from', None)
        if anchor is None or anchor.col != 2:
            continue
        row = anchor.row + 1
        group = groups.get(row)
        if group is None:
            warnings_list.append(f'Фото без товарной строки: {row}')
            continue
        try:
            path = store_photo(output, image._data())
            photo_by_group[group].append((row,path))
            photo_by_row[row].append(path)
        except (ValueError, OSError) as exc:
            warnings_list.append(f'Фото, строка {row}: {exc}')
    for row, raw in embedded_emf_jpegs(price_path):
        group = groups.get(row)
        if group is None:
            continue
        try:
            path=store_photo(output,raw)
            photo_by_group[group].append((row,path))
            photo_by_row[row].append(path)
            warnings_list.append(f'Восстановлен вложенный JPEG из EMF, строка {row}')
        except ValueError as exc:
            warnings_list.append(f'Не удалось восстановить EMF строки {row}: {exc}')
    # A vertically merged photo cell explicitly covers all its rows.
    for area in sheet.merged_cells.ranges:
        if area.min_col == area.max_col == 3:
            anchored = [p for r in range(area.min_row, area.max_row+1) for p in photo_by_row.get(r,[])]
            if anchored:
                for r in range(area.min_row, area.max_row+1):
                    photo_by_row.setdefault(r, anchored)
    group_rows=defaultdict(list)
    for r, group in groups.items():
        group_rows[group].append(r)
    records, used_ids, used_keys = [], set(), set()
    next_id = max(template_ids, default=0)+1
    unmatched_template_ids = set(template_ids)
    for r, group in groups.items():
        name = clean(names[r])
        if not name:
            continue
        size = clean(sizes[r])
        raw_price = costs[r]
        price = prices(raw_price)
        # Skip completely blank non-product rows but keep real unpriced models.
        if not size and price is None and not photo_by_group.get(group):
            continue
        aliases = {name_key(name)} | {name_key(x) for x in name.split('//')}
        match_sets = [template[k] for k in aliases if k in template]
        matches = match_sets[0] if len(match_sets) == 1 else []
        # Explicit text in the photo column distinguishes variants (e.g. colours).
        variant = clean(sheet.cell(r,3).value)
        display_name = name + (f' — {variant}' if variant else '')
        detailed=belt_variants(name,size,template) or color_variants(name,size,template,group_rows[group],sizes,costs)
        if detailed:
            variants=[(x['name'],x['size'],x if x['id'] is not None else None) for x in detailed]
        else:
            variants=[]
            for actual_size in candidate_sizes(size,matches):
                same=[x for x in matches if size_key(x['size'])==size_key(actual_size) and x['id'] not in used_ids]
                variants.append((display_name,actual_size,same[0] if len(same)==1 else None))
        for variant_name, actual_size, match in variants:
            key = (name_key(variant_name),size_key(actual_size))
            if key in used_keys:
                if not detailed:
                    warnings_list.append(f'Повтор товара в строке {r}: {variant_name}, {actual_size}')
                continue
            used_keys.add(key)
            if match and match['id'] in used_ids:
                match=None
            pid = match['id'] if match else next_id
            if match:
                unmatched_template_ids.discard(pid)
            else:
                next_id += 1
            used_ids.add(pid)
            chosen_price = price if price is not None else (match['price'] if match else None)
            photo = next(iter(photo_by_row.get(r,[])), None)
            if not photo and photo_by_group.get(group):
                # Same model only. Prefer nearest preceding anchor within that group.
                anchors = sorted(photo_by_group[group])
                preceding = [p for row,p in anchors if row <= r]
                photo = preceding[-1] if preceding else anchors[0][1]
            records.append(dict(id=pid,name=variant_name,size=actual_size,price=chosen_price if chosen_price is not None else 0,
                                active=int(chosen_price is not None),photo_path=photo,price_row=r,
                                template_id=match['id'] if match else None,template_name=match['name'] if match else '',
                                source_price=clean(raw_price),price_source='прайс' if price is not None else ('шаблон' if chosen_price is not None else 'нет цены')))
    if not records:
        raise ValueError('В прайсе не найдены товары')
    conn = connect_db(output)
    try:
        create_tables(conn)
        ensure_photo_column(conn)
        sid = conn.execute("INSERT INTO seasons(start_date,status) VALUES(?,'active')",
                           (date.fromisoformat(start_date).isoformat() if start_date else date.today().isoformat(),)).lastrowid
        conn.executemany('INSERT INTO products(id,name,size,price,current_stock,active,photo_path) VALUES(?,?,?,?,0,?,?)',
                         [(p['id'],p['name'],p['size'],p['price'],p['active'],p['photo_path']) for p in records])
        conn.executemany('INSERT INTO season_opening_stock(season_id,product_id,opening_stock) VALUES(?,?,0)',
                         [(sid,p['id']) for p in records])
        check = conn.execute('INSERT INTO inventory_check(season_id,date) SELECT id,start_date FROM seasons WHERE id=?',(sid,)).lastrowid
        conn.executemany('INSERT INTO inventory_items(inventory_check_id,product_id,expected_remain,actual_remain,difference) VALUES(?,?,0,0,0)',
                         [(check,p['id']) for p in records])
        conn.commit()
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    finally:
        conn.close()
    with (output.parent/'catalog_import.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.DictWriter(file,fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    report = dict(products=len(records),with_photos=sum(bool(p['photo_path']) for p in records),
                  images=len({p['photo_path'] for p in records if p['photo_path']}),
                  template_matches=sum(p['template_id'] is not None for p in records),
                  no_price=sum(not p['active'] for p in records),
                  template_price=sum(p['price_source']=='шаблон' for p in records),
                  template_ids_not_imported=len(unmatched_template_ids),
                  no_photo=[dict(id=p['id'],name=p['name'],size=p['size']) for p in records if not p['photo_path']],
                  notes=warnings_list)
    (output.parent/'import_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--price',required=True,type=Path)
    parser.add_argument('--template',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--start-date')
    args=parser.parse_args()
    report=import_catalog(args.price,args.template,args.output,args.start_date)
    print(json.dumps({k:v for k,v in report.items() if not isinstance(v,list)},ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
