from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from tests.conftest import PASSWORD, browser, invite, join, new_email, token_of


def accept(app, token, password=PASSWORD, **extra):
    body = {"token": token, "name": "New Person", "password": password, **extra}
    return browser(app).post("/api/invites/accept", json=body)


def test_the_secret_sits_after_the_hash_so_servers_never_log_it(founder):
    link = invite(founder, "finance")["link"]
    path, token = link.split("#")
    assert path.endswith("/invite") and "?" not in link and len(token) >= 40


def test_the_token_is_stored_only_as_a_hash(founder, owner):
    token = token_of(invite(founder, "finance"))
    with owner.connect() as c:
        assert c.execute(text("SELECT token_hash FROM invites")).scalar_one() != token


def test_preview_shows_who_the_invitation_is_for(founder, app):
    invitation = invite(founder, "finance")
    preview = browser(app).post("/api/invites/lookup", json={"token": token_of(invitation)}).json()
    assert preview == {"email": invitation["email"], "role": "finance", "workspace_name": "Acme"}


def test_an_invitation_works_exactly_once(founder, app):
    token = token_of(invite(founder, "finance"))
    assert accept(app, token).status_code == 201
    assert accept(app, token).status_code == 404
    assert browser(app).post("/api/invites/lookup", json={"token": token}).status_code == 404


def test_two_people_cannot_race_for_one_invitation(founder, app):
    token = token_of(invite(founder, "finance"))
    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(lambda _: accept(app, token).status_code, range(6)))
    assert codes.count(201) == 1 and codes.count(404) == 5


def test_a_rejected_password_does_not_use_up_the_invitation(founder, app):
    token = token_of(invite(founder, "finance"))
    assert accept(app, token, password="short").status_code == 422
    assert accept(app, token).status_code == 201


def test_the_invited_person_cannot_choose_their_role(founder, app):
    token = token_of(invite(founder, "finance"))
    assert accept(app, token, role="founder").status_code == 422
    assert accept(app, token).json()["role"] == "finance"


def test_expired_revoked_and_replaced_links_stop_working(founder, app, owner):
    expired = token_of(invite(founder, "finance"))
    with owner.begin() as c:
        c.execute(text("UPDATE invites SET expires_at = now() - interval '1 second'"))
    revoked = invite(founder, "finance")
    assert founder.delete(f"/api/invites/{revoked['id']}").status_code == 204
    email = new_email()
    old = token_of(invite(founder, "finance", email=email))
    new = token_of(invite(founder, "finance", email=email))
    for token in (expired, token_of(revoked), old, "A" * 43):
        assert accept(app, token).status_code == 404
    assert accept(app, new).status_code == 201


def test_existing_accounts_cannot_be_invited(founder):
    _, me = join(founder, "finance")
    response = founder.post("/api/invites", json={"email": me["email"], "role": "finance"})
    assert response.status_code == 400


def test_a_team_role_needs_a_team(founder):
    response = founder.post("/api/invites", json={"email": new_email(), "role": "member"})
    assert response.status_code == 422
