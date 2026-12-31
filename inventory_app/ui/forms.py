"""Forms for adding inventory products, supplies and manually entered orders."""
from datetime import date
import logging
import base64
from .photos import UNCHANGED, normalize_photo, photo_data
from nicegui import ui
from .operations import add_product, add_supply, add_order, integer
from .record_changes import edit_product, edit_order, edit_supply

logger = logging.getLogger(__name__)


def product_form(db_path, season_id, refresh, record=None):
    done = False
    photo = UNCHANGED
    with ui.dialog() as dialog, ui.card().classes('form-card'):
        ui.label('Редактирование товара' if record else 'Новый товар').classes('form-title')
        ui.label('Наличие и исторические цены заказов не изменяются.' if record else 'Новая позиция начнёт сезон с нулевым остатком. Наличие увеличивается через поставку.').classes('muted text-sm')
        name = ui.input('Название товара', value=record['name'] if record else '').mark('product-name').props('outlined autofocus').classes('w-full')
        size = ui.input('Размер (необязательно)', value=record['size'] or '' if record else '').mark('product-size').props('outlined').classes('w-full')
        price = ui.number('Цена, ₽', min=0, step=1, value=record['price'] if record else None, format='%.0f').mark('product-price').props('outlined').classes('w-full')
        initial = photo_data(db_path, record.get('photo_path')) if record else None
        preview = ui.image(initial or '').classes('w-32 h-32 self-center').props('fit=contain')
        preview.set_visibility(bool(initial))

        async def upload_photo(e):
            nonlocal photo
            try:
                photo = normalize_photo(await e.file.read())
                preview.set_source('data:image/jpeg;base64,' + base64.b64encode(photo).decode())
                preview.set_visibility(True)
                error.set_text('')
            except ValueError as exc:
                error.set_text(str(exc))
            finally:
                uploader.reset()

        def remove_photo():
            nonlocal photo
            photo = None
            preview.set_visibility(False)

        with ui.row().classes('w-full items-center'):
            uploader = ui.upload(label='Загрузить фотографию', on_upload=upload_photo, auto_upload=True,
                                 max_file_size=25_000_000).props('accept=image/jpeg,image/png,image/webp').classes('w-full')
            ui.button('Убрать фото', on_click=remove_photo).props('flat')
        error = ui.label('').classes('form-error')

        def save():
            nonlocal done
            if done:
                return
            done = True
            button.disable()
            try:
                if record:
                    pid = record['id']
                    edit_product(db_path, season_id, pid, name.value, size.value, price.value, photo)
                else:
                    pid = add_product(db_path, season_id, name.value, size.value, price.value, photo)
            except Exception as exc:
                logger.warning('Не удалось добавить товар: %s', exc)
                error.set_text(str(exc))
                done = False
                button.enable()
                return
            dialog.close()
            refresh()
            ui.notify(f'Товар №{pid} сохранён', type='positive')

        with ui.row().classes('w-full justify-end gap-3'):
            ui.button('Отмена', on_click=dialog.close).mark('cancel-product').props('flat no-caps')
            button = ui.button('Сохранить товар', on_click=save).mark('save-operation').props('unelevated no-caps').classes('action-button')
    dialog.open()


