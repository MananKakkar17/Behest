"""Taking back something you approved.

Nothing is deleted. An undone task or follow-up is marked as cancelled and hidden, the activity record
keeps both events, and copies already sent to other tools are removed by the outbox.

Only your own approvals, for a day. After that it is ordinary work: change it or mark it done.
"""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import outbox
from app.models import Command, FollowUp, ProposedAction, Task, User
from app.task_access import visible

WINDOW = timedelta(hours=24)
UNDOABLE = ("create_task", "create_followup", "update_task")
GONE = "That can no longer be undone."


def recent(db: Session, user: User) -> list[ProposedAction]:
    """This person's approvals that can still be undone, newest first."""
    query = (
        select(ProposedAction)
        .join(Command, Command.id == ProposedAction.command_id)
        .where(
            Command.workspace_id == user.workspace_id,
            Command.user_id == user.id,
            ProposedAction.state == "approved",
            ProposedAction.type.in_(UNDOABLE),
            ProposedAction.undone_at.is_(None),
            ProposedAction.decided_at > datetime.now(UTC) - WINDOW,
        )
        .order_by(ProposedAction.decided_at.desc(), ProposedAction.position.desc())
    )
    return list(db.scalars(query))


def can_undo(action: ProposedAction) -> bool:
    return (
        action.state == "approved"
        and action.type in UNDOABLE
        and action.undone_at is None
        and action.decided_at > datetime.now(UTC) - WINDOW
    )


def task_of(db: Session, action: ProposedAction) -> Task | None:
    """The task an approved card made or changed."""
    if action.type == "create_task":
        return db.scalar(select(Task).where(Task.action_id == action.id))
    if action.type == "create_followup":
        query = select(Task).join(FollowUp, FollowUp.task_id == Task.id)
        return db.scalar(query.where(FollowUp.action_id == action.id))
    return db.get(Task, uuid.UUID(action.payload["task_id"]))


def plain(value) -> str | None:
    """A field's value as it is kept in the undo record."""
    return None if value is None else str(value)


def apply(db: Session, user: User, action_id: uuid.UUID) -> str:
    """Takes one approval back and returns the task's title. The caller commits."""
    action = next((a for a in recent(db, user) if a.id == action_id), None)
    if action is None:
        raise HTTPException(409, GONE)
    db.refresh(action, with_for_update=True)
    task = task_of(db, action)
    # What the person may see can have changed since they approved it.
    if task is None or db.scalar(visible(user).where(Task.id == task.id).with_for_update()) is None:
        raise HTTPException(409, "That task is no longer there.")
    if action.undone_at is not None:
        raise HTTPException(409, GONE)
    now = datetime.now(UTC)

    if action.type == "create_task":
        if task.payment_status == "paid":
            raise HTTPException(409, "Finance has marked this paid, so it cannot be undone.")
        task.cancelled_at = now
        followups = list(
            db.scalars(select(FollowUp).where(FollowUp.task_id == task.id, FollowUp.cancelled_at.is_(None)))
        )
        for followup in followups:
            followup.cancelled_at = now
            db.get(ProposedAction, followup.action_id).undone_at = now
        # A follow-up still waiting for approval has nothing left to follow.
        waiting = select(ProposedAction).where(
            ProposedAction.depends_on == action.id, ProposedAction.state == "pending"
        )
        for card in db.scalars(waiting):
            card.state, card.decided_at = "rejected", now
        outbox.for_removed_task(db, task, followups)
    elif action.type == "create_followup":
        followup = db.scalar(select(FollowUp).where(FollowUp.action_id == action.id))
        followup.cancelled_at = now
        outbox.for_removed_followup(db, followup)
    else:
        before, after = action.undo["before"], action.undo["after"]
        if any(plain(getattr(task, field)) != value for field, value in after.items()):
            raise HTTPException(409, "It has changed since, so change it by hand instead.")
        for field, value in before.items():
            if field == "due_date" and value:
                value = datetime.fromisoformat(value).date()
            setattr(task, field, value)
        outbox.for_task_change(db, task, set(before))

    action.undone_at = now
    db.flush()
    return task.title
