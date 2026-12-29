"""A business's own Groq key: founder only, encrypted, never shown, never shared."""

import base64
import logging
import uuid

import pytest
from sqlalchemy import text

from app.llm import ModelError
from app.security.vault import Unreadable, Vault
from tests.conftest import SECRETS_KEY, browser, join, signup
from tests.test_commands import command

KEY = "gsk_" + "a1B2c3D4e5F6g7H8i9J0" + "WXYZ"
OTHER_SECRETS_KEY = base64.urlsafe_b64encode(b"other-test-key-other-test-key-12").decode()


def connect(client, key=KEY):
    client.app.state.limiter.reset()
    return client.put("/api/connections/groq", json={"key": key})


def test_the_key_is_stored_encrypted_and_never_sent_back(founder, owner, caplog):
    with caplog.at_level(logging.DEBUG):
        saved = connect(founder)
    assert saved.status_code == 200, saved.text
    assert saved.json()["groq"]["last4"] == "WXYZ"
    everywhere = saved.text + founder.get("/api/connections").text + founder.get("/api/audit").text
    assert KEY not in everywhere and KEY not in caplog.text
    with owner.connect() as c:
        sealed = bytes(c.execute(text("SELECT encrypted FROM workspace_keys")).scalar_one())
    assert KEY.encode() not in sealed
    assert "connection.added" in everywhere


def test_commands_use_the_businesss_own_key_and_nobody_elses(founder, owner):
    connect(founder)
    other = browser(founder.app)
    signup(other, workspace="Other")
    assert command(founder).status_code == 201
    assert command(other).status_code == 201
    assert founder.app.state.model.keys == [KEY, None]
    assert other.get("/api/connections").json()["groq"] is None
    with owner.connect() as c:  # the graph's saved state must not hold the key
        for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes"):
            rows = c.execute(text(f"SELECT to_jsonb(t)::text FROM {table} t")).scalars().all()
            assert not any(KEY in row or KEY.encode().hex() in row for row in rows)
    founder.delete("/api/connections/groq")
    command(founder)
    assert founder.app.state.model.keys[-1] is None


@pytest.mark.parametrize("role", ["team_lead", "member", "finance"])
def test_only_the_founder_manages_connections(founder, role):
    person, _ = join(founder, role, None if role == "finance" else "Marketing")
    assert person.get("/api/connections").status_code == 403
    assert connect(person).status_code == 403
    assert person.delete("/api/connections/groq").status_code == 403


def test_signed_out_visitors_get_nothing(app):
    visitor = browser(app)
    assert visitor.get("/api/connections").status_code == 401
    assert visitor.put("/api/connections/groq", json={"key": KEY}).status_code == 401


@pytest.mark.parametrize(
    "key", ["", "hello", "sk-abc", "gsk_short", "gsk_" + "a" * 30 + " x", "gsk_" + "é" * 30]
)
def test_a_key_that_is_not_shaped_like_one_is_refused_without_echoing_it(founder, key):
    response = connect(founder, key)
    assert response.status_code == 422
    assert not key or key not in response.text


def test_a_key_groq_refuses_is_not_saved(founder):
    founder.app.state.model.key_accepted = False
    assert connect(founder).status_code == 422
    assert founder.get("/api/connections").json()["groq"] is None
    founder.app.state.model.error = ModelError("down")
    assert connect(founder).status_code == 502


def test_without_an_encryption_key_nothing_is_stored(make_app):
    client = browser(make_app(secrets_key=""))
    signup(client)
    assert client.get("/api/connections").json()["own_keys_ready"] is False
    assert connect(client).status_code == 503


def test_a_saved_key_that_can_no_longer_be_opened_says_so(founder, make_app):
    connect(founder)
    founder.app.state.vault = Vault(OTHER_SECRETS_KEY)
    response = command(founder)
    assert response.status_code == 409 and "add it again" in response.text
    assert founder.app.state.model.keys == []  # it did not quietly use the server's key


def test_own_keys_do_not_spend_the_shared_quota(make_app):
    app = make_app(commands_in_total_per_day=1)
    first, second = browser(app), browser(app)
    signup(first)
    signup(second, workspace="Other")
    assert command(first).status_code == 201
    assert command(second).status_code == 429
    connect(second)
    assert command(second).status_code == 201
    assert command(first).status_code == 429


def test_a_sealed_value_opens_only_for_its_workspace_and_survives_rotation():
    vault, workspace = Vault(SECRETS_KEY), uuid.uuid4()
    sealed = vault.seal(workspace, KEY)
    assert sealed != vault.seal(workspace, KEY)  # a fresh nonce every time
    assert vault.open(workspace, sealed) == KEY
    with pytest.raises(Unreadable):
        vault.open(uuid.uuid4(), sealed)
    with pytest.raises(Unreadable):
        vault.open(workspace, sealed[:-1] + bytes([sealed[-1] ^ 1]))
    assert Vault(f"{OTHER_SECRETS_KEY},{SECRETS_KEY}").open(workspace, sealed) == KEY


def test_a_short_encryption_key_stops_the_server_at_start_up():
    with pytest.raises(ValueError, match="32"):
        Vault("c2hvcnQ=")
