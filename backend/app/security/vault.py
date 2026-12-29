"""Encrypts the secrets a business gives us, with AES-256-GCM.

The key comes from the SECRETS_KEY setting and is never stored in the database, so a copy of the
database alone cannot open anything. Each value is bound to its workspace: moved to another
workspace's row, it will not open.
"""

import base64
import binascii
import os
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NONCE = 12


class Unreadable(Exception):
    """Sealed with a key we no longer have, or changed after it was sealed."""


def parse_keys(value: str) -> list[bytes]:
    """One key, or several separated by commas while rotating: the first seals, all of them open."""
    keys = []
    for part in filter(None, (p.strip() for p in value.split(","))):
        try:
            key = base64.urlsafe_b64decode(part)
        except binascii.Error, ValueError:
            raise ValueError("SECRETS_KEY is not valid base64") from None
        if len(key) != 32:
            raise ValueError("SECRETS_KEY must be 32 random bytes, base64 encoded")
        keys.append(key)
    return keys


class Vault:
    def __init__(self, value: str) -> None:
        self._keys = parse_keys(value)

    @property
    def ready(self) -> bool:
        return bool(self._keys)

    def seal(self, workspace_id: uuid.UUID, secret: str) -> bytes:
        nonce = os.urandom(NONCE)
        return nonce + AESGCM(self._keys[0]).encrypt(nonce, secret.encode(), workspace_id.bytes)

    def open(self, workspace_id: uuid.UUID, sealed: bytes) -> str:
        for key in self._keys:
            try:
                return AESGCM(key).decrypt(sealed[:NONCE], sealed[NONCE:], workspace_id.bytes).decode()
            except InvalidTag:
                continue
        raise Unreadable("no key opens this value")
