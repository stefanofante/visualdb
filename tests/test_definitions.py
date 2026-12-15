"""Definition rules shared by the pages and the REST API, applications
created once, and secrets removed with the definition that owns them.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import IntegrityError

from dbvisual.app import state as app_state
from dbvisual.app.definitions import (
    DefinitionError,
    delete_application,
    delete_definition,
    dependents,
    validated_json,
)
from dbvisual.app.rest_api import issue_token, router, token_key
from dbvisual.app.webhooks import (
    webhook_secret_key,
)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(app_state, "_state", None)
    return app_state.init_state(
        tmp_path / "metadata.db", use_keyring=False, data_dir=tmp_path
    )


def _sheet(connection_id: int, **spec) -> dict:
    return {
        "connection_id": connection_id,
        "spec": {"main_table": "orders", **spec},
    }


# -- M02: applications -------------------------------------------------------


def test_default_application_is_reused_not_created_twice(service) -> None:
    store = service.store
    first = store.get_or_create_application("Default")
    assert store.get_or_create_application("Default") == first
    cid = store.create_connection("c", "sqlite")
    spec = json.dumps(_sheet(cid))
    # Two dialogs that both fall back to "Default" end up in the same application.
    a = store.create_definition_in("Default", "sheet", "One", spec)
    b = store.create_definition_in("Default", "sheet", "Two", spec)
    assert {store.get_definition(a)["app_id"], store.get_definition(b)["app_id"]} == {
        first
    }
    assert [x["name"] for x in store.list_applications()] == ["Default"]


def test_failed_definition_insert_leaves_no_empty_application(service) -> None:
    store = service.store
    cid = store.create_connection("c", "sqlite")
    spec = json.dumps(_sheet(cid))
    store.create_definition_in("Sales", "sheet", "Orders", spec)
    with pytest.raises(IntegrityError):
        store.create_definition_in("Sales", "sheet", "Orders", spec)  # duplicate
    # A brand-new application is rolled back together with the failed insert.
    engine = store.engine
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER no_defs BEFORE INSERT ON definitions "
            "WHEN NEW.name = 'Boom' BEGIN SELECT RAISE(ABORT, 'x'); END"
        )
    with pytest.raises(IntegrityError):
        store.create_definition_in("Fresh", "sheet", "Boom", spec)
    assert [x["name"] for x in store.list_applications()] == ["Sales"]


# -- M12: semantic checks shared by UI and REST ------------------------------


def test_definitions_that_could_not_be_opened_are_refused(service) -> None:
    store = service.store
    cid = store.create_connection("c", "sqlite")

    def refused(kind: str, spec: dict, match: str) -> None:
        with pytest.raises(DefinitionError, match=match):
            validated_json(kind, spec, store)

    refused("sheet", _sheet(cid + 1), "existing local connection")
    refused("report", {"connection_id": cid, "source": "custom"}, "needs its SQL")
    refused(
        "report",
        {"connection_id": cid, "source": "custom", "custom_sql": "DELETE FROM t"},
        "single SELECT",
    )
    refused("report", {"connection_id": cid, "source": "builder"}, "needs its query")
    two_ids = [{"table": "orders", "name": "id"}, {"table": "orders", "name": "id"}]
    refused("sheet", _sheet(cid, columns=two_ids), "share the output name")
    refused(
        "sheet",
        _sheet(cid, columns=[{"table": "elsewhere", "name": "id"}]),
        "not part of the query",
    )
    undeclared = {
        "column": {"table": "orders", "name": "id"},
        "op": "eq",
        "param": "missing",
    }
    refused("sheet", _sheet(cid, filters=[undeclared]), "undeclared parameter")
    refused(
        "form",
        {**_sheet(cid), "fields": [{"field": "ghost"}]},
        "unknown field",
    )
    refused(
        "form",
        {
            **_sheet(cid, columns=[{"table": "orders", "name": "id"}]),
            "fields": [{"field": "id", "rule": {"regex": "("}}],
        },
        "regex is not a valid pattern",
    )
    detail = {
        "spec": {"main_table": "lines", "params": [{"name": "p"}]},
        "param_name": "p",
        "fk_column": "order_id",
    }
    refused(
        "master_detail",
        {
            "connection_id": cid,
            "master_spec": {"main_table": "orders"},
            "details": [detail],
        },
        "must filter the foreign key",
    )
    with pytest.raises(DefinitionError, match="connection_id"):
        validated_json("sheet", {"spec": {"main_table": "orders"}}, store)


def test_valid_definitions_are_normalized(service) -> None:
    store = service.store
    cid = store.create_connection("c", "sqlite")
    stored = json.loads(
        validated_json(
            "sheet",
            {
                **_sheet(cid, columns=[{"table": "orders", "name": "amount"}]),
                "totals": {"amount": "sum"},
                "formulas": {"double": "amount * 2"},
                "rules": {"amount": {"min": 0}},
            },
            store,
        )
    )
    assert stored["totals"] == {"amount": "sum"} and stored["rls"] is False
    custom = {
        "connection_id": cid,
        "source": "custom",
        "custom_sql": "SELECT 1 AS n WHERE 1 = :flag",
        "params": [{"name": "flag", "type": "integer"}],
    }
    assert json.loads(validated_json("report", custom, store))["source"] == "custom"


@pytest.mark.anyio
async def test_rest_import_answers_422_with_the_reason(service) -> None:
    store = service.store
    app_id = store.create_application("Sales")
    cid = store.create_connection("Source", "sqlite")
    api = FastAPI()
    api.include_router(router)
    headers = {"Authorization": f"Bearer {issue_token(app_id)}"}
    path = f"/api/v1/apps/{app_id}/definitions"
    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        incomplete = {
            "kind": "report",
            "name": "Broken",
            "specification": {"connection_id": cid, "source": "custom"},
        }
        response = await client.post(path, headers=headers, json=incomplete)
        assert response.status_code == 422
        assert "needs its SQL" in response.json()["detail"]
        assert store.list_definitions(app_id) == []

        # Deleting through the API also removes the webhook's stored URL.
        ok = {"kind": "sheet", "name": "Orders", "specification": _sheet(cid)}
        created = await client.post(path, headers=headers, json=ok)
        did = created.json()["id"]
        hook = store.create_webhook(did, "orders", "h", ["created"])
        service.secrets.set_secret(webhook_secret_key(hook), "https://example.test/x")
        gone = await client.delete(
            f"{path}/{did}", headers={**headers, "If-Match": created.headers["etag"]}
        )
        assert gone.status_code == 204
        assert service.secrets.get_secret(webhook_secret_key(hook)) is None


# -- M10: secrets follow their definition ------------------------------------


def test_deleting_a_definition_removes_views_webhooks_and_urls(service) -> None:
    store, secrets = service.store, service.secrets
    cid = store.create_connection("c", "sqlite")
    app_id = store.create_application("Sales")
    did = store.create_definition(app_id, "sheet", "Orders", json.dumps(_sheet(cid)))
    hook = store.create_webhook(did, "orders", "h", ["created"])
    secrets.set_secret(webhook_secret_key(hook), "https://example.test/hook")
    store.create_view(did, "mine", {}, owner_identity="a@example.test")
    store.create_view(did, "theirs", {}, owner_identity="b@example.test")
    assert dependents(store, did) == (2, 1)  # views of every owner are counted

    assert delete_definition(service, did)
    assert store.get_definition(did) is None
    assert secrets.get_secret(webhook_secret_key(hook)) is None
    assert not delete_definition(service, did)  # already gone


def test_deleting_an_application_removes_its_secrets(service) -> None:
    store, secrets = service.store, service.secrets
    cid = store.create_connection("c", "sqlite")
    app_id = store.create_application("Sales")
    did = store.create_definition(app_id, "sheet", "Orders", json.dumps(_sheet(cid)))
    hook = store.create_webhook(did, "orders", "h", ["created"])
    secrets.set_secret(webhook_secret_key(hook), "https://example.test/hook")
    issue_token(app_id)

    assert delete_application(service, app_id)
    assert store.list_definitions(app_id) == []
    assert secrets.get_secret(webhook_secret_key(hook)) is None
    assert secrets.get_secret(token_key(app_id)) is None
