"""One local SQLite database per source workbook."""
from contextlib import closing
from dataclasses import dataclass
import gzip
import json
import math
import os
import tempfile
from pathlib import Path
import shutil
import sqlite3

HERE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Book:
    key: str
    source: str
    group: int
    case: int = 0


BOOKS = (
    Book('riverbero', 'tempo di riverberazione_CORREZIONE.xls', 0),
    Book('massa', 'Calcolo Rw - legge di massa.xlsx', 1),
    Book('barriera', 'Calcolo barriere.xlsx', 2),
    Book('modi', 'Room-Mode-Calculator-Metric.xlsm', 3),
    Book('tonale', 'Componente Tonale [226 confronto isofoniche Aesse Ambiente].xls', 4),
    Book('parete-1', 'Parete 1 - Rw.xls', 5, 1), Book('p1', 'p1.xls', 5, 2),
    Book('facciata', 'Facciata - D2mntw.xls', 5, 3), Book('f', 'f.xls', 5, 4),
    Book('solaio-3', 'Solaio 3 - Lnw.xls', 5, 5),
)


def groups_for(book, groups):
    indexes = [book.group]
    if book.case:
        indexes.append(6)
    if book.key == 'tonale':
        indexes.append(7)
    return [groups[i] for i in indexes]


def register_math(conn):
    for name,arity in [('pow',2),('sqrt',1),('log10',1),('tanh',1),('floor',1)]:
        def safe(*args, f=getattr(math,name)):
            if None in args: return None
            try: return f(*args)
            except (ValueError,OverflowError): return None
        conn.create_function(name,arity,safe,deterministic=True)


def materialize(book, groups, source, target, archive):
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as src, closing(sqlite3.connect(target)) as db:
        src.backup(db)
        register_math(db)
        objects = dict(db.execute("SELECT name,type FROM sqlite_schema WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%'"))
        roots = {n for _, inputs, outputs in groups_for(book, groups) for n, _ in inputs + outputs}
        keep = roots.copy()
        def inspect(op, name, column, database, caller):
            if op == sqlite3.SQLITE_READ:
                keep.update((name, caller))
            return sqlite3.SQLITE_OK
        db.set_authorizer(inspect)
        try:
            for n in roots:
                db.execute(f'EXPLAIN SELECT * FROM "{n}"')
        finally:
            db.set_authorizer(None)
        for kind in ('view','table'):
            for n, obj in objects.items():
                if obj == kind and n not in keep:
                    db.execute(f'DROP {kind} "' + n.replace('"','""') + '"')
        if book.case:
            for table in ('spettri_edilizia','elementi_edilizia'):
                db.execute(f'DELETE FROM {table} WHERE prospetto_id<>?', (book.case,))
            db.execute('DELETE FROM prospetti WHERE id<>?', (book.case,))
            # IDs 1–5 belong to source sheets; 6–8 are the three complete examples.
            example = 6 if book.case <= 2 else 7 if book.case <= 4 else 8
            db.execute('DELETE FROM pr_caso WHERE id NOT IN (?,?)', (book.case,example))
            for table in ('pr_elemento','pr_giunto','pr_forma'):
                db.execute(f'DELETE FROM {table} WHERE caso NOT IN (SELECT id FROM pr_caso)')
            for table, key, parent in [('pr_accoppiamento','giunto','pr_giunto'),
                                       ('pr_prestazione','elemento','pr_elemento'),('pr_rivestimento','elemento','pr_elemento')]:
                db.execute(f'DELETE FROM {table} WHERE {key} NOT IN (SELECT id FROM {parent})')
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError(f'Foreign key conflict in {book.source}')
        db.execute('CREATE TABLE workbook_sheets (id INTEGER PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL)')
        db.execute('CREATE TABLE workbook_cells (sheet INTEGER, row_no INTEGER, col_no INTEGER, value, formula TEXT, PRIMARY KEY(sheet,row_no,col_no)) WITHOUT ROWID')
        with gzip.open(archive, 'rt', encoding='utf-8') as stream:
            for index, (title, kind, cells) in enumerate(json.load(stream), 1):
                db.execute('INSERT INTO workbook_sheets VALUES (?,?,?)', (index,title,kind))
                db.executemany('INSERT INTO workbook_cells VALUES (?,?,?,?,?)', ((index,*c) for c in cells))
        db.commit()
        db.execute('VACUUM')


def install_book(book, groups, profile):
    path = profile / (book.key + '.sqlite')
    if path.exists():
        return path
    with tempfile.NamedTemporaryFile(dir=profile, prefix=f".{book.key}-", delete=False) as handle:
        temp = Path(handle.name)
    try:
        seed = HERE / 'seeds' / path.name
        legacy = profile / 'ACUSTICA.sqlite'
        if seed.exists() and not legacy.exists():
            shutil.copyfile(seed,temp)
        else:
            materialize(book, groups, legacy if legacy.exists() else HERE/'ACUSTICA.sqlite', temp,
                        HERE/'workbook-data'/f'{book.key}.json.gz')
        try:
            if os.name == 'nt':
                os.rename(temp, path)
            else:
                os.link(temp, path)
        except FileExistsError:
            # Another launch finished first. Never overwrite the working database.
            if not path.is_file():
                raise
    finally:
        temp.unlink(missing_ok=True)
    return path
