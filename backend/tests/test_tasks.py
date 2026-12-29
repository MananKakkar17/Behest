"""Who sees which task and may change what, including guessing another task's id."""

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from tests.conftest import browser, join, signup, team_id
from tests.fake_model import followup, task
from tests.test_commands import approve, cards

FINANCE_FIELDS = {
    "id",
    "title",
    "amount",
    "vendor",
    "due_date",
    "overdue",
    "status",
    "payment_status",
    "editable",
}


def make(founder, title, team="Marketing", **more) -> dict:
    founder.app.state.model.actions = [task(title=title, team=team, **more)]
    [card] = cards(founder)
    assert approve(founder, card).status_code == 200
    return by_title(founder, title)


def by_title(client, title) -> dict:
    return next(t for t in tasks(client) if t["title"] == title)


def tasks(client, query="") -> list[dict]:
    client.app.state.limiter.reset()
    response = client.get(f"/api/tasks{query}")
    assert response.status_code == 200, response.text
    return response.json()


def edit(client, task_id, **changes):
    client.app.state.limiter.reset()
    return client.patch(f"/api/tasks/{task_id}", json=changes)


@pytest.fixture
def company(founder):
    lead, _ = join(founder, "team_lead", "Marketing")
    member, joined = join(founder, "member", "Marketing")
    finance, _ = join(founder, "finance")
    mine = make(founder, "Member's post")
    make(founder, "Sales call", team="Sales")
    bill = make(founder, "Printer bill", team="Sales")
    assert edit(founder, mine["id"], assignee_id=joined["id"]).status_code == 200
    changed = edit(founder, bill["id"], amount="1500.50", vendor="PrintCo", notes="margin is thin")
    assert changed.status_code == 200, changed.text
    return {
        "founder": founder,
        "lead": lead,
        "member": member,
        "finance": finance,
        "mine": mine,
        "bill": bill,
    }


def test_each_role_sees_only_its_own_slice(company):
    titles = {role: {t["title"] for t in tasks(company[role])} for role in ("founder", "lead", "member")}
    assert titles["founder"] == {"Member's post", "Sales call", "Printer bill"}
    assert titles["lead"] == {"Member's post"}
    assert titles["member"] == {"Member's post"}
    assert [t["title"] for t in tasks(company["finance"])] == ["Printer bill"]


def test_finance_is_sent_only_its_fields(company):
    finance = company["finance"]
    [bill] = tasks(finance)
    assert set(bill) == FINANCE_FIELDS
    assert (bill["amount"], bill["vendor"], bill["editable"]) == ("1500.50", "PrintCo", ["payment_status"])
    paid = edit(finance, bill["id"], payment_status="paid")
    assert paid.status_code == 200 and set(paid.json()) == FINANCE_FIELDS
    assert "margin is thin" not in paid.text
    # A filter cannot be used to find out which team a bill belongs to.
    assert len(tasks(finance, f"?team_id={team_id(company['founder'], 'Marketing')}")) == 1


def test_the_founder_can_put_a_task_in_finance_without_an_amount(company):
    founder, finance = company["founder"], company["finance"]
    edit(founder, company["mine"]["id"], for_finance=True)
    assert {t["title"] for t in tasks(finance)} == {"Member's post", "Printer bill"}


@pytest.mark.parametrize(
    ("role", "change"),
    [
        ("member", {"title": "Mine now"}),
        ("member", {"assignee_id": None}),
        ("member", {"amount": "1"}),
        ("member", {"payment_status": "paid"}),
        ("lead", {"payment_status": "paid"}),
        ("lead", {"team_id": str(uuid.uuid4())}),
    ],
)
def test_a_role_cannot_change_fields_that_are_not_its_own(company, role, change):
    response = edit(company[role], company["mine"]["id"], **change)
    assert response.status_code == 403, response.text
    assert by_title(company["founder"], "Member's post")["payment_status"] == "unpaid"


