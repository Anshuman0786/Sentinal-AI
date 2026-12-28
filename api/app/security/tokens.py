"""Opaque random tokens. Only SHA-256 digests are ever stored."""

import hashlib
import hmac
import secrets

API_KEY_PREFIX = "snt_"


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    # Tokens carry >=256 bits of entropy, so an unsalted fast hash is sufficient.
    return hashlib.sha256(token.encode()).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def new_api_key() -> tuple[str, str, str]:
    """Return (plaintext key, display prefix, hash). The plaintext is shown once."""
    key = API_KEY_PREFIX + secrets.token_urlsafe(32)
    return key, key[:12], hash_token(key)