def transaction_form(db_path, season_id, products, refresh, *, sale, start_date, record=None, items=()):
    existing = {i['product_id'] for i in items}
    options = {p['id']: dict(p) for p in products if not sale or p['active'] or p['id'] in existing}
    if sale and record:
        for item in items:
            options[item['product_id']]['price'] = item['price_at_moment']
    labels = {pid: f"{p['name']} • {p['size'] or 'Без размера'} · №{pid}"
              + (f" · {p['price']} ₽" if sale else '')
              + (' · неактивен' if not p['active'] else '') for pid, p in options.items()}
    cart = {}
    for item in items:
        if item['quantity'] > 0:
            pid = item['product_id']
            cart[pid] = cart.get(pid, 0) + item['quantity']
    done = False
    with ui.dialog() as dialog, ui.card().classes('form-card wide-form'):
        ui.label(('Редактирование заказа' if sale else 'Редактирование поставки') if record else ('Новый заказ' if sale else 'Новая поставка')).classes('form-title')
        if record:
            ui.label('Измените количество кнопками − / + или замените позицию.').classes('muted text-sm')
        ui.label('Списание после проведения. Отрицательное наличие допускается.' if sale else
                 'Поступление увеличит наличие. Неактивные товары из поставки будут восстановлены.').classes('muted text-sm')
        if sale:
            with ui.row().classes('w-full gap-3'):
                client = ui.input('Имя клиента', value=record['client_fio'] if record else '').mark('order-client').props('outlined').classes('flex-1')
                telegram = ui.input('Telegram (необязательно)', value=(record['tg_user'] or '') if record else '').props('outlined').classes('flex-1')
        initial_date = record['date'] if record else max(date.today().isoformat(), start_date)
        when = ui.input('Дата', value=initial_date).props('type=date outlined stack-label').classes('w-full')
        with ui.row().classes('w-full items-end gap-2 flex-nowrap'):
            choice = ui.select(labels, label='Найти товар', with_input=True).mark('line-product').props('outlined clearable options-dense').classes('flex-1 min-w-0')
            quantity = ui.number('Количество', value=1, min=1, step=1, format='%.0f').mark('line-quantity').props('outlined').classes('w-28')
            def append():
                try:
                    pid = integer(choice.value, 'Товар')
                    amount = integer(quantity.value, 'Количество')
                    if pid not in options:
                        raise ValueError('Выберите товар из списка')
                    new_quantity = integer(cart.get(pid, 0) + amount, 'Количество')
                    cart[pid] = new_quantity
                    choice.value = None
                    quantity.value = 1
                    error.set_text('')
                    cart_view.refresh()
                except ValueError as exc:
                    error.set_text(str(exc))
            ui.button('Добавить', icon='add', on_click=append).mark('add-line').props('unelevated no-caps').classes('action-button self-center').tooltip('Добавить позицию')
        error = ui.label('').classes('form-error')
        if not options:
            ui.label('Нет подходящих товаров. Сначала добавьте товар в каталог.').classes('muted text-sm')

        @ui.refreshable
        def cart_view():
            with ui.column().classes('w-full gap-2 cart-list'):
                if not cart:
                    ui.label('Позиции ещё не добавлены').classes('muted py-6 self-center')
                for pid, amount in cart.items():
                    p = options[pid]
                    with ui.row().classes('w-full items-center cart-row'):
                        with ui.column().classes('flex-1 gap-0'):
                            ui.label(p['name']).classes('font-medium')
                            ui.label(f"Размер {p['size'] or '—'} • №{pid}").classes('muted text-xs')
                        def adjust(delta, product_id):
                            try:
                                cart[product_id] = integer(cart[product_id] + delta, 'Количество')
                                error.set_text('')
                                cart_view.refresh()
                            except ValueError as exc:
                                error.set_text(str(exc))
                        ui.button(icon='remove', on_click=lambda product_id=pid: adjust(-1, product_id)).props('flat round dense').set_enabled(amount > 1)
                        ui.label(f'{amount} шт.').classes('font-medium')
                        ui.button(icon='add', on_click=lambda product_id=pid: adjust(1, product_id)).props('flat round dense')
                        if sale:
                            ui.label(f"{p['price'] * amount:,} ₽".replace(',', ' ')).classes('font-semibold w-24 text-right')
                        def remove(product_id=pid):
                            cart.pop(product_id, None)
                            cart_view.refresh()
                        ui.button(icon='close', on_click=remove).props('flat round dense').tooltip('Убрать позицию')
                if cart:
                    with ui.row().classes('w-full items-center justify-between pt-2'):
                        ui.label(f'Всего: {sum(cart.values())} шт.').classes('muted')
                        if sale:
                            total = sum(options[pid]['price'] * q for pid, q in cart.items())
                            ui.label(f'{total:,} ₽'.replace(',', ' ')).classes('text-2xl font-semibold')
            button.set_enabled(bool(cart) and not done)

        def save():
            nonlocal done
            if done:
                return
            done = True
            button.disable()
            lines = [{'product_id': pid, 'quantity': amount, 'price': options[pid]['price']} for pid, amount in cart.items()]
            try:
                if sale:
                    if record:
                        oid, total = edit_order(db_path, season_id, record['id'], client.value, telegram.value, when.value, lines)
                    else:
                        oid, total = add_order(db_path, season_id, client.value, telegram.value, when.value, lines)
                    message = f'Заказ №{oid} проведён на {total:,} ₽'.replace(',', ' ')
                else:
                    sid = edit_supply(db_path, season_id, record['id'], when.value, lines) if record else add_supply(db_path, season_id, when.value, lines)
                    message = f'Поставка №{sid} проведена'
            except Exception as exc:
                logger.warning('Операция не проведена: %s', exc)
                error.set_text(str(exc))
                done = False
                button.set_enabled(bool(cart))
                return
            dialog.close()
            refresh()
            ui.notify(message, type='positive')

        with ui.column().classes('w-full'):
            # The refreshable renders before the footer; the button is created first
            # in a row below, then the content is rendered in its reserved container.
            cart_slot = ui.column().classes('w-full')
            with ui.row().classes('w-full justify-end gap-3'):
                ui.button('Отмена', on_click=dialog.close).props('flat no-caps')
                button = ui.button('Сохранить изменения' if record else ('Провести заказ' if sale else 'Провести поставку'), on_click=save).mark('save-operation').props('unelevated no-caps').classes('action-button')
            with cart_slot:
                cart_view()
    dialog.open()



def confirm_status(title, message, action, refresh):
    with ui.dialog() as dialog, ui.card().classes('form-card'):
        ui.label(title).classes('form-title')
        ui.label(message)
        error = ui.label('').classes('form-error')

        def confirm():
            button.disable()
            try:
                action()
            except Exception as exc:
                error.set_text(str(exc))
                button.enable()
                return
            dialog.close()
            refresh()
            ui.notify('Статус изменён', type='positive')

        with ui.row().classes('w-full justify-end'):
            ui.button('Отмена', on_click=dialog.close).props('flat')
            button = ui.button('Подтвердить', on_click=confirm).mark('confirm-status').classes('action-button')
    dialog.open()
