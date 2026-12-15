"""Offline layout suggestions and reversible edits to an ordinary FormSpec."""

from __future__ import annotations

from dataclasses import dataclass

import sqlalchemy as sa

from dbvisual.app.form_layout_service import (
    effective_layout,
    move_element,
    synchronize_fields,
)
from dbvisual.app.form_service import (
    AvailableValues,
    FieldConfig,
    FormElement,
    FormSpec,
)
from dbvisual.core.introspect import resolve_table


def _control(column):
    kind = column.type
    for sql, control, width in (
        (sa.Boolean, "checkbox", 3),
        (sa.DateTime, "datetime", 6),
        (sa.Date, "date", 4),
        (sa.Time, "time", 4),
        ((sa.Integer, sa.Numeric), "number", 4),
        (sa.Text, "multiline", 12),
    ):
        if isinstance(kind, sql):
            return control, width
    if isinstance(kind, sa.String):
        if (kind.length or 0) > 160:
            return "multiline", 12
        return "text", 4 if (kind.length or 100) <= 35 else 6
    return "text", 6


def _lookup(column):
    if len(column.foreign_keys) != 1:
        return None
    fk = next(iter(column.foreign_keys))
    if len(fk.constraint.elements) != 1:
        return None
    try:
        target = fk.column
    except sa.exc.NoReferenceError:
        return None
    preferred = ("name", "label", "title", "description", "nome", "descrizione")
    labels = {
        c.name.casefold(): c.name
        for c in target.table.c
        if isinstance(c.type, sa.String)
    }
    label = next((labels[key] for key in preferred if key in labels), target.name)
    return AvailableValues(
        source="table", table=target.table.key, value_col=target.name, label_col=label
    )


def tuple_lookups(model, main, allowed):
    """Match complete, unambiguous composite references, including column aliases."""
    names = {c.name: c.alias or c.name for c in model.spec.columns if c.table == model.spec.main_table}
    configs = {c.field: c for c in model.fields}
    guarded = {rule.target for rule in model.form_rules}
    for fk in sorted(main.foreign_key_constraints, key=lambda fk: tuple(fk.column_keys)):
        if len(fk.elements) < 2:
            continue
        local = [item.parent for item in fk.elements]
        fields = tuple(names.get(column.name) for column in local)
        if any(name not in allowed or name in guarded or name not in configs for name in fields):
            continue
        if any(len(c.foreign_keys) != 1 for c in local) or len(set(fields)) != len(fields):
            continue
        if any(configs[f].read_only or configs[f].available.source != "none"
               or configs[f].input not in ("text", "number", "multiline") for f in fields):
            continue
        try:
            target = tuple(item.column for item in fk.elements)
        except sa.exc.NoReferenceError:
            continue
        if all(isinstance(c.type, (sa.Integer, sa.String)) for c in [*local, *target]):
            yield fields, target


def tuple_options(engine, columns, limit=500):
    """Offer only complete key tuples. Large lookups retain manual input."""
    table = columns[0].table
    titles = {c.name.casefold(): c for c in table.c if isinstance(c.type, sa.String)}
    label = next((titles[k] for k in ("name", "title", "description", "nome", "descrizione")
                  if k in titles), None)
    select = sa.select(*columns, *([label] if label is not None else []))
    select = select.where(*(c.is_not(None) for c in columns)).order_by(*columns).limit(limit + 1)
    with engine.connect() as conn:
        rows = conn.execute(select).all()
    if len(rows) > limit:
        return []
    result = []
    for row in rows:
        key = tuple(row[:len(columns)])
        if any(isinstance(v, int) and abs(v) > 2**53 - 1 for v in key):
            return []
        caption = f"{row[-1]} · " if label is not None and row[-1] is not None else ""
        result.append((key, caption + " / ".join(map(str, key))))
    return result


def _title(name):
    name = name.replace("_", " ").strip()
    return name[:1].upper() + name[1:]


