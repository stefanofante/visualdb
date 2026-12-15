"""Multi-dialect SQLAlchemy engine creation.

Abstracts away the URL differences between the supported database dialects and
provides a lightweight connection test. Credentials arrive already resolved:
this module never reads the keyring or the encrypted vault (``meta/secrets``).

Two engine-level safeguards are applied to every connection opened here:

* SQLite enforces foreign keys only when ``PRAGMA foreign_keys`` is switched on
  for each connection, so it is enabled on connect.
* DuckDB can read and write arbitrary local files and URLs from plain SQL
  (``read_csv``, ``COPY``, ``ATTACH``, extensions). The application never needs
  that, so external access is disabled once the database itself is open.
"""

from __future__ import annotations

import importlib.util
import re
from threading import Lock
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import quote

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.pool import QueuePool

Dialect = Literal[
    "postgresql", "mysql", "mssql", "oracle", "sqlite", "duckdb", "sqlcipher"
]

# Mapping of logical dialect -> SQLAlchemy ``dialect+driver`` string.
_DRIVERS: dict[Dialect, str] = {
    "postgresql": "postgresql+psycopg",
    "mysql": "mysql+pymysql",
    "mssql": "mssql+pyodbc",
    "oracle": "oracle+oracledb",
    "sqlite": "sqlite",
    "duckdb": "duckdb",  # provided by the duckdb_engine package
    "sqlcipher": "sqlite+pysqlcipher",  # encrypted SQLite (SQLCipher)
}

# File-based / embedded dialects: ``database`` is a file path (or in-memory).
FILE_DIALECTS = {"sqlite", "duckdb", "sqlcipher"}

# Dialects that understand ``SET <name> = <value>`` for session settings.
_SET_DIALECTS = {"postgresql", "mysql"}


@dataclass(slots=True)
class ConnectionConfig:
    """Resolved connection parameters for a single database.

    ``credentials`` are assumed to be already decrypted by the caller.
    For SQLite use ``database`` as the file path (or ``":memory:"``).
    """

    dialect: Dialect
    host: str | None = None
    port: int | None = None
    database: str | None = None
    username: str | None = None
    password: str | None = None
    # Extra dialect-specific URL query args, e.g. {"driver": "ODBC Driver 18 for SQL Server"}.
    query: dict[str, str] = field(default_factory=dict)
    # Session settings applied via ``SET`` on every new connection (e.g. timezone,
    # search_path, statement_timeout, app.current_user_email for Postgres RLS).
    session_settings: dict[str, str] = field(default_factory=dict)
    # Passphrase for an encrypted local file DB (SQLCipher / encrypted DuckDB).
    # Assumed already decrypted by the caller; absent = no file encryption.
    encryption_key: str | None = None
    # Extra kwargs forwarded to ``create_engine`` (pool sizing, echo, ...).
    engine_kwargs: dict[str, Any] = field(default_factory=dict)
    # Open a SQLite file only if it already exists. Saved connections set this so
    # a moved or mistyped path fails instead of silently creating an empty file.
    must_exist: bool = False
    read_only: bool = False
    file_stamp: str | None = None
    # DuckDB only: keep ``read_csv``/``COPY``/``ATTACH``/extension loading
    # available to SQL run on this engine. Off unless a caller opts in.
    allow_external_access: bool = False


def _build_url(config: ConnectionConfig) -> URL:
    """Translate a :class:`ConnectionConfig` into a SQLAlchemy ``URL``."""
    if config.dialect not in _DRIVERS:
        raise ValueError(f"Unsupported dialect: {config.dialect!r}")

    drivername = _DRIVERS[config.dialect]

    if config.dialect in FILE_DIALECTS:
        # No host/user; ``database`` is the file path (empty => in-memory).
        database = config.database or ":memory:"
        if config.dialect == "sqlcipher":
            if not config.encryption_key:
                raise ValueError("Encrypted SQLite requires a passphrase.")
            return URL.create(
                drivername, password=config.encryption_key, database=database
            )
        if config.dialect == "sqlite" and config.must_exist and database != ":memory:":
            # ``mode=rw`` makes the driver itself refuse to create the file, which
            # closes the gap between an existence check and the actual open.
            normalized = database.replace("\\", "/")
            if normalized.startswith("//"):
                normalized = "//" + normalized
            uri = "file:" + quote(normalized, safe="/:")
            return URL.create(
                drivername, database=uri, query={"mode": "ro" if config.read_only else "rw", "uri": "true"}
            )
        return URL.create(drivername=drivername, database=database)

    return URL.create(
        drivername=drivername,
        username=config.username,
        password=config.password,
        host=config.host,
        port=config.port,
        database=config.database,
        query=config.query,
    )


