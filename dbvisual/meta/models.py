"""Local metadata store: SQLAlchemy Core schema definitions.

Five tables persist the user's local configuration:

* ``connections``  - saved database connections (credentials live in ``secrets``).
* ``applications`` - logical groupings of definitions.
* ``definitions``  - form/sheet/report/master-detail specifications (JSON) bound
  to an application.
* ``webhooks``     - HTTP notifications configured for a definition.
* ``views``        - saved search/grouping settings for a definition.

A definition's JSON names its connection by id. That reference is not a
database foreign key: removing a connection leaves its definitions in place,
and they report the missing connection when opened.

No ORM is used: everything is declared with :class:`sqlalchemy.Table`.
"""

from __future__ import annotations

from sqlalchemy import (
    Column as SAColumn,
)
from sqlalchemy import (
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)

# Dedicated MetaData for the local store (kept separate from reflected target DBs).
metadata = MetaData()

connections = Table(
    "connections",
    metadata,
    SAColumn("id", Integer, primary_key=True, autoincrement=True),
    SAColumn("name", String(200), nullable=False, unique=True),
    SAColumn("dialect", String(50), nullable=False),
    SAColumn("host", String(255), nullable=True),
    SAColumn("port", Integer, nullable=True),
    SAColumn("database", String(500), nullable=True),
    SAColumn("username", String(255), nullable=True),
    # JSON-encoded dict of extra dialect-specific URL options.
    SAColumn("options", Text, nullable=True),
    SAColumn("schemas", Text, nullable=False, server_default="[]"),
)

# Additive extension to the v1 schema. "name" remains the unique legacy
# profile name. An alias can be shared by any number of profiles.
bindings = Table(
    "connection_bindings", metadata,
    SAColumn("connection_id", ForeignKey("connections.id", ondelete="CASCADE"), primary_key=True),
    SAColumn("resource_id", String(32), nullable=False, index=True),
    SAColumn("canonical", Text),
    SAColumn("stamp", Text),
    SAColumn("alias", Text),
    SAColumn("last_opened", Text),
    SAColumn("recent", Integer, nullable=False, server_default="0"),
    SAColumn("expanded", Text, nullable=False, server_default="[]"),
    SAColumn("read_only", Integer, nullable=False, server_default="0"),
)

applications = Table(
    "applications",
    metadata,
    SAColumn("id", Integer, primary_key=True, autoincrement=True),
    SAColumn("name", String(200), nullable=False, unique=True),
)

definitions = Table(
    "definitions",
    metadata,
    SAColumn("id", Integer, primary_key=True, autoincrement=True),
    SAColumn(
        "app_id",
        Integer,
        ForeignKey("applications.id", ondelete="CASCADE"),
        nullable=False,
    ),
    # One of: "form", "sheet", "report", "master_detail".
    SAColumn("kind", String(20), nullable=False),
    SAColumn("name", String(200), nullable=False),
    # The kind's serialized model (SheetSpec, FormSpec, ReportSpec or
    # MasterDetailSpec). The column keeps its original name.
    SAColumn("queryspec_json", Text, nullable=False),
    UniqueConstraint("app_id", "name", name="uq_definition_app_name"),
)


application_objects = Table(
    "application_objects",
    metadata,
    SAColumn("id", String(32), primary_key=True),
    SAColumn("app_id", ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True),
    SAColumn("kind", String(40), nullable=False),
    SAColumn("revision", Integer, nullable=False),
    SAColumn("body", Text, nullable=False),
)

webhooks = Table(
    "webhooks",
    metadata,
    SAColumn("id", Integer, primary_key=True, autoincrement=True),
    SAColumn(
        "definition_id",
        Integer,
        ForeignKey("definitions.id", ondelete="CASCADE"),
        nullable=False,
    ),
    # Denormalized target table (matched against emitted CRUD events).
    SAColumn("table_name", String(200), nullable=False),
    SAColumn("name", String(200), nullable=False),
    # JSON list among "created" / "updated" / "deleted".
    SAColumn("events", Text, nullable=False),
    # "default" (auto body with all fields) or "custom" (body_template).
    SAColumn("body_mode", String(20), nullable=False, default="default"),
    SAColumn("body_template", Text, nullable=True),
    # NOTE: the URL is a secret and is NOT stored here; it lives in SecretStore
    # under the key ``webhook:<id>`` (may contain tokens).
)

views = Table(
    "views",
    metadata,
    SAColumn("id", Integer, primary_key=True, autoincrement=True),
    SAColumn(
        "definition_id",
        Integer,
        ForeignKey("definitions.id", ondelete="CASCADE"),
        nullable=False,
    ),
    SAColumn("name", String(200), nullable=False),
    # "private" (visible only to the owner identity) or "shared" (everyone).
    SAColumn("scope", String(20), nullable=False, default="private"),
    # A locked view cannot be modified or overwritten (0/1).
    SAColumn("locked", Integer, nullable=False, default=0),
    # JSON blob with the saved view config (filters, grouping, columns, etc.).
    SAColumn("config_json", Text, nullable=False),
    # Email/identity of the owner; used to filter private views.
    SAColumn("owner_identity", String(320), nullable=True),
)
