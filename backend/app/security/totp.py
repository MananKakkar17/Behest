"""Time-based one-time codes (RFC 6238), as shown by authenticator apps, and backup codes.

The app and the server share a secret. Both take the number of 30-second steps since 1970, run it
through HMAC with that secret and keep six digits of the result, so they agree without talking.
"""

import base64
import hashlib
import hmac
import os
import re
from urllib.parse import quote, urlencode

STEP = 30  # seconds
DIGITS = 6
DRIFT = 1  # steps either side, for a phone clock that is slightly out
BACKUP_CODES = 8
SIX_DIGITS = re.compile(r"[0-9]{6}")


def new_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode()  # 160 bits, as the RFC advises


def code_at(secret: str, step: int) -> str:
    # SHA-1 is what authenticator apps expect. Its known weakness does not apply inside HMAC.
    mac = hmac.new(base64.b32decode(secret), step.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = int.from_bytes(mac[offset : offset + 4], "big") & 0x7FFFFFFF
    return f"{number % 10**DIGITS:0{DIGITS}d}"


def matching_step(secret: str, code: str, now: float, after: int) -> int | None:
    """The step this code belongs to, or None. Steps up to `after` were already used."""
    current = int(now // STEP)
    found = None
    for step in range(current - DRIFT, current + DRIFT + 1):
        if hmac.compare_digest(code_at(secret, step), code) and step > after:
            found = step
    return found


def uri(secret: str, email: str) -> str:
    """What the QR code holds."""
    query = urlencode({"secret": secret, "issuer": "Behest", "digits": DIGITS, "period": STEP})
    return f"otpauth://totp/Behest:{quote(email)}?{query}"


def new_backup_codes() -> list[str]:
    """For when the phone is lost. 50 random bits each; letters and 2 to 7 only, so none look alike."""
    codes = []
    for _ in range(BACKUP_CODES):
        text = base64.b32encode(os.urandom(7)).decode()[:10].lower()
        codes.append(f"{text[:5]}-{text[5:]}")
    return codes


def plain_backup(code: str) -> str:
    """The same code however it was typed."""
    return re.sub(r"[\s-]", "", code).lower()
