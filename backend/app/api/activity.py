from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Auth, require
from app.db import get_db
from app.models import AuditLog, User
from app.permissions import Permission
from app.schemas import AuditOut

router = APIRouter(prefix="/api", tags=["audit"])


@router.get("/audit", response_model=list[AuditOut])
def audit_log(auth: Auth = Depends(require(Permission.VIEW_AUDIT)), db: Session = Depends(get_db)):
    rows = db.execute(
        select(AuditLog, User.name)
        .outerjoin(User, User.id == AuditLog.actor_id)
        .where(AuditLog.workspace_id == auth.user.workspace_id)
        .order_by(AuditLog.id.desc())
        .limit(100)
    )
    return [
        AuditOut(id=a.id, actor=name or "System", action=a.action, target=a.target, created_at=a.created_at)
        for a, name in rows
    ]
