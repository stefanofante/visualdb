import sqlalchemy as sa

from dbvisual.app.form_service import FormSpec, FieldConfig, FormElement
from dbvisual.app.layout_generation import (
    LayoutHistory,
    arrange,
    changes,
    generate_layout,
)
from dbvisual.core.queryspec import QuerySpec


def fixture():
    meta = sa.MetaData()
    sa.Table(
        "areas",
        meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String),
    )
    t = sa.Table(
        "sales",
        meta,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("active", sa.Boolean, nullable=False),
        sa.Column("day", sa.Date),
        sa.Column("price", sa.Numeric),
        sa.Column("notes", sa.String(200)),
        sa.Column("area_id", sa.ForeignKey("areas.id")),
        sa.Column("net", sa.Integer, sa.Computed("price * 2")),
    )
    m = FormSpec(
        connection_id=1,
        spec=QuerySpec(
            main_table=t.name, columns=[dict(table=t.name, name=c.name) for c in t.c]
        ),
        fields=[
            FieldConfig(
                field="price", default=20, rule={"min": 0}, width=5, label="Price EUR"
            )
        ],
    )
    return m, meta


def test_offline_regeneration_preserves_constraints_and_draft():
    m, meta = fixture()
    old = m.to_json()
    proposal = generate_layout(m, meta)
    assert m.to_json() == old and changes(m, proposal)
    fields = {f.field: f for f in proposal.fields}
    assert fields["id"].read_only and fields["net"].read_only
    assert fields["active"].input == "checkbox" and fields["active"].rule.required
    assert fields["day"].input == "date" and fields["price"].input == "number"
    assert fields["notes"].input == "multiline" and fields["notes"].rule.max_len == 200
    assert (
        fields["price"].default == 20
        and fields["price"].width == 5
        and fields["price"].rule.min == 0
    )
    lookup = fields["area_id"].available
    assert (lookup.value_col, lookup.label_col) == ("id", "name")
    saved = FormSpec.from_json(proposal.to_json())
    assert generate_layout(saved, meta) == saved
    selected = generate_layout(saved, meta, ["price"])
    assert [b.field for b in selected.layout if b.kind == "field"] == ["price"]
    assert fields["price"].label == "Price EUR"


def test_reorder_sections_and_branching_history():
    model, meta = fixture()
    draft = generate_layout(model, meta)
    stable = draft.to_json()
    h = LayoutHistory()
    h.record(draft, draft.layout[0].id)
    arrange(draft, draft.layout[0].id, "next")
    assert draft.layout[0].label == "Areas"
    h.record(draft, draft.layout[0].id)
    assert h.step(-1)[0].to_json() == stable
    assert h.step(1)[0].layout[0].label == "Areas"
    copy, selection = h.step(-1)
    arrange(copy, "field:price", "size")
    arrange(copy, "field:price", "space")
    copy.layout[0].label = "Changed"
    h.record(copy, selection)
    assert h.step(1)[0].layout[0].label == "Changed"
    assert h.step(-1)[0].to_json() == stable


def test_result_form_preserves_authored_blocks_and_ids():
    m, meta = fixture()
    m.mode = "results"
    m.layout = [
        FormElement(
            id="old", kind="chart", analysis_id="existing", source_definition_id=22
        )
    ]
    generated = generate_layout(m, meta, ["price"])
    assert generate_layout(generated, meta, ["price"]) == generated
    assert generated.layout[0] == m.layout[0]
    assert generated.layout[2].aggregation == "sum"
    assert generated.layout[-1].kind == "table"
    assert {e.id for e in generate_layout(generated, meta, ["price"]).layout} == {
        e.id for e in generated.layout
    }


def test_composite_lookup_respects_pairs_aliases_and_protected_fields():
    from dbvisual.app.layout_generation import tuple_lookups, tuple_options

    engine = sa.create_engine("sqlite://")
    meta = sa.MetaData()
    products = sa.Table("products", meta, sa.Column("area", sa.String, primary_key=True),
                        sa.Column("id", sa.Integer, primary_key=True), sa.Column("name", sa.String))
    sales = sa.Table("sales", meta, sa.Column("id", sa.Integer, primary_key=True),
                     sa.Column("area", sa.String), sa.Column("product", sa.Integer),
                     sa.ForeignKeyConstraint(["area", "product"], ["products.area", "products.id"]))
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(products.insert(), [dict(area="S", id=2, name="LED"), dict(area="N", id=2, name="LED")])
    spec = QuerySpec(main_table="sales", columns=[
        dict(table="sales", name="area", alias="region"), dict(table="sales", name="product")])
    model = generate_layout(FormSpec(connection_id=1, spec=spec), meta)
    model = FormSpec.from_json(model.to_json())
    assert model.fields[0].composite_lookup
    [(fields, columns)] = tuple_lookups(model, sales, {"region", "product"})
    assert fields == ("region", "product")
    options = tuple_options(engine, columns)
    assert [key for key, _ in options] == [("N", 2), ("S", 2)]
    assert len({text for _, text in options}) == 2
    assert not tuple_options(engine, columns, limit=1)
    assert not list(tuple_lookups(model, sales, {"region"}))
    model.fields[1].read_only = True
    assert not list(tuple_lookups(model, sales, set(fields)))
    engine.dispose()
