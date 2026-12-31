"""The action registry: every ability the app has is one entry here.

An entry says what it is called, who may use it, what a person may edit on its card and what runs when
it is approved. Nothing outside this table can run, whatever a model or a request says.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import outbox, undo
from app.models import FollowUp, ProposedAction, Task, Team, User
from app.permissions import Permission, Role
from app.task_access import visible

FURTHEST = timedelta(days=5 * 366)


class _Card(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TaskCard(_Card):
    title: str = Field(max_length=200)
    team_id: uuid.UUID
    assignee_id: uuid.UUID | None = None
    priority: Literal["low", "medium", "high"]
    due_date: date | None = None

    @field_validator("title")
    @classmethod
    def clean(cls, value: str) -> str:
        value = value.strip()
        if not value or not value.isprintable():
            raise ValueError("Enter a title")
        return value


class FollowUpCard(_Card):
    due_date: date


class ChangeCard(_Card):
    """Only what is filled in changes. Money, names and notes cannot be changed by a command."""

    task_id: uuid.UUID | None = None
    status: Literal["open", "in_progress", "done"] | None = None
    priority: Literal["low", "medium", "high"] | None = None
    due_date: date | None = None


class UndoCard(_Card):
    target_id: uuid.UUID


def _problem(field: str, message: str) -> HTTPException:
    return HTTPException(422, [{"field": field, "message": message}])


def _check_date(value: date | None, today: date) -> None:
    if value and not (today <= value <= today + FURTHEST):
        raise _problem("due_date", "Pick a date from today onwards, within five years")


def allowed_teams(db: Session, user: User) -> list[Team]:
    """The founder may add work to any team, a team lead only to their own."""
    query = select(Team).where(Team.workspace_id == user.workspace_id).order_by(Team.name)
    if user.role != Role.FOUNDER:
        query = query.where(Team.id == user.team_id)
    return list(db.scalars(query))


def check_task(db: Session, user: User, card: TaskCard, today: date, action: ProposedAction) -> None:
    if card.team_id not in {t.id for t in allowed_teams(db, user)}:
        raise _problem("team_id", "Choose a team you can add tasks to")
    if card.assignee_id:
        person = db.scalar(
            select(User).where(
                User.id == card.assignee_id, User.workspace_id == user.workspace_id, User.is_active
            )
        )
        if person is None or (user.role != Role.FOUNDER and person.team_id != user.team_id):
            raise _problem("assignee_id", "Choose someone you can give tasks to")
    _check_date(card.due_date, today)


def check_followup(db: Session, user: User, card: FollowUpCard, today: date, action: ProposedAction) -> None:
    task = db.scalar(select(Task).where(Task.action_id == action.depends_on))
    if task is None:
        raise HTTPException(409, "Approve the task before its follow-up")
    if task.cancelled_at is not None:
        raise HTTPException(409, "That task was undone")
    _check_date(card.due_date, today)


def _changes(task: Task, card: ChangeCard) -> dict:
    wanted = {"status": card.status, "priority": card.priority, "due_date": card.due_date}
    return {f: v for f, v in wanted.items() if v is not None and v != getattr(task, f)}


def check_change(db: Session, user: User, card: ChangeCard, today: date, action: ProposedAction) -> None:
    task = db.scalar(visible(user).where(Task.id == card.task_id))
    if task is None:
        raise _problem("task_id", "Choose a task")
    changes = _changes(task, card)
    if not changes:
        raise _problem("status", "Nothing would change. Pick a new status, priority or date.")
    _check_date(changes.get("due_date"), today)


def check_undo(db: Session, user: User, card: UndoCard, today: date, action: ProposedAction) -> None:
    if card.target_id not in {a.id for a in undo.recent(db, user)}:
        raise _problem("target_id", undo.GONE)


def run_task(db: Session, user: User, card: TaskCard, action: ProposedAction) -> str:
    task = Task(
        id=uuid.uuid4(),
        workspace_id=user.workspace_id,
        created_by=user.id,
        action_id=action.id,
        **card.model_dump(),
    )
    db.add(task)
    db.flush()
    outbox.for_new_task(db, task)  # saved in the same transaction as the task
    return card.title


def run_followup(db: Session, user: User, card: FollowUpCard, action: ProposedAction) -> str:
    task = db.scalars(select(Task).where(Task.action_id == action.depends_on)).one()
    followup = FollowUp(
        id=uuid.uuid4(),
        workspace_id=user.workspace_id,
        task_id=task.id,
        due_date=card.due_date,
        created_by=user.id,
        action_id=action.id,
    )
    db.add(followup)
    db.flush()
    outbox.for_followup(db, followup)
    return task.title


def run_change(db: Session, user: User, card: ChangeCard, action: ProposedAction) -> str:
    task = db.scalars(visible(user).where(Task.id == card.task_id).with_for_update()).one()
    changes = _changes(task, card)
    # Kept so that this can be undone, and so that undoing never overwrites a later change.
    action.undo = {
        "before": {f: undo.plain(getattr(task, f)) for f in changes},
        "after": {f: undo.plain(v) for f, v in changes.items()},
    }
    for field, value in changes.items():
        setattr(task, field, value)
    outbox.for_task_change(db, task, set(changes))
    return task.title


def run_undo(db: Session, user: User, card: UndoCard, action: ProposedAction) -> str:
    return undo.apply(db, user, card.target_id)


@dataclass(frozen=True)
class ActionType:
    permission: Permission
    level: Literal["approval"]  # nothing runs by itself yet
    card: type[_Card]
    check: Callable
    run: Callable
    audit_name: str


REGISTRY: dict[str, ActionType] = {
    "create_task": ActionType(
        Permission.CREATE_TASKS, "approval", TaskCard, check_task, run_task, "task.created"
    ),
    "create_followup": ActionType(
        Permission.CREATE_TASKS, "approval", FollowUpCard, check_followup, run_followup, "followup.created"
    ),
    "update_task": ActionType(
        Permission.CREATE_TASKS, "approval", ChangeCard, check_change, run_change, "task.updated"
    ),
    "undo": ActionType(Permission.CREATE_TASKS, "approval", UndoCard, check_undo, run_undo, "action.undone"),
}
