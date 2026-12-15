"""Authentication, session, CSRF, and rate-limiting package for Finance Copilot."""

from app.auth.csrf import (
    CSRFValidationError,
    validate_double_submit_csrf,
    validate_state_changing_origin,
)
from app.auth.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    PasswordValidationError,
    hash_password,
    validate_password_policy,
    verify_dummy_password,
    verify_password,
)
from app.auth.rate_limit import AuthRateLimitError, InMemoryAuthRateLimiter
from app.auth.repository import (
    AuthRepository,
    DuplicateEmailError,
    PostgresAuthRepository,
    SessionRecord,
    SessionWithUser,
    UserRecord,
)
from app.auth.service import (
    AuthenticatedUser,
    AuthService,
    AuthSessionResult,
    InvalidCredentialsError,
    RegistrationConflictError,
    SessionInvalidError,
)
from app.auth.tokens import (
    constant_time_equals,
    generate_opaque_token,
    hash_session_token,
)

__all__ = [
    "AuthRateLimitError",
    "AuthRepository",
    "AuthService",
    "AuthSessionResult",
    "AuthenticatedUser",
    "CSRFValidationError",
    "DuplicateEmailError",
    "InMemoryAuthRateLimiter",
    "InvalidCredentialsError",
    "MAX_PASSWORD_LENGTH",
    "MIN_PASSWORD_LENGTH",
    "PasswordValidationError",
    "PostgresAuthRepository",
    "RegistrationConflictError",
    "SessionInvalidError",
    "SessionRecord",
    "SessionWithUser",
    "UserRecord",
    "constant_time_equals",
    "generate_opaque_token",
    "hash_password",
    "hash_session_token",
    "validate_double_submit_csrf",
    "validate_password_policy",
    "validate_state_changing_origin",
    "verify_dummy_password",
    "verify_password",
]
