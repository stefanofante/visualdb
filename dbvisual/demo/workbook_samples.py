"""Open the two acoustic examples shared by the demo and the desktop edition."""
from contextlib import closing
import gzip
import json
from importlib.resources import files
import sqlite3

from filelock import FileLock

from dbvisual.app.notebook_store import exists, save_notebook
from dbvisual.demo.install import install
from dbvisual.i18n import LANGUAGES, catalog, t
from dbvisual.notebook.document import Cell, Notebook
from editions.acustica.acustica import GROUPS, install_math, register_book
from editions.acustica.workbooks import BOOKS

SAMPLES = {b.key: b for b in BOOKS if b.key in ('riverbero', 'tonale')}


def tonal_notebook_name(profile):
    """Reuse the saved notebook across upgrades and interface language changes."""
    title = 'examples.contour_notebook'
    for language in LANGUAGES:
        name = catalog(language)[title]
        if exists(name, profile):
            return name
    return str(t(title))


def load_factory(db, key):
    if key not in SAMPLES:
        raise KeyError(key)
    source = files('dbvisual.demo').joinpath('assets', 'workbooks', key + '.sql.gz')
    db.executescript(gzip.decompress(source.read_bytes()).decode('utf-8'))


def copy_model(source, target, key):
    """Reuse the demo's editable room data and give each source workbook its own cell tables."""
    objects = source.execute(
        "SELECT type,name,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' "
        "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'view' THEN 1 ELSE 2 END"
    )
    for kind, name, statement in objects:
        dest = key + '_' + name if name in ('workbook_sheets', 'workbook_cells') else name
        if key == 'riverbero' and name.startswith('rt_') and target.execute(
            'SELECT 1 FROM sqlite_schema WHERE name=? AND type=?', (name, kind)
        ).fetchone():
            continue
        if dest != name:
            statement = statement.replace('TABLE ' + name, 'TABLE ' + dest, 1)
        target.execute(statement)
        if kind == 'table':
            rows = source.execute('SELECT * FROM "' + name + '"')
            marks = ','.join('?' for _ in rows.description)
            target.executemany(f'INSERT INTO "{dest}" VALUES ({marks})', rows)


def open_workbook(key, state, profile):
    book = SAMPLES[key]
    demo = install(state, profile)
    install_math()
    with FileLock(str(demo.path.parent / 'setup.lock')):
        with closing(sqlite3.connect(demo.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS demo_workbooks (name TEXT PRIMARY KEY)')
            if not db.execute('SELECT 1 FROM demo_workbooks WHERE name=?', (key,)).fetchone():
                with closing(sqlite3.connect(':memory:')) as source:
                    load_factory(source, key)
                    copy_model(source, db, key)
                db.execute('INSERT INTO demo_workbooks VALUES (?)', (key,))
        entry = register_book(state, book, demo.path, application='DBVisual Demo · ' + book.source)
        if key == 'tonale':
            ensure_tonal_notebook(entry[1], profile, tonal_notebook_name(profile))
        return entry


def ensure_tonal_notebook(ids, profile, name):
    if not exists(name, profile):
        result_id = ids['report', GROUPS[4][2][0][1]]
        caption = json.dumps(t("examples.contour_chart"), ensure_ascii=False)
        save_notebook(name, Notebook(
            source={'kind': 'report', 'definition_id': result_id},
            cells=[Cell(source='bands = dbv.read("all")\nprint(bands.description)'),
                   Cell(source=f'dbv.publish({caption}, list(bands), x="hz", '
                               'y=["livello_db", "curva_2003_db", "curva_precedente_db"], '
                               'kind="line", source=bands)')]
        ), profile)
