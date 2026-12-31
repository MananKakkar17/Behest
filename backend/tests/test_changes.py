"""Commands that change, list and undo tasks, and every way of reaching a task that is not yours."""

from sqlalchemy import text

from tests.conftest import browser, join, signup, team_id
from tests.fake_model import change, followup, show, task, undo
from tests.test_commands import approve, cards, command, count, reject
from tests.test_integrations import connect_google, connect_notion, connect_slack, drain


def post(client, path, **kwargs):
    client.app.state.limiter.reset()
    return client.post(f"/api{path}", **kwargs)


def say(client, *actions, words="do it") -> dict:
    client.app.state.model.actions = list(actions)
    response = command(client, words)
    assert response.status_code == 201, response.text
    return response.json()


def one(client, *actions) -> dict:
    [card] = say(client, *actions)["actions"]
    return card


def tasks(client) -> list[dict]:
    return client.get("/api/tasks").json()


def make(client, title="Influencer profile review", **more) -> dict:
    """Creates a task through the front door and returns the approved card."""
    [card] = say(client, task(title=title, **more))["actions"]
    done = approve(client, card)
    assert done.status_code == 200, done.text
    return done.json()["actions"][0]


def test_a_change_happens_only_after_approval(founder):
    make(founder)
    card = one(founder, change(status="done", priority="high", due_phrase="tomorrow"))
    assert card["type"] == "update_task" and card["about"] == "Influencer profile review"
    assert card["notes"] == [] and card["payload"]["task_id"] == tasks(founder)[0]["id"]
    assert (tasks(founder)[0]["status"], tasks(founder)[0]["priority"]) == ("open", "medium")

    assert approve(founder, card).status_code == 200
    [saved] = tasks(founder)
    assert (saved["status"], saved["priority"]) == ("done", "high") and saved["due_date"]
    assert founder.get("/api/audit").json()[0]["action"] == "task.updated"


def test_an_unclear_task_is_chosen_by_the_person_never_guessed(founder, owner):
    make(founder, "Influencer review for May")
    make(founder, "Influencer review for June")
    card = one(founder, change(status="done"))
    assert card["payload"]["task_id"] is None and "More than one" in card["notes"][0]
    refused = approve(founder, card)
    assert refused.status_code == 422 and refused.json()["detail"][0]["field"] == "task_id"

    nothing = one(founder, change("payroll", status="done"))
    assert nothing["payload"]["task_id"] is None and "No task matches" in nothing["notes"][0]

    june = next(t for t in tasks(founder) if t["title"].endswith("June"))
    assert approve(founder, card, task_id=june["id"]).status_code == 200
    assert {t["title"][-4:]: t["status"] for t in tasks(founder)} == {"June": "done", " May": "open"}


def test_a_change_that_changes_nothing_is_refused(founder):
    make(founder)
    card = one(founder, change(status="open"))
    assert approve(founder, card).status_code == 422
    empty = one(founder, change())
    assert "Say what to change" in empty["notes"][0] and approve(founder, empty).status_code == 422


def test_a_change_card_cannot_touch_money_or_notes(founder):
    make(founder)
    card = one(founder, change(status="done"))
    for extra in ({"amount": 1}, {"payment_status": "paid"}, {"title": "x"}, {"team_id": None}):
        assert approve(founder, card, **extra).status_code == 422
    assert tasks(founder)[0]["status"] == "open"


def test_nobody_reaches_a_task_they_cannot_see(founder, app):
    make(founder, "Influencer review", team="Marketing")
    hidden = tasks(founder)[0]["id"]
    lead, _ = join(founder, "team_lead", "Sales")
    stranger = browser(app)
    signup(stranger, email="other@example.com", workspace="Other")
    for person in (lead, stranger):
        card = one(person, change(status="done"))
        assert card["payload"]["task_id"] is None and card["about"] == ""
        assert approve(person, card, task_id=hidden).status_code == 422
    assert tasks(founder)[0]["status"] == "open"


