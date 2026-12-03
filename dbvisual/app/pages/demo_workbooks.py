from fastapi import HTTPException
from nicegui import ui

from dbvisual.app.app_settings import data_dir
from dbvisual.app.notebook_store import notebook_url
from dbvisual.app.shell import frame
from dbvisual.app.state import get_state
from dbvisual.demo.workbook_samples import open_workbook, SAMPLES, TONAL_NOTEBOOK
from dbvisual.i18n import t
from editions.acustica.acustica import GROUPS
from editions.acustica.workbooks import groups_for
from editions.acustica.lingua_acustica import label
from editions.acustica.worksheet import worksheet


@ui.page('/demo/workbooks/{key}')
def demo_workbook(key: str, section: str = ""):
    if key not in SAMPLES:
        raise HTTPException(404)
    book, ids, engine, metadata = open_workbook(key, get_state(), data_dir())
    groups = groups_for(book, GROUPS)
    active = next((g for g in groups if g[1][0][0] == section), groups[0])
    with frame(active='/schema'):
        with ui.row():
            ui.link(t('shell.sample_database_cba744'), '/schema?demo=true')
            if key == 'tonale':
                ui.link(t('help.4cf84b3175b7'), notebook_url(TONAL_NOTEBOOK))
            for group in groups:
                if group != active:
                    ui.link(label(group[0]), f'/demo/workbooks/{key}?section={group[1][0][0]}')
        worksheet(active, ids, engine, metadata, book, shared_demo=True)
