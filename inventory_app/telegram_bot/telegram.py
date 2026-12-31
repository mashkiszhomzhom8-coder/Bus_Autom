"""Small Telegram Bot API long-polling client; no bot credentials in URLs logged."""
import json
import logging
import time
from urllib.request import Request, urlopen

from . import service
from .matching import catalog, extract_order

logger=logging.getLogger(__name__)
STATUS={'draft':'черновик','pending':'ожидает владельца','approved':'проведён',
        'rejected':'отклонён','cancelled':'отменён'}


class TelegramError(Exception):
    pass


class Telegram:
    def __init__(self, token):
        self.base='https://api.telegram.org/bot'+token+'/'

    def call(self, method, **params):
        try:
            request=Request(self.base+method,data=json.dumps(params).encode(),headers={'Content-Type':'application/json'})
            with urlopen(request,timeout=40) as response:
                result=json.load(response)
            if not result.get('ok'):
                raise TelegramError()
            return result['result']
        except Exception:
            raise TelegramError(f'Ошибка Telegram API: {method}') from None

    def send(self,chat,text,buttons=None):
        params={'chat_id':chat,'text':text}
        if buttons:
            params['reply_markup']={'inline_keyboard':[[{'text':label,'callback_data':value}] for label,value in buttons]}
        return self.call('sendMessage',**params)


def label(p):
    return f"{p['name']} · {p['size'] or 'без размера'} · {p['price']} ₽"


def summary(request):
    lines=[]
    total=0
    stock={}
    for line in request['lines']:
        p=line['selected']
        qty=line['quantity']
        subtotal=p['price']*qty
        total+=subtotal
        stock[p['id']]=stock.get(p['id'],0)+qty
        lines.append(f"{p['name']} ({p['size'] or '—'}) × {qty} = {subtotal} ₽")
    warning=any(stock[l['selected']['id']]>l['selected']['current_stock'] for l in request['lines'])
    return '\n'.join(lines)+f'\nИтого: {total} ₽'+('\n⚠ На момент разбора часть товара отсутствовала.' if warning else '')


