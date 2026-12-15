import ipaddress
import socket
import sqlite3
import ssl
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from dbvisual.app.form_service import FormSpec, FieldConfig, SubmitRule
from dbvisual.app.sharing import Workspace, Service, review
from dbvisual.app.state import init_state
from dbvisual.core.queryspec import Column, QuerySpec


def cert_files(base):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=2))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    path = base / "test.crt"
    pem = base / "test.key"
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(path), str(pem)


def setup_workspace(base):
    state = init_state(base / "metadata.db", use_keyring=False, data_dir=base)
    path = base / "experiments.db"
    with sqlite3.connect(path) as con:
        con.executescript("""create table readings(id integer primary key,site text,reading real, password text,attachment text);
            insert into readings values(1,'A',12,'secret','a'),(2,'B',88,'other','b');""")
    cid = state.store.create_connection("Records", "sqlite", database=str(path))
    model = FormSpec(
        connection_id=cid,
        spec=QuerySpec(
            main_table="readings",
            columns=[
                Column(table="readings", name=k)
                for k in ("id", "site", "reading", "password", "attachment")
            ],
        ),
        fields=[
            FieldConfig(field="reading", label="Measurement"),
            FieldConfig(field="attachment", input="attachment"),
        ],
        submit_rules=[
            SubmitRule(kind="expression", fields=["reading"], expression="reading >= 0")
        ],
    )
    did = state.store.create_definition_in(
        "Experiment", "form", "Measurements", model.model_dump_json()
    )
    owner = Workspace(state, base)

    def grant(role="viewer", site="A", **opts):
        return review(
            state,
            did,
            workspace="Site " + site,
            member="Control",
            role=role,
            fields=opts.get("fields", ["site", "reading"]),
            editable=["reading"] if role == "editor" else [],
            row_field="site",
            equals=site,
            export=opts.get("export", False),
            expires=int(time.time()) + 600,
        )

    return owner, grant, path


def test_restricted_https_and_conflicts(tmp_path):
    owner, grant, path = setup_workspace(tmp_path)
    assert not owner.running
    for secret in ("password", "attachment"):
        with pytest.raises(ValueError):
            grant(fields=[secret])
    ident, key = owner.publish(grant("editor"))
    _, other = owner.publish(grant(site="B", export=True))
    _, designer = owner.publish(grant("designer"))
    service = Service()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cert, pem = cert_files(tmp_path)
    with pytest.raises(ValueError):
        service.start(owner, "0.0.0.0", port, cert, pem)
    service.start(owner, "127.0.0.1", port, cert, pem)
    try:
        for _ in range(120):
            if service.server.started:
                break
            time.sleep(0.025)
        with httpx.Client(
            base_url=service.url,
            verify=ssl.create_default_context(cafile=cert),
            trust_env=False,
        ) as client:

            def post(op, token=key, body=None, origin=service.url):
                return client.post(
                    "/form/" + op,
                    json=body or {},
                    headers={
                        "Authorization": "Bearer " + token,
                        "X-DBV-Form": "1",
                        "Origin": origin,
                    },
                )

            assert client.get("/").status_code == 200
            assert client.get("/settings").status_code == 404
            assert client.get("/form.js").status_code == 200
            assert client.get("/form.css").status_code == 200
            assert (
                post("open", origin="https://unauthorized.invalid").status_code == 403
            )
            assert post("open", "unknown").status_code == 403
            assert post("open", body={"definition": 123}).status_code == 403
            assert post("attachments").status_code == 403
            assert post("export").status_code == 403
            assert "88" in post("export", other).text
            data = post("open").json()
            assert len(data["records"]) == 1 and "password" not in str(data)
            row = data["records"][0]
            assert row["values"] == {"site": "A", "reading": 12}

            def change(token, values):
                return post("update", token, dict(record=row["record"], changes=values))

            for invalid in ({"site": "B"}, {"reading": -10}, {"password": "k"}):
                assert change(key, invalid).status_code == 403
            assert change(other, {"reading": 70}).status_code == 403
            assert change(key, {"reading": 21}).status_code == 200
            assert change(key, {"reading": 20}).status_code == 403
            assert (
                post("design", designer, dict(labels={"reading": "Value"})).status_code
                == 200
            )
            assert (
                post("design", other, dict(labels={"reading": "Value"})).status_code
                == 403
            )
            with sqlite3.connect(path) as db:
                assert db.execute(
                    "select reading from readings order by id"
                ).fetchall() == [(21.0,), (88.0,)]
            owner.revoke(ident)
            assert post("open").status_code == 403
            assert key not in str(owner.history())
            owner.running = False
            assert post("open", other).status_code == 403
    finally:
        service.stop()
    assert not owner.running
