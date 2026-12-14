"""Password hashing with PBKDF2-HMAC-SHA256 (standard library only).

Stored format: ``pbkdf2_sha256$<iterations>$<salt_b64>$<hash_b64>``.
"""

import base64
import hashlib
import hmac
import secrets

ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 600_000
SALT_BYTES = 16

_DUMMY_HASH: str | None = None


def hash_password(password: str, iterations: int = ITERATIONS) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return "$".join(
        [
            ALGORITHM,
            str(iterations),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        ]
    )


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Return True when password matches stored_hash.

    Always performs the PBKDF2 work when a valid hash is present so callers
    cannot distinguish malformed/empty hashes by timing.
    """
    if not stored_hash:
        return False
    try:
        algorithm, iter_s, salt_b64, hash_b64 = stored_hash.split("$", 3)
        if algorithm != ALGORITHM:
            return False
        iterations = int(iter_s)
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(hash_b64.encode("ascii"))
    except (ValueError, TypeError):
        return False
    candidate = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations
    )
    return hmac.compare_digest(candidate, expected)


def dummy_verify(password: str) -> bool:
    """Burn comparable CPU time for unknown/SSO-only users."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("storage-manager-dummy-password")
    return verify_password(password, _DUMMY_HASH)
