import hashlib
import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit, two_step
from app.api.deps import Auth, current_auth, end_session, start_session
from app.db import get_db
from app.models import AgentToken, LoginAttempt, PasswordReset, Team, User, UserSession, Workspace
from app.permissions import Role, permissions_for
from app.schemas import LoginIn, MeOut, PasswordChangeIn, SignupIn, TeamOut
from app.security import captcha, passwords
from app.security.client import client_ip

router = APIRouter(prefix="/api/auth", tags=["auth"])
log = logging.getLogger("behest.security")

DEFAULT_TEAMS = ("Marketing", "Sales", "Finance")
CAPTCHA_AFTER = 2
LOCK_AFTER = 5
LOCK_WINDOW = timedelta(minutes=15)
EMAIL_LOCK_AFTER = 20
EMAIL_WINDOW = timedelta(hours=1)
SIGNUP_REFUSED = "Could not create an account with these details"


def me_payload(db: Session, user: User, session: UserSession) -> MeOut:
    workspace = db.get(Workspace, user.workspace_id)
    team = db.get(Team, user.team_id) if user.team_id else None
    return MeOut(
        id=user.id,
        name=user.name,
        email=user.email,
        role=user.role,
        team=TeamOut(id=team.id, name=team.name) if team else None,
        workspace_name=workspace.name,
        timezone=workspace.timezone,
        permissions=sorted(permissions_for(user.role)),
        csrf_token=session.csrf_token,
        two_step=user.totp_enabled,
        backup_codes_left=len(user.backup_codes),
    )


def _email_tag(email: str) -> str:
    """For logs: enough to correlate, without writing the address down."""
    return hashlib.sha256(email.encode()).hexdigest()[:12]


@router.get("/config")
def config(request: Request) -> dict:
    return {"captcha_site_key": request.app.state.settings.turnstile_site_key or None}


@router.post("/signup", response_model=MeOut, status_code=201)
def signup(body: SignupIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = client_ip(request)
    limiter = request.app.state.limiter
    limiter.check(f"signup:{ip}", 5, 3600)
    limiter.check("signup:everyone", 50, 3600)
    if body.website:
        raise HTTPException(400, SIGNUP_REFUSED)
    if not captcha.verify_captcha(request.app.state.settings, body.captcha_token, ip):
        raise HTTPException(400, "Complete the “I am human” check and try again")
    if problem := passwords.policy_problem(body.password, body.email):
        raise HTTPException(422, [{"field": "password", "message": problem}])
    password_hash = passwords.hash_password(body.password)
    if db.scalar(select(User.id).where(User.email == body.email)):
        raise HTTPException(400, SIGNUP_REFUSED)

    workspace = Workspace(name=body.workspace_name, timezone=body.timezone)
    db.add(workspace)
    db.flush()
    db.add_all(Team(workspace_id=workspace.id, name=n) for n in DEFAULT_TEAMS)
    user = User(
        workspace_id=workspace.id,
        email=body.email,
        name=body.name,
        password_hash=password_hash,
        role=Role.FOUNDER,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(400, SIGNUP_REFUSED) from None
    session = start_session(request, response, db, user)
    audit.record(db, workspace.id, user.id, "workspace.created", workspace.name)
    db.commit()
    return me_payload(db, user, session)


@router.post("/login", response_model=MeOut)
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = client_ip(request)
    request.app.state.limiter.check(f"login:{ip}", 10, 60)
    wrong = HTTPException(401, "Wrong email or password")
    if body.website:
        raise wrong

    # One sign-in attempt per email at a time, so parallel guesses cannot skip past the lock.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:email))"), {"email": body.email})
    now = datetime.now(UTC)
    failures = select(func.count()).select_from(LoginAttempt).where(LoginAttempt.email == body.email)
    here = db.scalar(failures.where(LoginAttempt.ip == ip, LoginAttempt.created_at > now - LOCK_WINDOW))
    anywhere = db.scalar(failures.where(LoginAttempt.created_at > now - EMAIL_WINDOW))
    if here >= LOCK_AFTER or anywhere >= EMAIL_LOCK_AFTER:
        log.warning("login_locked email=%s", _email_tag(body.email))
        raise HTTPException(429, "Too many wrong passwords. Try again in 15 minutes.")
    if here >= CAPTCHA_AFTER and not captcha.verify_captcha(
        request.app.state.settings, body.captcha_token, ip
    ):
        raise HTTPException(400, "Complete the “I am human” check and try again")

    user = db.scalar(select(User).where(User.email == body.email))
    valid = passwords.verify_password(user.password_hash if user else None, body.password)
    if not (valid and user.is_active):
        db.add(LoginAttempt(email=body.email, ip=ip))
        if user:
            audit.record(db, user.workspace_id, user.id, "login.failed")
        db.commit()
        log.warning("login_failed email=%s", _email_tag(body.email))
        raise wrong

    if user.totp_enabled:
        # Asked for only after the password was right, so this tells a stranger nothing.
        if not body.code:
            raise HTTPException(401, [{"field": "code", "message": "Enter your two-step code"}])
        if not two_step.accept(db, request.app.state.vault, user, body.code):
            db.add(LoginAttempt(email=body.email, ip=ip))  # wrong codes count towards the lock
            audit.record(db, user.workspace_id, user.id, "login.failed")
            db.commit()
            log.warning("login_failed_second_step email=%s", _email_tag(body.email))
            raise HTTPException(401, [{"field": "code", "message": "That code did not work"}])

    db.execute(delete(LoginAttempt).where(LoginAttempt.email == body.email, LoginAttempt.ip == ip))
    db.execute(delete(LoginAttempt).where(LoginAttempt.created_at <= now - EMAIL_WINDOW))
    session = start_session(request, response, db, user)
    audit.record(db, user.workspace_id, user.id, "login.succeeded")
    db.commit()
    return me_payload(db, user, session)


@router.get("/me", response_model=MeOut)
def me(auth: Auth = Depends(current_auth), db: Session = Depends(get_db)):
    return me_payload(db, auth.user, auth.session)


@router.post("/logout", status_code=204)
def logout(
    request: Request, response: Response, auth: Auth = Depends(current_auth), db: Session = Depends(get_db)
):
    end_session(request, response, db)
    db.commit()


@router.post("/password", response_model=MeOut)
def change_password(
    body: PasswordChangeIn,
    request: Request,
    response: Response,
    auth: Auth = Depends(current_auth),
    db: Session = Depends(get_db),
):
    request.app.state.limiter.check(f"password:{auth.user.id}", 5, 900)
    user = db.get(User, auth.user.id)
    if not passwords.verify_password(user.password_hash, body.current_password):
        raise HTTPException(422, [{"field": "current_password", "message": "That is not your password"}])
    if problem := passwords.policy_problem(body.new_password, user.email):
        raise HTTPException(422, [{"field": "new_password", "message": problem}])
    user.password_hash = passwords.hash_password(body.new_password)
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))  # signs out other devices
    db.execute(delete(AgentToken).where(AgentToken.user_id == user.id))  # and disconnects assistants
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id))  # and any reset link
    session = start_session(request, response, db, user)
    audit.record(db, user.workspace_id, user.id, "password.changed")
    db.commit()
    return me_payload(db, user, session)
