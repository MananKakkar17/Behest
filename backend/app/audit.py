import uuid

from sqlalchemy.orm import Session

from app.models import AuditLog


def record(
    db: Session, workspace_id: uuid.UUID, actor_id: uuid.UUID | None, action: str, target: str = "", **detail
) -> None:
    """Add an audit row to the current transaction. Never pass passwords or tokens."""
    db.add(
        AuditLog(workspace_id=workspace_id, actor_id=actor_id, action=action, target=target, detail=detail)
    )
