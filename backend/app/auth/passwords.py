"""Argon2id password hashing, constant-effort timing mitigation, and passphrase validation.

Design choices:
- Uses Argon2id via `argon2-cffi` (`argon2.Type.ID`), the current OWASP-recommended
  memory-hard password hashing algorithm resistant to both GPU and side-channel attacks.
- Allows spaces and multi-word passphrases cleanly without imposing frustrating symbol/case rules,
  enforcing length bounds (`10..128` chars) and rejecting whitespace-only passwords.
"""

from __future__ import annotations

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_PASSWORD_LENGTH: int = 10
MAX_PASSWORD_LENGTH: int = 128

# Explicit OWASP-aligned Argon2id parameters (time_cost=3, 64 MiB memory, 4 threads).
_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

# Precomputed dummy Argon2id digest used during unknown/inactive login attempts so an
# attacker cannot easily distinguish registered vs. unregistered emails via timing.
_DUMMY_ARGON2ID_HASH: str = _PASSWORD_HASHER.hash("finance-copilot-dummy-timing-guard")


class PasswordValidationError(ValueError):
    """Raised when a candidate password violates length or blankness bounds."""


def validate_password_policy(candidate_password: str) -> str:
    """Validate password length bounds while allowing multi-word passphrases and Unicode.

    Preserves exact password bytes (does not strip meaningful spaces inside a passphrase),
    while rejecting passwords composed strictly of whitespace.
    """
    if not isinstance(candidate_password, str):
        raise PasswordValidationError("Password must be a text value.")
    if not candidate_password.strip():
        raise PasswordValidationError("Password cannot be blank or whitespace-only.")
    if len(candidate_password) < MIN_PASSWORD_LENGTH:
        raise PasswordValidationError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
        )
    if len(candidate_password) > MAX_PASSWORD_LENGTH:
        raise PasswordValidationError(
            f"Password cannot exceed {MAX_PASSWORD_LENGTH} characters."
        )
    return candidate_password


def hash_password(plaintext_password: str) -> str:
    """Hash a plaintext password using Argon2id and return the encoded PHC hash string."""
    validated = validate_password_policy(plaintext_password)
    return _PASSWORD_HASHER.hash(validated)


def verify_password(stored_hash: str, candidate_password: str) -> bool:
    """Verify a candidate password against a stored Argon2id hash safely."""
    if not stored_hash or not candidate_password:
        return False
    try:
        return bool(_PASSWORD_HASHER.verify(stored_hash, candidate_password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_dummy_password(candidate_password: str) -> None:
    """Run an equivalent Argon2id verification against a dummy digest to equalize timing."""
    try:
        _PASSWORD_HASHER.verify(_DUMMY_ARGON2ID_HASH, candidate_password or "dummy")
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return None
