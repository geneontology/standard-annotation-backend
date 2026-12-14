"""Protect requests that change state through a browser session from forgery.

A browser sends the session cookie with every request to SABE, including requests
that another site causes it to make. A state-changing request must therefore also
carry a CSRF value in the `X-CSRF-Token` header. The value is an HMAC of the session
secret, keyed by the application secret. A page on SABE reads it from
`GET /auth/session`. Another site can neither read that response nor compute the
value.

The value is derived as in OWASP's signed double-submit pattern. It reaches the
page in a response body rather than in a cookie, so no script ever reads a cookie:
https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html#signed-double-submit-cookie-recommended
"""

from hashlib import sha256
from hmac import compare_digest, new

from fastapi import Request

from standard_annotation_backend.domain.errors import ForbiddenError

SESSION_COOKIE = "sabe_session"
CSRF_HEADER = "X-CSRF-Token"
_CSRF_PREFIX = "sabe_csrf_"

CSRF_OPENAPI = {
    "parameters": [
        {
            "name": CSRF_HEADER,
            "in": "header",
            "required": True,
            "description": "The `csrf_token` value returned by `GET /auth/session`.",
            "schema": {"type": "string"},
        }
    ]
}
"""Declare the CSRF header, which `require_session_csrf` reads directly."""


class CsrfValidationError(ForbiddenError):
    """Refuse a session request that lacks the session's CSRF value."""

    code = "invalid_csrf_token"
    message = "Browser request could not be verified"


def session_csrf_token(raw_session: str, application_secret: str) -> str:
    """Derive the CSRF value bound to one browser session.

    Args:
        raw_session: Session secret from the session cookie.
        application_secret: Server secret that keys the HMAC.

    Returns:
        `sabe_csrf_` followed by the hexadecimal HMAC-SHA256 of the session secret.
    """
    digest = new(
        application_secret.encode(),
        raw_session.encode(),
        sha256,
    ).hexdigest()
    return _CSRF_PREFIX + digest


def require_session_csrf(request: Request) -> None:
    """Require the session's CSRF value in the request's `X-CSRF-Token` header.

    Args:
        request: Request that changes state through a browser session.

    Raises:
        CsrfValidationError: If the session cookie or the header is absent, or the
            header does not hold the session's CSRF value.
    """
    raw_session = request.cookies.get(SESSION_COOKIE)
    header_value = request.headers.get(CSRF_HEADER)
    if not raw_session or header_value is None:
        raise CsrfValidationError
    expected = session_csrf_token(
        raw_session, request.app.state.settings.application_secret
    )
    # Compare bytes: `compare_digest` rejects str values with non-ASCII characters.
    if not compare_digest(header_value.encode(), expected.encode()):
        raise CsrfValidationError


def require_csrf_if_session_cookie(request: Request) -> None:
    """Require the CSRF value only when the request carries a session cookie.

    Sign-out uses this check. A request with no session cookie has no session to
    protect, so it passes. A request with the cookie must still send the session's
    CSRF value, even when that session has already ended.

    Args:
        request: Request that ends a browser session.

    Raises:
        CsrfValidationError: If the request has a session cookie and its header does
            not hold the session's CSRF value.
    """
    if not request.cookies.get(SESSION_COOKIE):
        return
    require_session_csrf(request)
