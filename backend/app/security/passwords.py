from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError

# OWASP's Argon2id minimum (19 MiB, 2 passes). The library default of 64 MiB per hash
# could exhaust a 512 MB free server when several people sign in at once.
_hasher = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)

# Checked when the email is unknown, so both cases take about the same time.
_DUMMY_HASH = _hasher.hash("behest-timing-equaliser")

MIN_LENGTH = 12
MAX_LENGTH = 128

_COMMON = {
    "123456789012",
    "1234567890123",
    "password1234",
    "password12345",
    "passwordpassword",
    "qwertyuiop12",
    "qwerty123456",
    "iloveyou1234",
    "welcome12345",
    "admin1234567",
    "letmein123456",
    "abcdefghijkl",
    "111111111111",
    "000000000000",
    "password@123",
    "p@ssw0rd1234",
    "india@123456",
    "changeme1234",
}


def policy_problem(password: str, email: str) -> str | None:
    if not MIN_LENGTH <= len(password) <= MAX_LENGTH:
        return f"Use {MIN_LENGTH} to {MAX_LENGTH} characters"
    lowered = password.lower()
    if lowered in _COMMON or len(set(lowered)) < 5:
        return "That password is too easy to guess"
    local = email.split("@")[0].lower()
    if len(local) >= 4 and local in lowered:
        return "Do not put your email name in your password"
    return None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        _hasher.verify(password_hash or _DUMMY_HASH, password)
    except Argon2Error, InvalidHashError:
        return False
    return password_hash is not None