def test_whats_on_my_list_is_answered_by_code_from_what_you_may_see(founder, app, owner):
    make(founder, "Late one", team="Sales", due_phrase="tomorrow")
    make(founder, "Today one", team="Marketing", due_phrase="today")
    make(founder, "Someday", team="Marketing", priority="low")
    with owner.begin() as c:
        c.execute(text("UPDATE tasks SET due_date = due_date - 9 WHERE title = 'Late one'"))

    def listed(client, **filters) -> list[str]:
        reply = say(client, show(**filters), words="what is on my list")
        assert reply["actions"] == []
        return [t["title"] for t in reply["answer"]["tasks"]]

    assert listed(founder) == ["Late one", "Today one", "Someday"]
    assert listed(founder, team="marketing") == ["Today one", "Someday"]
    assert listed(founder, due_phrase="overdue") == ["Late one"]
    assert listed(founder, due_phrase="today") == ["Late one", "Today one"]
    assert listed(founder, status="done") == []
    lead, _ = join(founder, "team_lead", "Marketing")
    assert listed(lead) == ["Today one", "Someday"] and listed(lead, team="Sales") == ["Today one", "Someday"]
    stranger = browser(app)
    signup(stranger, email="other@example.com", workspace="Other")
    assert listed(stranger) == []
    # The model was told team names and the words, and never a task's title.
    assert all(
        "Late one" not in str(seen) for seen in app.state.model.seen if seen[0] == "what is on my list"
    )


def test_undo_hides_the_task_and_deletes_nothing(founder, owner):
    founder.app.state.model.actions = [task(), followup()]
    first, second = cards(founder)
    approve(founder, first)
    approve(founder, second)

    done = post(founder, f"/actions/{first['id']}/undo")
    assert done.status_code == 200, done.text
    assert [(a["undone"], a["can_undo"]) for a in done.json()["actions"]] == [(True, False), (True, False)]
    assert tasks(founder) == []
    assert (count(owner, "tasks"), count(owner, "followups")) == (1, 1)
    assert founder.get("/api/audit").json()[0]["action"] == "action.undone"
    with owner.connect() as c:
        saved = str(c.execute(text("SELECT id FROM tasks")).scalar_one())
    founder.app.state.limiter.reset()
    assert founder.patch(f"/api/tasks/{saved}", json={"status": "done"}).status_code == 404
    assert post(founder, f"/actions/{first['id']}/undo").status_code == 409


def test_a_waiting_follow_up_is_dropped_with_its_task(founder, owner):
    founder.app.state.model.actions = [task(), followup()]
    first, second = cards(founder)
    approve(founder, first)
    view = post(founder, f"/actions/{first['id']}/undo").json()
    assert view["actions"][1]["state"] == "rejected"
    assert approve(founder, second).status_code == 409 and count(owner, "followups") == 0


def test_undo_by_command_takes_the_latest_or_the_one_named(founder):
    make(founder, "First job")
    make(founder, "Second job")
    card = one(founder, undo())
    assert card["type"] == "undo" and card["about"] == "the new task “Second job”"
    assert len(tasks(founder)) == 2
    assert approve(founder, card).status_code == 200
    assert [t["title"] for t in tasks(founder)] == ["First job"]

    named = one(founder, undo("first job"))
    reject(founder, named)
    assert len(tasks(founder)) == 1
    assert say(founder, undo("payroll"))["unclear"] == [
        "Nothing you approved in the last 24 hours matches “payroll”."
    ]


def test_two_undo_cards_for_one_thing_undo_it_once(founder):
    make(founder)
    first, second = one(founder, undo()), one(founder, undo())
    assert approve(founder, first).status_code == 200
    assert approve(founder, second).status_code == 422


def test_undoing_a_change_puts_back_what_was_there(founder):
    make(founder, due_phrase="tomorrow")
    before = tasks(founder)[0]
    card = one(founder, change(status="done", priority="high", due_phrase="next week"))
    approve(founder, card)
    assert post(founder, f"/actions/{card['id']}/undo").status_code == 200
    after = tasks(founder)[0]
    assert all(after[f] == before[f] for f in ("status", "priority", "due_date"))


def test_undo_never_overwrites_a_later_change(founder):
    make(founder)
    card = one(founder, change(priority="high"))
    approve(founder, card)
    founder.app.state.limiter.reset()
    founder.patch(f"/api/tasks/{tasks(founder)[0]['id']}", json={"priority": "low"})
    refused = post(founder, f"/actions/{card['id']}/undo")
    assert refused.status_code == 409 and tasks(founder)[0]["priority"] == "low"


