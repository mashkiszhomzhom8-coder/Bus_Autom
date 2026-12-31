from io import BytesIO
from pathlib import Path
from PIL import Image
import pytest
from openpyxl import Workbook
from openpyxl.drawing.image import Image as ExcelImage

from inventory_app.ui.demo import create_demo
from inventory_app.ui.operations import add_product
from inventory_app.ui.record_changes import edit_product
from inventory_app.ui.queries import read_database, inventory_snapshot
from inventory_app.ui.photos import photo_data, photo_url
from inventory_app.scripts.import_catalog import import_catalog


def picture(color):
    data=BytesIO()
    Image.new('RGB',(100,80),color).save(data,'PNG')
    return data.getvalue()


def test_create_replace_remove_photo(tmp_path):
    db=tmp_path/'demo.db'
    create_demo(db)
    pid=add_product(db,2,'Тест фото','M',100,picture('red'))
    def path():
        with read_database(db) as conn:
            return conn.execute('SELECT photo_path FROM products WHERE id=?',(pid,)).fetchone()[0]
    old=path()
    assert photo_data(db,old).startswith('data:image/jpeg;base64,')
    assert photo_url(db,old).startswith('/product-photos/')
    assert photo_url(db,'../../demo.db') is None
    edit_product(db,2,pid,'Тест фото','M',100,picture('blue'))
    assert path()!=old
    with pytest.raises(ValueError):
        edit_product(db,2,pid,'Не должно сохраниться','M',100,b'not an image')
    with read_database(db) as conn:
        assert conn.execute('SELECT name FROM products WHERE id=?',(pid,)).fetchone()[0]=='Тест фото'
    edit_product(db,2,pid,'Тест фото','M',100,None)
    assert path() is None


def test_catalog_import(tmp_path):
    price=tmp_path/'price.xlsx'
    book=Workbook(); sheet=book.active
    sheet.append(['','Описание','Фото','Размер','Розница','Мелкий опт','Опт'])
    sheet.append(['','Категория']);sheet.merge_cells('B2:G2')
    sheet.append(['','Куртка',None,'S,M',None,None,1000])
    sheet.add_image(ExcelImage(BytesIO(picture('red'))),'C3')
    sheet.append(['','Шлем',None,'L',None,None,None])
    book.save(price)
    template=tmp_path/'template.xlsx'
    book=Workbook(); sheet=book.active; sheet.title='Шаблон прайса'
    sheet.append(['ID','Описание','Цена','Фото','Размеры','Поставка','Остатки','Наличие'])
    sheet.append([10,'Куртка',900,None,'S',50,10,60])
    sheet.append([11,'Куртка',900,None,'M',50,10,60])
    sheet.append([12,'Первый товар',100,None,'M',50,10,60])
    book.save(template)
    db=tmp_path/'catalog'/'catalog.db'
    report=import_catalog(price,template,db,'2026-12-31')
    assert report['products']==3 and report['with_photos']==2 and report['template_matches']==2
    with read_database(db) as conn:
        rows=inventory_snapshot(conn,1)['products']
        assert {p['id'] for p in rows if p['name']=='Куртка'}=={10,11}
        assert all(p['price']==1000 and p['stock']==0 for p in rows if p['name']=='Куртка')
        assert next(p for p in rows if p['name']=='Шлем')['active']==0
        assert conn.execute('SELECT COUNT(*) FROM orders').fetchone()[0]==0
    with pytest.raises(FileExistsError):
        import_catalog(price,template,db)
