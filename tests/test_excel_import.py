import io
import os
import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa
from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904

from dbvisual.app.excel_import import Mapping, apply, prepare, review, validate_links
from dbvisual.core.excel import inspect_bytes
from dbvisual.core.rowstream import Cancelled, CancelToken


@pytest.mark.parametrize("db", ["sqlite", "duckdb"])
def test_destination_limits_are_checked_before_writes(tmp_path, db):
    from dbvisual.app.excel_import import DestinationConflict
    from dbvisual.core.excel import Cell

    if db == "duckdb":
        pytest.importorskip("duckdb_engine")
    engine = sa.create_engine(db + ":///" + (tmp_path / "limits.db").as_posix())
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE stock (id BIGINT PRIMARY KEY, amount DECIMAL(4,1), "
                "sku VARCHAR(4), required DECIMAL(4,2) NOT NULL DEFAULT 0)"
            )
        w = makefile()
        m = Mapping(
            sheet="Lots",
            region="A2:D5",
            table="stock",
            mode="update",
            columns={"A": "id", "B": "amount"},
            key=["id"],
        )
        with pytest.raises(DestinationConflict, match=r"Lots!B4 → stock.amount"):
            review(engine, w, [m])
        m.columns["B"] = "required"
        with pytest.raises(DestinationConflict, match=r"Lots!B5 .* NOT NULL"):
            review(engine, w, [m])
        if db == "sqlite":  # DuckDB normalizes VARCHAR(n) to unconstrained VARCHAR.
            m.columns = {"A": "id", "C": "sku"}
            with pytest.raises(DestinationConflict, match=r"Lots!C3 → stock.sku"):
                review(engine, w, [m])
        m.columns = {"A": "id", "B": "amount"}
        for n in ("1000.0", "-1000.0", "-0.01"):
            w.sheets["Lots"].cells["B4"] = Cell(Decimal(n), status="value")
            with pytest.raises(DestinationConflict, match="Lots!B4"):
                review(engine, w, [m])
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM stock").scalar() == 0
        w.sheets["Lots"].cells["B4"] = Cell(Decimal("-999.900"), status="value")
        assert apply(engine, w, review(engine, w, [m])) == 3
        with engine.connect() as conn:
            amount = conn.exec_driver_sql(
                "SELECT amount FROM stock WHERE id=2"
            ).scalar()
            assert Decimal(str(amount)) == Decimal("-999.9")
    finally:
        engine.dispose()


def test_explicit_decimals_keep_their_type_when_a_later_file_contains_text():
    from dbvisual.app.excel_import import DestinationConflict
    from dbvisual.core.excel import Cell

    w = makefile()
    m = Mapping(
        sheet="Lots",
        region="A2:D5",
        table="stock",
        errors="null",
        columns={"A": "id", "B": "amount"},
        types={"amount": "decimal"},
    )
    w.sheets["Lots"].cells["B5"] = Cell("bad", status="value")
    plan = prepare(w, m, "sqlite")
    assert plan.issues == ["Lots!B5 · decimal"]
    assert plan.mapping.types["amount"] == "decimal"
    assert [r["amount"] for r in plan.rows] == [Decimal(0), Decimal("10.25"), None]
    w.sheets["Lots"].cells["B5"] = Cell(Decimal("10000000000000001.25"), status="value")
    with pytest.raises(DestinationConflict, match="amount"):
        prepare(w, m, "sqlite")
    assert prepare(w, m, "duckdb").rows[-1]["amount"] == Decimal("10000000000000001.25")


def test_renamed_columns_keep_source_headers_and_detect_changes():
    from dbvisual.app.excel_import import changed_headers

    w = makefile()
    m = Mapping(
        sheet="Lots",
        region="A2:D5",
        table="stock",
        columns={"A": "sku", "B": "n"},
        key=["sku"],
    )
    prior = prepare(w, m, "sqlite").mapping
    saved = Mapping.model_validate_json(prior.model_dump_json())
    assert not changed_headers(w, saved)
    assert prepare(w, saved, "sqlite").rows[0] == {"sku": 1, "n": 0}
    assert saved.headers["A"] == "key"
    w.sheets["Lots"].cells["A2"] = w.cell("Lots!B2")
    with pytest.raises(ValueError, match=r"Lots!A2.*key → value"):
        prepare(w, saved, "sqlite")


def test_join_evidence_uses_converted_keys_and_rejects_stale_parent():
    from dbvisual.app.excel_import import relationships

    w = makefile()
    parent = Mapping(sheet="Lots", region="A2:D5", table="catalog", key=["key"])
    child = Mapping(
        sheet="Lots",
        region="A7:A9",
        table="use",
        references={"ref": ("catalog", "key")},
    )
    (link,) = relationships(w, [child, parent], "sqlite")
    assert (link.distinct, link.matched, link.missing, link.first_error) == (
        3,
        1,
        1,
        "Lots!9",
    )
    child.omit = [9]
    db = sa.create_engine("sqlite://")
    plan = review(db, w, [parent, child])
    assert apply(db, w, plan) == 4
    parent.key = ["code"]
    with pytest.raises(ValueError, match="catalog.key"):
        review(db, w, [parent, child])
    child.types = {"ref": "text"}
    with pytest.raises(ValueError, match="text"):
        review(db, w, [parent, child])
    db.dispose()


