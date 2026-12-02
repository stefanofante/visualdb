"""Shared validation and execution for user-defined reporting and lookup queries.

Two independent layers keep a custom query from changing data:

1. :func:`ensure_readonly` parses the text and accepts a single ``SELECT`` (set
   operations and read-only CTEs included) with no DML, DDL, ``INTO``, locking
   clause or opaque command.
2. :func:`readonly_result` runs it in a read-only transaction where the database
   offers one: SQLite (``PRAGMA query_only``), DuckDB, PostgreSQL, Oracle and
   MySQL/MariaDB. SQL Server has no read-only transaction mode, so there only
   the parse check and the privileges of the connection's login apply.

Neither layer restricts what a ``SELECT`` may *read*, nor functions with side
effects that the login is allowed to call. A report definition is therefore as
trusted as the person who wrote it; DuckDB file and network access is switched
off separately in :mod:`dbvisual.core.connections`.
"""

from contextlib import contextmanager
import re
from typing import Any

import sqlglot
from sqlalchemy import Engine, text
from sqlglot import exp
from sqlglot.errors import SqlglotError

_DIALECT = {"postgresql": "postgres", "mssql": "tsql", "mariadb": "mysql"}

_SQL_LITERAL = re.compile(
    r"'(?:''|\\.|[^'\\])*'|\"(?:\"\"|[^\"])*\"|`(?:``|[^`])*`"
    r"|(?P<dollar>\$(?:[A-Za-z_]\w*)?\$).*?(?P=dollar)"
    r"|--[^\n]*|/\*.*?\*/", re.DOTALL
)
_SQL_BIND = re.compile(r"(?<![:\w\\]):(\w+)(?!:)")


def bound_query(sql: str, names=()):
    """Bind declared names outside literals; preserve all other SQL colons."""
    names = set(names)

    def outside(segment):
        segment = segment.replace("::", r"\:\:")
        return _SQL_BIND.sub(
            lambda match: match[0] if match[1] in names else "\\" + match[0], segment
        )

    parts = []
    end = 0
    for literal in _SQL_LITERAL.finditer(sql):
        parts.append(outside(sql[end:literal.start()]))
        parts.append(re.sub(r"(?<!\\):", r"\\:", literal[0]))
        end = literal.end()
    parts.append(outside(sql[end:]))
    return text("".join(parts))


def ensure_readonly(sql: str, dialect: str | None = None) -> None:
    """Accept one SELECT, including set operations and read-only CTEs."""
    try:
        trees = sqlglot.parse(sql, read=_DIALECT.get(dialect or "", dialect))
    except SqlglotError as exc:
        raise ValueError("Invalid report SQL.") from exc
    trees = [tree for tree in trees if tree is not None and not isinstance(tree, exp.Semicolon)]
    allowed = (exp.Query, exp.Values)
    if dialect == "duckdb":
        allowed += (exp.Pivot, exp.Summarize, exp.Describe)
    if len(trees) != 1 or not isinstance(trees[0], allowed):
        raise ValueError("Only a single SELECT query is allowed.")
    if trees[0].find(exp.DML, exp.DDL, exp.Into, exp.Lock, exp.Command, exp.Copy):
        raise ValueError("The query must be read-only.")


@contextmanager
def readonly_connection(engine: Engine, sql: str):
    """Yield a connection restricted to reading, after checking ``sql``.

    The restriction is set for this checkout only and SQLite's setting is put
    back before the connection returns to the pool.
    """
    dialect = engine.dialect.name
    ensure_readonly(sql, dialect)
    with engine.connect() as conn:
        sqlite = dialect == "sqlite"
        if sqlite:
            prior = conn.exec_driver_sql("PRAGMA query_only").scalar_one()
            conn.exec_driver_sql("PRAGMA query_only = ON")
        elif dialect == "duckdb":
            # duckdb-engine starts an ordinary native transaction on autobegin.
            # This private checkout has no work yet. Replace its transaction mode.
            conn.begin()
            conn.exec_driver_sql("ROLLBACK")
            conn.exec_driver_sql("BEGIN TRANSACTION READ ONLY")
        elif dialect in {"postgresql", "oracle"}:
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        elif dialect in {"mysql", "mariadb"}:
            conn.exec_driver_sql("START TRANSACTION READ ONLY")
        try:
            yield conn
        finally:
            if sqlite:
                try:
                    conn.exec_driver_sql(f"PRAGMA query_only = {int(prior)}")
                except Exception:
                    conn.invalidate()
                    raise


@contextmanager
def readonly_result(engine: Engine, sql: str, params: dict[str, Any] | None = None):
    """Keep the result and any database read-only settings within one checkout."""
    with readonly_connection(engine, sql) as conn:
        with conn.execute(bound_query(sql, params or {}), params or {}) as result:
            yield result
