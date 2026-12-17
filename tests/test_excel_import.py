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


def test_signed_integer_limits_account_for_asymmetric_range():
    from dbvisual.app.excel_import import convert, suggest

    minimum = -(2**63)
    assert convert(str(minimum), "bigint") == minimum
    assert suggest([minimum, 2**63 - 1], "sqlite")[0] == "bigint"
    for value in [minimum - 1, 2**63]:
        with pytest.raises(ValueError):
            convert(str(value), "bigint")


def test_repeated_delivery_does_not_fire_update_triggers(tmp_path):
    engine = sa.create_engine("sqlite:///" + (tmp_path / "import.db").as_posix())
    try:
        book = makefile()
        mapping = Mapping(sheet="Lots", region="A2:D5", table="stock",
                          columns={"A": "id", "B": "amount"}, key=["id"])
        apply(engine, book, review(engine, book, [mapping]))
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE changes(id INTEGER)")
            conn.exec_driver_sql("CREATE TRIGGER updated AFTER UPDATE ON stock "
                                 "BEGIN INSERT INTO changes VALUES (NEW.id); END")
        mapping.mode = "update"
        preview = review(engine, book, [mapping])
        assert preview.loads[0].unchanged == 3
        assert apply(engine, book, preview) == 3
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM changes").scalar() == 0
    finally:
        engine.dispose()


def test_biff8_cross_sheet_relative_ranges():
    from types import SimpleNamespace
    from dbvisual.core.excel import _xls_formula

    book = SimpleNamespace(
        biff_version=80, _externsheet_info=[(0, 0, 0)],
        _supbook_locals_inx=0, _supbook_addins_inx=-1,
        _all_sheets_map=[0], nsheets=1, sheet_names=lambda: ["Production"],
    )
    for row, tokens, expected in (
        (0, "3b00000200030003c003c019100000", "SUM(Production!D3:D4)"),
        (14, "170400426574613b00000200030006c007c01e02001d0042046600",
         'VLOOKUP("Beta",Production!G3:H4,2.0,FALSE)'),
    ):
        data = bytes.fromhex(tokens)
        assert _xls_formula(book, data, len(data), row, 0) == expected


def test_macro_parts_are_omitted_but_hidden_worksheet_formulas_recalculate():
    import zipfile
    from dbvisual.app.workbook_formulas import Blocked, Calculation

    w = Workbook()
    w.active.title = "Job's rates"
    w.active["A1"] = 4
    w.active["B1"] = "=ROUND(Results!A1,2)"
    calc = w.create_sheet("Hidden costs")
    calc.sheet_state = "veryHidden"
    calc["C1"] = "='Job''s rates'!$A1*12.25"
    calc["C2"] = 26.6
    result = w.create_sheet("Results")
    result["A1"] = "=SUM('Hidden costs'!$C$1:$C$2)"
    result["B1"] = "=Legacy!A1"
    result["C1"] = "=UnknownCost(A1)"
    result["D1"] = "=IFERROR(C1,0)"
    w.create_sheet("Legacy")["A1"] = 99
    source = io.BytesIO()
    w.save(source)
    raw = io.BytesIO()
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(raw, "w") as dst:
        for path in src.namelist():
            data = src.read(path)
            if path == "xl/_rels/workbook.xml.rels":
                data = data.replace(b"worksheets/sheet4.xml", b"macrosheets/sheet4.xml")
            dst.writestr(path.replace("worksheets/sheet4.xml", "macrosheets/sheet4.xml"), data)
        dst.writestr("xl/vbaProject.bin", b"inert placeholder")
    b = inspect_bytes(raw.getvalue(), ".xlsm")
    assert list(b.sheets) == ["Job's rates", "Hidden costs", "Results"]
    assert b.sheets["Hidden costs"].hidden
    assert b.macros and "xl/vbaProject.bin" in b.warnings
    assert any("Legacy" in warning for warning in b.warnings)
    for units, total in ((4, "75.60"), (8, "124.60")):
        conversion = Calculation(b, {"Job's rates!A1": units})
        assert conversion.get("Job's rates!B1") == Decimal(total)
        assert conversion.dependencies["Results!A1"] == {"Hidden costs!C1", "Hidden costs!C2"}
        for address in ("B1", "C1", "D1"):
            assert isinstance(conversion.get("Results!" + address), Blocked)


