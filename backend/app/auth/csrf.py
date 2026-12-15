"""Origin verification and double-submit CSRF defenses for cookie-authenticated endpoints.

CORS preflight checks and `SameSite=Lax` cookies reduce casual cross-origin risks
but MUST NOT be relied on as standalone CSRF defenses:
- Sibling subdomain attacks or permissive headers can weaken `SameSite` assumptions.
- Simple POST requests can reach handlers unless explicit CSRF tokens are verified.

Accordingly:
1. State-changing auth bootstrap routes (`POST /auth/login`, `POST /auth/register`) verify
   explicit `Origin` / `Referer` / `Sec-Fetch-Site` headers against the configured allowlist.
2. Authenticated state-changing routes (`POST /chat`, `POST /auth/logout`) require BOTH
   origin allowlist validation AND a constant-time `X-CSRF-Token` header matching the
   issued `fc_csrf` cookie (explicit double-submit token pattern).
"""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import Request

from app.auth.tokens import constant_time_equals
from app.core.config import ApplicationSettings

ALLOWED_SEC_FETCH_SITES: frozenset[str] = frozenset({"same-origin", "same-site", "none"})


class CSRFValidationError(RuntimeError):
    """Raised when origin verification or CSRF token matching fails."""


def _normalize_origin_header(raw_origin: str) -> str | None:
    """Extract canonical `scheme://netloc` from an Origin or Referer URL header."""
    cleaned = raw_origin.strip()
    if not cleaned or cleaned.lower() == "null":
        return None
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}".rstrip("/")


def validate_state_changing_origin(
    request: Request,
    settings: ApplicationSettings,
) -> None:
    """Verify browser `Origin`, `Referer`, and `Sec-Fetch-Site` headers against allowed origins.

    Note: Non-browser CLI/HTTP test requests that omit `Origin`, `Referer`, and
    `Sec-Fetch-Site` are allowed to proceed to double-submit CSRF / credential checks,
    whereas ANY present origin signal outside the strict allowlist fails closed with 403.
    """
    allowed_origins = {origin.lower().rstrip("/") for origin in settings.allowed_cors_origins}

    sec_fetch_site = request.headers.get("sec-fetch-site")
    if sec_fetch_site is not None:
        if sec_fetch_site.strip().lower() not in ALLOWED_SEC_FETCH_SITES:
            raise CSRFValidationError(
                "Cross-site browser request blocked by security policy."
            )

    raw_origin = request.headers.get("origin")
    if raw_origin is not None:
        normalized_origin = _normalize_origin_header(raw_origin)
        if normalized_origin is None or normalized_origin not in allowed_origins:
            raise CSRFValidationError(
                "Request Origin is not permitted by application security policy."
            )
        return

    raw_referer = request.headers.get("referer")
    if raw_referer is not None:
        normalized_referer_origin = _normalize_origin_header(raw_referer)
        if (
            normalized_referer_origin is None
            or normalized_referer_origin not in allowed_origins
        ):
            raise CSRFValidationError(
                "Request Referer origin is not permitted by application security policy."
            )


def validate_double_submit_csrf(
    request: Request,
    settings: ApplicationSettings,
) -> None:
    """Verify the `X-CSRF-Token` request header matches the `fc_csrf` cookie."""
    cookie_token = (request.cookies.get(settings.auth_csrf_cookie_name) or "").strip()
    header_token = (request.headers.get("x-csrf-token") or "").strip()

    if not cookie_token or not header_token:
        raise CSRFValidationError(
            "Missing CSRF protection token. Refresh your session and try again."
        )

    if not constant_time_equals(cookie_token, header_token):
        raise CSRFValidationError(
            "Invalid CSRF protection token. Refresh your session and try again."
        )