def generate_layout(model: FormSpec, metadata, selected=None) -> FormSpec:
    draft = model.model_copy(deep=True)
    layout = effective_layout(draft)
    configs = {f.field: f for f in draft.fields}
    elements = {e.field: e for e in layout if e.kind == "field"}
    existing = {e.id: e for e in layout}
    groups = {}
    main = resolve_table(metadata, draft.spec.main_table)
    for spec in draft.spec.columns:
        name = spec.alias or spec.name
        if selected is not None and name not in selected:
            continue
        table = resolve_table(metadata, spec.table)
        column = table.c[spec.name]
        control, width = _control(column)
        if draft.mode == "results":
            identifier = "generated:summary:" + name
            block = existing.get(identifier)
            if not block:
                block = FormElement(
                    id=identifier,
                    kind="summary",
                    field=name,
                    label=_title(name),
                    width=4,
                    aggregation="sum"
                    if control == "number"
                    and not column.primary_key
                    and not column.foreign_keys
                    else "count",
                )
            groups.setdefault(spec.table, []).append(block)
            continue
        config = configs.get(name)
        if config is None:
            config = FieldConfig(field=name)
            draft.fields.append(config)
        protected = (
            table is not main
            or not len(main.primary_key)
            or table.info.get("read_only")
            or column.computed is not None
            or column.identity is not None
            or column is table.autoincrement_column
            or column.info.get("read_only")
            or isinstance(column.type, (sa.LargeBinary, sa.types.NullType))
        )
        config.read_only = bool(config.read_only or protected)
        if not config.label:
            config.label = _title(name)
        if config.input == "auto":
            lookup = _lookup(column)
            if lookup and config.available.source == "none":
                config.available = lookup
            config.input = "dropdown" if config.available.source != "none" else control
        if (
            not config.read_only
            and not column.nullable
            and column.server_default is None
            and column.default is None
        ):
            config.rule.required = True
        if (
            isinstance(column.type, sa.String)
            and column.type.length
            and config.rule.max_len is None
        ):
            config.rule.max_len = column.type.length
        block = elements.get(name) or FormElement(
            id="field:" + name, kind="field", field=name
        )
        block.label = block.label or config.label
        if config.layout_row is None and config.width == 12 and block.width == 12:
            block.width = width
        elif name not in elements:
            block.width = config.width if config.width != 12 else width
        section = (
            config.available.table if config.available.source == "table" else spec.table
        )
        groups.setdefault(section or spec.table, []).append(block)

    # Keep authored sections and non-field blocks, including all their filter bindings.
    retained = [
        e
        for e in layout
        if e.kind != "field"
        and e.id != "generated:detail"
        and not e.id.startswith(("generated:section:", "generated:summary:"))
    ]
    order = [e.id for e in layout]
    last = max((e.row for e in retained), default=-1)
    result = list(retained)
    for title, blocks in sorted(
        groups.items(),
        key=lambda pair: (
            order.index("generated:section:" + pair[0])
            if "generated:section:" + pair[0] in order
            else len(order)
        ),
    ):
        identifier = "generated:section:" + title
        section = existing.get(identifier) or FormElement(
            id=identifier, kind="section", label=_title(title)
        )
        section.row = last + 1
        result.append(section)
        row, col = section.row + 1, 0
        for block in blocks:
            if col + block.width > 12:
                row, col = row + 1, 0
            block.row, block.column = row, col
            result.append(block)
            col += block.width
        last = row
    if model.mode == "results" and not any(e.kind == "table" for e in result):
        detail = existing.get("generated:detail") or FormElement(
            id="generated:detail", kind="table", label=_title(main.name)
        )
        detail.row = last + 1
        result.append(detail)
    draft.layout = result
    if draft.mode == "record":
        shown = {e.field for e in result if e.kind == "field"}
        active = {fields[0] for fields, _ in tuple_lookups(draft, main, shown)}
        for config in draft.fields:
            config.composite_lookup = config.field in active
    return synchronize_fields(draft)


def changes(before, after):
    """Report changed controls and positions, including fields removed from the canvas."""

    def describe(model):
        configs = {f.field: f for f in model.fields}
        for e in effective_layout(model):
            f = configs.get(e.field) if e.kind == "field" else None
            yield (
                e.id,
                (
                    e.label or e.field or e.kind,
                    e.row + 1,
                    e.column + 1,
                    e.width,
                    f.input if f else e.kind,
                    f.read_only if f else False,
                    f.rule.required if f else False,
                    (f.field + " (FK)" if f and f.composite_lookup
                     else f.available.label_col if f else ""),
                ),
            )

    left, right = dict(describe(before)), dict(describe(after))
    return [
        (left.get(i), right.get(i))
        for i in dict.fromkeys([*left, *right])
        if left.get(i) != right.get(i)
    ]


def arrange(model, selected, action):
    e = next(b for b in model.layout if b.id == selected)
    if action in ("previous", "next"):
        groups = [[]]
        for block in sorted(model.layout, key=lambda b: (b.row, b.column)):
            if block.kind == "section":
                groups.append([])
            groups[-1].append(block)
        i = next(i for i, group in enumerate(groups) if e in group)
        j = i + (1 if action == "next" else -1)
        if min(i, j) < 1 or j >= len(groups):
            return
        groups[i], groups[j] = groups[j], groups[i]
        row = 0
        for group in groups:
            if group:
                offset = row - group[0].row
                for item in group:
                    item.row += offset
                row = group[-1].row + 1
        model.layout = [item for group in groups for item in group]
    elif action in ("size", "space"):
        line = sorted(
            (b for b in model.layout if b.row == e.row), key=lambda b: b.column
        )
        size = 12 // len(line)
        if action == "size":
            for item in line:
                item.width = size
        free = 12 - sum(item.width for item in line)
        col = 0
        for i, item in enumerate(line):
            item.column = col + round(i * free / max(1, len(line) - 1))
            col += item.width
    else:
        move_element(
            model,
            selected,
            row=e.row,
            column={"left": 0, "center": (12 - e.width) // 2, "right": 12 - e.width}[
                action
            ],
        )


@dataclass
class LayoutHistory:
    limit: int = 50

    def __post_init__(self):
        self.items = []
        self.position = -1

    def record(self, model, selected):
        if self.items and self.items[self.position][0] == model:
            self.items[self.position] = self.items[self.position][0], selected
            return
        del self.items[self.position + 1 :]
        self.items.append((model.model_copy(deep=True), selected))
        self.items = self.items[-self.limit :]
        self.position = len(self.items) - 1

    def step(self, offset):
        self.position = max(0, min(len(self.items) - 1, self.position + offset))
        model, selected = self.items[self.position]
        return model.model_copy(deep=True), selected
