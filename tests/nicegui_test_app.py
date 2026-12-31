import os
from nicegui import ui
from inventory_app.ui.layout import register
register(os.environ['BUSAUTOM_TEST_DB'], demo=os.environ.get('BUSAUTOM_TEST_READONLY') != '1')
ui.run(show=False, reload=False)
