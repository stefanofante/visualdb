import json

import pytest
import sqlalchemy as sa

from dbvisual.app.ai.proposals import Proposal, compile_draft
from dbvisual.app.report_service import ReportSpec, load_report
from dbvisual.app.state import init_state
from dbvisual.core.introspect import reflect_schema


@pytest.fixture
def observations(tmp_path):
    state = init_state(tmp_path / "meta.db", data_dir=tmp_path, use_keyring=False)
    path = tmp_path / "observations.db"
    engine = sa.create_engine("sqlite:///" + path.as_posix())
    with engine.begin() as conn:
        conn.exec_driver_sql("create table stations(id integer primary key, name text)")
        conn.exec_driver_sql(
            "create table samples(id integer primary key, site integer references stations(id), reading numeric)"
        )
        for i, n in enumerate([2, 6, 9], 1):
            conn.exec_driver_sql("insert into stations values (?,?)", (i, "Same"))
            conn.exec_driver_sql(
                "insert into samples(site,reading) values (?,?)",
                [(i, i * 1000 + x) for x in range(n)],
            )
    cid = state.store.create_connection("observations", "sqlite", database=str(path))
    meta = reflect_schema(engine)
    scope = {t.key: list(t.c.keys()) for t in meta.tables.values()}

    def compile_plan(**values):
        return compile_draft(
            Proposal(**values), cid, scope, meta, engine.dialect, state.store
        )

    yield engine, meta, state, compile_plan
    engine.dispose()


def test_incremental_reading_report(observations):
    engine, meta, state, compile_plan = observations
    plan = dict(
        kind="report",
        table="samples",
        join="stations",
        group=["stations.id", "stations.name"],
        aggregate="avg",
        field="samples.reading",
        alias="mean",
    )
    assert len(load_report(engine, meta, compile_plan(**plan).model).rows) == 3
    plan["minimum"] = 6
    plan["chart"] = dict(type="bar", x="name", y="mean")
    plan["descending"] = True
    model = compile_plan(**plan).model
    assert ":min_count" in model.custom_sql
    did = state.store.create_definition_in(
        "Monitoring", "report", "By station", model.to_json()
    )
    reopened = ReportSpec.from_json(state.store.get_definition(did)["queryspec_json"])
    assert reopened.analyses[0].chart.type == "bar"
    actual = load_report(engine, meta, reopened, {"min_count": 6})
    with engine.connect() as c:
        expected = (
            c.exec_driver_sql(
                "select d.id,d.name,avg(reading) as mean from samples e join stations d on d.id=e.site group by d.id,d.name having count(*)>=6 order by mean desc"
            )
            .mappings()
            .all()
        )
    assert actual.rows == expected and [r["id"] for r in actual.rows] == [3, 2]


def test_destinations_and_rejection(observations):
    engine, meta, state, compile_plan = observations
    assert compile_plan(
        kind="sheet", table="samples", formulas={"scaled": "reading / 1000"}
    ).model.formulas
    assert compile_plan(
        kind="form", table="samples", rules={"reading": dict(min=0)}
    ).model.layout
    assert (
        compile_plan(
            kind="dashboard", table="samples", blocks=[dict(field="reading")]
        ).model.mode
        == "results"
    )
    assert (
        compile_plan(kind="notebook", code="raise RuntimeError('not executed')").kind
        == "notebook"
    )
    with pytest.raises(ValueError):
        compile_plan(kind="sheet", table="samples", formulas={"reading": "nope"})
    with pytest.raises(ValueError):
        compile_plan(kind="report", table="samples", field="missing", aggregate="avg")
    with pytest.raises(ValueError):
        Proposal.parse(
            json.dumps(dict(kind="report", custom_sql="DELETE FROM samples"))
        )
    assert not state.store.list_definitions()


def test_dependency_order_without_execution(observations):
    engine, meta, state, compile_plan = observations
    parent = dict(
        name="owners", columns=[dict(name="id", type="integer", primary=True)]
    )
    child = dict(
        name="things",
        columns=[dict(name="owner", type="integer", reference="owners.id")],
    )
    draft = compile_plan(kind="schema", tables=[child, parent])
    assert draft.fields == ["owners", "things"]
    assert "FOREIGN KEY" in draft.sql[1]
    assert set(sa.inspect(engine).get_table_names()) == {"samples", "stations"}
    child["columns"][0]["reference"] = "unknown.id"
    with pytest.raises(ValueError):
        compile_plan(kind="schema", tables=[child, parent])


