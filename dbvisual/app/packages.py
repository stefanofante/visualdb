"""Local DBVisual application packages. Parse only two bounded, hash-checked members."""

from __future__ import annotations

import hashlib
import io
import json
import re
import secrets
import zipfile
from pathlib import Path

import sqlalchemy as sa

from dbvisual.app import measures as ms
from dbvisual.app.definitions import check_definition, parse_specification
from dbvisual.meta import objects
from dbvisual.meta.models import applications, definitions, views

LIMIT = 8 * 1024 * 1024
MEMBERS = {"manifest.json", "application.json"}
SENSITIVE = re.compile(
    r"(?i)(?:[a-z]:[\\/]|^/|^\\\\|(?:https?|ftp|file|postgres(?:ql)?|mysql)://|\bBearer\s+|sk-[\w-]{15,}|gh[pousr]_[\w]{12,}|(?:password|passwd|secret|token|api[_-]?key)\s*[:=]\s*\S)"
)


def screen(value):
    if isinstance(value, dict):
        for k, v in value.items():
            if v and re.fullmatch(
                "password|passwd|secret|token|api[_-]?key|webhook|credentials", k, re.I
            ):
                raise ValueError("credentials")
            if SENSITIVE.search(k):
                raise ValueError("sensitive")
            screen(v)
    elif isinstance(value, list):
        for item in value:
            screen(item)
    elif isinstance(value, str) and SENSITIVE.search(value):
        raise ValueError("sensitive")


