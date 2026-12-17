import io

import pytest
import sqlalchemy as sa
from openpyxl import Workbook

from dbvisual.app import workbook_conversion as wc
from dbvisual.app.excel_import import Mapping, apply, review
from dbvisual.core.excel import inspect_bytes
from dbvisual.meta import objects
from dbvisual.meta.store import MetadataStore


def test_update_formula_outputs_guards_source_and_target(tmp_path):
    store = MetadataStore(tmp_path / "meta.sqlite")
    store.create_all()
    path = tmp_path / "stock.sqlite"
    engine = sa.create_engine("sqlite:///" + str(path))
    cid = store.create_connection(name="stock", dialect="sqlite", database=str(path))
    aid = store.get_or_create_application("Stock")
    w = Workbook()
    tab = w.active
    tab.title = "Stock"
    tab.append(["item", "qty", "price", "amount"])
    tab.append([1, 4, 12, "=B2*C2"])
    tab.append([2, 1, 14, "=B3*C3"])
    data = io.BytesIO()
    w.save(data)
    book = inspect_bytes(data.getvalue(), ".xlsx")
    m = Mapping(
        sheet="Stock",
        table="stock",
        region="A1:D3",
        key=["item"],
        types={"amount": "bigint"},
        errors="null",
    )
    load = review(engine, book, [m])
    apply(engine, book, load)
    record = {
        "cid": cid,
        "state": "complete",
        "target": load.target,
        "sha256": book.sha256,
        "maps": [p.mapping.model_dump(mode="json") for p in load.loads],
        "rows": [p.numbers for p in load.loads],
    }
    with store.engine.begin() as conn:
        record = objects.replace(conn, aid, "import", record)

    def inspect():
        return wc.review(store, aid, engine, book, record)

    def change(stmt):
        with engine.begin() as conn:
            conn.exec_driver_sql(stmt)

    def results():
        with engine.connect() as conn:
            return (
                conn.exec_driver_sql("SELECT amount FROM stock ORDER BY item")
                .scalars()
                .all()
            )

    initial = inspect()
    assert [v[-1] for v in wc.output_changes(initial)] == [48, 14]
    assert results() == [None, None]
    change("UPDATE stock SET qty=7 WHERE item=1")
    with pytest.raises(ValueError, match="revision"):
        wc.write_outputs(engine, initial)
    stale = inspect()
    change("UPDATE stock SET amount=55 WHERE item=2")
    with pytest.raises(ValueError, match="revision"):
        wc.write_outputs(engine, stale)
    assert results() == [None, 55]
    plan = inspect()
    change(
        "CREATE TRIGGER reject_update BEFORE UPDATE ON stock WHEN OLD.item=2 BEGIN SELECT RAISE(ABORT, 'cancel'); END"
    )
    with pytest.raises(sa.exc.IntegrityError):
        wc.write_outputs(engine, plan)
    assert results() == [None, 55]
    change("DROP TRIGGER reject_update")
    assert wc.write_outputs(engine, plan, excluded=["Stock!D3"]) == 1
    assert results() == [84, 55]
    assert wc.write_outputs(engine, inspect()) == 1
    assert results() == [84, 14]
    assert not wc.output_changes(inspect())
    store.engine.dispose()
    engine.dispose()


def test_duckdb_formula_updates_use_composite_keys_and_exact_decimals(tmp_path):
    from decimal import Decimal

    from dbvisual.app.excel_import import DestinationConflict
    from dbvisual.core.excel import Cell

    pytest.importorskip("duckdb_engine")
    store = MetadataStore(tmp_path / "meta.sqlite")
    store.create_all()
    path = tmp_path / "sample.duckdb"
    engine = sa.create_engine("duckdb:///" + path.as_posix())
    try:
        cid = store.create_connection("Run", "duckdb", database=str(path))
        aid = store.get_or_create_application("Flow")
        w = Workbook()
        tab = w.active
        tab.title = "Lines"
        tab.append(["station", "seq", "pressure", "power"])
        tab.append([1, 1, 1.25, "=C2*2"])
        tab.append([1, 2, 2.25, "=C3*2"])
        f = io.BytesIO()
        w.save(f)
        book = inspect_bytes(f.getvalue(), ".xlsx")
        for r in (2, 3):
            book.sheets["Lines"].cells["D" + str(r)] = Cell(
                Decimal("0.00"), formula=f"=C{r}*2", status="value"
            )
        m = Mapping(sheet="Lines", table="flow", region="A1:D3", key=["station", "seq"])
        load = review(engine, book, [m])
        apply(engine, book, load)
        record = {
            "cid": cid,
            "state": "complete",
            "target": load.target,
            "sha256": book.sha256,
            "maps": [p.mapping.model_dump(mode="json") for p in load.loads],
            "rows": [p.numbers for p in load.loads],
        }
        with store.engine.begin() as conn:
            record = objects.replace(conn, aid, "import", record)

        def plan(**kw):
            return wc.review(store, aid, engine, book, record, **kw)

        def amounts():
            with engine.connect() as conn:
                return (
                    conn.exec_driver_sql("select power from flow order by seq")
                    .scalars()
                    .all()
                )

        before = plan()
        assert wc.write_outputs(engine, before) == 2
        assert amounts() == [Decimal("2.50"), Decimal("4.50")]
        assert not wc.output_changes(plan())
        with pytest.raises(DestinationConflict, match="Lines!D3"):
            wc.write_outputs(
                engine, plan(overrides={"Lines!D2": "=C2*4", "Lines!D3": "=C3/10"})
            )
        assert amounts() == [Decimal("2.50"), Decimal("4.50")]
    finally:
        store.engine.dispose()
        engine.dispose()