def makefile(calendar=1900):
    w = Workbook()
    if calendar == 1904:
        w.epoch = CALENDAR_MAC_1904
    s = w.active
    s.title = "Lots"
    s.merge_cells("A1:D1")
    s["A1"] = "Lots"
    s.append(["key", "value", "code", "ready"])
    s.append([1, 0, "00123", True])
    s.append([2, 10.25, "00124", False])
    s.append([3, None, "00125", False])
    s.append([])
    s.append(["ref", "derived", "value"])
    s.append([1, "=1+1", "#DIV/0!"])
    s.append([7, "", 5])
    hidden = w.create_sheet("Ref")
    hidden.sheet_state = "hidden"
    hidden.append(["id", "name"])
    hidden.append(["1", "Alpha"])
    hidden.append([" 1", "Beta"])
    stream = io.BytesIO()
    w.save(stream)
    return inspect_bytes(stream.getvalue(), ".xlsx")


@pytest.mark.parametrize("calendar", [1900, 1904])
def test_workbook_data_and_checks(calendar):
    w = makefile(calendar)
    assert (
        w.calendar == calendar
        and w.sheets["Ref"].hidden
        and len(list(w.sheets["Lots"].regions())) == 2
    )
    assert w.cell("Lots!B8").status == "uncached"
    assert w.cell("Lots!C8").status == "error"
    assert w.cell("Lots!B5").status == "blank" and w.cell("Lots!B9").status == "empty"
    m = Mapping(
        sheet="Ref", region="A1:B3", table="product", key=["id"], types={"id": "bigint"}
    )
    with pytest.raises(ValueError, match="key"):
        prepare(w, m, "sqlite")
    parent = prepare(w, Mapping(sheet="Lots", region="A2:D5", table="lots"), "sqlite")
    child = prepare(
        w,
        Mapping(
            sheet="Lots",
            region="A7:C9",
            table="entries",
            references={"ref": ("lots", "key")},
        ),
        "sqlite",
    )
    with pytest.raises(ValueError, match="Lots!9"):
        validate_links([parent, child])
    assert child.issues == ["Lots!B8 · uncached", "Lots!C8 · error"]


@pytest.mark.parametrize("db", ["sqlite", "duckdb", "postgres"])
def test_full_mapping(tmp_path, db):
    if db == "postgres":
        url = os.getenv("DBVISUAL_TEST_POSTGRES_URL")
        if not url:
            pytest.skip("DBVISUAL_TEST_POSTGRES_URL")
    else:
        if db == "duckdb":
            pytest.importorskip("duckdb_engine")
        url = db + ":///" + (tmp_path / "work.db").as_posix()
    name = "lots_" + uuid.uuid4().hex[:12]
    engine = sa.create_engine(url)
    w = makefile()
    m = Mapping(sheet="Lots", region="A2:D5", table=name, key=["key"])
    created = False
    try:
        p = review(engine, w, [m])
        with pytest.raises(ValueError, match="revision"):
            apply(engine, makefile(1904), p)
        token = CancelToken()
        with pytest.raises(Cancelled):
            apply(
                engine,
                w,
                p,
                progress=lambda n: token.cancel(),
                cancel=token,
                batch_size=1,
            )
        assert not sa.inspect(engine).has_table(name)

        def fail(n):
            raise RuntimeError("batch")

        with pytest.raises(RuntimeError, match="batch"):
            apply(engine, w, p, progress=fail, batch_size=2)
        assert not sa.inspect(engine).has_table(name)
        assert apply(engine, w, p) == 3
        created = True
        with engine.connect() as c:
            records = c.exec_driver_sql(
                f"SELECT code,value FROM {name} ORDER BY code"
            ).all()
            assert records == [
                ("00123", 0),
                ("00124", Decimal("10.25")),
                ("00125", None),
            ]
        m.mode = "update"
        next_plan = review(engine, w, [m])
        assert next_plan.loads[0].unchanged == 3
        assert apply(engine, w, next_plan) == 3
        with engine.begin() as c:
            c.exec_driver_sql(f"UPDATE {name} SET value=9 WHERE code='00123'")
        with pytest.raises(ValueError, match="revision"):
            apply(engine, w, next_plan)
        changed = review(engine, w, [m])
        assert changed.loads[0].updates == 1
        apply(engine, w, changed)
        assert review(engine, w, [m]).loads[0].unchanged == 3

        from dbvisual.core.excel import Cell

        w.sheets["Lots"].cells["B4"] = Cell(Decimal("109.73"), status="value")
        larger = review(engine, w, [m])
        assert larger.loads[0].updates == 1
        apply(engine, w, larger)
        with engine.connect() as c:
            value = c.exec_driver_sql(
                f"SELECT value FROM {name} WHERE code='00124'"
            ).scalar()
        assert Decimal(str(value)) == Decimal("109.73")
    finally:
        if created:
            with engine.begin() as c:
                c.exec_driver_sql(f"DROP TABLE {name}")
        engine.dispose()
