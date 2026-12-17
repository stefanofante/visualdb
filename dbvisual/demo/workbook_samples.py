"""Open the ACUSTICA catalog without replacing earlier demo data."""
from contextlib import closing
import gzip
import json
from importlib.resources import files
import sqlite3

from filelock import FileLock

from dbvisual.app.notebook_store import exists, save_notebook
from dbvisual.demo.install import install, personal_copy
from dbvisual.i18n import LANGUAGES, catalog, t
from dbvisual.notebook.document import Cell, Notebook
from editions.acustica.acustica import GROUPS, install_math, register_book
from editions.acustica.workbooks import BOOKS, groups_for, install_book

SAMPLES = {book.key: book for book in BOOKS}
# These worksheets already belong to DBVisual_Demo.sqlite in earlier versions.
SHARED = frozenset({"riverbero", "tonale"})


def workbook_path(book, profile):
    demo = personal_copy(profile)
    if book.key in SHARED:
        return demo
    return demo.parent / "acustica" / (book.key + ".sqlite")


def application_name(book):
    # The source filename is also the persistent application identifier.
    return "DBVisual Demo · " + book.source


def definition_book(store, definition, profile):
    """Match only definitions in the demo application on its own local database."""
    from dbvisual.app.catalog import binding
    from editions.acustica.localization import built_in

    if not built_in(definition["name"]):
        return None
    app = store.get_application(definition["app_id"])
    if app is None:
        return None
    book = next((b for b in BOOKS if application_name(b) == app["name"]), None)
    if book is None:
        return None
    cid = binding(definition).get("connection_id")
    connection = store.get_connection(cid) if cid else None
    if (connection and connection["dialect"] == "sqlite"
            and connection["database"] == str(workbook_path(book, profile))):
        return book
    return None


def source_group(book, name):
    """Identify a shipped input form without changing the saved definition."""
    for group in groups_for(book, GROUPS):
        for table, title in group[1]:
            if name == title:
                return group, table
    return None


def tonal_notebook_name(profile):
    """Reuse the saved notebook across upgrades and interface language changes."""
    title = 'examples.contour_notebook'
    for language in LANGUAGES:
        name = catalog(language)[title]
        if exists(name, profile):
            return name
    return str(t(title))


def load_factory(db, key):
    if key not in SHARED:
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
    with FileLock(str(demo.path.parent / 'setup.lock'), timeout=120):
        if key not in SHARED:
            # Several building models use the same schema with different cases.
            # Opening one must never change another model's data or formula views.
            folder = workbook_path(book, profile).parent
            folder.mkdir(exist_ok=True)
            path = install_book(book, GROUPS, folder)
            return register_book(state, book, path, application=application_name(book))

        with closing(sqlite3.connect(demo.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS demo_workbooks (name TEXT PRIMARY KEY)')
            if not db.execute('SELECT 1 FROM demo_workbooks WHERE name=?', (key,)).fetchone():
                with closing(sqlite3.connect(':memory:')) as source:
                    load_factory(source, key)
                    copy_model(source, db, key)
                db.execute('INSERT INTO demo_workbooks VALUES (?)', (key,))
        entry = register_book(state, book, demo.path, application=application_name(book))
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