class Bot:
    def __init__(self,api,path,owner=None,key=None,model='gpt-6-luna',daily_limit=100):
        self.api,self.path,self.owner,self.key,self.model,self.daily_limit=api,path,owner,key,model,daily_limit
        if owner is not None:
            service.initialize(path)

    def draft_screen(self,request):
        chat,rid=request['chat_id'],request['id']
        if request['status']!='draft':
            self.api.send(chat,f"Заявка №{rid}: {STATUS[request['status']]}.")
            return
        for index,line in enumerate(request['lines']):
            if line['selected'] is None:
                options=[(f"{n+1}. {p['size'] or '—'} · {p['price']} ₽",f"c:{rid}:{index}:{p['id']}")
                         for n,p in enumerate(line['choices'])]
                variants='\n'.join(f'{n+1}. {label(p)}' for n,p in enumerate(line['choices']))
                options.append(('Отменить / уточнить текст',f'x:{rid}'))
                self.api.send(chat,f"Заявка №{rid}, позиция {index+1}/{len(request['lines'])}: "
                              f"{line['query']}, размер {line['size'] or 'не указан'}, {line['quantity']} шт.\n"
                              'Выберите точную модель и размер. Если нужного варианта нет, отмените и уточните заказ.\n'+variants,options)
                return
        self.api.send(chat,f"Проверьте заявку №{rid}:\n"+summary(request),
                      [('Отправить владельцу',f's:{rid}'),('Отменить',f'x:{rid}')])

    def owner_screen(self,request):
        rid=request['id']
        text=f"Заявка №{rid} · сезон №{request['season_id']}\nКлиент: {request['client_name']} {request['username']}\n"
        text+=summary(request)+'\nОстатки могут измениться; допускается отрицательное наличие.\nИсходный текст:\n'+request['raw_text']
        # Telegram messages are limited to 4096 characters.
        self.api.send(self.owner,text[:4000],[('Подтвердить и провести',f'a:{rid}'),('Отклонить',f'r:{rid}')])

    def message(self,msg):
        if msg.get('chat',{}).get('type')!='private' or msg.get('from',{}).get('id')!=msg['chat']['id']:
            return
        chat=msg['chat']['id']
        text=msg.get('text','').strip()
        command=text.split()[0].split('@')[0] if text.startswith('/') else ''
        if command=='/id' or self.owner is None:
            self.api.send(chat,f'Ваш Telegram ID: {chat}')
            return
        if command in ('/start','/help'):
            disclosure=' Текст заказа обрабатывается OpenAI API; не отправляйте телефон, адрес и другие личные данные.' if self.key else ''
            self.api.send(chat,'Напишите заказ: название, размер и количество, например: «2 шлема KHAN M, защита голени S 1 шт».'
                          ' Затем выберите товары и отправьте заявку владельцу. Сам заказ будет проведён только владельцем.'
                          +disclosure+'\n/myorders — мои заявки.\n/id — ваш ID.')
            return
        if command=='/pending':
            if chat!=self.owner:
                self.api.send(chat,'Команда доступна владельцу.')
                return
            requests=service.pending(self.path)
            if not requests:
                self.api.send(chat,'Нет ожидающих заявок.')
            for request in requests:
                self.owner_screen(request)
            return
        if command=='/myorders':
            requests=service.my_requests(self.path,chat)
            if not requests:
                self.api.send(chat,'Заявок пока нет.')
            for request in requests:
                if request['status']=='draft':
                    self.draft_screen(request)
                else:
                    self.api.send(chat,f"Заявка №{request['id']}: {STATUS[request['status']]}"
                                  +(f", заказ №{request['order_id']}" if request['order_id'] else ''),
                                  [('Отменить',f"x:{request['id']}")] if request['status']=='pending' else None)
            return
        if command or not text:
            self.api.send(chat,'Отправьте текст заказа или /help.')
            return
        previous=service.find_message(self.path,chat,msg['message_id'])
        if previous:
            self.draft_screen(previous)
            return
        try:
            if len(text)>1500:
                raise ValueError('Заказ должен содержать не более 1500 символов.')
            rows=catalog(self.path)
            if self.key:
                service.claim_parse(self.path,chat,msg['message_id'],self.daily_limit)
            lines=extract_order(text,rows,self.key,self.model)
            user=msg['from']
            name=' '.join(s for s in (user.get('first_name'),user.get('last_name')) if s) or f'Telegram {chat}'
            username='@'+user['username'] if user.get('username') else str(chat)
            draft=service.create_draft(self.path,chat,msg['message_id'],name,username,text,lines,rows)
        except ValueError as exc:
            self.api.send(chat,str(exc))
            return
        self.draft_screen(draft)

    def callback(self,callback):
        user=callback['from']['id']
        message=callback.get('message',{})
        if message.get('chat',{}).get('type')!='private' or message['chat']['id']!=user or self.owner is None:
            return
        try:
            self.api.call('answerCallbackQuery',callback_query_id=callback['id'])
            parts=callback.get('data','').split(':')
            action=parts[0]
            if action not in ('c','s','x','a','r') or len(parts)!=(4 if action=='c' else 2):
                raise ValueError('Неизвестная кнопка.')
            rid=int(parts[1])
            if action=='c':
                self.draft_screen(service.select(self.path,rid,user,int(parts[2]),int(parts[3])))
            elif action=='s':
                request=service.submit(self.path,rid,user)
                try:
                    self.owner_screen(request)
                except TelegramError:
                    self.api.send(user,f'Заявка №{rid} сохранена. Владельцу доступна в списке /pending, но уведомление не доставлено.')
                else:
                    self.api.send(user,f'Заявка №{rid} отправлена владельцу. Ожидайте решения.', [('Отменить',f'x:{rid}')])
            elif action=='x':
                service.cancel(self.path,rid,user)
                self.api.send(user,f'Заявка №{rid} отменена.')
            else:
                request,changed=service.decide(self.path,rid,user,self.owner,action=='a')
                status=STATUS[request['status']]
                details=f" · заказ №{request['order_id']}" if request['order_id'] else ''
                self.api.send(user,f'Заявка №{rid}: {status}{details}.')
                if changed:
                    try:
                        self.api.send(request['chat_id'],f'Заявка №{rid}: {status}{details}.')
                    except TelegramError:
                        logger.warning('Уведомление клиента не доставлено; статус доступен в /myorders')
        except ValueError as exc:
            self.api.send(user,str(exc))

    def handle(self,update):
        if 'message' in update:
            self.message(update['message'])
        elif 'callback_query' in update:
            self.callback(update['callback_query'])

    def poll(self):
        offset=None
        while True:
            try:
                params={'timeout':25,'allowed_updates':['message','callback_query']}
                if offset is not None:
                    params['offset']=offset
                updates=self.api.call('getUpdates',**params)
                for update in updates:
                    try:
                        self.handle(update)
                    except Exception:
                        # Business changes, if committed, remain recoverable via lists.
                        msg=update.get('message') or update.get('callback_query',{}).get('message',{})
                        if msg.get('chat',{}).get('type')=='private':
                            try:
                                self.api.send(msg['chat']['id'],'Не удалось завершить действие. Проверьте /myorders или /pending перед повтором.')
                            except TelegramError:
                                pass
                        # Never print raw customer messages or secret-bearing URLs.
                        logger.warning('Ошибка обработки обновления Telegram %s',update.get('update_id'))
                    offset=update['update_id']+1
            except TelegramError:
                logger.warning('Telegram недоступен. Повтор через 5 секунд.')
                time.sleep(5)
