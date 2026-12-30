"""Two-step login: checking a code, and switching the second step off.

Someone who has lost both their phone and their backup codes can only be helped from the server, with
`python -m app.two_step <email>`. There is no reset by email.
"""

import logging
import sys
import time

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.db import make_session_factory
from app.models import User, UserSession
from app.security import totp
from app.security.tokens import digest
from app.security.vault import Unreadable, Vault

log = logging.getLogger("behest.security")


def accept(db: Session, vault: Vault, user: User, code: str) -> bool:
    """True if the code is right. Each code works once. The caller commits."""
    db.refresh(user, with_for_update=True)  # two requests must not both spend one code
    typed = code.replace(" ", "")
    if totp.SIX_DIGITS.fullmatch(typed):
        try:
            secret = vault.open(user.workspace_id, user.totp_sealed or b"")
        except Unreadable, ValueError:  # a new key, or nothing stored
            log.error("two_step_unreadable user=%s", user.id)
            return False
        step = totp.matching_step(secret, typed, time.time(), user.totp_last_step)
        if step is None:
            return False
        user.totp_last_step = step
        return True
    spent = digest(totp.plain_backup(code))
    if spent not in user.backup_codes:
        return False
    user.backup_codes = [c for c in user.backup_codes if c != spent]
    audit.record(db, user.workspace_id, user.id, "two_step.backup_used")
    return True


def switch_off(user: User) -> None:
    user.totp_enabled, user.totp_sealed, user.totp_last_step, user.backup_codes = False, None, 0, []


def reset(sessions, email: str) -> bool:
    with sessions() as db:
        user = db.scalar(select(User).where(User.email == email.lower()))
        if user is None or not user.totp_enabled:
            return False
        switch_off(user)
        db.execute(delete(UserSession).where(UserSession.user_id == user.id))
        audit.record(db, user.workspace_id, None, "two_step.reset_by_server", user.email)
        db.commit()
    return True


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python -m app.two_step <email>")
    done = reset(make_session_factory(get_settings().database_url), sys.argv[1])
    print("Two-step login switched off." if done else "No account with two-step login has that email.")
