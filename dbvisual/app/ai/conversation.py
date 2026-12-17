"""Session-only conversation. A reviewed attachment is never a history item."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import sqlalchemy as sa

from dbvisual.app.ai.proposals import Proposal
from dbvisual.app.fingerprints import dumps as dumps
from dbvisual.app.fingerprints import fingerprint as fingerprint
from dbvisual.i18n import t

SENSITIVE = re.compile(
    r"password|passwd|secret|token|credential|api.?key|private.?key|attachment|binary|blob|allegato|contrase.a|kennwort|senha",
    re.I,
)


@dataclass
class Thread:
    draft: str = ""
    turns: list[dict[str, str]] = field(default_factory=list)
    proposals: list[Proposal] = field(default_factory=list)
    checkpoints: list[tuple[int, bool]] = field(default_factory=list)
    scope: dict = field(default_factory=dict)
    source: str = ""
    task: str = "report"
    private: bool = False
    mapping: tuple | None = None

    @property
    def plan(self):
        return self.proposals[-1] if self.proposals else None

    def request(self, rows=None, code=None, schema=None):
        data = {
            "request": self.draft,
            "schema": self.scope if schema is None else schema,
            "task": self.task,
            "history": self.turns[-8:],
        }
        if self.plan and not self.private:
            data["proposal"] = self.plan.model_dump(exclude_defaults=True)
        if rows is not None:
            data["selected_rows"] = rows
        if code:
            data["selection"] = code
        return dumps(data)

    def receive(self, plan: Proposal, private=False):
        if plan.kind != "explain":
            self.push(plan, private)
        if not private:
            turn = {"request": self.draft}
            if plan.text:
                turn["reply"] = plan.text
            self.turns.append(turn)
        self.draft = ""

    def push(self, plan: Proposal, private: bool):
        self.checkpoints.append((len(self.turns), self.private))
        self.proposals.append(plan)
        self.private = self.private or private

    def undo(self):
        if self.checkpoints:
            length, self.private = self.checkpoints.pop()
            self.proposals.pop()
            del self.turns[length:]

    def reset(self):
        self.turns.clear()
        self.proposals.clear()
        self.checkpoints.clear()
        self.private = False

    def narrow(self, scope, mapping=None):
        if scope != self.scope or mapping!=self.mapping:
            self.scope = scope
            self.reset()
            self.mapping=mapping


def authorized_rows(tab, scope, engine, metadata):
    """Only original selected rows of a single base table, verified again under RLS."""
    from dbvisual.app.identity import get_identity

    context = getattr(tab, "assistant_grid", None)
    error = ValueError(str(t("workspace.ai_limit")))
    if not context:
        raise error
    grid, model, identity = context
    if (
        get_identity() != identity
        or model.connection_id != tab.cid
        or model.spec.related
    ):
        raise error
    table = metadata.tables[model.spec.main_table]
    fields = scope.get(table.key, [])
    aliases = {
        c.name: c.alias or c.name for c in model.spec.columns if c.table == table.key
    }
    keys = [c.name for c in table.primary_key]
    selected = grid.selected_originals()
    if (
        not 1 <= len(selected) <= 20
        or not keys
        or not fields
        or set(keys) - aliases.keys()
    ):
        raise error
    for name in fields:
        if (
            name not in aliases
            or aliases[name] in model.attachment_fields
            or SENSITIVE.search(name)
            or SENSITIVE.search(aliases[name])
            or isinstance(table.c[name].type, sa.LargeBinary)
        ):
            raise error
    rows = []
    with engine.connect() as conn:
        for record in selected:
            conditions = [table.c[k] == record[aliases[k]] for k in keys]
            actual = (
                conn.execute(
                    sa.select(*(table.c[n] for n in fields)).where(*conditions)
                )
                .mappings()
                .one_or_none()
            )
            if actual is None or any(
                actual[n] != record.get(aliases[n]) for n in fields
            ):
                raise error
            if any(
                isinstance(v, (bytes, dict, list, bytearray)) for v in actual.values()
            ):
                raise error
            rows.append(dict(actual))
    if len(dumps(rows).encode()) > 8192:
        raise error
    return rows


def import_choices(store,cid,meta):
    """Offer only explicitly imported visible tables in the current connection."""
    from dbvisual.meta import objects
    for app in store.list_applications():
        for key,record in objects.items(store,app["id"],"import").items():
            if record.get("state")!="complete" or record.get("cid")!=cid:
                continue
            fields={}
            for m in record.get("maps",[]):
                name=m["table"]
                if name not in record.get("visible_tables",[]) or name not in meta.tables or SENSITIVE.search(name):
                    continue
                names=[n for n in m["columns"].values() if n in meta.tables[name].c and not SENSITIVE.search(n)]
                if names:
                    fields[name]=names
            if fields:
                yield (app["id"],key,record["revision"]), app["name"]+" · "+", ".join(fields)+" · "+record["sha256"][:8], fields


def authorized_schema(session,store,cid,meta):
    schema=describe_schema(meta,session.scope)
    if not session.mapping or session.task!="application":
        return schema
    from dbvisual.meta import objects

    aid,key,rev=session.mapping
    record=objects.items(store,aid,"import").get(key)
    if not record or record["cid"]!=cid or record["revision"]!=rev or record["state"]!="complete":
        raise ValueError("revision")
    allowed=next((x for k,_,x in import_choices(store,cid,meta) if k==session.mapping),{})
    if not session.scope or any(not set(names)<=set(allowed.get(table,())) for table,names in session.scope.items()):
        raise ValueError("scope")
    for m in record["maps"]:
        name=m["table"]
        if name not in schema:
            continue
        selected=session.scope[name]
        schema[name]["workbook"]={
            "columns":[n for n in m["columns"].values() if n in selected],
            "key":m["key"] if set(m["key"])<=set(selected) else [],
            "references":[[n,parent,pk] for n,(parent,pk) in m.get("references",{}).items() if n in selected and pk in session.scope.get(parent,())],
        }
    return schema


def describe_schema(meta, scope):
    """Only selected identifiers, type names, key constraints and complete joins."""
    result = {}
    for key, names in scope.items():
        table = meta.tables[key]
        columns = {}
        for name in names:
            column = table.c[name]
            entry = {
                "type": str(column.type),
                "nullable": bool(column.nullable),
                "primary": bool(column.primary_key),
            }
            # Never include defaults, samples, comments or the contents of a value list.
            if isinstance(column.type, sa.Enum):
                entry["type"] = "ENUM"
            columns[name] = entry
        joins = []
        for constraint in table.foreign_key_constraints:
            links = []
            for fk in constraint.elements:
                try:
                    remote = fk.column
                except sa.exc.NoReferenceError:
                    break
                if fk.parent.name not in columns or remote.name not in scope.get(
                    remote.table.key, []
                ):
                    break
                links.append([fk.parent.name, remote.table.key, remote.name])
            else:
                joins.append(links)
        result[key] = {"columns": columns, "relationships": sorted(joins)}
    return result


def schema_signature(meta, scope):
    return fingerprint(describe_schema(meta, scope))
