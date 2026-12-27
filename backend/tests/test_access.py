"""Who can see and change what, inside one workspace and across two."""

import pytest

from tests.conftest import browser, invite, join, signup, team_id

# endpoint -> status each role must get
MATRIX = {
    ("GET", "/api/auth/me"): {"founder": 200, "team_lead": 200, "member": 200, "finance": 200},
    ("GET", "/api/teams"): {"founder": 200, "team_lead": 200, "member": 200, "finance": 200},
    ("GET", "/api/members"): {"founder": 200, "team_lead": 200, "member": 200, "finance": 200},
    ("GET", "/api/audit"): {"founder": 200, "team_lead": 403, "member": 403, "finance": 403},
    ("GET", "/api/invites"): {"founder": 200, "team_lead": 403, "member": 403, "finance": 403},
    ("POST", "/api/invites"): {"founder": 201, "team_lead": 403, "member": 403, "finance": 403},
}


@pytest.fixture
def people(founder):
    lead, _ = join(founder, "team_lead", "Marketing")
    member, _ = join(founder, "member", "Marketing")
    finance, _ = join(founder, "finance", "Finance")
    join(founder, "member", "Sales")
    return {"founder": founder, "team_lead": lead, "member": member, "finance": finance}


def test_role_matrix(people):
    for (method, path), expected in MATRIX.items():
        for role, status in expected.items():
            body = {"email": f"new-{role}@example.com", "role": "finance"} if method == "POST" else None
            response = people[role].request(method, path, json=body)
            assert response.status_code == status, f"{role} {method} {path}: {response.text}"


@pytest.mark.parametrize("role", ["team_lead", "member", "finance"])
def test_only_the_founder_changes_or_revokes(people, role):
    founder = people["founder"]
    target = founder.get("/api/members").json()[1]["id"]
    pending = invite(founder, "finance")["id"]
    actor = people[role]
    assert actor.patch(f"/api/members/{target}", json={"role": "finance"}).status_code == 403
    assert actor.delete(f"/api/invites/{pending}").status_code == 403


def test_member_list_is_limited_by_role(people):
    def seen(role):
        return people[role].get("/api/members").json()

    assert len(seen("founder")) == 5
    assert sorted(m["role"] for m in seen("team_lead")) == ["member", "team_lead"]
    assert sorted(m["role"] for m in seen("member")) == ["member", "team_lead"]
    assert [m["role"] for m in seen("finance")] == ["finance"]
    assert sum(m["email"] is not None for m in seen("member")) == 1  # only their own
    assert all(m["is_active"] is None for m in seen("team_lead"))


def test_the_founder_cannot_be_demoted_and_nobody_can_be_promoted_to_founder(people):
    founder = people["founder"]
    members = founder.get("/api/members").json()
    boss = next(m for m in members if m["role"] == "founder")
    other = next(m for m in members if m["role"] == "member")
    assert founder.patch(f"/api/members/{boss['id']}", json={"is_active": False}).status_code == 403
    assert founder.patch(f"/api/members/{other['id']}", json={"role": "founder"}).status_code == 422
    assert founder.patch(f"/api/members/{other['id']}", json={"role": None}).status_code == 422
    assert founder.patch(f"/api/members/{other['id']}", json={"team_id": None}).status_code == 422


def test_a_role_change_takes_effect_at_once(people):
    founder = people["founder"]
    me = people["team_lead"].get("/api/auth/me").json()
    assert founder.patch(f"/api/members/{me['id']}", json={"role": "finance"}).status_code == 200
    assert people["team_lead"].get("/api/auth/me").status_code == 401


def test_another_workspace_is_invisible_and_untouchable(people):
    founder = people["founder"]
    victim = founder.get("/api/members").json()[1]["id"]
    victims_invite = invite(founder, "finance")["id"]
    victims_team = team_id(founder, "Sales")

    stranger = browser(founder.app)
    signup(stranger, workspace="Rival")
    assert len(stranger.get("/api/members").json()) == 1
    assert stranger.get("/api/invites").json() == []
    assert [a["action"] for a in stranger.get("/api/audit").json()] == ["workspace.created"]
    assert victims_team not in {t["id"] for t in stranger.get("/api/teams").json()}
    assert stranger.patch(f"/api/members/{victim}", json={"is_active": False}).status_code == 404
    assert stranger.delete(f"/api/invites/{victims_invite}").status_code == 404
    body = {"email": "spy@example.com", "role": "member", "team_id": victims_team}
    assert stranger.post("/api/invites", json=body).status_code == 422
    assert founder.get("/api/members").status_code == 200
