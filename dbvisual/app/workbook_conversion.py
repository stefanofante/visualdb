"""Generate native editable definitions from an approved workbook load."""

from __future__ import annotations

import re
import secrets
from contextlib import nullcontext
from dataclasses import dataclass, replace

import sqlalchemy as sa

from dbvisual.app import measures as ms
from dbvisual.app.analysis.model import AnalysisSpec, Chart, FieldRef, Series
from dbvisual.app.definitions import validated_json
from dbvisual.app.excel_import import (
    DestinationConflict,
    Mapping,
    _fits,
    convert,
    destination,
    prepare,
)
from dbvisual.app.form_service import FieldConfig, FormElement, FormSpec
from dbvisual.app.master_detail_service import DetailQuery, MasterDetailSpec
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.sheet_service import SheetSpec
from dbvisual.app.workbook_formulas import Blocked, Calculation, Error
from dbvisual.core.comparison import compare
from dbvisual.core.queryspec import Column, Filter, Param
from dbvisual.meta import objects
from dbvisual.meta.models import definitions


def address(mapping, letter, row):
    return f"{mapping.sheet}!{letter}{row}"


def current_inputs(engine, book, record, cancel=None, *, connection=None, outputs=None):
    """Match to source row numbers by the approved keys, never by SQL row order."""
    if record["state"] != "complete" or (
        connection is None and record["target"] != destination(engine)
    ):
        raise ValueError("revision")
    values = {}
    links = {}
    meta = sa.MetaData()
    with engine.connect() if connection is None else nullcontext(connection) as conn:
        for i, raw in enumerate(record["maps"]):
            if cancel:
                cancel.check()
            m = Mapping.model_validate(raw)
            load = prepare(book, m, engine.dialect.name, cancel)
            if not m.key or load.numbers != record["rows"][i]:
                raise ValueError(m.table + " · key")
            if conn.dialect.name == "duckdb":
                from dbvisual.core.duckdb_catalog import reflect_duckdb

                reflect_duckdb(conn, None, meta, only=m.table)
                table = meta.tables[m.table]
                if table.info.get("read_only"):
                    raise ValueError(m.table)
            else:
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
                if connection is not None and conn.dialect.name in (
                    "postgresql",
                    "mysql",
                    "mariadb",
                    "oracle",
                ):
                    stmt = stmt.with_for_update()
                for row in conn.execute(stmt).mappings():
                    pk = tuple(row[k] for k in m.key)
                    n = keys.pop(pk)
                    formulas = {}
                    for letter, name in m.columns.items():
                        key = address(m, letter, n)
                        links[key] = [m.table, name, str(pk)]
                        if not book.cell(key).formula:
                            values[key] = row[name]
                        else:
                            formulas[key] = (
                                name,
                                m.types.get(name, load.mapping.types[name]),
                            )
                    if formulas and outputs is not None:
                        outputs.append(
                            OutputRow(
                                m.table, dict(zip(m.key, pk)), dict(row), formulas
                            )
                        )
            for n in keys.values():
                for letter in m.columns:
                    key = address(m, letter, n)
                    if not book.cell(key).formula:
                        values[key] = Blocked(m.table + " · key")
    if outputs is not None:
        outputs.sort(key=lambda row: (row.table, repr(row.keys)))
    return meta, values, links


def numeric_fields(record):
    """Propose totals only for non-key numeric fields. The user can correct the list."""
    fields = {}
    defaults = []
    for raw in record["maps"]:
        m = Mapping.model_validate(raw)
        for f in m.columns.values():
            if m.types.get(f) not in ("bigint", "decimal") or f in m.key:
                continue
            key = f"{m.table}.{f}"
            fields[key] = (m.table, f)
            if f not in m.references and not re.search(
                r"(?:^|[\W_])(?:id|key|code|pk|fk)$", f, re.I
            ):
                defaults.append(key)
    return fields, defaults


