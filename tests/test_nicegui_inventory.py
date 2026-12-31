from io import BytesIO
from pathlib import Path
import pytest
from PIL import Image
from openpyxl import load_workbook
from inventory_app.ui.demo import create_demo
from inventory_app.ui.inventory import conduct_inventory
from inventory_app.ui.operations import add_supply, add_order, add_product
from inventory_app.ui.queries import read_database, inventory_snapshot
from inventory_app.ui.excel_export import export_season
from inventory_app.ui.photos import photo_data
from inventory_app.ui.record_changes import edit_product


@pytest.fixture
def db(tmp_path):
    p=tmp_path/'demo.db'
    create_demo(p)
    return p


def situation(db):
    with read_database(db) as conn:
        return inventory_snapshot(conn,2)


def expected(db):
    return {p['id']:p['stock'] for p in situation(db)['products']}


def test_partial_inventory_after_sales_and_supplies(db):
    initial=expected(db)
    cid,checked,changed=conduct_inventory(db,2,{1:0,2:initial[2]+3,3:initial[3]},initial)
    assert (checked,changed)==(3,2)
    after=situation(db)
    assert expected(db)[1]==0
    assert expected(db)[2]==initial[2]+3
    assert expected(db)[4]==initial[4]
    lines=[x for x in after['inventory'] if x['id']==cid]
    assert len(lines)==3 and all(i['kind']=='partial' for i in lines)
    assert next(i for i in lines if i['product_id']==1)['difference']==-initial[1]
    assert len([m for m in after['movements'] if m['type']=='инвентаризация' and m['source_id']==cid])==2
    assert all(p['stock']==p['calculated_stock'] for p in after['products'])
    # An order afterwards uses the actual stock from the inventory.
    add_order(db,2,'Клиент','', '2026-12-29',[{'product_id':1,'quantity':2,'price':2400}])
    assert expected(db)[1]==-2
    # G is the accounting base (initial + adjustments), not the physical count.
    sheet=load_workbook(BytesIO(export_season(db,2))).active
    r=next(i for i in range(2,sheet.max_row+1) if sheet.cell(i,1).value==1)
    assert sheet.cell(r,7).value==12-initial[1]
    assert sheet.cell(r,8).value==-2


def test_full_requires_all_including_inactive(db):
    before=expected(db)
    with pytest.raises(ValueError):
        conduct_inventory(db,2,{1:0},before,full=True)
    cid,count,changed=conduct_inventory(db,2,{pid:0 for pid in before},before,full=True)
    assert count==len(before)
    assert all(stock==0 for stock in expected(db).values())
    assert all(i['kind']=='full' for i in situation(db)['inventory'] if i['id']==cid)


def test_invalid_and_stale_inventory_atomic(db):
    before=expected(db)
    for counts in ({1:-1},{1:1.5},{1:None},{1:True},{9999:1},{}):
        data=db.read_bytes()
        with pytest.raises(ValueError):
            conduct_inventory(db,2,counts,before)
        assert db.read_bytes()==data
    add_supply(db,2,'2026-12-29',[{'product_id':1,'quantity':1}])
    data=db.read_bytes()
    with pytest.raises(ValueError,match='изменилось'):
        conduct_inventory(db,2,{1:0,2:0},before)
    assert db.read_bytes()==data
    with pytest.raises(ValueError):
        conduct_inventory(db,1,{1:0},before)
    assert db.read_bytes()==data


def test_template_style_and_shared_photo(db):
    data=BytesIO()
    Image.new('RGB',(100,80),'red').save(data,'PNG')
    edit_product(db,2,1,'Костюм спортивный','46',2400,data.getvalue())
    edit_product(db,2,2,'Костюм спортивный','48',2400,data.getvalue())
    book=load_workbook(BytesIO(export_season(db,2,lambda p:photo_data(db,p))))
    sheet=book.active
    row=next(i for i in range(2,sheet.max_row+1) if sheet.cell(i,1).value==1)
    assert sheet.cell(row+1,1).value==2
    assert f'B{row}:B{row+1}' in sheet.merged_cells
    assert f'C{row}:C{row+1}' in sheet.merged_cells
    assert f'D{row}:D{row+1}' in sheet.merged_cells
    assert sheet['B1'].font.name=='Times New Roman'
    assert sheet['C1'].font.color.rgb=='FFC00000'
    assert sheet['A1'].border.left.style=='medium'
    assert sheet.column_dimensions['D'].width==41
    assert sheet.row_dimensions[1].height==35
    assert len(sheet._images)==1
