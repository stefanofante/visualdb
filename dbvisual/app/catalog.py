"""Progressive object discovery. No row scans or recursive FK reflection."""

from __future__ import annotations

import json
from dataclasses import dataclass
from urllib.parse import urlencode

from sqlalchemy import inspect, text

from dbvisual.app.open_database import saved_engine

PAGE = 40


@dataclass(frozen=True)
class Relation:
    name: str
    view: bool
    columns: int | None = None
    rows: int | None = None

    def url(self, cid):
        return "/sheets/0?" + urlencode({"connection_id": cid, "table": self.name})


def relations(row, secrets, search="", offset=0, views=None, *, counts=True):
    engine = saved_engine(row, secrets)
    try:
        with engine.connect() as conn:
            return page(conn, row.get("schemas"), search, offset, views, counts)
    finally:
        engine.dispose()


def page(conn, schemas, search, offset, views, counts):
    dial = conn.dialect.name
    inspector = inspect(conn)
    out = []
    remaining = offset
    for schema in schemas or [None]:
        prefix = schema + "." if schema else ""
        if dial in ("sqlite", "duckdb"):
            # Avoid scanning the remote schema or loading all column metadata.
            if dial == "sqlite":
                scope = conn.dialect.identifier_preparer.quote(schema or "main")
                select = (
                    f"SELECT name, type='view' AS v, NULL AS n, NULL AS r "
                    f"FROM {scope}.sqlite_schema WHERE type IN ('table','view') "
                    "AND substr(name,1,7) != 'sqlite_'"
                )
            else:
                select = """SELECT table_name AS name, false AS v, column_count AS n,
                            estimated_size AS r FROM duckdb_tables()
                            WHERE database_name=current_database() AND NOT internal
                              AND schema_name=coalesce(:schema,current_schema())
                            UNION ALL SELECT view_name, true, column_count, NULL FROM duckdb_views()
                            WHERE database_name=current_database() AND NOT internal
                              AND schema_name=coalesce(:schema,current_schema())"""
            stmt = f"SELECT * FROM ({select}) AS objects WHERE instr(lower(:prefix || name),lower(:q))>0"
            if views is not None:
                stmt += " AND v" if views else " AND NOT v"
            stmt += " ORDER BY name LIMIT :size OFFSET :skip"
            args = dict(
                prefix=prefix,
                q=search,
                schema=schema,
                size=PAGE + 1 - len(out),
                skip=remaining,
            )
            items = conn.execute(text(stmt), args).all()
            if remaining and not items and len(schemas or []) > 1:
                # An offset can span schemas. Count only matching catalog entries.
                query = stmt.split(" ORDER BY ")[0]
                remaining -= conn.scalar(
                    text(f"SELECT count(*) FROM ({query}) AS names"), args
                )
                continue
            remaining = 0
            for name, view, cols, estimate in items:
                if counts and dial == "sqlite":
                    try:
                        cols = conn.scalar(
                            text("SELECT count(*) FROM pragma_table_xinfo(:n,:s)"),
                            {"n": name, "s": schema or "main"},
                        )
                    except Exception:
                        # E.g. a view referencing an unavailable extension.
                        cols = None
                out.append(Relation(prefix + name, bool(view), cols, estimate))
        else:
            names = []
            if views is not True:
                names.extend(
                    (n, False) for n in inspector.get_table_names(schema=schema)
                )
            if views is not False:
                names.extend((n, True) for n in inspector.get_view_names(schema=schema))
            matches = [
                (n, v)
                for n, v in sorted(names)
                if search.casefold() in (prefix + n).casefold()
            ]
            chunk = matches[remaining : remaining + PAGE + 1 - len(out)]
            remaining = max(0, remaining - len(matches))
            columns = {}
            if counts and chunk:
                from sqlalchemy.engine.reflection import ObjectKind

                try:
                    columns = inspector.get_multi_columns(
                        schema=schema,
                        kind=ObjectKind.ANY,
                        filter_names=[n for n, _ in chunk],
                    )
                except NotImplementedError:
                    pass
            for name, view in chunk:
                fields = columns.get((schema, name))
                out.append(
                    Relation(prefix + name, view, len(fields) if fields else None)
                )
        if len(out) > PAGE:
            break
    return out[:PAGE], len(out) > PAGE


def binding(definition):
    try:
        data = json.loads(definition["queryspec_json"])
        return data if isinstance(data, dict) else {}
    except (ValueError, KeyError, TypeError):
        return {}


def definitions(store, cid):
    return [
        d for d in store.list_definitions() if binding(d).get("connection_id") == cid
    ]
