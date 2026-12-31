"""Teams, members and invitations. Every query is limited to the caller's workspace."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit, password_reset
from app.api.auth import me_payload
from app.api.deps import Auth, current_auth, require, start_session
from app.db import get_db
from app.erase import ERASED_DOMAIN
from app.models import AgentToken, Invite, LoginAttempt, PasswordReset, Team, User, UserSession, Workspace
from app.permissions import Permission, Role
from app.schemas import (
    InviteAcceptIn,
    InviteCreatedOut,
    InviteIn,
    InviteOut,
    InvitePreviewOut,
    InviteTokenIn,
    MemberOut,
    MemberPatch,
    MeOut,
    ResetAcceptIn,
    ResetLinkOut,
    ResetPreviewOut,
    TeamOut,
)
from app.security import passwords
from app.security.client import client_ip
from app.security.tokens import digest, new_token

router = APIRouter(prefix="/api", tags=["team"])

INVITE_LIFETIME = timedelta(days=3)
NEEDS_TEAM = {Role.TEAM_LEAD, Role.MEMBER}
BAD_INVITE = "This invitation is not valid. Ask for a new one."
manager = require(Permission.MANAGE_MEMBERS)


def _teams(db: Session, workspace_id: uuid.UUID) -> dict[uuid.UUID, TeamOut]:
    rows = db.scalars(select(Team).where(Team.workspace_id == workspace_id))
    return {t.id: TeamOut(id=t.id, name=t.name) for t in rows}


def _check_team(teams: dict, role: str, team_id: uuid.UUID | None) -> None:
    if team_id is not None and team_id not in teams:
        raise HTTPException(422, [{"field": "team_id", "message": "Unknown team"}])
    if team_id is None and role in NEEDS_TEAM:
        raise HTTPException(422, [{"field": "team_id", "message": "Choose a team for this role"}])


@router.get("/teams", response_model=list[TeamOut])
def list_teams(auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    return sorted(_teams(db, auth.user.workspace_id).values(), key=lambda t: t.name)


@router.get("/members", response_model=list[MemberOut])
def list_members(auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    me = auth.user
    query = select(User).where(User.workspace_id == me.workspace_id).order_by(User.created_at).limit(500)
    query = query.where(~User.email.endswith(ERASED_DOMAIN))
    if me.role != Role.FOUNDER:
        # Leads and members see their own team. Finance, and anyone without a team, sees only themselves.
        if me.role in NEEDS_TEAM and me.team_id:
            query = query.where(User.team_id == me.team_id, User.is_active)
        else:
            query = query.where(User.id == me.id)
    teams = _teams(db, me.workspace_id)
    founder = me.role == Role.FOUNDER
    return [
        MemberOut(
            id=u.id,
            name=u.name,
            role=u.role,
            team=teams.get(u.team_id),
            email=u.email if founder or me.role == Role.TEAM_LEAD or u.id == me.id else None,
            is_active=u.is_active if founder else None,
        )
        for u in db.scalars(query)
    ]


@router.patch("/members/{member_id}", response_model=MemberOut)
def update_member(
    member_id: uuid.UUID, body: MemberPatch, auth: Auth = Depends(manager), db: Session = Depends(get_db)
):
    workspace_id = auth.user.workspace_id
    member = db.scalar(select(User).where(User.id == member_id, User.workspace_id == workspace_id))
    if member is None or member.email.endswith(ERASED_DOMAIN):
        raise HTTPException(404, "Member not found")
    if member.role == Role.FOUNDER:
        raise HTTPException(403, "The founder's access cannot be changed here")

    changes = body.model_dump(exclude_unset=True)
    if any(changes.get(k, "") is None for k in ("role", "is_active")):
        raise HTTPException(422, [{"field": "role", "message": "This cannot be empty"}])
    teams = _teams(db, workspace_id)
    _check_team(teams, changes.get("role", member.role), changes.get("team_id", member.team_id))
    changes = {k: v for k, v in changes.items() if getattr(member, k) != v}
    if changes:
        for key, value in changes.items():
            setattr(member, key, value)
        # Their old sessions carry the old access, so end them.
        db.execute(delete(UserSession).where(UserSession.user_id == member.id))
        db.execute(delete(AgentToken).where(AgentToken.user_id == member.id))
        db.execute(delete(PasswordReset).where(PasswordReset.user_id == member.id))
        audit.record(
            db,
            workspace_id,
            auth.user.id,
            "member.updated",
            member.email,
            **{k: str(v) for k, v in changes.items()},
        )
        db.commit()
    return MemberOut(
        id=member.id,
        name=member.name,
        role=member.role,
        team=teams.get(member.team_id),
        email=member.email,
        is_active=member.is_active,
    )


@router.get("/invites", response_model=list[InviteOut])
def list_invites(auth: Auth = Depends(manager), db: Session = Depends(get_db)):
    teams = _teams(db, auth.user.workspace_id)
    rows = db.scalars(
        select(Invite)
        .where(
            Invite.workspace_id == auth.user.workspace_id,
            Invite.used_at.is_(None),
            Invite.expires_at > datetime.now(UTC),
        )
        .order_by(Invite.created_at)
    )
    return [
        InviteOut(id=i.id, email=i.email, role=i.role, team=teams.get(i.team_id), expires_at=i.expires_at)
        for i in rows
    ]


@router.post("/invites", response_model=InviteCreatedOut, status_code=201)
def create_invite(
    body: InviteIn, request: Request, auth: Auth = Depends(manager), db: Session = Depends(get_db)
):
    request.app.state.limiter.check(f"invite:{auth.user.id}", 20, 3600)
    workspace_id = auth.user.workspace_id
    teams = _teams(db, workspace_id)
    _check_team(teams, body.role, body.team_id)
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise HTTPException(400, "This email cannot be invited")
    # A new invitation replaces the old link for the same person.
    db.execute(
        delete(Invite).where(
            Invite.workspace_id == workspace_id, Invite.email == body.email, Invite.used_at.is_(None)
        )
    )
    token = new_token()
    invite = Invite(
        workspace_id=workspace_id,
        email=body.email,
        role=body.role,
        team_id=body.team_id,
        token_hash=digest(token),
        created_by=auth.user.id,
        expires_at=datetime.now(UTC) + INVITE_LIFETIME,
    )
    db.add(invite)
    audit.record(db, workspace_id, auth.user.id, "invite.created", body.email, role=body.role)
    db.commit()
    origin = request.app.state.settings.app_origin
    return InviteCreatedOut(
        id=invite.id,
        email=invite.email,
        role=invite.role,
        team=teams.get(invite.team_id),
        expires_at=invite.expires_at,
        # The part after # is never sent to a server, so the token stays out of access logs.
        link=f"{origin}/invite#{token}",
    )


@router.delete("/invites/{invite_id}", status_code=204)
def revoke_invite(invite_id: uuid.UUID, auth: Auth = Depends(manager), db: Session = Depends(get_db)):
    invite = db.scalar(
        select(Invite).where(
            Invite.id == invite_id,
            Invite.workspace_id == auth.user.workspace_id,
            Invite.used_at.is_(None),
        )
    )
    if invite is None:
        raise HTTPException(404, "Invitation not found")
    db.delete(invite)
    audit.record(db, auth.user.workspace_id, auth.user.id, "invite.revoked", invite.email)
    db.commit()


@router.post("/invites/lookup", response_model=InvitePreviewOut)
def lookup_invite(body: InviteTokenIn, request: Request, db: Session = Depends(get_db)):
    request.app.state.limiter.check(f"invite-lookup:{client_ip(request)}", 20, 60)
    invite = db.scalar(
        select(Invite).where(
            Invite.token_hash == digest(body.token),
            Invite.used_at.is_(None),
            Invite.expires_at > datetime.now(UTC),
        )
    )
    if invite is None:
        raise HTTPException(404, BAD_INVITE)
    workspace = db.get(Workspace, invite.workspace_id)
    return InvitePreviewOut(email=invite.email, role=invite.role, workspace_name=workspace.name)


@router.post("/invites/accept", response_model=MeOut, status_code=201)
def accept_invite(body: InviteAcceptIn, request: Request, response: Response, db: Session = Depends(get_db)):
    request.app.state.limiter.check(f"invite-accept:{client_ip(request)}", 10, 60)
    now = datetime.now(UTC)
    # Claim the invitation in one statement, so two people cannot both use the same link.
    invite = db.scalar(
        update(Invite)
        .where(Invite.token_hash == digest(body.token), Invite.used_at.is_(None), Invite.expires_at > now)
        .values(used_at=now)
        .returning(Invite)
    )
    if invite is None:
        raise HTTPException(404, BAD_INVITE)
    if problem := passwords.policy_problem(body.password, invite.email):
        db.rollback()
        raise HTTPException(422, [{"field": "password", "message": problem}])
    user = User(
        workspace_id=invite.workspace_id,
        team_id=invite.team_id,
        email=invite.email,
        name=body.name,
        role=invite.role,
        password_hash=passwords.hash_password(body.password),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(404, BAD_INVITE) from None
    session = start_session(request, response, db, user)
    audit.record(db, user.workspace_id, user.id, "invite.accepted", user.email)
    db.commit()
    return me_payload(db, user, session)


BAD_RESET = "This link is not valid. Ask for a new one."


@router.post("/members/{member_id}/reset-link", response_model=ResetLinkOut, status_code=201)
def create_reset_link(
    member_id: uuid.UUID, request: Request, auth: Auth = Depends(manager), db: Session = Depends(get_db)
):
    """For someone in your business who forgot their password. You pass the link on yourself."""
    request.app.state.limiter.check(f"reset:{auth.user.id}", 10, 3600)
    member = db.scalar(select(User).where(User.id == member_id, User.workspace_id == auth.user.workspace_id))
    if member is None or member.email.endswith(ERASED_DOMAIN):
        raise HTTPException(404, "Member not found")
    if member.role == Role.FOUNDER:
        raise HTTPException(403, "Change your own password on the Account screen")
    if not member.is_active:
        raise HTTPException(409, "Reactivate this person first")
    link, expires = password_reset.create(db, member, request.app.state.settings.app_origin)
    audit.record(db, member.workspace_id, auth.user.id, "password.link_created", member.email)
    db.commit()
    return ResetLinkOut(link=link, expires_at=expires)


def _open_reset(token: str):
    return (
        PasswordReset.token_hash == digest(token),
        PasswordReset.used_at.is_(None),
        PasswordReset.expires_at > datetime.now(UTC),
    )


@router.post("/resets/lookup", response_model=ResetPreviewOut)
def lookup_reset(body: InviteTokenIn, request: Request, db: Session = Depends(get_db)):
    request.app.state.limiter.check(f"reset-lookup:{client_ip(request)}", 20, 60)
    reset = db.scalar(select(PasswordReset).where(*_open_reset(body.token)))
    if reset is None:
        raise HTTPException(404, BAD_RESET)
    return ResetPreviewOut(email=db.get(User, reset.user_id).email)


@router.post("/resets/accept", status_code=204)
def accept_reset(body: ResetAcceptIn, request: Request, db: Session = Depends(get_db)):
    """Sets the new password. It does not sign anyone in, so two-step login still applies."""
    request.app.state.limiter.check(f"reset-accept:{client_ip(request)}", 10, 60)
    # Claimed in one statement, so a link works once even if it is opened twice at the same moment.
    reset = db.scalar(
        update(PasswordReset)
        .where(*_open_reset(body.token))
        .values(used_at=datetime.now(UTC))
        .returning(PasswordReset)
    )
    user = db.get(User, reset.user_id) if reset else None
    if user is None or not user.is_active:
        raise HTTPException(404, BAD_RESET)
    if problem := passwords.policy_problem(body.password, user.email):
        db.rollback()
        raise HTTPException(422, [{"field": "password", "message": problem}])
    user.password_hash = passwords.hash_password(body.password)
    for model in (UserSession, AgentToken):
        db.execute(delete(model).where(model.user_id == user.id))
    db.execute(delete(LoginAttempt).where(LoginAttempt.email == user.email))  # lifts a lock
    audit.record(db, user.workspace_id, user.id, "password.reset", user.email)
    db.commit()
