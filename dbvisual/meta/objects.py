"""Revision-checked local application objects. Only JSON definitions belong here."""

from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import uuid4

import sqlalchemy as sa

from dbvisual.meta.models import application_objects as table


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, default=str, ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


def items(store, app_id: int, kind: str, *, conn=None) -> dict[str, dict]:
    if conn is None:
        with store.engine.connect() as conn:
            return items(store, app_id, kind, conn=conn)
    query = sa.select(table).where(table.c.app_id == app_id, table.c.kind == kind)
    return {
        r.id: dict(json.loads(r.body), id=r.id, revision=r.revision)
        for r in conn.execute(query)
    }


def replace(conn, app_id: int, kind: str, body: dict, *, remove=False) -> dict:
    """Caller validates all affected objects inside the same transaction."""
    data = dict(body)
    key = data.pop("id", "") or uuid4().hex
    revision = data.pop("revision", 0)
    match = sa.and_(
        table.c.app_id == app_id,
        table.c.id == key,
        table.c.kind == kind,
        table.c.revision == revision,
    )
    if remove:
        result = conn.execute(table.delete().where(match))
    else:
        values = dict(
            body=json.dumps(data, ensure_ascii=False, allow_nan=False),
            revision=revision + 1,
        )
        if revision:
            result = conn.execute(table.update().where(match).values(**values))
        else:
            result = conn.execute(
                table.insert().values(id=key, app_id=app_id, kind=kind, **values)
            )
    if result.rowcount != 1:
        raise ValueError("revision")
    return dict(data, id=key, revision=revision + 1)
