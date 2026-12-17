import pytest
import sqlalchemy as sa

from dbvisual.app import reconcile as rc
from dbvisual.core.comparison import compare


def test_select_snapshot_block(tmp_path):
    import json

    from dbvisual.app.components.reconciliation import read_source
    from dbvisual.core.rowstream import CancelToken

    path = tmp_path / "view.json"
    blocks = [
        dict(columns=["n"], rows=[{"n": n}], filters={}, partial=n == 2) for n in (1, 2)
    ]
    path.write_text(json.dumps({"blocks": blocks}))
    old = read_source(None, ["snapshot", str(path)], CancelToken())
    assert old.rows == [{"n": 1}]
    config = ["snapshot", {"path": str(path), "block": 2}]
    source = read_source(None, config, CancelToken())
    assert source.rows == [{"n": 2}] and source.partial
    config[1]["block"] = 0
    with pytest.raises(ValueError):
        read_source(None, config, CancelToken())


def test_sqlite_duckdb(tmp_path):
    a = sa.create_engine("sqlite:///" + str(tmp_path / "a.sqlite"))
    b = sa.create_engine("duckdb:///" + str(tmp_path / "b.duckdb"))
    tables = []
    for engine, rows in (
        (a, [(1, 1, "Lamp", 100), (1, 2, "Lamp", 0), (1, 3, None, -100)]),
        (b, [(1, 4, None, 0), (1, 3, None, -101), (1, 1, "Lamp", 101.01)]),
    ):
        t = sa.Table(
            "inventory",
            sa.MetaData(),
            sa.Column("sku", sa.Integer, primary_key=True, autoincrement=False),
            sa.Column("batch", sa.Integer, primary_key=True, autoincrement=False),
            sa.Column("caption", sa.String),
            sa.Column("price", sa.Numeric(12, 2)),
        )
        t.create(engine)
        with engine.begin() as conn:
            conn.execute(t.insert(), [dict(zip(t.c.keys(), r)) for r in rows])
        tables.append(t)
    rules = [
        rc.Rule(left=k, right=k, key=i < 2, relative=0.01 if i == 3 else 0)
        for i, k in enumerate(t.c.keys())
    ]

    def fresh():
        return rc.reconcile(
            rc.read(a, tables[0]), rc.read(b, tables[1], writable=True), rules
        )

    proof = fresh()
    assert proof.counts == {"left": 1, "right": 1, "changed": 1, "within": 1}
    sel = [0, 1, 3]
    assert [op.kind for op in rc.operations(proof, sel)] == [
        "update",
        "insert",
        "delete",
    ]
    with pytest.raises(ValueError, match="delete"):
        rc.apply(proof, sel, fresh)

    def stop(_):
        raise RuntimeError("cancel")

    with pytest.raises(RuntimeError, match="cancel"):
        rc.apply(proof, sel, fresh, delete=True, before_commit=stop)
    assert proof.revision == fresh().revision
    with b.begin() as conn:
        conn.execute(t.update().where(t.c.batch == 1).values(price=160))
    with pytest.raises(ValueError, match="revision"):
        rc.apply(proof, sel, fresh, delete=True)
    rc.apply(fresh(), sel, fresh, delete=True)
    assert fresh().counts == {"same": 2, "within": 1}
    a.dispose()
    b.dispose()


def test_partial_multiplicity_and_null_keys():
    def src(ids):
        return rc.Source("snapshot", {"id": {}}, [], [{"id": v} for v in ids])

    a, b = src([1, 1, None, 3]), src([1, None])
    r = rc.Rule(left="id", right="id")
    assert rc.reconcile(a, b, [r]).counts == {"multiplicity": 2, "same": 1}
    r.key = True
    b.partial = True
    result = rc.reconcile(a, b, [r])
    assert result.counts == {"duplicate": 1, "null": 1, "partial": 1}
    with pytest.raises(ValueError):
        rc.operations(result, [0])
    assert compare(100, 101, 0, 0.01).status == "match"
    assert compare(100, 101.01, 0, 0.01).status == "different"
    assert compare(-100, -101, 0, 0.01).status == "match"
    assert compare(0, 0.01, 0, 0.01).status == "different"
