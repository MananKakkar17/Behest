"""Deleting data: it must really be gone, and nothing else may go with it."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from app import erase
from tests.conftest import APP_URL, PASSWORD, browser, join, signup, token_of
from tests.fake_model import followup, task
from tests.test_commands import approve, cards, command
from tests.test_integrations import approved, connect_google, connect_notion, connect_slack, drain
from tests.test_voice import speak as send

# Bookkeeping that holds nobody's data, and the anonymous usage count.
NOT_PERSONAL = {"alembic_version", "checkpoint_migrations", "spent_quota"}


def tables(connection) -> list[str]:
    query = text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
    return sorted(set(connection.execute(query).scalars()) - NOT_PERSONAL)


def counts(owner) -> dict[str, int]:
    with owner.connect() as c:
        return {t: c.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in tables(c)}


def holding(owner, needle: str) -> list[str]:
    """Every table and column, text or bytes, in which the words can still be found."""
    found = []
    with owner.connect() as c:
        columns = c.execute(
            text(
                "SELECT table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'public'"
            )
        ).all()
        for table, column, kind in columns:
            if table in NOT_PERSONAL:
                continue
            match = (
                f"position(convert_to(:needle, 'UTF8') in {column}) > 0"
                if kind == "bytea"
                else f"position(:needle in {column}::text) > 0"
            )
            if c.execute(text(f"SELECT 1 FROM {table} WHERE {match} LIMIT 1"), {"needle": needle}).first():
                found.append(f"{table}.{column}")
    return found


def delete(client, **body):
    client.app.state.limiter.reset()
    return client.post("/api/account/delete", json={"password": PASSWORD, **body})


def use_everything(founder) -> None:
    """Leaves at least one row of every kind behind."""
    connect_notion(founder)
    connect_slack(founder)
    connect_google(founder)
    approved(founder, task(due_phrase="tomorrow"), followup())
    drain(founder.app)
    founder.app.state.model.actions = [task(title="Still waiting")]
    cards(founder)
    founder.app.state.limiter.reset()
    founder.put("/api/connections/groq", json={"key": "gsk_" + "k" * 30})
    founder.post("/api/agent-tokens", json={"name": "My assistant"})
    send(founder)
    founder.post("/api/invites", json={"email": "later@example.com", "role": "finance"})
    member, _ = join(founder, "member", "Sales")
    member_id = member.get("/api/auth/me").json()["id"]
    founder.app.state.limiter.reset()
    founder.post(f"/api/members/{member_id}/reset-link")
    other = browser(founder.app)
    email = founder.get("/api/auth/me").json()["email"]
    other.post("/api/auth/login", json={"email": email, "password": "wrong-password-000"})
    founder.app.state.limiter.reset()
    founder.post("/api/integrations/google/connect")  # leaves a sign-in half done


def test_deleting_a_business_leaves_nothing_of_it_and_all_of_the_others(client, app, owner):
    neighbour = browser(app)
    signup(neighbour, workspace="Neighbour")
    use_everything(neighbour)
    before = counts(owner)

    signup(client, email="gone@example.com", workspace="Lotus Skincare")
    use_everything(client)
    after_use = counts(owner)
    assert [t for t in before if after_use[t] <= before[t]] == [], "a table the test does not fill"
    revoked = len(app.state.services.revoked)

    assert delete(client, confirm="Lotus Skincare").status_code == 204
    after = counts(owner)
    assert {t: after[t] - before[t] for t in before if after[t] != before[t]} == {}
    assert holding(owner, "gone@example.com") == []
    assert holding(owner, "Lotus Skincare") == []
    assert len(app.state.services.revoked) > revoked  # access withdrawn at Slack and Google
    assert client.get("/api/auth/me").status_code == 401
    assert neighbour.get("/api/auth/me").status_code == 200

    again = browser(app)
    signup(again, email="gone@example.com")  # the address is free again


@pytest.mark.parametrize(
    "body",
    [
        {"confirm": ""},
        {"confirm": "Acm"},
        {"confirm": "Acme", "password": "wrong-password-000"},
    ],
)
def test_a_business_is_not_deleted_by_mistake(founder, owner, body):
    assert delete(founder, **body).status_code == 422
    assert counts(owner)["workspaces"] == 1


def test_two_step_login_also_guards_deletion(founder, owner):
    with owner.begin() as c:
        c.execute(text("UPDATE users SET totp_enabled = true"))
    assert delete(founder, confirm="Acme").status_code == 422
    assert delete(founder, confirm="Acme", code="123456").status_code == 422
    assert counts(owner)["workspaces"] == 1


def test_a_failure_half_way_deletes_nothing(founder, owner, monkeypatch):
    use_everything(founder)
    before = counts(owner)
    real = erase.workspace

    def breaks(db, workspace_id):
        real(db, workspace_id)
        raise RuntimeError("power cut")

    monkeypatch.setattr(erase, "workspace", breaks)
    assert delete(founder, confirm="Acme").status_code == 500
    after = counts(owner)
    assert {t: n for t, n in after.items() if n != before[t] and t != "sessions"} == {}
    assert founder.get("/api/tasks").status_code == 200


def test_deletion_works_when_a_connected_service_is_down(founder, owner):
    connect_slack(founder)
    founder.app.state.services.fail("/auth.revoke", 500)
    assert delete(founder, confirm="Acme").status_code == 204
    assert counts(owner)["workspaces"] == 0


def test_a_person_can_delete_themselves_and_the_business_keeps_its_work(founder, owner, app):
    invitation = founder.post(
        "/api/invites",
        json={"email": "priya@example.com", "role": "team_lead", "team_id": _team(founder, "Marketing")},
    ).json()
    lead = browser(app)
    accepted = lead.post(
        "/api/invites/accept",
        json={"token": token_of(invitation), "name": "Priya Sharma", "password": PASSWORD},
    ).json()
    lead.headers["X-CSRF-Token"] = accepted["csrf_token"]

    app.state.model.actions = [task(title="Kept task", assignee="Priya Sharma")]
    [card] = cards(lead, "my private words about the launch")
    assert approve(lead, card).status_code == 200
    app.state.model.actions = [task(title="Unapproved idea")]
    cards(lead, "more private words")
    lead.post("/api/agent-tokens", json={"name": "Hers"})
    send(lead)

    assert delete(lead).status_code == 204
    for words in ("priya@example.com", "Priya Sharma", "private words", "Unapproved idea"):
        assert holding(owner, words) == [], words
    assert lead.get("/api/auth/me").status_code == 401

    [kept] = founder.get("/api/tasks").json()
    assert (kept["title"], kept["assignee"]) == ("Kept task", None)
    assert [m["name"] for m in founder.get("/api/members").json()] == ["Founder"]
    record = founder.get("/api/audit").json()
    assert record[0]["action"] == "account.erased" and record[0]["actor"] == "Deleted person"
    gone = accepted["id"]
    founder.app.state.limiter.reset()
    assert founder.patch(f"/api/members/{gone}", json={"is_active": True}).status_code == 404
    again = founder.post("/api/invites", json={"email": "priya@example.com", "role": "finance"})
    assert again.status_code == 201


def _team(client, name):
    return next(t["id"] for t in client.get("/api/teams").json() if t["name"] == name)


def test_deleting_and_signing_up_again_does_not_reset_the_shared_limit(make_app):
    app = make_app(commands_in_total_per_day=1, voice_in_total_per_day=1)
    first = browser(app)
    signup(first, workspace="Acme")
    assert command(first).status_code == 201
    assert send(first).status_code == 200
    assert delete(first, confirm="Acme").status_code == 204

    second = browser(app)
    signup(second)
    assert command(second).status_code == 429
    assert send(second).status_code == 429


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT erase_audit((SELECT id FROM workspaces))",
        "SELECT redact_audit((SELECT email FROM users))",
    ],
)
def test_the_app_cannot_use_deletion_to_rewrite_history(founder, statement):
    engine = create_engine(APP_URL)
    with pytest.raises(DBAPIError, match="still"), engine.begin() as c:
        c.execute(text(statement))
    engine.dispose()
