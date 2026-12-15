"""Separate, owner-managed HTTPS service for reviewed record forms."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, time as clock
from decimal import Decimal
import hashlib
import hmac
import ipaddress
import json
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from typing import Literal

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa
from starlette.concurrency import run_in_threadpool

from dbvisual.app.app_settings import data_dir
from dbvisual.app.fingerprints import dumps, fingerprint
from dbvisual.app.form_service import FormSpec, validate_record, check_submit_rules
from dbvisual.app.mcp_access import require, scope_id
from dbvisual.app.mcp_tools import available_fields, safe_value
from dbvisual.app.sheet_service import resolve_saved_engine


class Publication(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace: str = Field(min_length=1, max_length=64)
    member: str = Field(min_length=1, max_length=80)
    role: Literal["viewer", "editor", "designer"]
    definition: int = Field(gt=0)
    revision: str
    profile: str
    fields: list[str] = Field(min_length=1, max_length=40)
    editable: list[str] = Field(default_factory=list)
    row_field: str
    equals: str
    expires: int
    export: bool = False


def convert(column, value):
    if value is None:
        require(column.nullable)
        return None
    kind = column.type.python_type
    text = str(value)
    require(len(text) <= 4000)
    if kind in (date, datetime, clock):
        return kind.fromisoformat(text)
    if kind is bool:
        require(text.lower() in ("true", "false", "1", "0"))
        return text.lower() in ("true", "1")
    require(kind in (str, int, float, Decimal))
    result = kind(text)
    if kind in (Decimal, float):
        require(Decimal(text).is_finite())
    if kind is str:
        safe_value(result)
    return result


def definition(state, did):
    entry = state.store.get_definition(did)
    require(entry and entry["kind"] == "form")
    model = FormSpec.from_json(entry["queryspec_json"])
    row = state.store.get_connection(model.connection_id)
    # This profile supports direct single-table forms, with no linked data or executable expressions.
    require(
        row and row["dialect"] == "sqlite" and not model.rls and model.mode == "record"
    )
    require(
        not (
            model.spec.related
            or model.spec.filters
            or model.spec.params
            or model.form_rules
        )
    )
    engine, meta = resolve_saved_engine(row, state.secrets)
    table = meta.tables[model.spec.main_table]
    require(len(table.primary_key.columns) > 0 and not table.info.get("view"))
    permitted = set(
        available_fields(meta, state, model.connection_id).get(table.key, [])
    )
    fields = [
        c.name
        for c in model.spec.columns
        if c.table == table.key and c.name in permitted and not c.alias
    ]
    blocked = {
        f.field for f in model.fields if f.input == "attachment" or f.available.table
    }
    fields = [k for k in fields if k not in blocked]
    writable = [
        k
        for k in fields
        if not table.c[k].primary_key
        and not table.c[k].computed
        and not any(
            f.field == k
            and (
                f.read_only
                or f.input not in ("auto", "text", "number", "date", "checkbox")
            )
            for f in model.fields
        )
    ]
    if row.get("read_only") or table.info.get("read_only"):
        writable = []
    return entry, model, row, engine, table, fields, writable


def review(state, did, **options):
    item, model, row, engine, table, fields, writable = definition(state, did)
    grant = Publication(
        definition=did, revision=fingerprint(item), profile=scope_id(row), **options
    )
    require(
        grant.expires > time.time()
        and grant.row_field in fields
        and set(grant.fields) <= set(fields)
    )
    require(
        len(set(grant.fields)) == len(grant.fields)
        and grant.row_field not in grant.editable
    )
    require(
        set(grant.editable) <= set(writable) & set(grant.fields)
        and (not grant.editable or grant.role == "editor")
    )
    convert(table.c[grant.row_field], grant.equals)
    return grant


class Workspace:
    """The desktop owner publishes a reviewed revision for one member at a time."""

    def __init__(self, state, base=None):
        self.state = state
        self.path = data_dir(base) / "form-access.sqlite"
        self.running = False
        self.lock = threading.RLock()

    @contextmanager
    def db(self):
        con = sqlite3.connect(self.path, timeout=2)
        try:
            with con:
                con.executescript("""
                    create table if not exists grants(id text primary key, digest text unique, body text);
                    create table if not exists events(at integer,actor text,object_id text,operation text,success integer);
                    create table if not exists designs(id text primary key, labels text);
                """)
                yield con
        finally:
            con.close()

    def members(self):
        if not self.path.exists():
            return {}
        with self.db() as db:
            return {
                k: Publication.model_validate_json(body)
                for k, body in db.execute("select id,body from grants")
            }

    def publish(self, grant):
        fresh = review(self.state, **grant_options(grant))
        require(fresh == grant)
        key = secrets.token_urlsafe(36)
        ident = secrets.token_hex(12)
        with self.lock, self.db() as db:
            db.execute(
                "insert into grants values(?,?,?)",
                (ident, fingerprint(key), grant.model_dump_json()),
            )
            db.execute(
                "insert into events values(?,?,?,?,?)",
                (int(time.time()), "owner", ident, "publish", 1),
            )
        return ident, key

    def revoke(self, ident):
        with self.lock, self.db() as db:
            db.execute("delete from grants where id=?", (ident,))
            db.execute(
                "insert into events values(?,?,?,?,?)",
                (int(time.time()), "owner", ident, "revoke", 1),
            )

    def history(self):
        if not self.path.exists():
            return []
        with self.db() as db:
            return db.execute(
                "select * from events order by rowid desc limit 50"
            ).fetchall()

    def request(self, key, operation, body):
        require(operation in ("open", "update", "export", "design"))
        with self.lock, self.db() as db:
            actor, ident, ok = "?", "?", False
            try:
                require(self.running and isinstance(key, str) and len(key) == 48)
                found = db.execute(
                    "select id,body from grants where digest=?", (fingerprint(key),)
                ).fetchone()
                require(found)
                ident, raw = found
                grant = Publication.model_validate_json(raw)
                actor = grant.member
                require(
                    grant.expires > time.time()
                    and review(self.state, **grant_options(grant)) == grant
                )
                result = self.serve(db, ident, key, grant, operation, body)
                require(len(dumps(result).encode()) <= 512 * 1024)
                ok = True
                return result
            finally:
                db.execute(
                    "insert into events values(?,?,?,?,?)",
                    (int(time.time()), actor, ident, operation, ok),
                )
                db.execute(
                    "delete from events where rowid<=(select max(rowid)-2000 from events)"
                )
                db.commit()

    def serve(self, db, ident, key, grant, op, body):
        entry, model, row, engine, table, fields, writable = definition(
            self.state, grant.definition
        )
        require(fingerprint(entry) == grant.revision and scope_id(row) == grant.profile)
        require(op != "export" or grant.export)
        design = fingerprint([grant.workspace, grant.definition, grant.revision])
        if op == "design":
            require(grant.role == "designer" and set(body) == {"labels"})
            labels = body["labels"]
            require(isinstance(labels, dict) and set(labels) <= set(grant.fields))
            require(
                all(
                    isinstance(v, str) and 0 < len(v.strip()) <= 60
                    for v in labels.values()
                )
            )
            db.execute(
                "insert or replace into designs values(?,?)", (design, dumps(labels))
            )
            return dict(saved=True)
        if op == "update":
            require(grant.role == "editor" and set(body) == {"record", "changes"})
            changes = body["changes"]
            require(
                isinstance(changes, dict)
                and changes
                and set(changes) <= set(grant.editable) & set(writable)
            )
        else:
            require(not body)
        field = table.c[grant.row_field]
        where = field == convert(field, grant.equals)
        columns = list(dict.fromkeys([*(c.name for c in table.primary_key), *fields]))
        query = (
            sa.select(*(table.c[n] for n in columns))
            .where(where)
            .order_by(*table.primary_key.columns)
            .limit(101)
        )

        def record_id(record):
            return hmac.new(
                key.encode(),
                dumps([ident, grant.revision, dict(record)]).encode(),
                hashlib.sha256,
            ).hexdigest()

        with engine.begin() as conn:
            rows = conn.execute(query).mappings().all()
            require(len(rows) <= 100)
            if op == "update":
                original = next(
                    (v for v in rows if record_id(v) == body["record"]), None
                )
                require(original is not None)
                values = {k: convert(table.c[k], v) for k, v in changes.items()}
                record = {**original, **values}
                require(
                    not validate_record(model.fields, record)
                    and not check_submit_rules(model.submit_rules, record)
                )
                conditions = [table.c[n] == v for n, v in original.items()]
                require(self.running and grant.expires > time.time())
                require(
                    conn.execute(
                        table.update().where(where, *conditions).values(**values)
                    ).rowcount
                    == 1
                )
                return dict(saved=True)
            content = [
                dict(
                    record=record_id(v),
                    values={n: safe_value(v[n]) for n in grant.fields},
                )
                for v in rows
            ]
        labels = {
            c.field: c.label or c.field for c in model.fields if c.field in grant.fields
        }
        saved = db.execute(
            "select labels from designs where id=?", (design,)
        ).fetchone()
        if saved:
            labels.update(
                {k: v for k, v in json.loads(saved[0]).items() if k in grant.fields}
            )
        for v in labels.values():
            safe_value(v)
        return dict(
            workspace=grant.workspace,
            title=entry["name"],
            fields=grant.fields,
            editable=grant.editable,
            labels=labels,
            records=content,
            role=grant.role,
            export=grant.export,
        )


def grant_options(grant):
    return dict(
        did=grant.definition,
        **grant.model_dump(exclude={"definition", "profile", "revision"}),
    )


def create_service(workspace, host):
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    origin = "https://" + host

    @app.middleware("http")
    async def restrict(request, call_next):
        if (
            not workspace.running
            or request.url.scheme != "https"
            or request.headers.get("host") != host
            or request.url.query
        ):
            return Response(status_code=403)
        if request.method != "GET" and (
            request.headers.get("origin") != origin
            or request.headers.get("content-type") != "application/json"
            or request.headers.get("x-dbv-form") != "1"
        ):
            return Response(status_code=403)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            }
        )
        return response

    @app.get("/")
    def index():
        from dbvisual.app.shared_page import page

        return Response(page(), media_type="text/html")

    @app.get("/form.js")
    def script():
        from dbvisual.app.shared_page import JS

        return Response(JS, media_type="text/javascript")

    @app.get("/form.css")
    def styles():
        from dbvisual.app.shared_page import CSS

        return Response(CSS, media_type="text/css")

    @app.post("/form/{operation}")
    async def submit(operation: str, request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            return Response(status_code=401)
        body = bytearray()
        async for part in request.stream():
            if len(body) + len(part) > 32768:
                return Response(status_code=413)
            body.extend(part)
        try:
            data = json.loads(body)
            require(isinstance(data, dict))
            result = await run_in_threadpool(
                workspace.request, auth[7:], operation, data
            )
            if operation == "export":
                from dbvisual.app.exports import spreadsheet_csv

                text = spreadsheet_csv(
                    result["fields"],
                    result["fields"],
                    [r["values"] for r in result["records"]],
                )
                return Response(text.encode("utf-8-sig"), media_type="text/csv")
            return Response(dumps(result), media_type="application/json")
        except Exception:
            return Response(status_code=403)

    return app


class Service:
    def __init__(self):
        self.server = None
        self.workspace = None
        self.thread = None
        self.url = ""

    def start(self, workspace, address, port, cert, key):
        import ssl
        import uvicorn

        ip = ipaddress.ip_address(address)
        require(
            ip.version == 4
            and not ip.is_unspecified
            and (ip.is_loopback or ip.is_private)
            and not ip.is_multicast
        )
        require(1024 <= port <= 65535 and not (self.thread and self.thread.is_alive()))
        for path in (cert, key):
            require(Path(path).is_file() and Path(path).is_absolute())
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(
            cert, key, password=lambda: ""
        )
        self.workspace = workspace
        host = f"{address}:{port}"
        app = create_service(workspace, host)
        config = uvicorn.Config(
            app,
            host=address,
            port=port,
            ssl_certfile=cert,
            ssl_keyfile=key,
            access_log=False,
            proxy_headers=False,
            log_config=None,
            limit_concurrency=12,
            timeout_keep_alive=5,
        )
        self.server = uvicorn.Server(config)
        self.url = "https://" + host

        def serve():
            workspace.running = True
            try:
                self.server.run()
            finally:
                workspace.running = False

        self.thread = threading.Thread(
            target=serve, name="DBVisual shared forms", daemon=True
        )
        self.thread.start()

    def stop(self):
        if self.workspace:
            self.workspace.running = False
        if self.server:
            self.server.should_exit = True
        if self.thread:
            self.thread.join(timeout=3)


service = Service()
