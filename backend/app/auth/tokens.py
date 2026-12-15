"""Cryptographically random opaque session/CSRF token generation and SHA-256 digest helpers."""

from __future__ import annotations

import hashlib
import hmac
import secrets


def generate_opaque_token(num_bytes: int = 32) -> str:
    """Generate a URL-safe cryptographically random token (256-bit entropy by default)."""
    return secrets.token_urlsafe(num_bytes)


def hash_session_token(raw_token: str) -> str:
    """Hash an opaque cookie token with SHA-256 before database storage or lookup.

    Storing only a cryptographic digest guarantees that a read-only leak of the
    `user_sessions` table cannot directly hijack active user cookies.
    """
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def constant_time_equals(left_value: str, right_value: str) -> bool:
    """Compare two sensitive strings (such as CSRF tokens) in constant time."""
    return hmac.compare_digest(
        left_value.encode("utf-8"),
        right_value.encode("utf-8"),
    )
