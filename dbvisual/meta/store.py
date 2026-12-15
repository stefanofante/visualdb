"""Local metadata store: CRUD over the SQLite metadata database.

Uses SQLAlchemy Core (no ORM). The store owns its own :class:`Engine` pointed at
a SQLite file inside the user's data directory (resolved with ``platformdirs``),
or at any path supplied by tests.
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir
from sqlalchemy import Engine, create_engine, delete, event, insert, inspect, select, update

from dbvisual.meta.models import (
    applications,
    bindings,
    connections,
    definitions,
    metadata,
    views,
    webhooks,
)

_APP_NAME = "dbvisual"


def default_db_path() -> Path:
    """Return the default metadata DB path (``<user data dir>/metadata.db``)."""
    data_dir = Path(user_data_dir(_APP_NAME, appauthor=False))
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "metadata.db"


class MetadataStore:
    """CRUD facade over the local metadata database."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        """Open (and create if needed) the metadata store at ``db_path``.

        When ``db_path`` is ``None`` the default user-data location is used.
        """
        path = Path(db_path) if db_path is not None else default_db_path()
        self.engine: Engine = create_engine(f"sqlite:///{path}")

        @event.listens_for(self.engine, "connect")
        def _enable_foreign_keys(dbapi_conn, _record):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

        try:
            self.create_all()
        except Exception:
            self.engine.dispose()
            raise

    def create_all(self) -> None:
        """Create or migrate the store atomically, retaining existing rows."""
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            version = conn.exec_driver_sql("PRAGMA user_version").scalar_one()
            if version > 1:
                raise ValueError("This metadata store was created by a newer DBVisual version.")
            metadata.create_all(conn)
            if version < 1:
                columns = {c["name"] for c in inspect(conn).get_columns("connections")}
                if "schemas" not in columns:
                    conn.exec_driver_sql(
                        "ALTER TABLE connections ADD COLUMN schemas TEXT NOT NULL DEFAULT '[]'"
                    )
                conn.exec_driver_sql("PRAGMA user_version = 1")
            # Also runs after a downgrade. Never recreate or merge a binding.
            missing = select(connections).where(
                ~connections.c.id.in_(select(bindings.c.connection_id))
            )
            for row in conn.execute(missing).mappings().all():
                self._bind(conn, self._decode_connection(row))

    @staticmethod
    def _bind(conn, row, *, alias=None, file=None):
        from dbvisual.core.connections import FILE_DIALECTS
        from dbvisual.core.resources import inspect_file, server_key

        canonical = stamp = None
        if row["dialect"] in FILE_DIALECTS:
            path = row.get("database")
            if path and path != ":memory:":
                try:
                    file = file or inspect_file(path)
                    canonical, stamp = file.path, file.stamp
                except (OSError, ValueError, RuntimeError):
                    # Preserve disconnected profiles without inventing evidence
                    # about the file that will be found on reconnection.
                    pass
        else:
            stamp = server_key(row)
        resource = None
        if stamp:
            resource = conn.execute(select(bindings.c.resource_id).where(
                bindings.c.canonical == canonical, bindings.c.stamp == stamp
            )).scalar()
        conn.execute(insert(bindings).values(
            connection_id=row["id"], resource_id=resource or secrets.token_hex(16),
            canonical=canonical, stamp=stamp, alias=alias, read_only=int(bool(file and file.read_only))
        ))

    def update_binding(self, connection_id, **values):
        with self.engine.begin() as conn:
            return conn.execute(update(bindings).where(
                bindings.c.connection_id == connection_id
            ).values(**values)).rowcount

    def record_open(self, row, file=None):
        """Only record a successful open if the profile is still the same."""
        from datetime import datetime, timezone

        values = dict(recent=1, last_opened=datetime.now(timezone.utc).isoformat())
        if file:
            values.update(canonical=file.path, stamp=file.stamp, read_only=int(file.read_only))
        with self.engine.begin() as conn:
            count = conn.execute(update(bindings).where(
                bindings.c.connection_id == row["id"],
                bindings.c.resource_id == row["resource_id"],
                bindings.c.stamp == row["stamp"],
            ).values(**values)).rowcount
            if count != 1:
                from dbvisual.i18n import t
                raise ValueError(t("workspace.changed"))

    # -- connections --------------------------------------------------------

    def create_connection(
        self,
        name: str,
        dialect: str,
        host: str | None = None,
        port: int | None = None,
        database: str | None = None,
        username: str | None = None,
        options: dict[str, str] | None = None,
        schemas: list[str] | None = None,
        *,
        alias: str | None = None,
        file=None,
    ) -> int:
        """Insert a connection and return its new id."""
        with self.engine.begin() as conn:
            result = conn.execute(
                insert(connections).values(
                    id=secrets.randbits(52) + 1,
                    name=name,
                    dialect=dialect,
                    host=host,
                    port=port,
                    database=database,
                    username=username,
                    options=json.dumps(options) if options else None,
                    schemas=json.dumps(self._schemas(schemas)),
                )
            )
            cid = int(result.inserted_primary_key[0])
            self._bind(conn, dict(id=cid, dialect=dialect, database=database,
                host=host, port=port, username=username, options=options,
                schemas=self._schemas(schemas)), alias=alias, file=file)
            return cid

    def list_connections(self) -> list[dict[str, Any]]:
        """Return all saved connections as dicts (ordered by name)."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(connections, bindings).join(bindings).order_by(connections.c.name)
            ).mappings()
            return [self._decode_connection(r) for r in rows]

    def get_connection(self, connection_id: int) -> dict[str, Any] | None:
        """Return a single connection by id, or ``None`` if not found."""
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    select(connections, bindings).join(bindings).where(connections.c.id == connection_id)
                )
                .mappings()
                .first()
            )
            return self._decode_connection(row) if row else None

    def update_connection(self, connection_id: int, **values: Any) -> int:
        """Update fields of a connection; return the affected row count.

        ``options`` (if present) is JSON-encoded automatically.
        """
        if "options" in values and isinstance(values["options"], dict):
            values["options"] = json.dumps(values["options"])
        if "schemas" in values:
            values["schemas"] = json.dumps(self._schemas(values["schemas"]))
        with self.engine.begin() as conn:
            old = conn.execute(select(connections, bindings).join(bindings).where(
                connections.c.id == connection_id
            )).mappings().first()
            result = conn.execute(
                update(connections)
                .where(connections.c.id == connection_id)
                .values(**values)
            )
            if old and any(old[k] != v for k, v in values.items() if k != "name"):
                new = self._decode_connection({**old, **values})
                from dbvisual.core.connections import FILE_DIALECTS
                if new["dialect"] not in FILE_DIALECTS or new["database"] != old["database"]:
                    from dbvisual.core.resources import inspect_file
                    if (new["dialect"] in FILE_DIALECTS and old["stamp"] and
                            inspect_file(new["database"]).stamp == old["stamp"]):
                        # An explicit relocation of the same file retains its
                        # resource identity, history and explorer preferences.
                        file = inspect_file(new["database"])
                        conn.execute(update(bindings).where(
                            bindings.c.connection_id == connection_id
                        ).values(canonical=file.path, read_only=int(file.read_only)))
                    else:
                        conn.execute(delete(bindings).where(bindings.c.connection_id == connection_id))
                        self._bind(conn, new, alias=old["alias"])
            return result.rowcount

    def delete_connection(self, connection_id: int) -> int:
        """Delete a connection by id; return the affected row count."""
        with self.engine.begin() as conn:
            result = conn.execute(
                delete(connections).where(connections.c.id == connection_id)
            )
            return result.rowcount

    # -- applications -------------------------------------------------------

    def create_application(self, name: str) -> int:
        """Insert an application and return its new id."""
        with self.engine.begin() as conn:
            result = conn.execute(
                insert(applications).values(id=secrets.randbits(52) + 1, name=name)
            )
            return int(result.inserted_primary_key[0])

    def get_or_create_application(self, name: str) -> int:
        """Return the id of the application called ``name``, creating it if needed.

        Lookup and insert share one transaction, so two dialogs that both fall
        back to the same default name end up with the same application.
        """
        with self.engine.begin() as conn:
            return self._application_id(conn, name)

    @staticmethod
    def _application_id(conn: Any, name: str) -> int:
        found = conn.execute(
            select(applications.c.id).where(applications.c.name == name)
        ).scalar()
        if found is not None:
            return int(found)
        result = conn.execute(
            insert(applications).values(id=secrets.randbits(52) + 1, name=name)
        )
        return int(result.inserted_primary_key[0])

    def list_applications(self) -> list[dict[str, Any]]:
        """Return all applications as dicts (ordered by name)."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(applications).order_by(applications.c.name)
            ).mappings()
            return [dict(r) for r in rows]

    def get_application(self, app_id: int) -> dict[str, Any] | None:
        """Return a single application by id, or ``None`` if not found."""
        with self.engine.connect() as conn:
            row = (
                conn.execute(select(applications).where(applications.c.id == app_id))
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def update_application(self, app_id: int, **values: Any) -> int:
        """Update fields of an application; return the affected row count."""
        with self.engine.begin() as conn:
            result = conn.execute(
                update(applications).where(applications.c.id == app_id).values(**values)
            )
            return result.rowcount

    def delete_application(self, app_id: int) -> int:
        """Delete an application and, by cascade, everything defined in it.

        Webhook URLs live in the secret store, which this class cannot reach;
        callers that own both stores use ``dbvisual.app.definitions`` instead.
        """
        with self.engine.begin() as conn:
            # Foreign keys are enforced on this engine, so views and webhooks go
            # with their definitions; the explicit delete keeps the order clear.
            conn.execute(delete(definitions).where(definitions.c.app_id == app_id))
            result = conn.execute(
                delete(applications).where(applications.c.id == app_id)
            )
            return result.rowcount

    # -- definitions --------------------------------------------------------

    def create_definition(
        self, app_id: int, kind: str, name: str, queryspec_json: str
    ) -> int:
        """Insert a definition (form/sheet/report) and return its new id."""
        with self.engine.begin() as conn:
            result = conn.execute(
                insert(definitions).values(
                    id=secrets.randbits(52) + 1,
                    app_id=app_id,
                    kind=kind,
                    name=name,
                    queryspec_json=queryspec_json,
                )
            )
            return int(result.inserted_primary_key[0])

    def create_definition_in(
        self, application: int | str, kind: str, name: str, queryspec_json: str
    ) -> int:
        """Insert a definition into an application given by id or by name.

        A name is looked up and created if missing in the same transaction as
        the definition, so a failed insert (e.g. a duplicate definition name)
        never leaves an empty application behind.
        """
        with self.engine.begin() as conn:
            app_id = (
                application
                if isinstance(application, int)
                else self._application_id(conn, application)
            )
            result = conn.execute(
                insert(definitions).values(
                    id=secrets.randbits(52) + 1,
                    app_id=app_id,
                    kind=kind,
                    name=name,
                    queryspec_json=queryspec_json,
                )
            )
            return int(result.inserted_primary_key[0])

    def list_definitions(self, app_id: int | None = None) -> list[dict[str, Any]]:
        """Return definitions, optionally filtered by ``app_id``."""
        stmt = select(definitions).order_by(definitions.c.name)
        if app_id is not None:
            stmt = stmt.where(definitions.c.app_id == app_id)
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def get_definition(self, definition_id: int) -> dict[str, Any] | None:
        """Return a single definition by id, or ``None`` if not found."""
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    select(definitions).where(definitions.c.id == definition_id)
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def update_definition(self, definition_id: int, **values: Any) -> int:
        """Update fields of a definition; return the affected row count."""
        with self.engine.begin() as conn:
            result = conn.execute(
                update(definitions)
                .where(definitions.c.id == definition_id)
                .values(**values)
            )
            return result.rowcount

    def replace_definition_spec(
        self, definition_id: int, original: str, new: str
    ) -> bool:
        """Store ``new`` only if the definition still holds ``original``.

        Returns ``False`` when another editor or an API client changed the
        definition in the meantime; nothing is written in that case.
        """
        with self.engine.begin() as conn:
            result = conn.execute(
                update(definitions)
                .where(
                    definitions.c.id == definition_id,
                    definitions.c.queryspec_json == original,
                )
                .values(queryspec_json=new)
            )
            return result.rowcount == 1

    def change_definition_if_current(
        self, row, *, name: str | None = None, spec: str | None = None
    ) -> bool:
        """Update (``spec`` given) or delete ``row`` only if it is unchanged.

        ``row`` is the definition as the caller last read it. Every stored field
        is compared in the same statement that writes, so a concurrent rename or
        edit from the UI or the API makes this return ``False``.
        """
        condition = (
            definitions.c.id == row["id"],
            definitions.c.app_id == row["app_id"],
            definitions.c.name == row["name"],
            definitions.c.kind == row["kind"],
            definitions.c.queryspec_json == row["queryspec_json"],
        )
        command = (
            delete(definitions)
            if spec is None
            else update(definitions).values(name=name, queryspec_json=spec)
        )
        with self.engine.begin() as conn:
            return conn.execute(command.where(*condition)).rowcount == 1

    def delete_definition(self, definition_id: int) -> int:
        """Delete a definition with its views and webhooks; return the row count.

        Webhook URLs are secrets kept outside this database: use
        ``dbvisual.app.definitions.delete_definition`` to remove those as well.
        """
        with self.engine.begin() as conn:
            conn.execute(
                delete(webhooks).where(webhooks.c.definition_id == definition_id)
            )
            conn.execute(delete(views).where(views.c.definition_id == definition_id))
            result = conn.execute(
                delete(definitions).where(definitions.c.id == definition_id)
            )
            return result.rowcount

    # -- webhooks -----------------------------------------------------------

    def create_webhook(
        self,
        definition_id: int,
        table_name: str,
        name: str,
        events: list[str],
        body_mode: str = "default",
        body_template: str | None = None,
    ) -> int:
        """Insert a webhook config (URL is stored separately as a secret)."""
        with self.engine.begin() as conn:
            result = conn.execute(
                insert(webhooks).values(
                    id=secrets.randbits(52) + 1,
                    definition_id=definition_id,
                    table_name=table_name,
                    name=name,
                    events=json.dumps(events),
                    body_mode=body_mode,
                    body_template=body_template,
                )
            )
            return int(result.inserted_primary_key[0])

    def list_webhooks(self, definition_id: int | None = None) -> list[dict[str, Any]]:
        """Return webhook configs, optionally filtered by ``definition_id``."""
        stmt = select(webhooks)
        if definition_id is not None:
            stmt = stmt.where(webhooks.c.definition_id == definition_id)
        with self.engine.connect() as conn:
            return [self._decode_webhook(r) for r in conn.execute(stmt).mappings()]

    def get_webhook(self, webhook_id: int) -> dict[str, Any] | None:
        """Return a single webhook config by id, or ``None``."""
        with self.engine.connect() as conn:
            row = (
                conn.execute(select(webhooks).where(webhooks.c.id == webhook_id))
                .mappings()
                .first()
            )
            return self._decode_webhook(row) if row else None

    def update_webhook(self, webhook_id: int, **values: Any) -> int:
        """Update webhook fields; ``events`` (list) is JSON-encoded automatically."""
        if "events" in values and isinstance(values["events"], list):
            values["events"] = json.dumps(values["events"])
        with self.engine.begin() as conn:
            result = conn.execute(
                update(webhooks).where(webhooks.c.id == webhook_id).values(**values)
            )
            return result.rowcount

    def delete_webhook(self, webhook_id: int) -> int:
        """Delete a webhook config by id; return the affected row count."""
        with self.engine.begin() as conn:
            result = conn.execute(delete(webhooks).where(webhooks.c.id == webhook_id))
            return result.rowcount

    # -- saved views --------------------------------------------------------

    def create_view(
        self,
        definition_id: int,
        name: str,
        config: dict[str, Any],
        *,
        scope: str = "private",
        locked: bool = False,
        owner_identity: str | None = None,
    ) -> int:
        """Insert a saved view and return its new id.

        ``scope`` is "private" (owner-only) or "shared". ``config`` is JSON-encoded.
        """
        with self.engine.begin() as conn:
            result = conn.execute(
                insert(views).values(
                    definition_id=definition_id,
                    name=name,
                    scope=scope,
                    locked=1 if locked else 0,
                    config_json=json.dumps(config),
                    owner_identity=owner_identity or None,
                )
            )
            return int(result.inserted_primary_key[0])

    def list_views(
        self, definition_id: int, identity: str | None = None
    ) -> list[dict[str, Any]]:
        """Return the views visible for ``definition_id`` given ``identity``.

        Shared views are always visible; private views only when their
        ``owner_identity`` matches the given ``identity`` (empty matches empty).
        The identity is the self-declared local email, so "private" keeps one
        person's views out of another's list; it is not access control.
        """
        want = identity or None
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(views)
                .where(views.c.definition_id == definition_id)
                .order_by(views.c.name)
            ).mappings()
            out = []
            for r in rows:
                data = self._decode_view(r)
                if data["scope"] == "shared" or data["owner_identity"] == want:
                    out.append(data)
            return out

    def count_views(self, definition_id: int) -> int:
        """Number of saved views of a definition, whoever owns them."""
        with self.engine.connect() as conn:
            return len(
                conn.execute(
                    select(views.c.id).where(views.c.definition_id == definition_id)
                ).all()
            )

    def get_view(self, view_id: int) -> dict[str, Any] | None:
        """Return a single view by id, or ``None``."""
        with self.engine.connect() as conn:
            row = (
                conn.execute(select(views).where(views.c.id == view_id))
                .mappings()
                .first()
            )
            return self._decode_view(row) if row else None

    def update_view(self, view_id: int, **values: Any) -> int:
        """Update view fields; ``config`` (dict) and ``locked`` (bool) are encoded.

        A locked view is immutable: the update is refused (returns 0) unless the
        change only clears the ``locked`` flag.
        """
        stmt = update(views).where(views.c.id == view_id)
        if values != {"locked": False}:
            stmt = stmt.where(views.c.locked == 0)
        if "config" in values:
            values["config_json"] = json.dumps(values.pop("config"))
        if "locked" in values:
            values["locked"] = 1 if values["locked"] else 0
        with self.engine.begin() as conn:
            result = conn.execute(stmt.values(**values))
            return result.rowcount

    def delete_view(self, view_id: int) -> int:
        """Delete an unlocked view; return the row count (0 for a locked view)."""
        with self.engine.begin() as conn:
            result = conn.execute(
                delete(views).where(views.c.id == view_id, views.c.locked == 0)
            )
            return result.rowcount

    # -- helpers ------------------------------------------------------------

    @staticmethod
    def _schemas(values):
        if values is None:
            return []
        if not isinstance(values, list) or any(not isinstance(v, str) or not v.strip() for v in values):
            raise ValueError("Schemas must be a list of non-empty names.")
        return list(dict.fromkeys(v.strip() for v in values))

    @staticmethod
    def _decode_connection(row: Any) -> dict[str, Any]:
        """Convert a connection row mapping into a dict with parsed ``options``."""
        data = dict(row)
        raw = data.get("options")
        data["options"] = json.loads(raw) if raw else {}
        data["schemas"] = json.loads(data.get("schemas") or "[]")
        return data

    @staticmethod
    def _decode_webhook(row: Any) -> dict[str, Any]:
        """Convert a webhook row mapping into a dict with parsed ``events``."""
        data = dict(row)
        raw = data.get("events")
        data["events"] = json.loads(raw) if raw else []
        return data

    @staticmethod
    def _decode_view(row: Any) -> dict[str, Any]:
        """Convert a view row mapping into a dict with parsed config and bool flag."""
        data = dict(row)
        raw = data.get("config_json")
        data["config"] = json.loads(raw) if raw else {}
        data["locked"] = bool(data.get("locked"))
        return data
