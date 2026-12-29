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

from app import outbox
from app.models import FollowUp, ProposedAction, Task, Team, User
from app.permissions import Permission, Role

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
    _check_date(card.due_date, today)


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
}
