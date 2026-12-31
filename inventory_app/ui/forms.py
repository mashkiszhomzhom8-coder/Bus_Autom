"""Forms for adding inventory products, supplies and manually entered orders."""
from datetime import date
import logging
from nicegui import ui
from .operations import add_product, add_supply, add_order, integer

logger = logging.getLogger(__name__)


def product_form(db_path, season_id, refresh):
    done = False
    with ui.dialog() as dialog, ui.card().classes('form-card'):
        ui.label('Новый товар').classes('form-title')
        ui.label('Новая позиция начнёт сезон с нулевым остатком. Наличие увеличивается через поставку.').classes('muted text-sm')
        name = ui.input('Название товара').mark('product-name').props('outlined autofocus').classes('w-full')
        size = ui.input('Размер (необязательно)').mark('product-size').props('outlined').classes('w-full')
        price = ui.number('Цена, ₽', min=0, step=1, value=None, format='%.0f').mark('product-price').props('outlined').classes('w-full')
        error = ui.label('').classes('form-error')

        def save():
            nonlocal done
            if done:
                return
            done = True
            button.disable()
            try:
                pid = add_product(db_path, season_id, name.value, size.value, price.value)
            except Exception as exc:
                logger.warning('Не удалось добавить товар: %s', exc)
                error.set_text(str(exc))
                done = False
                button.enable()
                return
            dialog.close()
            refresh()
            ui.notify(f'Товар №{pid} добавлен', type='positive')

        with ui.row().classes('w-full justify-end gap-3'):
            ui.button('Отмена', on_click=dialog.close).props('flat no-caps')
            button = ui.button('Сохранить товар', on_click=save).mark('save-operation').props('unelevated no-caps').classes('action-button')
    dialog.open()


def transaction_form(db_path, season_id, products, refresh, *, sale, start_date):
    options = {p['id']: p for p in products if not sale or p['active']}
    labels = {pid: f"{p['name']} • {p['size'] or 'Без размера'} · №{pid}"
              + (f" · {p['price']} ₽" if sale else '')
              + (' · неактивен' if not p['active'] else '') for pid, p in options.items()}
    cart = {}
    done = False
    with ui.dialog() as dialog, ui.card().classes('form-card wide-form'):
        ui.label('Новый заказ' if sale else 'Новая поставка').classes('form-title')
        ui.label('Списание после проведения. Отрицательное наличие допускается.' if sale else
                 'Поступление увеличит наличие. Неактивные товары из поставки будут восстановлены.').classes('muted text-sm')
        if sale:
            with ui.row().classes('w-full gap-3'):
                client = ui.input('Имя клиента').mark('order-client').props('outlined').classes('flex-1')
                telegram = ui.input('Telegram (необязательно)').props('outlined').classes('flex-1')
        initial_date = max(date.today().isoformat(), start_date)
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
                        ui.label(f'{amount} шт.').classes('font-medium')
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
                    oid, total = add_order(db_path, season_id, client.value, telegram.value, when.value, lines)
                    message = f'Заказ №{oid} проведён на {total:,} ₽'.replace(',', ' ')
                else:
                    sid = add_supply(db_path, season_id, when.value, lines)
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
                button = ui.button('Провести заказ' if sale else 'Провести поставку', on_click=save).mark('save-operation').props('unelevated no-caps').classes('action-button')
            with cart_slot:
                cart_view()
    dialog.open()
