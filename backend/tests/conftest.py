"""Tests run against a real PostgreSQL, with the app connected as its restricted role."""

import base64
import itertools
import os

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.config import Settings
from app.main import create_app
from tests.fake_model import FakeModel
from tests.fake_services import FakeServices

OWNER_URL = os.environ.get("TEST_OWNER_URL", "postgresql+psycopg://postgres@127.0.0.1:54329/behest_test")
APP_URL = os.environ.get(
    "TEST_APP_URL", "postgresql+psycopg://behest_app:behest_dev@127.0.0.1:54329/behest_test"
)
ORIGIN = "https://testserver"
PASSWORD = "Correct-Horse-Battery-9"
SECRETS_KEY = base64.urlsafe_b64encode(b"test-only-key-test-only-key-1234").decode()
_emails = itertools.count(1)


def alembic_config() -> Config:
    config = Config("alembic.ini")
    config.attributes["url"] = OWNER_URL
    return config


@pytest.fixture(scope="session")
def owner():
    engine = create_engine(OWNER_URL)
    with engine.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(), "head")
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_database(owner):
    with owner.begin() as c:
        c.execute(text("ALTER TABLE audit_log DISABLE TRIGGER USER"))
        c.execute(
            text(
                "TRUNCATE workspaces, teams, users, sessions, invites, login_attempts, audit_log, "
                "commands, proposed_actions, tasks, followups, "
                "checkpoints, checkpoint_blobs, checkpoint_writes, workspace_keys, agent_tokens, "
                "integrations, oauth_states, outbox, voice_uses, spent_quota, password_resets CASCADE"
            )
        )
        c.execute(text("ALTER TABLE audit_log ENABLE TRIGGER USER"))


def make_settings(**overrides) -> Settings:
    values = {
        "env": "test",
        "database_url": APP_URL,
        "app_origin": ORIGIN,
        "secrets_key": SECRETS_KEY,
        "run_worker": False,
    }
    return Settings(_env_file=None, **{**values, **overrides})


@pytest.fixture
def make_app():
    apps = []

    def build(**overrides):
        app = create_app(make_settings(**overrides))
        app.state.model = FakeModel()
        app.state.services = FakeServices()  # nothing in a test reaches a real service
        app.state.http = app.state.services.client()
        apps.append(app)
        return app

    yield build
    for app in apps:
        app.state.sessions.kw["bind"].dispose()
        app.state.pipeline.close()


@pytest.fixture
def app(make_app):
    return make_app()


def browser(app) -> TestClient:
    """A separate client with its own cookies, sending Origin the way a browser does."""
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})


@pytest.fixture
def client(app):
    return browser(app)


def new_email(prefix: str = "person") -> str:
    return f"{prefix}{next(_emails)}@example.com"


def signup(client: TestClient, email: str | None = None, workspace: str = "Acme") -> dict:
    client.app.state.limiter.reset()
    response = client.post(
        "/api/auth/signup",
        json={
            "workspace_name": workspace,
            "name": "Founder",
            "email": email or new_email("founder"),
            "password": PASSWORD,
        },
    )
    assert response.status_code == 201, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return response.json()


def team_id(client: TestClient, name: str) -> str:
    return next(t["id"] for t in client.get("/api/teams").json() if t["name"] == name)


def invite(founder: TestClient, role: str, team: str | None = None, email: str | None = None) -> dict:
    body = {"email": email or new_email(role), "role": role}
    if team:
        body["team_id"] = team_id(founder, team)
    response = founder.post("/api/invites", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def token_of(invitation: dict) -> str:
    return invitation["link"].split("#", 1)[1]


def join(founder: TestClient, role: str, team: str | None = None) -> tuple[TestClient, dict]:
    invitation = invite(founder, role, team)
    person = browser(founder.app)
    person.app.state.limiter.reset()
    response = person.post(
        "/api/invites/accept",
        json={"token": token_of(invitation), "name": role.title(), "password": PASSWORD},
    )
    assert response.status_code == 201, response.text
    person.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return person, response.json()


@pytest.fixture
def founder(client):
    signup(client)
    return client
