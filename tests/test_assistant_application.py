
import pytest
import sqlalchemy as sa

from dbvisual.app import measures as ms
from dbvisual.app.ai.applications import apply, inspect_join
from dbvisual.app.ai.proposals import Proposal, compile_draft
from dbvisual.meta import objects
from dbvisual.meta.store import MetadataStore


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
