import hashlib
import secrets


def new_token() -> str:
    """A 256-bit random value, safe in URLs."""
    return secrets.token_urlsafe(32)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