def test_only_your_own_and_only_for_a_day(founder, app, owner):
    mine = make(founder)
    lead, _ = join(founder, "team_lead", "Marketing")
    stranger = browser(app)
    signup(stranger, email="other@example.com", workspace="Other")
    for person in (lead, stranger):
        assert post(person, f"/actions/{mine['id']}/undo").status_code == 404
        assert say(person, undo())["actions"] == []
    member, _ = join(founder, "member", "Marketing")
    assert post(member, f"/actions/{mine['id']}/undo").status_code == 403

    with owner.begin() as c:
        c.execute(text("UPDATE proposed_actions SET decided_at = decided_at - interval '25 hours'"))
    assert post(founder, f"/actions/{mine['id']}/undo").status_code == 409
    assert len(tasks(founder)) == 1


def test_paid_work_cannot_be_undone(founder, owner):
    mine = make(founder)
    with owner.begin() as c:
        c.execute(text("UPDATE tasks SET amount = 500, payment_status = 'paid'"))
    refused = post(founder, f"/actions/{mine['id']}/undo")
    assert refused.status_code == 409 and "paid" in refused.json()["detail"]


def connected(founder):
    connect_notion(founder)
    connect_slack(founder)
    connect_google(founder)
    founder.app.state.model.actions = [task(due_phrase="tomorrow"), followup()]
    first, second = cards(founder)
    approve(founder, first)
    approve(founder, second)
    return first


def test_undo_takes_the_copies_back_from_every_tool(founder):
    first = connected(founder)
    services = founder.app.state.services
    drain(founder.app)
    assert (len(services.pages), len(services.messages), len(services.events)) == (1, 1, 1)

    post(founder, f"/actions/{first['id']}/undo")
    drain(founder.app)
    assert services.pages[0]["in_trash"] is True and services.events == {}
    assert services.messages[-1]["text"] == "Cancelled: *Influencer review*"
    drain(founder.app)
    assert len(services.messages) == 2


def test_undo_before_anything_was_sent_sends_nothing(founder):
    first = connected(founder)
    services = founder.app.state.services
    post(founder, f"/actions/{first['id']}/undo")
    drain(founder.app)
    assert (services.pages, services.messages, services.events) == ([], [], {})


def test_a_page_whose_reply_was_lost_is_still_found_and_removed(founder):
    services = founder.app.state.services
    services.fail("/v1/pages", 500, after=True)
    first = connected(founder)
    drain(founder.app)
    assert len(services.pages) == 1
    post(founder, f"/actions/{first['id']}/undo")
    drain(founder.app)
    assert services.pages[0]["in_trash"] is True


def test_a_removal_that_fails_is_written_in_the_activity_record(founder):
    first = connected(founder)
    drain(founder.app)
    founder.app.state.services.refresh_error = "invalid_grant"
    post(founder, f"/actions/{first['id']}/undo")
    drain(founder.app)
    entry = next(a for a in founder.get("/api/audit").json() if a["action"] == "removal.failed")
    assert entry["target"] == "Influencer review (Google)"


def test_an_event_already_removed_by_hand_is_not_an_error(founder):
    first = connected(founder)
    drain(founder.app)
    founder.app.state.services.events.clear()
    post(founder, f"/actions/{first['id']}/undo")
    drain(founder.app)
    assert "removal.failed" not in [a["action"] for a in founder.get("/api/audit").json()]


def test_undoing_only_the_follow_up_keeps_the_task(founder):
    connected(founder)
    drain(founder.app)
    card = one(founder, undo())
    assert card["about"] == "the follow-up on “Influencer review”"
    approve(founder, card)
    drain(founder.app)
    [kept] = tasks(founder)
    assert kept["followups"] == [] and founder.app.state.services.events == {}
    assert "Calendar" not in [d["target"] for d in kept["deliveries"]]


def test_a_team_lead_moving_work_elsewhere_loses_the_right_to_undo_it(founder, owner):
    lead, _ = join(founder, "team_lead", "Marketing")
    mine = make(lead)
    with owner.begin() as c:
        c.execute(text("UPDATE tasks SET team_id = :t"), {"t": team_id(founder, "Sales")})
    assert post(lead, f"/actions/{mine['id']}/undo").status_code == 409
