"""Editable count sheet; the backend verifies the snapshot before writing."""
from nicegui import ui
from .inventory import conduct_inventory
from .operations import integer


def inventory_form(path, season_id, products, refresh):
    expected = {p['id']:p['stock'] for p in products}
    records = [dict(id=p['id'], name=p['name'], size=p['size'], status=p['status'], expected=p['stock'], actual=None)
               for p in products]
    with ui.dialog().props('persistent') as dialog, ui.card().classes('w-full gap-3 p-5').style('width: min(1100px, 95vw); max-width: 95vw !important;'):
        ui.label('Новая инвентаризация').classes('form-title')
        ui.label('Введите фактическое количество только у пересчитанных товаров. Пустая ячейка не изменяет наличие. Ноль — подтверждённое отсутствие товара.').classes('muted text-sm')
        full = ui.checkbox('Полная инвентаризация (все позиции каталога, включая неактивные)').mark('inventory-full')
        search = ui.input(placeholder='Поиск по названию, размеру или ID').props('outlined dense clearable').classes('w-full')
        grid = ui.aggrid({
            'columnDefs':[
                {'field':'id','headerName':'ID','width':85},
                {'field':'name','headerName':'Товар','flex':2,'minWidth':220},
                {'field':'size','headerName':'Размер','width':110},
                {'field':'status','headerName':'Статус','width':125},
                {'field':'expected','headerName':'По учёту','width':115},
                {'field':'actual','headerName':'Факт (введите)','editable':True,'cellDataType':'number',
                 'cellEditor':'agNumberCellEditor','cellEditorParams':{'min':0,'precision':0},'width':150,
                 'cellClass':'inventory-edit-cell'},
            ],
            'rowData':records,'defaultColDef':{'sortable':True,'filter':True,'resizable':True},
            'singleClickEdit':True,'stopEditingWhenCellsLoseFocus':True,
            'rowHeight':35, ':getRowId':'p => String(p.data.id)',
        }).classes('w-full h-[56vh] summary-grid').mark('inventory-grid')
        search.on_value_change(lambda e:grid.run_grid_method('setGridOption','quickFilterText',e.value or ''))
        error=ui.label('').classes('form-error')
        saving=False

        async def preview():
            nonlocal saving
            if saving:
                return
            saving=True
            button.disable()
            try:
                await grid.run_grid_method('stopEditing',timeout=5)
                edited=await grid.get_client_data(timeout=5)
                counts={}
                for row in edited:
                    if row.get('actual') is None or row.get('actual')=='':
                        continue
                    pid=integer(row['id'],'ID')
                    if pid not in expected or pid in counts:
                        raise ValueError('Неизвестный или повторный товар')
                    counts[pid]=integer(row['actual'],'Фактическое количество',minimum=0)
                if not counts:
                    raise ValueError('Заполните хотя бы одну фактическую ячейку')
                full_count=bool(full.value)
                if full_count and set(counts)!=set(expected):
                    raise ValueError(f'Для полной проверки заполните все {len(expected)} позиций')
                diffs=[counts[pid]-expected[pid] for pid in counts]
            except Exception as exc:
                error.set_text(str(exc))
                saving=False
                button.enable()
                return
            error.set_text('')
            with ui.dialog().props('persistent') as confirmation, ui.card().classes('form-card'):
                ui.label('Провести инвентаризацию?').classes('form-title')
                ui.label(f'Проверено позиций: {len(counts)}; расхождений: {sum(d!=0 for d in diffs)}')
                ui.label(f'Излишек: +{sum(d for d in diffs if d>0)} шт. · Недостача: {sum(d for d in diffs if d<0)} шт.')
                ui.label('Фактические количества станут текущим наличием. Проверка и движения сохранятся в истории.').classes('muted text-sm')
                confirm_error=ui.label('').classes('form-error')
                def back():
                    nonlocal saving
                    confirmation.close()
                    saving=False
                    button.enable()
                def save():
                    confirm.disable()
                    try:
                        cid, checked, adjusted=conduct_inventory(path,season_id,counts,expected,full=full_count)
                    except Exception as exc:
                        confirm_error.set_text(str(exc))
                        confirm.enable()
                        return
                    confirmation.close()
                    dialog.close()
                    refresh()
                    ui.notify(f'Инвентаризация №{cid}: {checked} позиций, {adjusted} корректировок',type='positive')
                with ui.row().classes('justify-end w-full'):
                    ui.button('Назад',on_click=back).props('flat')
                    confirm=ui.button('Провести',on_click=save).mark('inventory-confirm').classes('action-button')
            confirmation.open()
        with ui.row().classes('w-full justify-end'):
            ui.button('Отмена',on_click=dialog.close).props('flat')
            button=ui.button('Проверить и провести',on_click=preview).mark('inventory-preview').classes('action-button')
    dialog.open()
