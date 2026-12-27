"""Things going wrong: database down, a restart, slow queries, and what ends up in the logs."""

import logging

import pytest
from sqlalchemy import text

from app import audit
from tests.conftest import PASSWORD, browser, join, signup, token_of

COOKIE = "__Host-behest_session"


def test_database_down_gives_a_plain_error(make_app):
    app = make_app(database_url="postgresql+psycopg://behest_app:hunter2secret@127.0.0.1:1/behest")
    client = browser(app)
    for response in (
        client.get("/api/health"),
        client.post("/api/auth/login", json={"email": "a@example.com", "password": PASSWORD}),
    ):
        assert response.status_code == 500
        assert response.json()["detail"] == "Something went wrong"
        assert "hunter2secret" not in response.text and "127.0.0.1" not in response.text


def test_sign_ins_and_lockouts_survive_a_restart(make_app):
    before = browser(make_app())
    email = signup(before)["email"]
    for _ in range(5):
        before.post("/api/auth/login", json={"email": email, "password": "wrong-password-000"})

    after = browser(make_app())
    after.cookies.set(COOKIE, before.cookies[COOKIE])
    assert after.get("/api/auth/me").status_code == 200
    locked = browser(make_app()).post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert locked.status_code == 429


def test_queries_cannot_run_for_ever(app):
    with app.state.sessions() as db:
        assert db.execute(text("SHOW statement_timeout")).scalar_one() == "10s"


def test_one_account_is_limited_even_from_many_addresses(make_app):
    client = browser(make_app(trusted_proxy_hops=1))
    signup(client)
    codes = []
    for n in range(121):
        client.headers["X-Forwarded-For"] = f"203.0.113.{n}"
        codes.append(client.get("/api/auth/me").status_code)
    assert codes[-1] == 429 and codes[:100] == [200] * 100


def test_logs_hold_no_secrets(client, caplog):
    caplog.set_level(logging.DEBUG)
    me = signup(client)
    other = browser(client.app)
    other.post("/api/auth/login", json={"email": me["email"], "password": "wrong-Guess-000111"})
    other.post("/api/auth/login", json={"email": me["email"], "password": PASSWORD})
    invitation = client.post("/api/invites", json={"email": "x@example.com", "role": "finance"}).json()
    browser(client.app).post(
        "/api/invites/accept", json={"token": token_of(invitation), "name": "X", "password": PASSWORD}
    )
    secrets = [PASSWORD, "wrong-Guess-000111", token_of(invitation), me["csrf_token"]]
    secrets += [client.cookies[COOKIE], other.cookies[COOKIE], me["email"]]
    for secret in secrets:
        assert secret not in caplog.text
    assert "login_failed" in caplog.text


def test_a_crash_inside_a_query_does_not_log_its_values(founder, caplog, monkeypatch):
    # Built at run time, so it cannot appear in the log merely as a line of source in the traceback.
    private = "-".join(["private", "value", "91"])

    def broken(db, *args, **kwargs):
        db.execute(text("SELECT CAST(:value AS text) FROM no_such_table"), {"value": private})

    monkeypatch.setattr(audit, "record", broken)
    response = founder.post("/api/invites", json={"email": "y@example.com", "role": "finance"})
    assert response.status_code == 500
    assert "no_such_table" in caplog.text and private not in caplog.text


@pytest.mark.parametrize("who, expected", [("member", "access_refused"), ("stranger", "origin_refused")])
def test_refusals_are_logged(founder, caplog, who, expected):
    if who == "member":
        person, _ = join(founder, "member", "Sales")
        assert person.get("/api/audit").status_code == 403
    else:
        founder.headers["Origin"] = "https://evil.example"
        assert founder.post("/api/auth/logout").status_code == 403
    assert expected in caplog.text