def proposal(
    store, book, record, meta, protected=(), existing=None, totals=None, axes=None
):
    available, defaults = numeric_fields(record)
    if totals is None:
        totals = defaults
    if set(totals) - set(available):
        raise ValueError("fields")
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
        numeric = [f for f in fields if f"{m.table}.{f}" in totals]
        axis = (axes or {}).get(m.table, m.key[0])
        if axis not in fields:
            raise ValueError("axis")
        plots = []
        blocks = []
        if numeric:
            by_unit = {}
            for f in numeric:
                by_unit.setdefault(m.units.get(f, ""), []).append(f)
            for unit, names in by_unit.items():
                for offset in range(0, len(names), 8):
                    label = f"{m.table} · {unit}" if unit else m.table
                    if len(names) > 8:
                        label += f" · {offset // 8 + 1}"
                    plots.append(
                        AnalysisSpec(
                            name=label,
                            chart=Chart(
                                x=FieldRef.source(axis),
                                series=[
                                    Series(y=FieldRef.source(f), aggregate="sum")
                                    for f in names[offset : offset + 8]
                                ],
                            ),
                        )
                    )
            source = objects.digest([c["resource_id"], cid, m.table, False])
            for i, f in enumerate(numeric):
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
            for index, plot in enumerate(plots):
                blocks.append(
                    FormElement(
                        id=f"chart{index}" if index else "chart",
                        kind="chart",
                        analysis_id=plot.id,
                        row=len(blocks),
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
    outputs: list
    totals: list
    axes: dict


@dataclass
class OutputRow:
    table: str
    keys: dict
    before: dict
    columns: dict


def output_changes(plan, excluded=()):
    """Return only exact, writable field differences. Never change record keys."""
    changes = []
    skipped = set(excluded)
    for row in plan.outputs:
        for addr, (field, kind) in row.columns.items():
            value = plan.calculation.get(addr)
            if addr in skipped:
                continue
            if isinstance(value, (Error, Blocked)):
                raise ValueError(f"{addr} · {value}")
            try:
                stored = convert(plan.calculation.stored_value(addr, kind), kind)
            except (ArithmeticError, ValueError, TypeError) as e:
                raise ValueError(f"{addr} · {kind}") from e
            old = row.before[field]
            if compare(old, stored).status == "match":
                continue
            if field in row.keys:
                raise ValueError(f"{addr} · key")
            changes.append((addr, row.table, row.keys, field, old, stored))
    return changes


def write_outputs(engine, plan, excluded=(), cancel=None):
    """Apply the reviewed cells atomically, guarded by all mapped inputs and outputs."""
    from dbvisual.core.crud import _exec_update

    reviewed = output_changes(plan, excluded)
    if not reviewed:
        return 0
    book = plan.calculation.book
    if destination(engine) != plan.record["target"]:
        raise ValueError("revision")
    with engine.begin() as conn:
        if conn.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        records = []
        meta, inputs, links = current_inputs(
            engine, book, plan.record, cancel, connection=conn, outputs=records
        )

        def check_values():
            return Calculation(book, inputs, plan.calculation.formulas, cancel)

        fresh = replace(plan, calculation=check_values(), outputs=records)
        if (
            fresh.calculation.revision != plan.calculation.revision
            or links != plan.links
            or records != plan.outputs
            or output_changes(fresh, excluded) != reviewed
        ):
            raise ValueError("revision")
        by_address = {}
        for addr, table_name, _, column, _, value in reviewed:
            target = meta.tables[table_name].c[column]
            if not _fits(value, target, conn.dialect.name):
                raise DestinationConflict(
                    f"{addr} → {table_name}.{column} ({target.type})"
                )
            by_address[addr] = value
        for row in records:
            if cancel:
                cancel.check()
            changes = {
                field: by_address[addr]
                for addr, (field, _) in row.columns.items()
                if addr in by_address
            }
            if (
                changes
                and _exec_update(
                    conn, meta.tables[row.table], row.keys, changes, row.before
                )
                != 1
            ):
                raise ValueError("revision")
        verified = []
        _, inputs, links = current_inputs(
            engine, book, plan.record, cancel, connection=conn, outputs=verified
        )
        final = replace(plan, calculation=check_values(), outputs=verified)
        if (
            final.calculation.revision != plan.calculation.revision
            or links != plan.links
            or output_changes(final, excluded)
        ):
            raise ValueError("revision")
        if cancel:
            cancel.check()
    return len(reviewed)


def review(
    store,
    app_id,
    engine,
    book,
    record,
    *,
    protected=None,
    overrides=None,
    totals=None,
    axes=None,
    cancel=None,
):
    previous = find_conversion(store, app_id, record)
    if protected is None:
        protected = previous.get("protected", [])
    if overrides is None:
        overrides = previous.get("overrides", {})
    if totals is None:
        totals = previous.get("totals", numeric_fields(record)[1])
    if axes is None:
        axes = previous.get("axes", {})
    outputs = []
    meta, inputs, links = current_inputs(engine, book, record, cancel, outputs=outputs)
    calc = Calculation(book, inputs, overrides, cancel)
    specs, measures = proposal(
        store, book, record, meta, protected, previous.get("measures"), totals, axes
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
    return Plan(
        record,
        previous,
        calc,
        links,
        specs,
        measures,
        conflicts,
        protected,
        outputs,
        totals,
        axes,
    )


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
                "warnings": list(calc.book.warnings),
                "units": units or {},
                "excluded": list(excluded),
                "protected": plan.protected,
                "totals": plan.totals,
                "axes": plan.axes,
            },
        )
