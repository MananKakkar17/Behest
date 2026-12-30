"""A person's own account: two-step login and deleting their data.

Both ask for the password again, so that someone who finds an unlocked screen cannot do either.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import audit, erase, two_step
from app.api.auth import me_payload
from app.api.deps import Auth, current_auth, end_session, start_session
from app.api.integrations import withdraw
from app.db import get_db
from app.models import Integration, User, UserSession, Workspace
from app.permissions import Role
from app.schemas import Input, MeOut, Secret
from app.security import passwords, totp
from app.security.tokens import digest

router = APIRouter(prefix="/api/account", tags=["account"])
log = logging.getLogger("behest.security")


class PasswordIn(Input):
    password: Secret


class CodeIn(Input):
    code: str = Field(max_length=20)


class PasswordCodeIn(Input):
    password: Secret
    code: str = Field(max_length=20)


class DeleteIn(Input):
    password: Secret
    code: str | None = Field(None, max_length=20)
    confirm: str = Field("", max_length=80)  # the founder types the business's name


class SetupOut(BaseModel):
    secret: str
    uri: str


class EnabledOut(BaseModel):
    me: MeOut
    backup_codes: list[str]  # shown this once


def _limit(request: Request, auth: Auth) -> None:
    request.app.state.limiter.check(f"account:{auth.user.id}", 10, 900)


def _again(db: Session, auth: Auth, password: str) -> User:
    user = db.get(User, auth.user.id)
    if not passwords.verify_password(user.password_hash, password):
        raise HTTPException(422, [{"field": "password", "message": "That is not your password"}])
    return user


def _wrong_code() -> HTTPException:
    return HTTPException(422, [{"field": "code", "message": "That code did not work"}])


def _renew(request: Request, response: Response, db: Session, user: User):
    """Signs out every other device when the way of signing in changes."""
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))
    return start_session(request, response, db, user)


@router.post("/two-step/setup", response_model=SetupOut)
def set_up(
    body: PasswordIn, request: Request, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)
):
    """Makes a new secret. Nothing changes about signing in until a code from it is entered."""
    _limit(request, auth)
    vault = request.app.state.vault
    if not vault.ready:
        raise HTTPException(503, "This server cannot store keys yet: SECRETS_KEY is not set.")
    user = _again(db, auth, body.password)
    if user.totp_enabled:
        raise HTTPException(409, "Two-step login is already on")
    secret = totp.new_secret()
    user.totp_sealed = vault.seal(user.workspace_id, secret)
    db.commit()
    return SetupOut(secret=secret, uri=totp.uri(secret, user.email))


@router.post("/two-step/enable", response_model=EnabledOut)
def enable(
    body: CodeIn,
    request: Request,
    response: Response,
    auth: Auth = Depends(current_auth),
    db: Session = Depends(get_db),
):
    _limit(request, auth)
    user = db.get(User, auth.user.id)
    if user.totp_enabled or user.totp_sealed is None:
        raise HTTPException(409, "Start setting up two-step login again")
    if not (totp.SIX_DIGITS.fullmatch(body.code.replace(" ", ""))):
        raise _wrong_code()
    if not two_step.accept(db, request.app.state.vault, user, body.code):
        raise _wrong_code()
    codes = totp.new_backup_codes()
    user.totp_enabled = True
    user.backup_codes = [digest(totp.plain_backup(c)) for c in codes]
    session = _renew(request, response, db, user)
    audit.record(db, user.workspace_id, user.id, "two_step.enabled")
    db.commit()
    return EnabledOut(me=me_payload(db, user, session), backup_codes=codes)


@router.post("/two-step/disable", response_model=MeOut)
def disable(
    body: PasswordCodeIn,
    request: Request,
    response: Response,
    auth: Auth = Depends(current_auth),
    db: Session = Depends(get_db),
):
    _limit(request, auth)
    user = _again(db, auth, body.password)
    if not user.totp_enabled:
        raise HTTPException(409, "Two-step login is not on")
    if not two_step.accept(db, request.app.state.vault, user, body.code):
        raise _wrong_code()
    two_step.switch_off(user)
    session = _renew(request, response, db, user)
    audit.record(db, user.workspace_id, user.id, "two_step.disabled")
    db.commit()
    return me_payload(db, user, session)


@router.post("/delete", status_code=204)
def delete_my_data(
    body: DeleteIn,
    request: Request,
    response: Response,
    auth: Auth = Depends(current_auth),
    db: Session = Depends(get_db),
):
    """The founder removes the whole business; anyone else removes their own account."""
    _limit(request, auth)
    user = _again(db, auth, body.password)
    if user.totp_enabled and not two_step.accept(db, request.app.state.vault, user, body.code or ""):
        raise _wrong_code()

    if user.role == Role.FOUNDER:
        workspace = db.get(Workspace, user.workspace_id)
        if body.confirm.strip() != workspace.name:
            raise HTTPException(422, [{"field": "confirm", "message": "Type the business name exactly"}])
        connections = list(db.scalars(select(Integration).where(Integration.workspace_id == workspace.id)))
        for row in connections:
            withdraw(request.app, row)  # best effort, at Slack and Google
        workspace_id = workspace.id
        end_session(request, response, db)
        erase.workspace(db, workspace_id)
        db.commit()
        log.warning("workspace_erased workspace=%s", workspace_id)
    else:
        user_id = user.id
        end_session(request, response, db)
        erase.person(db, user)
        db.commit()
        log.warning("account_erased user=%s", user_id)