def test_category_grouping_does_not_add_record_key(observations):
    engine, meta, state, compile_plan = observations
    plan = dict(
        kind="report",
        table="stations",
        group=["name"],
        aggregate="sum",
        measure="id * 2.5",
    )
    report = compile_plan(**plan).model
    assert report.key_fields == ["name"]
    assert load_report(engine, meta, report).rows == [{"name": "Same", "value": 15}]
    for bad in [
        "missing * 5",
        "name * id",
        "abs(id)",
        "id; DROP TABLE stations",
        "id ** 300",
        "id + 1e99",
    ]:
        with pytest.raises(ValueError):
            compile_plan(**{**plan, "measure": bad})


def test_derived_results_in_dashboard_and_report(observations):
    from dbvisual.app.form_layout_service import load_result_blocks
    from dbvisual.app.form_service import FormSpec

    engine, meta, state, compile_plan = observations
    plan = dict(
        table="samples",
        columns=["id", "site", "reading"],
        formulas={"price": "reading * 1.1", "difference": "price - reading"},
        chart=dict(type="pie", x="site", y="difference", aggregate="sum"),
    )
    report = compile_plan(**plan, kind="report").model
    assert (
        report.analyses[0].chart.series[0].y.ref == report.analyses[0].formulas[-1].id
    )
    form = compile_plan(
        **plan, kind="dashboard", blocks=[dict(field="difference", unit="EUR")]
    ).model
    saved_id = state.store.create_definition_in(
        "Equipment", "form", "Overview", form.to_json()
    )
    saved = FormSpec.from_json(state.store.get_definition(saved_id)["queryspec_json"])
    summary, pie, table = load_result_blocks(saved, {}, state)
    with engine.connect() as conn:
        expected = dict(
            conn.exec_driver_sql(
                "SELECT site,sum(reading * 0.1) FROM samples GROUP BY site"
            ).all()
        )
    assert float(summary.value) == pytest.approx(sum(expected.values()))
    assert {int(pt["x"]): float(pt["y"]) for pt in pie.plot.table} == pytest.approx(
        expected
    )
    assert len(table.rows) == 17 and table.expressions["price"] == "reading * 1.1"
    for broken in [
        dict(formulas={"price": "other_field*2"}),
        dict(chart=dict(x="site", y="other_field")),
    ]:
        with pytest.raises(ValueError):
            compile_plan(
                **{**plan, **broken}, kind="dashboard", blocks=[dict(field="reading")]
            )


def test_ordered_lookup_chain_matches_independent_sql(observations):
    engine, _, state, _ = observations
    with engine.begin() as conn:
        conn.exec_driver_sql("create table regions(code integer primary key, area text)")
        conn.exec_driver_sql("insert into regions values (1, 'North'), (2, 'South')")
        conn.exec_driver_sql("alter table stations add column region integer references regions(code)")
        conn.exec_driver_sql("update stations set region = 1 + id % 2")
    meta = reflect_schema(engine)
    scope = {t.key: list(t.c.keys()) for t in meta.tables.values()}

    def build(table, joins):
        plan = Proposal(kind="report", table=table, joins=joins, aggregate="sum",
                        field="samples.reading", group=["regions.area"])
        return compile_draft(plan, state.store.list_connections()[0]["id"], scope, meta, engine.dialect, state.store).model

    report = build("samples", ["stations", "regions"])
    with engine.connect() as conn:
        expected = dict(conn.exec_driver_sql(
            "select r.area, sum(s.reading) from samples s join stations t on s.site=t.id "
            "join regions r on t.region=r.code group by r.area"
        ).all())
    assert {r["area"]: r["value"] for r in load_report(engine, meta, report).rows} == expected
    for table, joins in [("samples", ["regions", "stations"]),
                         ("stations", ["samples", "regions"]),
                         ("samples", ["stations", "stations"])]:
        with pytest.raises(ValueError):
            build(table, joins)
    scope["stations"].remove("region")
    with pytest.raises(ValueError):
        build("samples", ["stations", "regions"])
