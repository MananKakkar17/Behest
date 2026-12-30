"""Re-encrypts every stored secret with the first key in SECRETS_KEY.

To change the key: set SECRETS_KEY=new,old, restart, run `python -m app.rotate_keys`, then set
SECRETS_KEY=new and restart. Nobody has to connect anything again.
"""

from sqlalchemy import select

from app.config import get_settings
from app.db import make_session_factory
from app.models import Integration, User, WorkspaceKey
from app.security.vault import Vault


def reseal(sessions, vault: Vault) -> int:
    """All or nothing: one value that will not open stops the run and changes none."""
    with sessions() as db:
        count = 0
        for model, column in ((WorkspaceKey, "encrypted"), (Integration, "sealed"), (User, "totp_sealed")):
            holds_one = getattr(model, column).is_not(None)
            for row in db.scalars(select(model).where(holds_one).with_for_update()):
                secret = vault.open(row.workspace_id, getattr(row, column))
                setattr(row, column, vault.seal(row.workspace_id, secret))
                count += 1
        db.commit()
    return count


if __name__ == "__main__":
    settings = get_settings()
    vault = Vault(settings.secrets_key.get_secret_value())
    print(f"Re-encrypted {reseal(make_session_factory(settings.database_url), vault)} stored secrets.")
