import json
from types import SimpleNamespace
import pytest
import sqlalchemy as sa
from dbvisual.app.ai.conversation import Thread, authorized_rows
from dbvisual.app.ai.proposals import Proposal
from dbvisual.app.identity import get_identity
from dbvisual.app.sheet_service import SheetSpec
from dbvisual.core.queryspec import QuerySpec
from tests.test_assistant_proposals import observations  # noqa: F401


def test_single_use_and_no_replay():
    chat = Thread(draft="summarize", scope={"items": ["value"]})
    assert "private" not in chat.request()
    assert "private" in chat.request([{"value": "private"}])
    chat.receive(Proposal(kind="explain", text="private"), private=True)
    chat.receive(Proposal(kind="sheet", table="items", name="private"), private=True)
    chat.draft = "continue"
    assert "private" not in chat.request()
    assert json.loads(chat.request())["history"] == []
    assert "selected_rows" not in chat.request()
    chat.narrow({"items": ["id"]})
    assert not chat.plan


def test_clarification_survives_followup_and_undo_without_private_replay():
    thread = Thread(draft="Compare readings", scope={"samples": ["reading"]})
    thread.receive(Proposal(kind="explain", text="Which reference?"))
    thread.draft = "Use 5"
    previous = json.loads(thread.request())["history"]
    assert previous == [{"request": "Compare readings", "reply": "Which reference?"}]
    report = Proposal(kind="report", table="samples")
    thread.receive(report)
    thread.receive(
        Proposal(kind="report", table="samples", text="confidential"), private=True
    )
    assert "confidential" not in thread.request()
    assert "proposal" not in json.loads(thread.request())
    thread.undo()
    assert json.loads(thread.request())["proposal"]["table"] == "samples"
    thread.undo()
    assert json.loads(thread.request())["history"] == previous and not thread.plan
    thread.narrow({})
    assert not thread.turns and not thread.checkpoints


def test_authorized_rows_are_original_and_current(observations):  # noqa: F811
    engine, meta, state, _ = observations
    fields = ["id", "reading", "site"]
    spec = SheetSpec(
        connection_id=7,
        spec=QuerySpec(
            main_table="samples",
            columns=[{"table": "samples", "name": f} for f in fields],
        ),
    )
    grid = SimpleNamespace(
        selected_originals=lambda: [dict(id=1, site=1, reading=1000)]
    )
    tab = SimpleNamespace(cid=7, assistant_grid=(grid, spec, get_identity()))
    scope = {"samples": ["reading"]}
    assert authorized_rows(tab, scope, engine, meta) == [{"reading": 1000}]
    spec.attachment_fields = ["reading"]
    with pytest.raises(ValueError):
        authorized_rows(tab, scope, engine, meta)
    spec.attachment_fields = []
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE samples SET reading=1001 WHERE id=1"))
    with pytest.raises(ValueError):
        authorized_rows(tab, scope, engine, meta)
    tab.cid = 8
    with pytest.raises(ValueError):
        authorized_rows(tab, scope, engine, meta)
