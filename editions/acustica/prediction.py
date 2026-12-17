"""Install the prediction schema once, preserving existing projects and spectra."""

import sqlite3
from contextlib import closing
from pathlib import Path

from dbvisual.i18n import t


def migrate_legacy_database(path):
    with closing(sqlite3.connect(path, timeout=60)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute("PRAGMA defer_foreign_keys=ON")
        db.execute("CREATE TABLE IF NOT EXISTS edizione_migrazioni (versione TEXT PRIMARY KEY)")
        if db.execute("SELECT 1 FROM edizione_migrazioni WHERE versione='previsione-r2'").fetchone():
            return

        script = Path(__file__).with_name("prediction_r2.sql")
        buffer = ""
        for line in script.read_text(encoding="utf-8").splitlines(keepends=True):
            buffer += line
            if sqlite3.complete_statement(buffer):
                db.execute(buffer)
                buffer = ""
        if buffer.strip():
            raise RuntimeError(t("acustica.incomplete_migration"))
        db.execute("INSERT INTO edizione_migrazioni VALUES ('previsione-r2')")
