"""Task lists and edits. Who sees a task, and which fields they may change, is decided here."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import Select, case, false, or_, select
from sqlalchemy.orm import Session

from app import audit, outbox
from app.actions import FURTHEST
from app.api.deps import Auth, current_auth
from app.db import get_db
from app.models import Delivery, FollowUp, Task, Team, User, Workspace
from app.outbox import TARGETS
from app.permissions import Role
from app.pipeline import today_in
from app.schemas import Input

router = APIRouter(prefix="/api", tags=["tasks"])

LIMIT = 200
PRIVATE = {
    "title",
    "assignee_id",
    "priority",
    "due_date",
    "status",
    "amount",
    "vendor",
    "for_finance",
    "notes",
}
# The fields each role may change on a task it can see. Anything not listed is refused.
EDITABLE: dict[str, frozenset[str]] = {
    Role.FOUNDER: frozenset(PRIVATE | {"team_id", "payment_status"}),
    Role.TEAM_LEAD: frozenset(PRIVATE),
    Role.MEMBER: frozenset({"status"}),
    Role.FINANCE: frozenset({"payment_status"}),
}


class DeliveryOut(BaseModel):
    """Where a copy of the task went, or why it has not yet."""

    id: uuid.UUID
    target: str
    state: str
    error: str
    url: str


class TaskOut(BaseModel):
    id: uuid.UUID
    title: str
    team_id: uuid.UUID
    team: str
    assignee_id: uuid.UUID | None
    assignee: str | None
    priority: str
    due_date: date | None
    overdue: bool
    status: str
    amount: Decimal | None
    vendor: str
    for_finance: bool
    payment_status: str
    notes: str
    followups: list[date]
    deliveries: list[DeliveryOut]
    editable: list[str]


class FinanceTaskOut(BaseModel):
    """Everything finance is sent. No notes, people or teams."""

    id: uuid.UUID
    title: str
    amount: Decimal | None
    vendor: str
    due_date: date | None
    overdue: bool
    status: str
    payment_status: str
    editable: list[str]


Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)]


class TaskPatch(Input):
    """Only the fields that are sent are changed."""

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = (
        None
    )
    team_id: uuid.UUID | None = None
    assignee_id: uuid.UUID | None = None
    priority: Literal["low", "medium", "high"] | None = None
    due_date: date | None = None
    status: Literal["open", "in_progress", "done"] | None = None
    amount: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] | None = None
    vendor: Line | None = None
    for_finance: bool | None = None
    payment_status: Literal["unpaid", "paid"] | None = None
    notes: Annotated[str, StringConstraints(max_length=2000)] | None = None

    @field_validator("title", "vendor")
    @classmethod
    def one_line(cls, value: str | None) -> str | None:
        if value is not None and not value.isprintable():
            raise ValueError("Remove hidden or control characters")
        return value

    @field_validator("notes")
    @classmethod
    def plain(cls, value: str | None) -> str | None:
        if (
            value is not None
            and not value.replace("\n", "").replace("\r", "").replace("\t", "").isprintable()
        ):
            raise ValueError("Remove hidden or control characters")
        return value


# These may be emptied by sending null. The rest must keep a value.
CLEARABLE = {"assignee_id", "due_date", "amount"}


def visible(user: User) -> Select:
    """Every query for tasks starts here, so a task outside this is "not found" everywhere."""
    query = select(Task).where(Task.workspace_id == user.workspace_id)
    if user.role == Role.FOUNDER:
        return query
    if user.role == Role.TEAM_LEAD:
        return query.where(Task.team_id == user.team_id)
    if user.role == Role.MEMBER:
        return query.where(Task.assignee_id == user.id)
    if user.role == Role.FINANCE:
        return query.where(or_(Task.amount.is_not(None), Task.for_finance))
    return query.where(false())


def ordered(query: Select, today: date) -> Select:
    """Unfinished first, then overdue, priority, due date and age."""
    return query.order_by(
        case((Task.status == "done", 1), else_=0),
        case((Task.due_date < today, 0), else_=1),
        case((Task.priority == "high", 0), (Task.priority == "medium", 1), else_=2),
        Task.due_date.asc().nulls_last(),
        Task.created_at,
        Task.id,
    )


def _today(db: Session, user: User) -> date:
    return today_in(db.get(Workspace, user.workspace_id).timezone)


def views(db: Session, user: User, tasks: list[Task], today: date) -> list[TaskOut] | list[FinanceTaskOut]:
    editable = sorted(EDITABLE.get(user.role, ()))

    def overdue(task: Task) -> bool:
        return task.status != "done" and task.due_date is not None and task.due_date < today

    if user.role == Role.FINANCE:
        return [
            FinanceTaskOut(
                id=t.id,
                title=t.title,
                amount=t.amount,
                vendor=t.vendor,
                due_date=t.due_date,
                overdue=overdue(t),
                status=t.status,
                payment_status=t.payment_status,
                editable=editable,
            )
            for t in tasks
        ]

    teams = dict(db.execute(select(Team.id, Team.name).where(Team.workspace_id == user.workspace_id)).all())
    people = dict(db.execute(select(User.id, User.name).where(User.workspace_id == user.workspace_id)).all())
    followups: dict[uuid.UUID, list[date]] = {}
    rows = db.execute(
        select(FollowUp.task_id, FollowUp.due_date)
        .where(FollowUp.task_id.in_([t.id for t in tasks]))
        .order_by(FollowUp.due_date)
    )
    for task_id, due in rows:
        followups.setdefault(task_id, []).append(due)
    deliveries: dict[uuid.UUID, list[DeliveryOut]] = {}
    sent = db.scalars(
        select(Delivery)
        .where(Delivery.task_id.in_([t.id for t in tasks]), Delivery.workspace_id == user.workspace_id)
        .order_by(Delivery.created_at, Delivery.kind)
    )
    for row in sent:
        if row.kind == "notion.update" and row.state == "done":
            continue  # the page itself is already listed
        out = DeliveryOut(id=row.id, target=TARGETS[row.kind], state=row.state, error=row.error, url=row.url)
        deliveries.setdefault(row.task_id, []).append(out)
    return [
        TaskOut(
            id=t.id,
            title=t.title,
            team_id=t.team_id,
            team=teams[t.team_id],
            assignee_id=t.assignee_id,
            assignee=people.get(t.assignee_id),
            priority=t.priority,
            due_date=t.due_date,
            overdue=overdue(t),
            status=t.status,
            amount=t.amount,
            vendor=t.vendor,
            for_finance=t.for_finance,
            payment_status=t.payment_status,
            notes=t.notes,
            followups=followups.get(t.id, []),
            deliveries=deliveries.get(t.id, []),
            editable=editable,
        )
        for t in tasks
    ]


@router.get("/tasks")
def list_tasks(
    show: Literal["active", "done", "all"] = "all",
    team_id: uuid.UUID | None = None,
    mine: Annotated[bool, Query()] = False,
    auth: Auth = Depends(current_auth),
    db: Session = Depends(get_db),
):
    user = auth.user
    today = _today(db, user)
    query = visible(user)
    if show != "all":
        done = Task.status == "done"
        query = query.where(done if show == "done" else ~done)
    # Filters only narrow what the role already sees. Finance is never told about teams or people.
    if user.role != Role.FINANCE:
        if team_id:
            query = query.where(Task.team_id == team_id)
        if mine:
            query = query.where(Task.assignee_id == user.id)
    tasks = list(db.scalars(ordered(query, today).limit(LIMIT)))
    return views(db, user, tasks, today)


@router.patch("/tasks/{task_id}")
def edit_task(
    task_id: uuid.UUID,
    body: TaskPatch,
    request: Request,
    auth: Auth = Depends(current_auth),
    db: Session = Depends(get_db),
):
    user = auth.user
    task = db.scalar(visible(user).where(Task.id == task_id).with_for_update())
    if task is None:
        raise HTTPException(404, "That task was not found")
    sent = body.model_dump(exclude_unset=True)
    if not set(sent) <= EDITABLE.get(user.role, frozenset()):
        raise HTTPException(403, "You cannot change that on this task")
    for field, value in sent.items():
        if value is None and field not in CLEARABLE:
            raise HTTPException(422, [{"field": field, "message": "This cannot be empty"}])
    changed = {field: value for field, value in sent.items() if getattr(task, field) != value}
    today = _today(db, user)

    if "team_id" in changed:
        team = db.scalar(
            select(Team.id).where(Team.id == changed["team_id"], Team.workspace_id == user.workspace_id)
        )
        if team is None:
            raise HTTPException(422, [{"field": "team_id", "message": "Unknown team"}])
    if changed.get("assignee_id"):
        person = db.scalar(
            select(User).where(
                User.id == changed["assignee_id"], User.workspace_id == user.workspace_id, User.is_active
            )
        )
        if person is None or (user.role != Role.FOUNDER and person.team_id != user.team_id):
            raise HTTPException(
                422, [{"field": "assignee_id", "message": "Choose someone you can give tasks to"}]
            )
    due = changed.get("due_date")
    if due and not (today <= due <= today + FURTHEST):
        raise HTTPException(
            422, [{"field": "due_date", "message": "Pick a date from today onwards, within five years"}]
        )

    for field, value in changed.items():
        setattr(task, field, value)
    if changed:
        # Names of the fields only: notes and amounts do not belong in the activity record.
        audit.record(db, user.workspace_id, user.id, "task.updated", task.title, fields=sorted(changed))
        outbox.for_task_change(db, task, set(changed))
    db.commit()
    request.app.state.worker.wake()
    seen = db.scalar(visible(user).where(Task.id == task_id))
    if seen is None:  # finance just unflagged it, or it moved out of their view
        raise HTTPException(404, "That task was not found")
    return views(db, user, [seen], today)[0]


@router.post("/deliveries/{delivery_id}/retry", status_code=204)
def retry_delivery(
    delivery_id: uuid.UUID,
    request: Request,
    auth: Auth = Depends(current_auth),
    db: Session = Depends(get_db),
):
    """Sends again, after a failure or when nobody knows whether it arrived."""
    user = auth.user
    if user.role not in (Role.FOUNDER, Role.TEAM_LEAD):
        raise HTTPException(403, "You do not have access to this")
    request.app.state.limiter.check(f"retry:{user.id}", 10, 60)
    row = db.scalar(
        select(Delivery)
        .where(Delivery.id == delivery_id, Delivery.workspace_id == user.workspace_id)
        .with_for_update()
    )
    # A delivery is only reachable through a task this person can see.
    if row is None or db.scalar(visible(user).where(Task.id == row.task_id)) is None:
        raise HTTPException(404, "That was not found")
    if row.state not in ("failed", "unknown"):
        raise HTTPException(409, "That is not waiting to be sent again")
    row.state, row.attempts, row.error, row.next_try = "pending", 0, "", datetime.now(UTC)
    target = TARGETS[row.kind]
    audit.record(db, user.workspace_id, user.id, "delivery.retried", target)
    db.commit()
    request.app.state.worker.wake()
    return Response(status_code=204)
