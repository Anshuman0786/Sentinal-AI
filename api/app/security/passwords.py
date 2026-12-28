"""Password hashing (Argon2id via argon2-cffi) and password policy."""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.config import settings

_hasher = PasswordHasher()  # library defaults follow RFC 9106 low-memory profile
# Verified against when the account does not exist, so timing does not reveal it.
_DUMMY_HASH = _hasher.hash("sentinel-dummy-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def password_problem(password: str, *, email: str = "") -> str | None:
    """Return a human-readable policy violation, or None if acceptable."""
    if len(password) < settings.password_min_length:
        return f"Password must be at least {settings.password_min_length} characters"
    if len(password) > 256:
        return "Password must be at most 256 characters"
    if email and password.lower() in {email.lower(), email.split("@")[0].lower()}:
        return "Password must not be your email address"
    if len(set(password)) < 5:
        return "Password is too repetitive"
    return None
