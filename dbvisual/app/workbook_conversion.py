"""Generate native editable definitions from an approved workbook load."""

from __future__ import annotations

import secrets
from dataclasses import dataclass

import sqlalchemy as sa

from dbvisual.app import measures as ms
from dbvisual.app.analysis.model import AnalysisSpec, Chart, FieldRef, Series
from dbvisual.app.definitions import validated_json
from dbvisual.app.excel_import import Mapping, destination, prepare
from dbvisual.app.form_service import FieldConfig, FormElement, FormSpec
from dbvisual.app.master_detail_service import DetailQuery, MasterDetailSpec
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.sheet_service import SheetSpec
from dbvisual.app.workbook_formulas import Blocked, Calculation
from dbvisual.core.queryspec import Column, Filter, Param
from dbvisual.meta import objects
from dbvisual.meta.models import definitions


def address(mapping, letter, row):
    return f"{mapping.sheet}!{letter}{row}"


def current_inputs(engine, book, record, cancel=None):
    """Match to source row numbers by the approved keys, never by SQL row order."""
    if record["state"] != "complete" or record["target"] != destination(engine):
        raise ValueError("revision")
    values = {}
    links = {}
    meta = sa.MetaData()
    with engine.connect() as conn:
        for i, raw in enumerate(record["maps"]):
            if cancel:
                cancel.check()
            m = Mapping.model_validate(raw)
            load = prepare(book, m, engine.dialect.name, cancel)
            if not m.key or load.numbers != record["rows"][i]:
                raise ValueError(m.table + " · key")
            table = sa.Table(m.table, meta, autoload_with=conn)
            if set(m.key) != {c.name for c in table.primary_key}:
                raise ValueError(m.table + " · key")
            keys = {
                tuple(row[k] for k in m.key): n
                for n, row in zip(load.numbers, load.rows, strict=True)
            }
            fields = list(m.columns.values())
            for start in range(0, len(load.rows), 50):
                if cancel:
                    cancel.check()
                where = sa.or_(
                    *(
                        sa.and_(*(table.c[k] == row[k] for k in m.key))
                        for row in load.rows[start : start + 50]
                    )
                )
                stmt = sa.select(*(table.c[k] for k in fields)).where(where)
                for row in conn.execute(stmt).mappings():
                    pk = tuple(row[k] for k in m.key)
                    n = keys.pop(pk)
                    for letter, name in m.columns.items():
                        key = address(m, letter, n)
                        links[key] = [m.table, name, str(pk)]
                        if not book.cell(key).formula:
                            values[key] = row[name]
            for n in keys.values():
                for letter in m.columns:
                    key = address(m, letter, n)
                    if not book.cell(key).formula:
                        values[key] = Blocked(m.table + " · key")
    return meta, values, links


def proposal(store, book, record, meta, protected=(), existing=None):
    specs = {}
    sources = {}
    catalog = {}
    cid = record["cid"]
    c = store.get_connection(cid)
    if not c or c.get("read_only"):
        raise ValueError("connection")

    def add(key, kind, spec):
        specs[key] = (kind, validated_json(kind, spec.model_dump(), store))

    for raw, rows in zip(record["maps"], record["rows"], strict=True):
        m = Mapping.model_validate(raw)
        fields = list(m.columns.values())
        spec = build_queryspec(meta, m.table, fields, [])
        sources[m.table] = spec
        args = {"connection_id": cid, "spec": spec}
        readonly = set(m.key)
        for letter, name in m.columns.items():
            if (
                any(book.cell(address(m, letter, n)).formula for n in rows)
                or f"{m.table}.{name}" in protected
            ):
                readonly.add(name)
        numeric = [
            f
            for f in fields
            if m.types.get(f) in ("bigint", "decimal") and f not in m.key
        ]
        plots = []
        blocks = []
        if numeric:
            plots = [
                AnalysisSpec(
                    name=m.table,
                    chart=Chart(
                        x=FieldRef.source(m.key[0]),
                        series=[Series(y=FieldRef.source(f)) for f in numeric[:8]],
                    ),
                )
            ]
            source = objects.digest([c["resource_id"], cid, m.table, False])
            for i, f in enumerate(numeric[:8]):
                name = (m.table + " · " + f)[:128]
                unit = m.units.get(f, "")
                measure = ms.Measure(
                    source=source,
                    name=name,
                    unit=unit,
                    expression="sum(x)",
                    level="group",
                    operands={"x": ms.Binding(target=f, unit=unit)},
                )
                measure.id = (existing or {}).get(m.table + "." + f, measure.id)
                ms.validate({measure.id: measure}, {source: set(fields)})
                catalog[m.table + "." + f] = measure
                blocks.append(
                    FormElement(
                        id="sum" + str(i),
                        kind="summary",
                        label=f,
                        field=f,
                        row=i,
                        measure_id=measure.id,
                    )
                )
            blocks.append(
                FormElement(
                    id="chart", kind="chart", analysis_id=plots[0].id, row=len(blocks)
                )
            )
        blocks.append(FormElement(id="data", kind="table", row=len(blocks)))
        add(m.table + " · Sheet", "sheet", SheetSpec(**args, analyses=plots))
        add(
            m.table + " · Form",
            "form",
            FormSpec(
                **args,
                fields=[FieldConfig(field=f, read_only=f in readonly) for f in fields],
            ),
        )
        add(m.table + " · Report", "report", ReportSpec(**args, analyses=plots))
        add(
            m.table + " · Results",
            "form",
            FormSpec(**args, mode="results", analyses=plots, layout=blocks),
        )
    for raw in record["maps"]:
        child = Mapping.model_validate(raw)
        for field, (table, pk) in child.references.items():
            if [x.name for x in meta.tables[table].primary_key] != [pk]:
                continue
            detail = sources[child.table].model_copy(deep=True)
            detail.params = [Param(name="parent", required=True)]
            detail.filters = [
                Filter(
                    column=Column(table=child.table, name=field),
                    op="eq",
                    param="parent",
                )
            ]
            link = DetailQuery(
                spec=detail, param_name="parent", fk_column=field, title=child.table
            )
            add(
                f"{table} → {child.table} · {field}",
                "master_detail",
                MasterDetailSpec(
                    connection_id=cid,
                    master_spec=sources[table],
                    master_pk_field=pk,
                    details=[link],
                ),
            )
    return specs, catalog


