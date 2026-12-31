"""Deleting data for good.

The founder deletes the whole business: every row it has. Anyone else deletes their own account: their
name, email, password and the words they said go, while tasks stay with the business. Copies already
sent to Notion, Slack or Google Calendar are in the business's own accounts and are not touched.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, insert, literal, select, text, update
from sqlalchemy.orm import Session

from app import audit
from app.models import (
    AgentToken,
    Command,
    Delivery,
    FollowUp,
    Integration,
    Invite,
    LoginAttempt,
    OAuthState,
    PasswordReset,
    ProposedAction,
    SpentQuota,
    Task,
    Team,
    User,
    UserSession,
    VoiceUse,
    Workspace,
    WorkspaceKey,
)

ERASED_DOMAIN = "@deleted.invalid"  # ".invalid" can never be a real address
ERASED_NAME = "Deleted person"


def erased_use(db: Session, kind: str, since: datetime) -> int:
    """What businesses that have since deleted themselves took from the shared key."""
    query = select(func.count()).select_from(SpentQuota)
    return db.scalar(query.where(SpentQuota.kind == kind, SpentQuota.created_at > since))


def _forget_checkpoints(db: Session, command_ids: list[uuid.UUID]) -> None:
    """LangGraph keeps what was asked in its own tables, filed under the command's id."""
    values = {"threads": [str(i) for i in command_ids]}
    db.execute(text("DELETE FROM checkpoints WHERE thread_id = ANY(:threads)"), values)
    db.execute(text("DELETE FROM checkpoint_blobs WHERE thread_id = ANY(:threads)"), values)
    db.execute(text("DELETE FROM checkpoint_writes WHERE thread_id = ANY(:threads)"), values)


def workspace(db: Session, workspace_id: uuid.UUID) -> None:
    """Removes a business completely. The caller commits."""
    # Nothing can be added to the business while this runs.
    db.execute(select(Workspace.id).where(Workspace.id == workspace_id).with_for_update())

    # The shared daily limit must still count what was used today.
    since = datetime.now(UTC) - timedelta(days=1)
    for kind, model in (("command", Command), ("voice", VoiceUse)):
        used = select(literal(kind), model.created_at).where(
            model.workspace_id == workspace_id, model.uses_server_key, model.created_at > since
        )
        db.execute(insert(SpentQuota).from_select(["kind", "created_at"], used))
    db.execute(delete(SpentQuota).where(SpentQuota.created_at <= since))

    people = select(User.id).where(User.workspace_id == workspace_id)
    emails = select(User.email).where(User.workspace_id == workspace_id)
    _forget_checkpoints(db, list(db.scalars(select(Command.id).where(Command.workspace_id == workspace_id))))
    db.execute(delete(UserSession).where(UserSession.user_id.in_(people)))
    db.execute(delete(LoginAttempt).where(LoginAttempt.email.in_(emails)))
    # Ordered so that nothing is removed while something else still points at it.
    for model in (
        Delivery,
        FollowUp,
        Task,
        ProposedAction,
        Command,
        VoiceUse,
        WorkspaceKey,
        AgentToken,
        Integration,
        OAuthState,
        Invite,
        PasswordReset,
        User,
        Team,
    ):
        db.execute(delete(model).where(model.workspace_id == workspace_id))
    db.execute(delete(Workspace).where(Workspace.id == workspace_id))
    db.execute(text("SELECT erase_audit(:id)"), {"id": workspace_id})


def person(db: Session, user: User) -> None:
    """Removes one person who is not the founder. The caller commits."""
    email, mine = user.email, list(db.scalars(select(Command.id).where(Command.user_id == user.id)))
    _forget_checkpoints(db, mine)
    cards = update(ProposedAction).where(ProposedAction.command_id.in_(mine))
    db.execute(
        cards.where(ProposedAction.state == "pending").values(state="rejected", decided_at=datetime.now(UTC))
    )
    db.execute(cards.values(notes=[]))
    db.execute(cards.where(ProposedAction.state == "rejected").values(payload={}))
    blank = update(Command).where(Command.id.in_(mine))
    db.execute(blank.values(text="", unclear=[], source="", asks=None))
    db.execute(update(Task).where(Task.assignee_id == user.id).values(assignee_id=None))
    for model in (UserSession, AgentToken, OAuthState, PasswordReset):
        db.execute(delete(model).where(model.user_id == user.id))
    db.execute(delete(Invite).where(Invite.email == email, Invite.workspace_id == user.workspace_id))
    db.execute(delete(LoginAttempt).where(LoginAttempt.email == email))

    user.email, user.name = f"deleted-{user.id}{ERASED_DOMAIN}", ERASED_NAME
    user.password_hash, user.is_active, user.team_id = "!", False, None  # "!" matches no password
    user.totp_enabled, user.totp_sealed, user.totp_last_step, user.backup_codes = False, None, 0, []
    db.flush()
    db.execute(text("SELECT redact_audit(:email)"), {"email": email})
    audit.record(db, user.workspace_id, user.id, "account.erased")