@pytest.mark.parametrize("change", [{"amount": "1"}, {"status": "done"}, {"title": "x"}, {"notes": "x"}])
def test_finance_can_change_nothing_but_payment(company, change):
    assert edit(company["finance"], company["bill"]["id"], **change).status_code == 403


def test_guessing_another_tasks_id_finds_nothing(company):
    for role in ("lead", "member"):
        response = edit(company[role], company["bill"]["id"], status="done")
        assert response.status_code == 404, response.text
    assert edit(company["finance"], company["mine"]["id"], payment_status="paid").status_code == 404
    other = browser(company["founder"].app)
    signup(other, workspace="Other")
    assert edit(other, company["bill"]["id"], status="done").status_code == 404
    assert tasks(other) == []


def test_members_and_leads_move_their_work_along(company):
    mine = company["mine"]["id"]
    assert edit(company["member"], mine, status="in_progress").status_code == 200
    assert edit(company["lead"], mine, priority="high", title="Reel").status_code == 200
    assert by_title(company["founder"], "Reel")["status"] == "in_progress"


def test_a_lead_can_only_assign_inside_their_team(company):
    founder = company["founder"]
    _, seller = join(founder, "member", "Sales")
    stranger = browser(founder.app)
    outsider = signup(stranger, workspace="Other")
    for person in (seller["id"], outsider["id"], str(uuid.uuid4())):
        assert edit(company["lead"], company["mine"]["id"], assignee_id=person).status_code == 422
    assert edit(founder, company["mine"]["id"], assignee_id=outsider["id"]).status_code == 422


@pytest.mark.parametrize(
    "change",
    [
        {"title": ""},
        {"title": None},
        {"title": "two\nlines"},
        {"status": "deleted"},
        {"priority": None},
        {"amount": "-1"},
        {"amount": "1e20"},
        {"due_date": "2020-01-01"},
        {"notes": "a\x00b"},
        {"notes": "x" * 2001},
        {"team_id": str(uuid.uuid4())},
        {"workspace_id": str(uuid.uuid4())},
        {"created_by": str(uuid.uuid4())},
    ],
)
def test_bad_edits_are_refused(company, change):
    assert edit(company["founder"], company["mine"]["id"], **change).status_code == 422


def test_an_edit_is_recorded_without_its_private_contents(company, owner):
    edit(company["founder"], company["mine"]["id"], notes="salary is 40000", amount="99")
    with owner.connect() as c:
        rows = c.execute(
            text("SELECT target, detail::text FROM audit_log WHERE action = 'task.updated'")
        ).all()
    assert any('"notes"' in detail for _, detail in rows)
    assert not any("40000" in target + detail for target, detail in rows)


def test_the_list_puts_overdue_first_and_finished_last(founder, owner):
    for title, priority in [("low", "low"), ("high", "high"), ("late", "low"), ("finished", "high")]:
        make(founder, title, priority=priority)
    with owner.begin() as c:
        c.execute(
            text("UPDATE tasks SET due_date = :d WHERE title = 'late'"), {"d": date.today() - timedelta(9)}
        )
    edit(founder, by_title(founder, "finished")["id"], status="done")
    assert [t["title"] for t in tasks(founder)] == ["late", "high", "low", "finished"]
    assert by_title(founder, "late")["overdue"] is True
    assert [t["title"] for t in tasks(founder, "?show=done")] == ["finished"]
    assert [t["title"] for t in tasks(founder, "?show=active")] == ["late", "high", "low"]
    assert tasks(founder, "?mine=true") == []


def test_follow_up_dates_are_shown_on_the_task(founder):
    founder.app.state.model.actions = [task(due_phrase="next week"), followup(when_phrase="two days later")]
    first, second = cards(founder)
    assert second["payload"]["due_date"] > first["payload"]["due_date"]
    approve(founder, first)
    approve(founder, second)
    assert tasks(founder)[0]["followups"] == [second["payload"]["due_date"]]
