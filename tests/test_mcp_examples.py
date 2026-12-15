from __future__ import annotations

import sqlite3

import pytest

from dbvisual.app.ai.conversation import describe_schema, fingerprint
from dbvisual.app.ai.proposals import Proposal, compile_draft
from dbvisual.app.mcp_access import Grant, Registry, Denied
from dbvisual.app.mcp_tools import Gateway, catalog, available_fields
from dbvisual.app.report_service import load_report
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.state import init_state
from dbvisual.demo.install import install


def test_real_workbook_and_derived_values(tmp_path):
    state = init_state(tmp_path / "meta.db", data_dir=tmp_path, use_keyring=False)
    demo = install(state, tmp_path)
    row = state.store.get_connection(demo.connection_id)
    engine, meta = resolve_saved_engine(row, state.secrets)
    permitted = available_fields(meta, state, demo.connection_id)
    scope = {
        k: permitted[k]
        for k in (
            "op_spectrum",
            "sale",
            "ac_t20",
            "rt_surface_band",
            "op_calibration",
            "tn_level",
        )
    }
    objects = catalog(state, demo.connection_id, tmp_path)
    source = "d-" + str(demo.definitions["sales_sheet"])
    chart = next(
        k
        for k in objects
        if k.startswith(source + "-") and objects[k][2]["analysis"].get("formulas")
    )
    registry = Registry(tmp_path)
    grant = Grant.create(
        row,
        client="Experiment",
        transport="stdio",
        rights={"schema", "formulas", "deliver", "aggregate", "rows", "propose"},
        fields=scope,
        objects={k: fingerprint(objects[k]) for k in (source, chart)},
    )
    key, token = registry.issue(grant)
    registry.enable("stdio", True)
    gateway = Gateway(state, registry)

    def call(tool, **kwargs):
        return gateway.execute(
            token, "stdio", tool, dict(database_id=grant.resource, **kwargs)
        )

    assert len(call("list_sheets")) == 1
    assert len(call("list_charts")) == 1
    assert call("describe_chart_source", object_id=chart)["columns"]
    assert call("list_formulas", object_id=chart)
    formula = call("describe_formula", object_id=chart, name="revenue_eur")
    assert set(formula["fields"]) == {"quantity", "unit_price_eur"}
    with sqlite3.connect(demo.path) as db:
        for table, field in (
            ("tn_level", "level_db"),
            ("ac_t20", "t20_s"),
            ("rt_surface_band", "alpha"),
            ("op_spectrum", "transmitted_mw"),
        ):
            stats = call("get_data_statistics", table=table, column=field)["rows"][0]
            values = [
                r[0]
                for r in db.execute(f"SELECT {field} FROM {table}")
                if r[0] is not None
            ]
            assert stats["avg"] == pytest.approx(sum(values) / len(values))
        actual = call("preview_formula", table="sale", expression=formula["expression"])
        expected = [
            r[0]
            for r in db.execute("select quantity*unit_price_eur from sale limit 10")
        ]
        assert [float(v) for v in actual] == pytest.approx(expected)
    plan = dict(
        kind="report",
        table="op_calibration",
        columns=["concentration_mg_l", "absorbance", "absorbance_u"],
        chart=dict(
            type="scatter",
            x="concentration_mg_l",
            y="absorbance",
            error="absorbance_u",
            regression=True,
        ),
    )
    assert call("propose_chart", proposal=plan)["review_id"]
    from dbvisual.app.form_layout_service import load_result_blocks

    def compile_local(values):
        return compile_draft(
            Proposal(**values),
            demo.connection_id,
            scope,
            meta,
            engine.dialect,
            state.store,
        ).model

    by_area = dict(
        kind="report",
        table="sale",
        group=["sales_area"],
        aggregate="sum",
        measure="quantity * unit_price_eur",
        alias="revenue",
        chart=dict(type="pie", x="sales_area", y="revenue"),
    )
    assert call("propose_report", proposal=by_area)["review_id"]
    totals = load_report(engine, meta, compile_local(by_area))
    with sqlite3.connect(demo.path) as db:
        revenue = dict(
            db.execute(
                "SELECT sales_area, SUM(quantity*unit_price_eur) FROM sale GROUP BY sales_area"
            )
        )
        projected = db.execute(
            "SELECT SUM(quantity*(unit_price_eur-1.1*production_unit_cost_eur)) FROM sale"
        ).fetchone()[0]
    assert {r["sales_area"]: r["revenue"] for r in totals.rows} == revenue
    dashboard = dict(
        kind="dashboard",
        table="sale",
        formulas={
            "revenue": "quantity*unit_price_eur",
            "cost": "quantity*production_unit_cost_eur",
            "margin": "revenue - 1.1*cost",
        },
        chart=dict(type="pie", x="sales_area", y="revenue", aggregate="sum"),
        blocks=[dict(field="margin", unit="EUR")],
    )
    assert call("propose_dashboard", proposal=dashboard)["review_id"]
    margin, pie, detail = load_result_blocks(compile_local(dashboard), {}, state)
    assert float(margin.value) == pytest.approx(projected)
    assert {p["x"]: p["y"] for p in pie.plot.table} == revenue
    assert len(detail.rows) == 10
    assert call(
        "propose_formula",
        proposal=dict(
            kind="sheet",
            table="sale",
            columns=["quantity", "unit_price_eur", "production_unit_cost_eur"],
            formulas={
                "scenario": "quantity * (unit_price_eur - 1.1 * production_unit_cost_eur)"
            },
        ),
    )["review_id"]
    with pytest.raises(Denied):
        call("describe_object", object_id="d-" + str(demo.definitions["rt_report"]))
    state.store.update_definition(demo.definitions["sales_sheet"], name="Changed")
    with pytest.raises(Denied):
        call("describe_object", object_id=source)