def find_conversion(store, app_id, record):
    return next(
        (
            v
            for v in objects.items(store, app_id, "workbook").values()
            if v["import_id"] == record["id"]
        ),
        {},
    )


@dataclass
class Plan:
    record: dict
    original: dict
    calculation: Calculation
    links: dict
    definitions: dict
    measures: dict
    conflicts: dict
    protected: list


def review(
    store, app_id, engine, book, record, *, protected=None, overrides=None, cancel=None
):
    previous = find_conversion(store, app_id, record)
    if protected is None:
        protected = previous.get("protected", [])
    if overrides is None:
        overrides = previous.get("overrides", {})
    meta, inputs, links = current_inputs(engine, book, record, cancel)
    calc = Calculation(book, inputs, overrides, cancel)
    specs, measures = proposal(
        store, book, record, meta, protected, previous.get("measures")
    )
    conflicts = {}
    for name, obj in previous.get("definitions", {}).items():
        existing = store.get_definition(obj["id"])
        if not existing or existing["app_id"] != app_id:
            conflicts[name] = "missing"
        elif fingerprint(existing) != obj["signature"]:
            conflicts[name] = "local"
        elif book.sha256 != previous["sha256"]:
            conflicts[name] = "source"
        else:
            conflicts[name] = "="
    return Plan(record, previous, calc, links, specs, measures, conflicts, protected)


def fingerprint(row):
    return objects.digest([row["name"], row["kind"], row["queryspec_json"]])


def save(store, app_id, plan, *, approved=(), partial=False, units=None, excluded=()):
    calc = plan.calculation
    unresolved = [k for k in calc.formulas if isinstance(calc.get(k), Blocked)]
    if not partial and (unresolved or excluded or calc.book.warnings):
        raise ValueError("partial")
    previous = plan.original
    saved = dict(previous.get("definitions", {}))
    measures = dict(previous.get("measures", {}))
    with store.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        record = objects.items(store, app_id, "import", conn=conn).get(
            plan.record["id"]
        )
        if record != plan.record:
            raise ValueError("revision")
        current = objects.items(store, app_id, "workbook", conn=conn)
        if not previous and any(
            x["import_id"] == record["id"] for x in current.values()
        ):
            raise ValueError("revision")
        for name, (kind, body) in plan.definitions.items():
            entry = saved.get(name)
            if entry and name not in approved:
                continue
            data = {"name": name, "kind": kind, "queryspec_json": body}
            if entry:
                key = entry["id"]
                match = sa.and_(definitions.c.id == key, definitions.c.app_id == app_id)
                row = conn.execute(sa.select(definitions).where(match)).mappings().one()
                if fingerprint(row) != entry["signature"]:
                    raise ValueError(name)
                conn.execute(definitions.update().where(match).values(**data))
            else:
                key = secrets.randbits(52) + 1
                conn.execute(definitions.insert().values(id=key, app_id=app_id, **data))
            saved[name] = {"id": key, "signature": fingerprint(data)}
        for key, m in plan.measures.items():
            if key not in measures:
                measures[key] = objects.replace(
                    conn, app_id, "measure", m.model_dump(mode="json")
                )["id"]
        return objects.replace(
            conn,
            app_id,
            "workbook",
            {
                **previous,
                "import_id": record["id"],
                "sha256": calc.book.sha256,
                "input_revision": calc.revision,
                "overrides": {
                    k: f
                    for k, f in calc.formulas.items()
                    if f != calc.book.cell(k).formula
                },
                "definitions": saved,
                "measures": measures,
                "links": plan.links,
                "unresolved": unresolved,
                "units": units or {},
                "excluded": list(excluded),
                "protected": plan.protected,
            },
        )