def _session_statement(dialect: str, key: str, value: str) -> str | None:
    """Build a ``SET`` statement for ``key``/``value`` on ``dialect`` (or ``None``).

    PostgreSQL and MySQL support generic session settings. File databases
    return ``None``; Oracle and SQL Server raise ``ValueError`` rather than
    sending invalid SQL. ``key`` is validated and MySQL values use UTF-8 hex
    text so quotes and backslashes are independent of the SQL mode.
    """
    if dialect in {"oracle", "mssql"}:
        raise ValueError(f"Generic session settings are not supported for {dialect}.")
    if dialect not in _SET_DIALECTS:
        return None
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)*", key):
        raise ValueError("Invalid session setting name.")
    safe = str(value).replace("'", "''")
    if dialect == "mysql":
        encoded = str(value).encode("utf-8").hex()
        return f"SET {key} = CONVERT(X'{encoded}' USING utf8mb4)"
    return f"SET {key} = '{safe}'"


def encryption_supported(dialect: str) -> bool:
    """Return ``True`` if the driver needed for encrypted files is installed.

    * ``sqlcipher`` requires ``pysqlcipher3`` or ``sqlcipher3``.
    * ``duckdb`` uses native encryption (via the ``duckdb_engine`` package).
    """
    if dialect == "sqlcipher":
        return bool(
            importlib.util.find_spec("pysqlcipher3")
            or importlib.util.find_spec("sqlcipher3")
        )
    if dialect == "duckdb":
        return bool(importlib.util.find_spec("duckdb_engine"))
    return False


def build_engine(config: ConnectionConfig) -> Engine:
    """Build a SQLAlchemy :class:`Engine` from resolved connection parameters.

    Pool pre-ping is enabled by default so stale connections are detected and
    recycled transparently. Callers may override any ``create_engine`` option
    through ``config.engine_kwargs``. When ``config.session_settings`` is given,
    the corresponding ``SET`` statements run on every new connection. When
    ``config.encryption_key`` is set, the encrypted file (SQLCipher or DuckDB) is
    opened with that passphrase.
    """
    if config.dialect == "duckdb" and config.encryption_key:
        engine = _build_encrypted_duckdb(config)
        _protect_file(engine, config)
        return engine

    if config.dialect == "sqlcipher" and not encryption_supported("sqlcipher"):
        raise RuntimeError(
            "Encrypted SQLite not available: install the SQLCipher driver "
            "(pysqlcipher3 or sqlcipher3)."
        )

    url = _build_url(config)
    kwargs: dict[str, Any] = {"pool_pre_ping": True}
    kwargs.update(config.engine_kwargs)
    if config.dialect == "duckdb" and config.read_only:
        kwargs.setdefault("connect_args", {})["read_only"] = True
    engine = create_engine(url, **kwargs)
    _protect_file(engine, config)
    if config.dialect in {"sqlite", "sqlcipher"}:
        _enforce_sqlite_foreign_keys(engine)
    if config.dialect == "duckdb" and not config.allow_external_access:
        _disable_duckdb_external_access(engine)
    _register_session_settings(engine, config)
    return engine


def _protect_file(engine, config):
    """Recheck before opening a new handle and before reusing a pool entry."""
    if (not config.must_exist or config.dialect not in FILE_DIALECTS
            or not config.database or config.database == ":memory:"):
        return
    from dbvisual.core.resources import inspect_file
    from dbvisual.i18n import t

    def check():
        file = inspect_file(config.database)
        if config.file_stamp and config.file_stamp != file.stamp:
            raise ValueError(t("workspace.replaced"))

    @event.listens_for(engine, "do_connect")
    def before_connect(*_):
        # mode=rw/ro already enforces this inside SQLite and preserves the
        # driver's DBAPIError contract when the file is absent.
        if config.dialect != "sqlite":
            check()

    @event.listens_for(engine, "checkout")
    def on_checkout(*_):
        check()


def _enforce_sqlite_foreign_keys(engine: Engine) -> None:
    """Turn on foreign-key enforcement for every new SQLite connection.

    The pragma is per connection and is ignored inside a transaction, so it runs
    in the ``connect`` event before SQLAlchemy starts any work.
    """

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
        finally:
            cursor.close()


