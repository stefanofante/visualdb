"""Inspect and edit the SELECT statements used by the local acoustic database."""
from contextlib import closing, contextmanager
from pathlib import Path
from functools import lru_cache
import re
import sqlite3
import time
import sqlparse

from dbvisual.i18n import t
from nicegui import ui

SOURCE = Path(__file__).with_name('ACUSTICA.sqlite')


def definitions(db):
    result = {}
    for name, sql in db.execute("SELECT name, sql FROM sqlite_schema WHERE type='view'"):
        match = re.match(r'^CREATE\s+VIEW\s+(?:"[^"]+"|\w+)\s+AS\s+', sql, re.I)
        if match:
            result[name] = sql[match.end():]
    return result


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def related(db, root, views):
    used = {root}
    def inspect(op, table, column, database, source):
        if op == sqlite3.SQLITE_READ:
            used.update((table, source))
        return sqlite3.SQLITE_OK
    db.set_authorizer(inspect)
    try:
        db.execute('EXPLAIN SELECT * FROM ' + quote(root))
    finally:
        db.set_authorizer(None)
    return [root, *sorted((used & views.keys()) - {root})]


@contextmanager
def connection(engine):
    pooled = engine.raw_connection()
    try:
        yield pooled.driver_connection
    finally:
        pooled.close()


def evaluate(db, name, original, statement, save=False):
    """SQLite validates a draft in the same schema; preview always rolls back."""
    db.execute('BEGIN IMMEDIATE')
    try:
        current = definitions(db)
        if name not in current or current[name] != original:
            raise ValueError(str(t('acustica.changed')))
        view = quote(name)
        columns = [c[0] for c in db.execute('SELECT * FROM ' + view + ' LIMIT 0').description]
        db.execute('DROP VIEW ' + view)
        db.execute('CREATE VIEW ' + view + ' AS ' + statement)
        deadline = time.monotonic() + 5
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
        try:
            cursor = db.execute('SELECT * FROM ' + view + ' LIMIT 10')
            if columns != [c[0] for c in cursor.description]:
                raise ValueError(str(t('acustica.keep_columns')) + ' ' + ', '.join(columns))
            sample = cursor.fetchall()
            for other in current:
                db.execute('EXPLAIN SELECT * FROM ' + quote(other))
        finally:
            db.set_progress_handler(None, 0)
        if save:
            db.commit()
        return columns, sample
    finally:
        if db.in_transaction:
            db.rollback()


@lru_cache(maxsize=128)
def format_statement(statement):
    return sqlparse.format(statement, reindent=True, keyword_case='upper')


def open_editor(engine, root, captions, refresh, demo_key=None):
    with connection(engine) as db:
        views = definitions(db)
        if root not in views:
            ui.notify(t('acustica.stored_value'))
            return
        names = related(db, root, views)
    if demo_key:
        from dbvisual.demo.workbook_samples import load_factory
        with closing(sqlite3.connect(':memory:')) as db:
            load_factory(db, demo_key)
            factory = definitions(db)
    else:
        seed = SOURCE.parent / 'seeds' / Path(engine.url.database).name
        with closing(sqlite3.connect((seed if seed.exists() else SOURCE).as_uri() + '?mode=ro', uri=True)) as db:
            factory = definitions(db)
    with ui.dialog() as dialog, ui.card().classes('w-full max-w-5xl'):
        ui.label(t('acustica.formulas')).classes('text-xl font-semibold')
        selector = ui.select({n: f'{captions.get(n, n)} ({n})' if n in captions else n
                              for n in names}, value=root, label=t('acustica.calculation')).classes('w-full')
        editor = ui.codemirror(format_statement(views[root]), language='SQL', line_wrapping=True).classes('w-full border rounded').style('height: 300px')
        preview = ui.column().classes('w-full overflow-x-auto')
        def change():
            editor.value = format_statement(views[selector.value])
            preview.clear()
        selector.on_value_change(change)
        def run(save):
            name = selector.value
            preview.clear()
            try:
                with connection(engine) as db:
                    columns, sample = evaluate(db, name, views[name], editor.value, save)
            except (sqlite3.Error, ValueError) as error:
                with preview:
                    ui.label(str(error)).classes('text-negative')
                return
            if save:
                dialog.close()
                refresh()
                return
            with preview:
                ui.table(columns=[{'name': c, 'label': c, 'field': c} for c in columns],
                         rows=[dict(zip(columns, row)) for row in sample]).props('dense flat')
        def restore():
            editor.value = format_statement(factory[selector.value])
            preview.clear()
        with ui.row():
            ui.button(t('acustica.preview_formula'), on_click=lambda: run(False))
            ui.button(t('acustica.save_formula'), on_click=lambda: run(True))
            ui.button(t('acustica.restore_formula'), on_click=restore).props('flat').bind_enabled_from(
                selector, 'value', backward=lambda n: n in factory)
            ui.button(t('acustica.close'), on_click=dialog.close).props('flat')
    dialog.open()