def test_xls_macro_sheet_detection_distinguishes_charts_and_text():
    import struct
    from dbvisual.core.excel import _xls_sheet_warnings

    def boundsheet(kind, name):
        payload = struct.pack("<IBBBB", 0, 0, kind, len(name), 0) + name.encode("ascii")
        return struct.pack("<HH", 0x85, len(payload)) + payload

    records = boundsheet(0, "VBA") + boundsheet(2, "Chart") + boundsheet(1, "Commands")
    assert list(_xls_sheet_warnings(records + bytes.fromhex("0a000000"), 0, 80)) == ["XLM · Commands"]


def test_approval_revoked_during_import_rolls_back(tmp_path):
    book = makefile()
    engine = sa.create_engine("sqlite:///" + str(tmp_path / "approval.db"),
                              pool_size=1, max_overflow=0, pool_timeout=0.1)
    mapping = Mapping(sheet="Lots", region="A2:D5", table="parts", key=["key"])

    def revoke():
        raise PermissionError("paused")

    try:
        apply(engine, book, review(engine, book, [mapping]))
        mapping.mode = "update"
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE parts SET value=9 WHERE code='00123'")
        plan = review(engine, book, [mapping])
        with pytest.raises(PermissionError, match="paused"):
            apply(engine, book, plan, before_commit=revoke)
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT value FROM parts WHERE code='00123'").scalar() == 9
    finally:
        engine.dispose()


@pytest.mark.parametrize("dialect", ["sqlite", "duckdb"])
def test_composite_links_validate_tuples_before_ddl_and_order_parent_first(dialect, tmp_path):
    if dialect == "duckdb":
        pytest.importorskip("duckdb_engine")
    w = Workbook()
    w.active.title = "Stock"
    for row in (["site", "code"], ["A", 1], ["B", 2], ["A", 3]):
        w.active.append(row)
    child = w.create_sheet("Moves")
    child.append(["piece", "plant"])
    child.append([2, "A"])
    source = io.BytesIO()
    w.save(source)
    book = inspect_bytes(source.getvalue(), ".xlsx")
    parent = Mapping(sheet="Stock", table="stock", region="A1:B4", key=["site", "code"])
    moves = Mapping(sheet="Moves", table="moves", region="A1:B2",
                    references={"piece": ("stock", "code"), "plant": ("stock", "site")})
    engine = sa.create_engine(dialect + ":///" + (tmp_path / "records.db").as_posix())
    try:
        # A and 2 exist individually but (A, 2) is not a valid stock key.
        with pytest.raises(ValueError, match="Moves!2"):
            review(engine, book, [moves, parent])
        assert not sa.inspect(engine).has_table("moves")
        from dbvisual.core.excel import Cell
        book.sheets["Moves"].cells["B2"] = Cell("B", status="value")
        plan = review(engine, book, [moves, parent])
        assert plan.loads[0].ddl.count("FOREIGN KEY") == 1
        assert apply(engine, book, plan) == 4
        with engine.connect() as conn:
            assert conn.exec_driver_sql("select * from moves").all() == [(2, "B")]
            if dialect == "sqlite":
                keys = conn.exec_driver_sql("pragma foreign_key_list(moves)").all()
                assert [(r[0], r[3], r[4]) for r in keys] == [(0, "plant", "site"), (0, "piece", "code")]
    finally:
        engine.dispose()


def test_detect_trigger_effect_on_an_earlier_import_batch(tmp_path):
    from dbvisual.app.excel_import import DestinationConflict

    book = makefile()
    engine = sa.create_engine("sqlite:///" + str(tmp_path / "trigger.db"))
    m = Mapping(sheet="Lots", region="A2:D5", table="parts", key=["key"])
    try:
        apply(engine, book, review(engine, book, [m]))
        m.mode = "update"
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE parts SET value=9 WHERE code='00124'")
            conn.exec_driver_sql("CREATE TRIGGER adjust AFTER UPDATE ON parts "
                                 "BEGIN UPDATE parts SET value=17 WHERE code='00123'; END")
        with pytest.raises(DestinationConflict):
            apply(engine, book, review(engine, book, [m]), batch_size=1)
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT value FROM parts ORDER BY code").scalars().all() == [0, 9, None]
    finally:
        engine.dispose()