def test_numeric_identifiers_are_not_default_totals():
    m = Mapping(
        sheet="Data",
        table="Events",
        region="A1:E3",
        columns={
            "A": "id",
            "B": "station_key",
            "C": "parent_id",
            "D": "amount",
            "E": "site",
        },
        key=["id"],
        references={"site": ("locations", "site")},
    )
    m.types = dict.fromkeys(m.columns.values(), "bigint")
    fields, defaults = wc.numeric_fields({"maps": [m.model_dump()]})
    assert defaults == ["Events.amount"]
    assert len(fields) == 4


@pytest.mark.parametrize("db", ["sqlite", "duckdb"])
def test_conversion(tmp_path, db):
    if db == "duckdb":
        pytest.importorskip("duckdb_engine")
    store = MetadataStore(tmp_path / "data.sqlite")
    store.create_all()
    path = tmp_path / ("new." + db)
    engine = sa.create_engine(db + ":///" + path.as_posix())
    with engine.connect():
        pass
    cid = store.create_connection(name="supplier", dialect=db, database=str(path))
    aid = store.get_or_create_application("Lab")
    w = Workbook()
    tab = w.active
    tab.title = "Purchases"
    tab.append(["batch", "qty", "price"])
    tab.append([1, 4, 12])
    tab.append([2, 0, 9])
    w.create_sheet("Overview")["B2"] = "=Purchases!B2*Purchases!C2"
    blob = io.BytesIO()
    w.save(blob)
    book = inspect_bytes(blob.getvalue(), ".xlsx")
    load = review(
        engine,
        book,
        [Mapping(sheet="Purchases", table="Input", region="A1:C3", key=["batch"])],
    )
    apply(engine, book, load)
    record = {
        "cid": cid,
        "state": "complete",
        "target": load.target,
        "sha256": book.sha256,
        "maps": [p.mapping.model_dump(mode="json") for p in load.loads],
        "rows": [p.numbers for p in load.loads],
    }
    with store.engine.begin() as conn:
        record = objects.replace(conn, aid, "import", record)
    plan = wc.review(store, aid, engine, book, record)
    assert plan.calculation.get("Overview!B2") == 48
    custom = wc.review(
        store, aid, engine, book, record, totals=["Input.price"], axes={"Input": "qty"}
    )
    assert list(custom.measures) == ["Input.price"]
    import json

    chart = json.loads(custom.definitions["Input · Sheet"][1])["analyses"][0]["chart"]
    assert "qty" in chart["x"].values() and chart["series"][0]["aggregate"] == "sum"
    with pytest.raises(ValueError):
        wc.review(store, aid, engine, book, record, totals=["Input.batch"])
    different_units = {
        **record,
        "maps": [dict(record["maps"][0], units={"qty": "pcs", "price": "EUR"})],
    }
    grouped = wc.review(store, aid, engine, book, different_units)
    charts = json.loads(grouped.definitions["Input · Results"][1])["analyses"]
    assert [a["name"] for a in charts] == ["Input · pcs", "Input · EUR"]
    assert all(len(a["chart"]["series"]) == 1 for a in charts)
    result = wc.save(store, aid, plan)
    assert result["totals"] == ["Input.qty", "Input.price"]
    assert len(result["definitions"]) == 4
    assert len(result["measures"]) == 2
    assert result["links"]["Purchases!C2"][:2] == ["Input", "price"]
    with pytest.raises(ValueError):
        wc.save(store, aid, plan)
    key = result["definitions"]["Input · Form"]["id"]
    store.update_definition(key, name="Manual")
    with engine.begin() as conn:
        conn.exec_driver_sql('UPDATE "Input" SET qty=6 WHERE batch=1')
    now = wc.review(store, aid, engine, book, record)
    assert now.conflicts["Input · Form"] == "local"
    assert now.calculation.get("Overview!B2") == 72
    assert now.calculation.revision != result["input_revision"]
    with pytest.raises(ValueError):
        wc.save(store, aid, now, approved=["Input · Form"])
    assert wc.save(store, aid, now)["revision"] == 2
    assert store.get_definition(key)["name"] == "Manual"
    assert len(store.list_definitions(aid)) == 4
    store.engine.dispose()
    engine.dispose()
