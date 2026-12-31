"""Which tasks a person may see, and in what order. Every query for tasks starts here."""

from datetime import date

from sqlalchemy import Select, case, false, or_, select

from app.models import Task, User
from app.permissions import Role


def visible(user: User) -> Select:
    """A task outside this is "not found" everywhere. An undone task is outside it for everyone."""
    query = select(Task).where(Task.workspace_id == user.workspace_id, Task.cancelled_at.is_(None))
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