def encode(data):
    return json.dumps(
        data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def archive(payload):
    validate(payload)
    body = encode(payload)
    if len(body) > LIMIT:
        raise ValueError("size")
    manifest = {
        "format": "DBVisual",
        "schema": 1,
        "compatible": [1],
        "id": payload["id"],
        "members": {
            "application.json": {
                "bytes": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
            }
        },
        "capabilities": payload["actions"],
        "sample": "sample" in payload,
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", encode(manifest))
        z.writestr("application.json", body)
    return out.getvalue()


def inspect_package(raw):
    if len(raw) > LIMIT + 65536:
        raise ValueError("size")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if len(z.infolist()) != 2 or set(z.namelist()) != MEMBERS:
            raise ValueError("inventory")
        for f in z.infolist():
            if f.file_size > LIMIT or f.flag_bits & 1 or f.compress_type not in (0, 8):
                raise ValueError("size")
        manifest = json.loads(z.read("manifest.json"))
        if (
            manifest["format"] != "DBVisual"
            or manifest["schema"] != 1
            or 1 not in manifest["compatible"]
        ):
            raise ValueError("version")
        raw = z.read("application.json")
        if manifest["members"] != {
            "application.json": {
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        }:
            raise ValueError("integrity")
        payload = json.loads(raw)
        if (
            payload["id"] != manifest["id"]
            or payload["actions"] != manifest["capabilities"]
            or manifest.get("sample", False) != ("sample" in payload)
        ):
            raise ValueError("manifest")
        validate(payload)
        return payload


def read_package(path):
    with Path(path).open("rb") as file:
        return inspect_package(file.read(LIMIT + 65537))


def validate(p):
    screen(p)
    if "sample" in p:
        from dbvisual.app.package_sample import checked

        checked(p)
    if p["icon"] not in {"apps", "inventory_2", "science", "analytics"}:
        raise ValueError("icon")
    if (
        not re.fullmatch("[0-9a-f]{32}", p["id"])
        or not p["name"].strip()
        or len(p["name"]) > 160
    ):
        raise ValueError("name")
    if set(p["actions"]) - {"view", "edit"} or "view" not in p["actions"]:
        raise ValueError("actions")
    if p["language"] not in ("it", "en", "fr", "de", "es", "pt"):
        raise ValueError("language")
    entries = {d["id"]: d for d in p["definitions"]}
    if not entries or len(entries) != len(p["definitions"]) or len(entries) > 1000:
        raise ValueError("definitions")
    if (
        not p["menu"]
        or not set(p["menu"]) <= entries.keys()
        or len(p["menu"]) != len(set(p["menu"]))
        or p["start"] not in p["menu"]
    ):
        raise ValueError("menu")
    measures = {m["id"]: ms.Measure.model_validate(m) for m in p["measures"]}
    ms.validate(measures)
    for d in entries.values():
        model = parse_specification(d["kind"], d["body"])
        if not isinstance(d.get("schema"), dict) or not d["schema"]:
            raise ValueError("schema")
        if model.connection_id not in p["connections"]:
            raise ValueError("binding")
        if (
            getattr(model, "bindings", None)
            or getattr(model, "custom_sql", None)
            or getattr(model, "source", "builder") != "builder"
        ):
            raise ValueError("source")
        for fc in getattr(model, "fields", []):
            if fc.available.query:
                raise ValueError("source")
        for e in getattr(model, "layout", None) or []:
            if (
                e.source_definition_id is not None
                and e.source_definition_id not in entries
            ):
                raise ValueError("dependency")
            if e.measure_id and e.measure_id not in measures:
                raise ValueError("measure")
        if model.model_dump(mode="json") != d["body"]:
            raise ValueError("fields")
    if len(measures) != len(p["measures"]):
        raise ValueError("measure")
    if any(v["definition_id"] not in entries for v in p["views"]):
        raise ValueError("view")
    from dbvisual.app.automation import Task

    for raw in p.get("tasks", []):
        task = Task.model_validate(raw)
        if (
            task.source not in entries
            or (task.watch is not None and task.watch not in entries)
            or task.mapping
            or task.comparison
            or task.enabled
            or task.export
            or task.approval
            or task.metric
            and task.metric not in measures
        ):
            raise ValueError("task")
    for m in measures.values():
        if m.source not in {d["source"] for d in entries.values() if d.get("source")}:
            raise ValueError("source")
        if any(b.kind not in {"measure", "field"} for b in m.operands.values()):
            raise ValueError("dependency")
    if any(b["definition_id"] not in entries for b in p["notebooks"]):
        raise ValueError("notebook")


def queries(model):
    if hasattr(model, "master_spec"):
        return [model.master_spec, *[q.spec for q in model.details]]
    return [model.spec]


def schema_for(model, meta):
    """Describe only the inputs a definition actually uses, without data or URLs."""
    from dbvisual.core.introspect import resolve_table

    selected = {}
    for spec in queries(model):
        if spec is None:
            raise ValueError("source")
        selected.setdefault(spec.main_table, set())
        for col in [*spec.columns, *(f.column for f in spec.filters)]:
            selected.setdefault(col.table, set()).add(col.name)
        for link in spec.related:
            selected[spec.main_table].add(link.local_col)
            selected.setdefault(link.table, set()).add(link.remote_col)
        for field in [
            *spec.params,
            *getattr(model, "fields", []),
            *getattr(model, "params", []),
        ]:
            a = field.available
            if a.query:
                raise ValueError("query")
            if a.source == "table" and a.table:
                selected.setdefault(a.table, set()).update(
                    k for k in (a.value_col, a.label_col) if k
                )
    schema = {}
    for name, fields in selected.items():
        table = resolve_table(meta, name)
        columns = {}
        for field in sorted(fields):
            if field not in table.c:
                raise ValueError(f"{name}.{field}")
            c = table.c[field]
            try:
                family = c.type.python_type.__name__
            except (NotImplementedError, AttributeError):
                family = str(c.type).partition("(")[0].upper()
            columns[field] = [
                family,
                bool(c.nullable),
                getattr(c.type, "scale", None),
                getattr(c.type, "length", None),
                getattr(c.type, "precision", None),
            ]
        schema[name] = {
            "primary": [c.name for c in table.primary_key],
            "columns": columns,
            "read_only": bool(table.info.get("read_only")),
        }
    return schema


def verify_schema(store, aid, key, model, meta):
    config = next(iter(objects.items(store, aid, "runtime").values()), None)
    if not config or config.get("schemas", {}).get(str(key)) != schema_for(model, meta):
        raise PermissionError("schema")


def package(
    state,
    app_id,
    *,
    name,
    menu,
    language="en",
    icon="apps",
    allow_edits=False,
    notebooks=(),
    start=None,
    include_sample=False,
):
    from dbvisual.app.components.measures import source_id
    from dbvisual.app.notebook_store import load_notebook
    from dbvisual.app.sheet_service import resolve_saved_engine

    store = state.store
    configs = objects.items(store, app_id, "distribution")
    if not configs:
        with store.engine.begin() as conn:
            config = objects.replace(conn, app_id, "distribution", {})
    else:
        config = next(iter(configs.values()))
    payload = {
        "id": config["id"],
        "name": name,
        "menu": menu,
        "start": start or menu[0],
        "language": language,
        "icon": icon,
        "actions": ["view", "edit"] if allow_edits else ["view"],
        "definitions": [],
        "views": [],
        "connections": [],
        "measures": [],
        "notebooks": [],
    }
    sources = set()
    connections = {}
    for d in store.list_definitions(app_id):
        model = parse_specification(d["kind"], d["queryspec_json"])
        body = model.model_dump(mode="json")
        if model.connection_id not in connections:
            connection = store.get_connection(model.connection_id)
            if not connection:
                raise ValueError("connection")
            connections[model.connection_id] = resolve_saved_engine(
                connection, state.secrets, refresh=True
            )[1]
        schema = schema_for(model, connections[model.connection_id])
        if d["kind"] != "master_detail":
            sources.add(source_id(store, d))
        if body["connection_id"] not in payload["connections"]:
            payload["connections"].append(body["connection_id"])
        payload["definitions"].append(
            {
                "id": d["id"],
                "name": d["name"],
                "kind": d["kind"],
                "body": body,
                "schema": schema,
            }
        )
        for v in store.list_views(d["id"]):
            if v["scope"] == "shared":
                payload["views"].append(
                    {
                        "definition_id": d["id"],
                        "name": v["name"],
                        "config": json.loads(v["config_json"]),
                    }
                )
    for m in ms.all_measures(store, app_id).values():
        if m.source in sources:
            payload["measures"].append(m.model_dump(mode="json"))
    from dbvisual.app.automation import tasks

    payload["tasks"] = []
    for rule in tasks(store, app_id).values():
        if rule.mapping or rule.comparison or rule.trigger == "file":
            raise ValueError("task dependency")
        payload["tasks"].append(
            rule.model_copy(
                update={"enabled": False, "approval": "", "export": "", "revision": 0}
            ).model_dump(mode="json")
        )
    for name in notebooks:
        book = load_notebook(name)
        payload["notebooks"].append(
            {
                "name": name,
                "definition_id": (book.source or {}).get("definition_id"),
                "cells": [{"kind": c.kind, "source": c.source} for c in book.cells],
            }
        )
    for d in payload["definitions"]:
        row = store.get_definition(d["id"])
        d["source"] = source_id(store, row) if d["kind"] != "master_detail" else ""
    if include_sample:
        from dbvisual.app.package_sample import capture

        validate(payload)
        payload["sample"] = capture(state, payload)
    return inspect_package(archive(payload))


def bind_package(state, p, bindings, old=None, prepared=None):
    from dbvisual.app.sheet_service import resolve_saved_engine

    validate(p)
    store = state.store
    old = old or {}
    remap = {
        str(d["id"]): old.get("objects", {}).get(str(d["id"]))
        or secrets.randbits(52) + 1
        for d in p["definitions"]
    }
    mids = {
        m["id"]: old.get("metrics", {}).get(m["id"]) or secrets.token_hex(16)
        for m in p["measures"]
    }
    sources = {}
    rows = {}
    connections = {}

    def get_source(key):
        if prepared and key == prepared[0]["id"]:
            return prepared[0]
        return store.get_connection(key)

    if prepared:
        connections[prepared[0]["id"]] = prepared[1]
    stamps = {}
    for d in p["definitions"]:
        model = parse_specification(d["kind"], d["body"])
        original = model.connection_id
        model.connection_id = cid = bindings[original]
        c = get_source(cid)
        if not c:
            raise ValueError("connection")
        stamps[str(cid)] = c["resource_id"]
        if cid not in connections:
            connections[cid] = resolve_saved_engine(c, state.secrets, refresh=True)[1]
        md = connections[cid]
        if schema_for(model, md) != d["schema"]:
            raise ValueError("schema · " + d["name"])
        if d["source"]:
            sources[d["source"]] = objects.digest(
                [
                    c["resource_id"],
                    cid,
                    model.spec.main_table,
                    bool(getattr(model, "rls", False)),
                ]
            )
        for e in getattr(model, "layout", None) or []:
            if e.source_definition_id:
                e.source_definition_id = remap[str(e.source_definition_id)]
            if e.measure_id:
                e.measure_id = mids[e.measure_id]
        key = remap[str(d["id"])]
        rows[key] = {
            "id": key,
            "name": d["name"],
            "kind": d["kind"],
            "queryspec_json": model.model_dump_json(),
        }

    class Reader:
        get_connection = staticmethod(get_source)
        get_definition = staticmethod(rows.get)

    for row in rows.values():
        check_definition(
            row["kind"],
            parse_specification(row["kind"], row["queryspec_json"]),
            Reader(),
        )
    metrics = []
    for raw in p["measures"]:
        m = ms.Measure.model_validate(raw)
        m.id = mids[m.id]
        m.revision = 0
        m.source = sources[m.source]
        for b in m.operands.values():
            if b.kind == "measure":
                b.target = mids[b.target]
                if b.revision:
                    b.revision = str(old.get("versions", {}).get(b.target, 0) + 1)
            elif b.kind != "field":
                raise ValueError("dependency")
        metrics.append(m)
    return rows, metrics, remap, mids, stamps


def install(
    state,
    p,
    bindings,
    *,
    name,
    allow_edits=False,
    upgrade=None,
    interrupt=None,
    use_sample=False,
):
    from contextlib import nullcontext

    from dbvisual.app.package_sample import prepare

    validate(p)
    if use_sample and (
        "sample" not in p or upgrade or any(v is not None for v in bindings.values())
    ):
        raise ValueError("sample")
    with prepare(state.store, p) if use_sample else nullcontext(None) as fresh:
        if fresh:
            bindings = {p["connections"][0]: fresh[0]["id"]}
        return _install(
            state, p, bindings, name, allow_edits, upgrade, interrupt, fresh
        )


def _install(state, p, bindings, name, allow_edits, upgrade, interrupt, fresh):
    store = state.store
    if not name.strip():
        raise ValueError("name")
    previous = {}
    if upgrade:
        previous = next(iter(objects.items(store, upgrade, "runtime").values()))
        if previous["package"] != p["id"]:
            raise ValueError("identity")
    rows, metrics, remap, mids, stamps = bind_package(
        state, p, bindings, previous, fresh
    )
    if previous.get("sample") and (
        previous["sample"] not in bindings.values()
        or previous.get("resources") != stamps
    ):
        raise ValueError("sample binding")
    config = {
        **previous,
        "package": p["id"],
        "objects": remap,
        "metrics": mids,
        "resources": stamps,
        "schemas": {str(remap[str(d["id"])]): d["schema"] for d in p["definitions"]},
        "menu": [remap[str(k)] for k in p["menu"]],
        "start": remap[str(p["start"])],
        "language": p["language"],
        "icon": p["icon"],
        "signature": objects.digest(p),
        "actions": ["view", "edit"]
        if allow_edits and "edit" in p["actions"]
        else ["view"],
    }
    with store.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        if fresh:
            from dbvisual.app.package_sample import register

            register(conn, fresh[0])
            config["sample"] = fresh[0]["id"]
        app_id = (
            upgrade
            or conn.execute(
                applications.insert().values(name=name.strip())
            ).inserted_primary_key[0]
        )
        installed = objects.items(store, app_id, "measure", conn=conn)
        if previous:
            if not set(previous["objects"]) <= set(remap) or not set(
                previous["metrics"]
            ) <= set(mids):
                raise ValueError("migration")
            for key, signature in previous.get("originals", {}).items():
                row = (
                    conn.execute(
                        sa.select(definitions).where(
                            definitions.c.id == int(key), definitions.c.app_id == app_id
                        )
                    )
                    .mappings()
                    .one()
                )
                if signature != objects.digest([row["name"], row["queryspec_json"]]):
                    raise ValueError("local")
        for key, row in rows.items():
            if previous and key in previous["objects"].values():
                match = sa.and_(definitions.c.app_id == app_id, definitions.c.id == key)
                if (
                    conn.execute(
                        definitions.update().where(match).values(**row)
                    ).rowcount
                    != 1
                ):
                    raise ValueError("revision")
            else:
                conn.execute(definitions.insert().values(**row, app_id=app_id))
        for m in metrics:
            if previous and m.id in previous["versions"]:
                m.revision = installed[m.id]["revision"]
                if m.revision != previous["versions"][m.id]:
                    raise ValueError("local")
            objects.replace(conn, app_id, "measure", m.model_dump(mode="json"))
        if not previous:
            for v in p["views"]:
                conn.execute(
                    views.insert().values(
                        definition_id=remap[str(v["definition_id"])],
                        name=v["name"],
                        scope="shared",
                        locked=0,
                        config_json=json.dumps(v["config"]),
                    )
                )
        config["originals"] = {
            str(k): objects.digest([row["name"], row["queryspec_json"]])
            for k, row in rows.items()
        }
        config["versions"] = {m.id: m.revision + 1 for m in metrics}
        config["notebooks"] = [
            {**b, "definition_id": remap[str(b["definition_id"])], "enabled": False}
            for b in p["notebooks"]
        ]
        if not previous:
            for task in p.get("tasks", []):
                objects.replace(
                    conn,
                    app_id,
                    "task",
                    {
                        **task,
                        "id": "",
                        "revision": 0,
                        "source": remap[str(task["source"])],
                        "watch": remap.get(str(task.get("watch"))),
                        "metric": mids.get(task["metric"], ""),
                        "enabled": False,
                        "approval": "",
                        "export": "",
                    },
                )
        objects.replace(conn, app_id, "runtime", config)
        if interrupt:
            interrupt()
    return app_id


def authorize(store, app_id, key, action):
    settings = next(iter(objects.items(store, app_id, "runtime").values()), None)
    if (
        not settings
        or key not in settings["menu"]
        or action not in settings["actions"]
        or action not in {"view", "edit"}
    ):
        raise PermissionError("actions")
    row = store.get_definition(key)
    if (
        not row
        or row["app_id"] != app_id
        or objects.digest([row["name"], row["queryspec_json"]])
        != settings["originals"][str(key)]
    ):
        raise PermissionError("definition")
    model = parse_specification(row["kind"], row["queryspec_json"])
    c = store.get_connection(model.connection_id)
    if not c or settings["resources"].get(str(c["id"])) != c["resource_id"]:
        raise PermissionError("resource")
    if action == "edit" and (
        c.get("read_only") or row["kind"] != "form" or model.mode != "record"
    ):
        raise PermissionError("edit")
    return row, model, c
