import os
from nicegui import ui
from inventory_app.ui.layout import register
register(os.environ['BUSAUTOM_TEST_DB'], demo=True)
ui.run(show=False, reload=False)
