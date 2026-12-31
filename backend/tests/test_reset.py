"""Password reset links: who may make one, and every way of misusing one."""

import logging

from sqlalchemy import text

from app import password_reset
from tests.conftest import PASSWORD, browser, join, signup

NEW = "A-Different-Long-Password-4"


def post(client, path, body=None):
    client.app.state.limiter.reset()
    return client.post(f"/api{path}", json=body)


def me(client) -> dict:
    return client.get("/api/auth/me").json()


def link_for(founder, member) -> str:
    response = post(founder, f"/members/{me(member)['id']}/reset-link")
    assert response.status_code == 201, response.text
    link = response.json()["link"]
    assert "/reset#" in link
    return link.rsplit("#", 1)[1]


def accept(app, token, password=NEW):
    return post(browser(app), "/resets/accept", {"token": token, "password": password})


def sign_in(app, email, password):
    client = browser(app)
    return client, post(client, "/auth/login", {"email": email, "password": password})


def test_a_link_changes_the_password_once_and_signs_every_device_out(founder, app):
    member, _ = join(founder, "team_lead", "Sales")  # members cannot connect assistants
    email = me(member)["email"]
    assistant = post(member, "/agent-tokens", {"name": "Mine"}).json()["token"]
    token = link_for(founder, member)
    assert post(browser(app), "/resets/lookup", {"token": token}).json() == {"email": email}

    outsider = browser(app)
    done = post(outsider, "/resets/accept", {"token": token, "password": NEW})
    assert done.status_code == 204 and not outsider.cookies  # a link is not a sign-in
    assert member.get("/api/auth/me").status_code == 401
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert (
        browser(app).post("/api/mcp", json=ping, headers={"Authorization": f"Bearer {assistant}"}).status_code
        == 401
    )
    assert sign_in(app, email, PASSWORD)[1].status_code == 401
    assert sign_in(app, email, NEW)[1].status_code == 200
    assert accept(app, token, "Yet-Another-Password-55").status_code == 404
    record = [a["action"] for a in founder.get("/api/audit").json()]
    assert {"password.link_created", "password.reset"} <= set(record)


def test_old_replaced_and_made_up_links_do_nothing(founder, app, owner):
    member, _ = join(founder, "member", "Sales")
    first = link_for(founder, member)
    second = link_for(founder, member)
    assert accept(app, first).status_code == 404
    with owner.begin() as c:
        c.execute(text("UPDATE password_resets SET expires_at = now() - interval '1 second'"))
    assert accept(app, second).status_code == 404
    assert accept(app, "x" * 43).status_code == 404


def test_a_weak_password_does_not_use_up_the_link(founder, app):
    member, _ = join(founder, "member", "Sales")
    token = link_for(founder, member)
    assert accept(app, token, "short").status_code == 422
    assert accept(app, token).status_code == 204


def test_only_the_founder_makes_links_and_only_for_their_own_business(founder, app):
    member, _ = join(founder, "member", "Sales")
    target = me(member)["id"]
    for role, team in (("team_lead", "Sales"), ("finance", "Finance"), ("member", "Sales")):
        person, _ = join(founder, role, team)
        assert post(person, f"/members/{target}/reset-link").status_code == 403
    stranger = browser(app)
    signup(stranger, email="other@example.com", workspace="Other")
    assert post(stranger, f"/members/{target}/reset-link").status_code == 404
    assert post(founder, f"/members/{me(founder)['id']}/reset-link").status_code == 403


def test_a_link_dies_when_the_person_is_deactivated_or_changes_the_password(founder, app):
    member, _ = join(founder, "member", "Sales")
    token = link_for(founder, member)
    body = {"current_password": PASSWORD, "new_password": NEW}
    assert post(member, "/auth/password", body).status_code == 200
    assert accept(app, token).status_code == 404

    token = link_for(founder, member)
    target = me(member)["id"]
    founder.app.state.limiter.reset()
    founder.patch(f"/api/members/{target}", json={"is_active": False})
    assert accept(app, token).status_code == 404
    assert post(founder, f"/members/{target}/reset-link").status_code == 409


def test_a_reset_does_not_get_past_two_step_login(founder, app, owner):
    member, _ = join(founder, "member", "Sales")
    email = me(member)["email"]
    token = link_for(founder, member)
    with owner.begin() as c:
        c.execute(text("UPDATE users SET totp_enabled = true WHERE email = :e"), {"e": email})
    assert accept(app, token).status_code == 204
    refused = sign_in(app, email, NEW)[1]
    assert refused.status_code == 401 and refused.json()["detail"][0]["field"] == "code"


def test_a_reset_lifts_a_lock(founder, app):
    member, _ = join(founder, "member", "Sales")
    email = me(member)["email"]
    for _ in range(5):
        sign_in(app, email, "wrong-password-000")
    assert sign_in(app, email, PASSWORD)[1].status_code == 429
    accept(app, link_for(founder, member))
    assert sign_in(app, email, NEW)[1].status_code == 200


def test_the_token_is_never_stored_or_logged(founder, app, owner, caplog):
    caplog.set_level(logging.DEBUG)
    member, _ = join(founder, "member", "Sales")
    token = link_for(founder, member)
    with owner.connect() as c:
        assert token not in str(c.execute(text("SELECT * FROM password_resets")).all())
        assert token not in str(c.execute(text("SELECT * FROM audit_log")).all())
    accept(app, token)
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("behest")]
    assert not any(token in line or NEW in line for line in ours)


def test_whoever_runs_the_server_can_rescue_the_founder(founder, app):
    email = me(founder)["email"]
    link = password_reset.link_for(app.state.sessions, "http://x", email.upper())
    assert accept(app, link.rsplit("#", 1)[1]).status_code == 204
    assert sign_in(app, email, NEW)[1].status_code == 200
    assert password_reset.link_for(app.state.sessions, "http://x", "nobody@example.com") is None