def _disable_duckdb_external_access(engine: Engine) -> None:
    """Confine SQL on this engine to the opened database.

    The setting belongs to the DuckDB instance and cannot be re-enabled while it
    is running; repeating it on later pooled connections is a no-op.
    """

    @event.listens_for(engine, "connect")
    def _lock(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SET enable_external_access = false")
        finally:
            cursor.close()


def _build_encrypted_duckdb(config: ConnectionConfig) -> Engine:
    """Open an encrypted DuckDB file via ``ATTACH ... (ENCRYPTION_KEY ...)``.

    A root connection owns the attachment. Each pooled connection is an
    independent DuckDB cursor so readers cannot roll back a writer's transaction.
    """
    path = (config.database or "").replace("\\", "/").replace("'", "''")
    if not path or path == ":memory:":
        raise ValueError("An encrypted DuckDB requires a file path.")
    key = (config.encryption_key or "").replace("'", "''")
    import duckdb
    from duckdb_engine import ConnectionWrapper

    root = None
    root_lock = Lock()

    def _connect():
        nonlocal root
        with root_lock:
            if root is None:
                if config.must_exist:
                    from dbvisual.core.resources import verified_file
                    verified_file({"database": config.database, "stamp": config.file_stamp})
                candidate = duckdb.connect(":memory:")
                try:
                    candidate.execute(
                        f"ATTACH '{path}' AS encdb (ENCRYPTION_KEY '{key}'"
                        + (", READ_ONLY)" if config.read_only else ")")
                    )
                    if not config.allow_external_access:
                        candidate.execute("SET enable_external_access = false")
                except Exception:
                    candidate.close()
                    # Native errors can contain the passphrase.
                    raise RuntimeError("Could not open the encrypted DuckDB file.") from None
                root = candidate
            connection = root.cursor()
            try:
                connection.execute("USE encdb")
            except Exception:
                connection.close()
                raise
            return ConnectionWrapper(connection)

    kwargs: dict[str, Any] = {"poolclass": QueuePool}
    kwargs.update(config.engine_kwargs)
    kwargs["creator"] = _connect
    engine = create_engine("duckdb:///:memory:", **kwargs)

    @event.listens_for(engine, "engine_disposed")
    def _close_root(_engine):
        nonlocal root
        with root_lock:
            if root is not None:
                root.close()
                root = None

    # Registered after the ATTACH listener: the file must be open first.
    if not config.allow_external_access:
        _disable_duckdb_external_access(engine)
    return engine


def _register_session_settings(engine: Engine, config: ConnectionConfig) -> None:
    """Attach a connect listener that applies ``config.session_settings``."""
    if not config.session_settings:
        return
    settings = dict(config.session_settings)
    dialect = config.dialect

    if config.dialect == "postgresql":

        @event.listens_for(engine, "connect")
        def _set_session(dbapi_conn, _record):
            previous = dbapi_conn.autocommit
            dbapi_conn.autocommit = True
            try:
                with dbapi_conn.cursor() as cursor:
                    for key, value in settings.items():
                        cursor.execute("SELECT set_config(%s, %s, false)", (key, value))
            finally:
                dbapi_conn.autocommit = previous

        return

    @event.listens_for(engine, "connect")
    def _apply_session_settings(dbapi_connection: Any, _record: Any) -> None:
        statements = [
            stmt
            for stmt in (_session_statement(dialect, k, v) for k, v in settings.items())
            if stmt
        ]
        if not statements:
            return
        cursor = dbapi_connection.cursor()
        try:
            for stmt in statements:
                cursor.execute(stmt)
        finally:
            cursor.close()


def connection_error(engine: Engine) -> str | None:
    """Return ``None`` when ``engine`` connects, else a short cause for the user.

    SQLite needs a catalog read because opening a file never fails by itself.
    The message names the kind of failure without echoing the driver text, which
    can contain the connection URL.
    """
    from sqlalchemy import literal, select
    from sqlalchemy.exc import (
        DatabaseError,
        InterfaceError,
        NoSuchModuleError,
        OperationalError,
    )

    file_based = engine.dialect.name in {"sqlite", "duckdb"}
    try:
        with engine.connect() as conn:
            if engine.dialect.name == "sqlite":
                conn.exec_driver_sql("SELECT count(*) FROM sqlite_master")
            else:
                conn.execute(select(literal(1)))
        return None
    except (ImportError, NoSuchModuleError):
        return "The database driver for this type is not installed."
    except (OperationalError, InterfaceError):
        if file_based:
            return "The file could not be opened as a database of this type."
        return "The server could not be reached or refused these credentials."
    except DatabaseError:
        if file_based:
            return (
                "The file is not a database of this type, or its passphrase is wrong."
            )
        return "The database rejected the connection."
    except Exception:  # driver-specific failures outside the DBAPI hierarchy
        return "The connection could not be opened."


def test_connection(engine: Engine) -> bool:
    """Return ``True`` when ``engine`` can open a working connection."""
    return connection_error(engine) is None
