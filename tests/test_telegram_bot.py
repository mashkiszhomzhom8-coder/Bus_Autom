from concurrent.futures import ThreadPoolExecutor
from datetime import date
import io
import json
import pytest

from inventory_app.ui.demo import create_demo
from inventory_app.ui.queries import read_database
from inventory_app.ui.seasons import close_season, closing_token
from inventory_app.ui.queries import inventory_snapshot
from inventory_app.telegram_bot import service, matching
from inventory_app.telegram_bot.telegram import Bot, TelegramError


@pytest.fixture
def db(tmp_path):
    path=tmp_path/'work.db'
    create_demo(path)
    service.initialize(path)
    return path


def test_local_match_and_size_guard(db):
    rows=matching.catalog(db)
    items=matching.local_parse('2 куртки M, костюм спортивный размер 46 3 шт')
    assert [i['quantity'] for i in items]==[2,3]
    assert matching.retrieve(rows,items[0]['query'],'M')[0]['name']=='Куртка утеплённая'
    assert not matching.retrieve(rows,'куртка','XXXL')
    assert matching.local_parse('защита голени и стопы M')[0]['query']=='защита голени и стопы'


def draft(db, msg=1):
    rows=matching.catalog(db)
    request=service.create_draft(db,10,msg,'Клиент','@test','2 костюма 46',
             [{'query':'костюм спортивный','size':'46','quantity':2}],rows)
    request=service.select(db,request['id'],10,0,1)
    return request


def test_approval_idempotent_and_atomic(db):
    with read_database(db) as conn:
        opening=conn.execute('SELECT current_stock FROM products WHERE id=1').fetchone()[0]
        order_count=conn.execute('SELECT COUNT(*) FROM orders').fetchone()[0]
    request=draft(db)
    assert draft(db)['id']==request['id']
    service.submit(db,request['id'],10)
    with pytest.raises(ValueError):
        service.decide(db,request['id'],10,99,True)
    with read_database(db) as conn:
        assert conn.execute('SELECT COUNT(*) FROM orders').fetchone()[0]==order_count
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:service.decide(db,request['id'],99,99,True),range(2)))
    assert sum(changed for _,changed in results)==1
    assert results[0][0]['order_id']==results[1][0]['order_id']
    with read_database(db) as conn:
        assert conn.execute('SELECT current_stock FROM products WHERE id=1').fetchone()[0]==opening-2
        assert conn.execute('SELECT COUNT(*) FROM orders').fetchone()[0]==order_count+1
        assert conn.execute('SELECT COUNT(*) FROM prod_movement WHERE source_id=? AND source=\'order\'',(results[0][0]['order_id'],)).fetchone()[0]==1


def test_price_change_rejection_and_cancel(db):
    req=draft(db)
    with pytest.raises(ValueError):
        service.submit(db,req['id'],11)
    service.submit(db,req['id'],10)
    with service.transaction(db) as conn:
        conn.execute('UPDATE products SET price=price+1 WHERE id=1')
    with pytest.raises(ValueError):
        service.decide(db,req['id'],99,99,True)
    assert service.get(db,req['id'])['status']=='pending'
    assert service.decide(db,req['id'],99,99,False)[0]['status']=='rejected'
    req=draft(db,2)
    service.submit(db,req['id'],10)
    service.cancel(db,req['id'],10)
    assert not service.decide(db,req['id'],99,99,True)[1]


def test_stale_season_and_api_budget(db):
    request=draft(db)
    service.submit(db,request['id'],10)
    with read_database(db) as conn:
        data=inventory_snapshot(conn,2)
    close_season(db,2,{p['id']:p['stock'] for p in data['products']},expected_token=closing_token(data))
    with pytest.raises(ValueError):
        service.decide(db,request['id'],99,99,True)
    service.claim_parse(db,10,1,1)
    for chat,msg in [(10,1),(11,2)]:
        with pytest.raises(ValueError):
            service.claim_parse(db,chat,msg,1)


def test_mocked_openai_retrieval_context(db,monkeypatch):
    def mocked(request,timeout):
        payload=json.loads(request.data)
        assert not payload['store']
        assert payload['text']['format']['strict']
        context=json.loads(payload['input'])
        assert any('Костюм' in p['name'] for p in context['catalog_context'])
        result={'status':'completed','output':[{'type':'message','content':[{'type':'output_text',
                'text':json.dumps({'items':[{'query':'костюм','size':'46','quantity':2}]})}]}]}
        return io.BytesIO(json.dumps(result).encode())
    monkeypatch.setattr(matching,'urlopen',mocked)
    assert matching.extract_order('2 костюма размер 46',matching.catalog(db),'fake')[0]['quantity']==2


class FakeTelegram:
    def __init__(self):
        self.sent=[]
    def send(self,chat,text,buttons=None):
        self.sent.append((chat,text,buttons or []))
    def call(self,method,**kwargs):
        return True


def test_bot_full_flow(db):
    api=FakeTelegram()
    bot=Bot(api,db,99)
    bot.handle({'message':{'chat':{'type':'private','id':10},'from':{'id':10,'first_name':'Test'},
                'message_id':12,'text':'2 костюма размер 46'}})
    def click(user,data):
        bot.handle({'callback_query':{'id':'test','from':{'id':user},'message':{'chat':{'id':user,'type':'private'}},'data':data}})
    select=api.sent[-1][2][0][1]
    assert select.startswith('c:')
    click(10,select)
    send=api.sent[-1][2][0][1]
    click(10,send)
    owner_msg=next(x for x in api.sent if x[0]==99)
    approve=owner_msg[2][0][1]
    click(10,approve)
    assert service.pending(db)
    click(99,approve)
    click(99,approve)
    assert not service.pending(db)
    assert service.my_requests(db,10)[0]['status']=='approved'
