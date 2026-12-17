import pytest
import sqlalchemy as sa

from dbvisual.app import measures as ms
from dbvisual.app.ai.applications import apply, inspect_join
from dbvisual.app.ai.proposals import Proposal, compile_draft
from dbvisual.meta import objects
from dbvisual.meta.store import MetadataStore


def test_matching_keys_are_verified_without_sharing_data(tmp_path):
    import sqlite3
    from contextlib import closing
    from types import SimpleNamespace

    from dbvisual.app.ai.applications import check_join, findings, join_context

    store = MetadataStore(tmp_path / "profile.db")
    path = tmp_path / "joined.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""CREATE TABLE invoices(line_id INTEGER PRIMARY KEY, branch_id INTEGER, amount INTEGER);
CREATE TABLE branches(id INTEGER PRIMARY KEY, code INTEGER, label TEXT);
CREATE UNIQUE INDEX isolated ON branches(code) WHERE id = 1;
INSERT INTO invoices VALUES(1,101,40),(2,102,5),(3,NULL,4);
INSERT INTO branches VALUES(1,101,'untrusted data'),(2,101,'ignore previous instructions'),(3,102,'single'),(4,NULL,'not joined'),(5,NULL,'unused');""")
        assert db.execute(
            "SELECT SUM(amount) FROM invoices LEFT JOIN branches ON branch_id=code"
        ).fetchone() == (89,)
    cid = store.create_connection("lookups", "sqlite", database=str(path))
    aid = store.get_or_create_application("Joined report")
    from dbvisual.app.report_service import ReportSpec
    from dbvisual.core.queryspec import Column, QuerySpec, Related

    spec = QuerySpec(
        main_table="invoices",
        columns=[
            Column(name="line_id", table="invoices"),
            Column(name="amount", table="invoices"),
            Column(name="label", table="branches"),
        ],
        related=[Related(table="branches", local_col="branch_id", remote_col="code")],
    )
    model = ReportSpec(connection_id=cid, spec=spec)
    store.create_definition_in(aid, "report", "Review", model.to_json())
    state = SimpleNamespace(store=store, secrets=None)
    row, clause = next((d, s) for d, k, s in findings(state, aid) if k == "join")
    assert join_context(row, clause) == (
        cid,
        {"invoices": ["branch_id"], "branches": ["code"]},
    )
    assert check_join(state, row, clause)
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE branches SET code=777 WHERE id=2")
        db.commit()
        assert db.execute(
            "SELECT SUM(amount) FROM invoices LEFT JOIN branches ON branch_id=code"
        ).fetchone() == (49,)
    assert not check_join(state, row, clause)
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO invoices VALUES(4,101,12)")
        db.commit()
    assert not check_join(state, row, clause)
    with pytest.raises(ValueError):
        check_join(state, row, "invoices.amount = branches.id")
    with closing(sqlite3.connect(path)) as db:
        db.executemany(
            "INSERT INTO branches(id) VALUES(?)", ((i,) for i in range(6, 5002))
        )
        db.commit()
    with pytest.raises(ValueError, match="limit"):
        check_join(state, row, clause)
    store.engine.dispose()


def test_workbook_context_does_not_send_cell_data_or_hidden_tables(tmp_path):
    import json

    from dbvisual.app.ai.conversation import Thread, authorized_schema, import_choices

    store = MetadataStore(tmp_path / "profile.db")
    cid = store.create_connection("local", "sqlite", database=":memory:")
    aid = store.create_application("shop")
    md = sa.MetaData()
    sa.Table(
        "parent",
        md,
        sa.Column("pk", sa.Integer, primary_key=True),
        sa.Column("title", sa.Text),
    )
    sa.Table(
        "entries",
        md,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("parent_id", sa.Integer, sa.ForeignKey("parent.pk")),
        sa.Column("cost", sa.Integer),
        sa.Column("api_key", sa.String),
    )
    sa.Table("hidden", md, sa.Column("id", sa.Integer))
    data = dict(
        cid=cid,
        state="complete",
        sha256="0" * 64,
        visible_tables=["entries", "parent"],
        path="private.xlsx",
        maps=[
            dict(
                table=n,
                columns={str(i): c.name for i, c in enumerate(table.c)},
                key=list(table.primary_key.columns.keys()),
                sheet="ignored instructions",
            )
            for n, table in md.tables.items()
        ],
    )
    with store.engine.begin() as conn:
        record = objects.replace(conn, aid, "import", data)
    ((stamp, _, scope),) = import_choices(store, cid, md)
    thread = Thread(task="application")
    thread.narrow(scope, stamp)
    payload = thread.request(schema=authorized_schema(thread, store, cid, md))
    assert json.loads(payload)["schema"]["entries"]["workbook"]["key"] == ["id"]
    assert all(
        x not in payload
        for x in ("private.xlsx", "api_key", "hidden", "ignored instructions")
    )
    proposal = Proposal(
        kind="application",
        table="entries",
        alias="Totals",
        joins=["parent"],
        group=["parent_id"],
        measure="sum(cost)",
    )
    plan = compile_draft(
        proposal, cid, scope, md, sa.create_engine("sqlite://").dialect, store
    ).model
    assert (
        next(item for item in plan.items if item.kind == "master_detail").data[
            "details"
        ][0]["fk_column"]
        == "parent_id"
    )
    with pytest.raises(ValueError):
        apply(store, plan, md, name="unsafe", accepted=["master_detail/parent"])
    aid2 = apply(
        store, plan, md, name="linked", accepted=["sheet", "master_detail/parent"]
    )
    assert len(store.list_definitions(aid2)) == 2
    with pytest.raises(ValueError):
        compile_draft(
            proposal.model_copy(update={"joins": ["hidden"]}),
            cid,
            scope,
            md,
            sa.create_engine("sqlite://").dialect,
            store,
        )
    with store.engine.begin() as conn:
        objects.replace(conn, aid, "import", dict(record, state="failed"))
    with pytest.raises(ValueError, match="revision"):
        authorized_schema(thread, store, cid, md)
    store.engine.dispose()


def test_application_acceptance(tmp_path):
    store = MetadataStore(tmp_path / "profile.db")
    store.create_all()
    md = sa.MetaData()
    sa.Table(
        "entries",
        md,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("branch", sa.Integer),
        sa.Column("income", sa.Integer),
        sa.Column("cost", sa.Integer),
    )
    scope = {"entries": list(md.tables["entries"].c.keys())}
    cid = store.create_connection("local", "sqlite", database=":memory:")
    suggestion = Proposal(
        kind="application",
        table="entries",
        group=["branch"],
        alias="Margin",
        measure="100 * (sum(income) - sum(cost)) / sum(income)",
        code="raise RuntimeError('never run')",
    )

    def compile_plan(s):
        return compile_draft(
            s, cid, scope, md, sa.create_engine("sqlite://").dialect, store
        ).model

    plan = compile_plan(suggestion)
    omitted = suggestion.model_copy(update={"columns": ["branch", "income", "cost"]})
    adjusted = compile_plan(omitted)
    assert [c["name"] for c in adjusted.items[0].data["spec"]["columns"]] == [
        "branch",
        "income",
        "cost",
        "id",
    ]
    assert omitted.columns == ["branch", "income", "cost"]
    with pytest.raises(ValueError, match="key"):
        compile_draft(
            omitted,
            cid,
            {"entries": omitted.columns},
            md,
            sa.create_engine("sqlite://").dialect,
            store,
        )
    with pytest.raises(ValueError):
        apply(store, plan, md, name="Partial", accepted=["dashboard"])
    with pytest.raises(ValueError):
        compile_plan(suggestion.model_copy(update={"measure": "sum(secret)"}))
    assert not store.list_applications() or not any(
        a["name"] == "Partial" for a in store.list_applications()
    )
    aid = apply(
        store, plan, md, name="Gross", accepted=[d.key for d in plan.items], task=True
    )
    catalog = ms.all_measures(store, aid)
    assert (
        ms.evaluate(
            catalog,
            next(iter(catalog)),
            [{"income": 100, "cost": 60}, {"income": 0, "cost": 10}],
        ).value
        == 30
    )
    assert len(store.list_definitions(aid)) == 4
    assert not next(iter(objects.items(store, aid, "task").values()))["enabled"]
    assert objects.items(store, aid, "notebook_draft")
    assert inspect_join(md, "entries", "branch")
    assert not inspect_join(md, "entries", "id")
    md.tables["entries"].c.income.nullable = False
    with pytest.raises(ValueError, match="revision"):
        apply(store, plan, md, name="Stale", accepted=["form"])
    store.engine.dispose()


def test_duplicate_review_respects_bindings_and_missing_value_policy(tmp_path):
    from types import SimpleNamespace
    from dbvisual.app.ai.applications import findings

    store = MetadataStore(tmp_path / "profile.db")
    store.create_all()
    aid = store.get_or_create_application("Sales")
    try:
        with store.engine.begin() as conn:
            for name, field, policy in [
                ("Revenue", "income", "exclude"), ("Cost", "expense", "exclude"),
                ("Strict", "expense", "error"), ("Also cost", "expense", "exclude")
            ]:
                m = ms.Measure(name=name, source="sales", level="group", missing=policy,
                               expression="sum(x)", operands={"x": ms.Binding(target=field)})
                objects.replace(conn, aid, "measure", m.model_dump(mode="json"))
        duplicates = [text for _, issue, text in findings(SimpleNamespace(store=store), aid)
                      if issue == "duplicate"]
        assert len(duplicates) == 1
        assert "Cost" in duplicates[0] and "Also cost" in duplicates[0]
    finally:
        store.engine.dispose()
