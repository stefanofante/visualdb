"""Revocable, local grants. No authorization is inferred from database names."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from dbvisual.app.fingerprints import dumps, fingerprint
from dbvisual.app.app_settings import data_dir
from dbvisual.app.identity import get_identity

Permission = Literal[
    "schema", "rows", "aggregate", "formulas", "results", "propose", "deliver"
]
Transport = Literal["stdio", "http"]


class Denied(ValueError):
    def __init__(self):
        super().__init__("Access denied")


def require(ok):
    if not ok:
        raise Denied()


def scope_id(row):
    # A connection's ID can survive a profile edit. Pin endpoint, role, file and options too.
    return fingerprint(
        {
            k: row.get(k)
            for k in (
                "id",
                "resource_id",
                "dialect",
                "host",
                "port",
                "database",
                "username",
                "options",
                "schemas",
                "stamp",
                "canonical",
                "read_only",
            )
        }
    )


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client: str = Field(min_length=1, max_length=64)
    transport: Transport
    cid: int = Field(gt=0)
    resource: str = Field(min_length=1)
    profile: str
    identity: str
    fields: dict[str, list[str]] = Field(default_factory=dict)
    objects: dict[str, str] = Field(default_factory=dict)
    rights: set[Permission] = Field(default_factory=set)
    limit: int = Field(default=20, ge=1, le=500)
    expires: int = Field(default_factory=lambda: int(time.time()) + 86400)

    @classmethod
    def create(cls, row, **options):
        return cls(
            cid=row["id"],
            resource=row["resource_id"],
            profile=scope_id(row),
            identity=fingerprint(get_identity()),
            **options,
        )

    def verify(self, state):
        row = state.store.get_connection(self.cid)
        require(
            row
            and row.get("resource_id") == self.resource
            and scope_id(row) == self.profile
        )
        require(fingerprint(get_identity()) == self.identity)
        return row


class Registry:
    def __init__(self, base: Path | None = None):
        self.base = data_dir(base)
        self.path = self.base / "mcp.sqlite"

    @contextmanager
    def db(self):
        con = sqlite3.connect(self.path, timeout=2)
        try:
            with con:
                con.executescript("""
                    CREATE TABLE IF NOT EXISTS service(transport TEXT PRIMARY KEY);
                    CREATE TABLE IF NOT EXISTS clients(id TEXT PRIMARY KEY, digest TEXT UNIQUE, body TEXT);
                    CREATE TABLE IF NOT EXISTS audit(at INTEGER, client TEXT, tool TEXT, allowed INTEGER);
                    CREATE TABLE IF NOT EXISTS drafts(client TEXT, body TEXT);
                """)
                yield con
        finally:
            con.close()

    def active(self, transport):
        if not self.path.exists():
            return False
        with self.db() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM service WHERE transport=?", (transport,)
                ).fetchone()
            )

    def enable(self, transport, active):
        require(transport in ("stdio", "http"))
        with self.db() as db:
            if active:
                db.execute("INSERT OR IGNORE INTO service VALUES(?)", (transport,))
            else:
                db.execute("DELETE FROM service WHERE transport=?", (transport,))

    def issue(self, grant: Grant):
        token = secrets.token_urlsafe(36)
        client_id = secrets.token_hex(12)
        with self.db() as db:
            db.execute(
                "INSERT INTO clients VALUES(?,?,?)",
                (client_id, self.digest(token), grant.model_dump_json()),
            )
        return client_id, token

    @staticmethod
    def digest(token):
        require(isinstance(token, str) and 32 <= len(token) <= 128)
        return hashlib.sha256(token.encode()).hexdigest()

    def revoke(self, client_id):
        with self.db() as db:
            db.execute("DELETE FROM clients WHERE id=?", (client_id,))
            db.execute("DELETE FROM drafts WHERE client=?", (client_id,))

    def clients(self):
        if not self.path.exists():
            return {}
        with self.db() as db:
            return {
                i: Grant.model_validate_json(body)
                for i, body in db.execute("SELECT id,body FROM clients")
            }

    def check(self, token, transport):
        require(self.active(transport))
        with self.db() as db:
            row = db.execute(
                "SELECT id,body FROM clients WHERE digest=?", (self.digest(token),)
            ).fetchone()
        require(row)
        grant = Grant.model_validate_json(row[1])
        require(grant.transport == transport and grant.expires > time.time())
        return row[0], grant

    def audit(self, client, tool, success):
        with self.db() as db:
            db.execute(
                "INSERT INTO audit VALUES(?,?,?,?)",
                (int(time.time()), client, tool, success),
            )
            db.execute(
                "DELETE FROM audit WHERE rowid <= (SELECT max(rowid)-500 FROM audit)"
            )

    def recent(self):
        if not self.path.exists():
            return []
        with self.db() as db:
            return db.execute(
                "SELECT * FROM audit ORDER BY rowid DESC LIMIT 50"
            ).fetchall()

    def queue(self, client, plan, schema):
        body = dumps({"plan": plan.model_dump(exclude_defaults=True), "schema": schema})
        require(len(body.encode()) <= 65536)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(
                db.execute("SELECT 1 FROM clients WHERE id=?", (client,)).fetchone()
            )
            require(
                db.execute(
                    "SELECT count(*) FROM drafts WHERE client=?", (client,)
                ).fetchone()[0]
                < 20
            )
            return db.execute(
                "INSERT INTO drafts VALUES(?,?)", (client, body)
            ).lastrowid

    def pending(self):
        if not self.path.exists():
            return []
        with self.db() as db:
            return [
                (i, c, json.loads(b))
                for i, c, b in db.execute(
                    "SELECT rowid,client,body FROM drafts ORDER BY rowid DESC LIMIT 100"
                )
            ]

    def discard(self, item):
        with self.db() as db:
            db.execute("DELETE FROM drafts WHERE rowid=?", (item,))
