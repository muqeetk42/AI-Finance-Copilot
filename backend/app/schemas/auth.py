"""Pydantic schemas for Phase 6.1 registration, login, session, and logout endpoints.

Security guarantees:
- Strict `extra="forbid"` rejects unexpected request fields (such as spoofed `user_id` or `role`).
- Public response schemas expose only safe account metadata and the CSRF partner token;
  plaintext passwords, Argon2id password hashes, raw session tokens, and token digests
  are NEVER serialized into any API response model.
"""

from __future__ import annotations

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict, Field


class RegisterRequest(BaseModel):
    """Validated account registration payload accepted by `POST /auth/register`."""

    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(
        ...,
        min_length=1,
        max_length=80,
        description="Public display name shown in the signed-in interface.",
    )
    email: str = Field(
        ...,
        min_length=3,
        max_length=320,
        description="Account email address used for authentication.",
    )
    password: str = Field(
        ...,
        min_length=10,
        max_length=128,
        description="Account password or multi-word passphrase (10-128 characters).",
    )


class LoginRequest(BaseModel):
    """Validated sign-in payload accepted by `POST /auth/login`."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(
        ...,
        min_length=3,
        max_length=320,
        description="Registered account email address.",
    )
    password: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Account password or passphrase.",
    )


class AuthUserResponse(BaseModel):
    """Sanitized public account profile returned by auth endpoints (never includes hashes)."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(..., description="Unique UUID identifier of the authenticated user.")
    email: str = Field(..., description="Canonical lowercase email address of the user.")
    display_name: str = Field(..., description="Display name of the authenticated user.")
    created_at: datetime = Field(..., description="Account creation timestamp (UTC).")


class AuthSessionResponse(BaseModel):
    """Response payload confirming an active authenticated cookie session plus CSRF token."""

    model_config = ConfigDict(extra="forbid")

    user: AuthUserResponse = Field(..., description="Public profile of the signed-in user.")
    csrf_token: str = Field(
        ...,
        description="Anti-CSRF token echoed back by browser clients via the `X-CSRF-Token` header.",
    )


class LogoutResponse(BaseModel):
    """Confirmation payload returned after revoking the active session cookie."""

    model_config = ConfigDict(extra="forbid")

    logged_out: bool = Field(
        default=True,
        description="True when the current session was revoked and cookies were cleared.",
    )
