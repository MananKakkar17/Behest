"""SQL injection, and what the database itself refuses even if the application were fooled."""

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from tests.conftest import APP_URL, PASSWORD, alembic_config, browser, signup

INJECTIONS = [
    "'; DROP TABLE users; --",
    "' OR '1'='1",
    "Robert'); DELETE FROM workspaces;--",
    "1; UPDATE users SET role='founder'",
    "\\'; TRUNCATE sessions; --",
    "%' UNION SELECT password_hash FROM users --",
]


@pytest.mark.parametrize("attack", INJECTIONS)
def test_injection_strings_are_stored_as_plain_text(client, owner, attack):
    me = signup(client, workspace=attack)
    assert me["workspace_name"] == attack.strip()
    with owner.connect() as c:
        assert c.execute(text("SELECT count(*) FROM users")).scalar_one() == 1
        assert c.execute(text("SELECT count(*) FROM workspaces")).scalar_one() == 1


@pytest.mark.parametrize("attack", INJECTIONS)
def test_injection_cannot_sign_in(founder, app, attack):
    email = founder.get("/api/auth/me").json()["email"]
    other = browser(app)
    for body in ({"email": email, "password": attack}, {"email": attack, "password": PASSWORD}):
        app.state.limiter.reset()
        assert other.post("/api/auth/login", json=body).status_code in (401, 422, 429)
    assert other.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET action = 'nothing happened'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
        "DROP TABLE users",
        "ALTER TABLE users ADD COLUMN backdoor text",
        "ALTER TABLE audit_log DISABLE TRIGGER USER",
        "CREATE TABLE sneaky (x int)",
        "CREATE ROLE sneaky",
    ],
)
def test_the_app_database_role_cannot_do_this(founder, statement):
    engine = create_engine(APP_URL)
    with pytest.raises(DBAPIError), engine.begin() as c:
        c.execute(text(statement))
    engine.dispose()


@pytest.mark.parametrize(
    "statement", ["UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"]
)
def test_even_the_owner_cannot_rewrite_history(founder, owner, statement):
    with pytest.raises(DBAPIError, match="append only"), owner.begin() as c:
        c.execute(text(statement))


def test_sensitive_actions_are_recorded(founder):
    founder.post("/api/invites", json={"email": "who@example.com", "role": "finance"})
    actions = [a["action"] for a in founder.get("/api/audit").json()]
    assert actions == ["invite.created", "workspace.created"]


def test_migrations_can_be_undone_and_redone(owner):
    config = alembic_config()
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    command.check(config)  # the models and the migration describe the same tables