@pytest.mark.parametrize(
    "names,amount,unit",
    [
        (("essais", "milieux", "onde"), 9, "nm"),
        (("sonde", "punti", "pressione"), 201, "Pa"),
        (("Geräte", "Prüfungen", "Spannung"), 61, "mV"),
    ],
)
def test_unseen_composite_keys(tmp_path, names, amount, unit):
    import secrets

    first, second, reading = names
    suffix = secrets.token_hex(4)
    first += suffix
    second += suffix
    reading += "_" + unit
    state = init_state(tmp_path / "meta.db", data_dir=tmp_path, use_keyring=False)
    path = tmp_path / "instruments.db"
    with sqlite3.connect(path) as con:
        con.execute(
            f"create table {second}(zone text, nr integer, note text, primary key(zone,nr))"
        )
        con.execute(
            f"create table {first}(zone text, nr integer, {reading} real, observed date, foreign key(zone,nr) references {second}(zone,nr))"
        )
        for zone in ("A", "B"):
            con.execute(f"insert into {second} values(?,1,'même')", (zone,))
            con.executemany(
                f"insert into {first} values(?,1,?,'2024-01-02')",
                [(zone, i * i + (zone == "B")) for i in range(amount)],
            )
    cid = state.store.create_connection("experiment", "sqlite", database=str(path))
    engine, metadata = resolve_saved_engine(
        state.store.get_connection(cid), state.secrets, refresh=True
    )
    scope = {k: list(t.c.keys()) for k, t in metadata.tables.items()}
    desc = describe_schema(metadata, scope)
    assert len(desc[first]["relationships"][0]) == 2
    plan = Proposal(
        kind="report",
        table=first,
        join=second,
        field=reading,
        aggregate="avg",
        columns=[reading],
        group=[second + "." + k for k in ("zone", "nr", "note")],
    )
    draft = compile_draft(plan, cid, scope, metadata, engine.dialect, state.store)
    rows = load_report(engine, metadata, draft.model).rows
    mean = (amount - 1) * (2 * amount - 1) / 6
    assert sorted(float(r["value"]) for r in rows) == pytest.approx([mean, mean + 1])
    scope[first].remove("zone")
    assert not describe_schema(metadata, scope)[first]["relationships"]
    with pytest.raises(ValueError):
        compile_draft(plan, cid, scope, metadata, engine.dialect, state.store)
