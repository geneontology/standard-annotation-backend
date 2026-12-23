"""Sign browsers in with GitHub, describe their session, and sign them out.

GitHub sign-in creates a 24-hour browser session held in the `sabe_session` cookie.
The sign-in routes are browser redirects rather than API operations, so they are
left out of the OpenAPI document. The session routes are documented, because
browser clients depend on them.
"""

from typing import Annotated
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import RedirectResponse

from standard_annotation_backend.api.csrf import (
    CSRF_OPENAPI,
    SESSION_COOKIE,
    CsrfValidationError,
    require_csrf_if_session_cookie,
    session_csrf_token,
)
from standard_annotation_backend.api.dependencies import (
    get_unit_of_work_factory,
    session_cookie,
)
from standard_annotation_backend.api.errors import (
    OAuthCallbackFailedError,
    UnexpectedError,
    error_responses,
)
from standard_annotation_backend.api.models import SessionResource
from standard_annotation_backend.auth.github_oauth import (
    GitHubOAuthClient,
    OAuthConfigurationError,
    OAuthUpstreamError,
)
from standard_annotation_backend.auth.secrets import generate_secret
from standard_annotation_backend.domain.sessions import (
    BROWSER_SESSION_TTL,
    SessionRequiredError,
    sign_in_destination,
)
from standard_annotation_backend.domain.tokens import (
    GitHubIdentityChangedError,
    OAuthCallbackError,
    OAuthIdentityNotAllowedError,
    OAuthStateError,
)
from standard_annotation_backend.persistence.repositories.auth import (
    CredentialPersistenceError,
)
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.browser_session_service import (
    BrowserSessionService,
)

OAUTH_STATE_COOKIE = "sabe_oauth_state"
OAUTH_NEXT_COOKIE = "sabe_oauth_next"
OAUTH_STATE_TTL_SECONDS = 600

router = APIRouter(tags=["browser sessions"])

_PRIVATE_HEADERS = {
    "Cache-Control": {
        "description": "Prevents storing credentials or identity in caches.",
        "schema": {"type": "string"},
    },
    "Referrer-Policy": {
        "description": "Prevents OAuth query values appearing in referrers.",
        "schema": {"type": "string"},
    },
}
_REDIRECT_HEADERS = {
    **_PRIVATE_HEADERS,
    "Location": {
        "description": "Next step in the GitHub sign-in flow.",
        "schema": {"type": "string"},
    },
    "Set-Cookie": {
        "description": "Sets HttpOnly, SameSite=Lax cookies, Secure outside development/testing.",
        "schema": {"type": "string"},
    },
}
_SESSION_HEADERS = {
    "Cache-Control": {
        "description": "Always `no-store`, because the response holds the CSRF value.",
        "schema": {"type": "string"},
    },
}


def secure_cookies(request: Request) -> bool:
    """Require HTTPS cookies outside explicitly local or test environments.

    Args:
        request: Incoming request whose application holds the environment setting.

    Returns:
        Whether sign-in and session cookies must use the `Secure` attribute.
    """
    return request.app.state.settings.environment not in {"development", "testing"}


def get_github_oauth_client(request: Request) -> GitHubOAuthClient:
    """Validate OAuth configuration lazily and build the GitHub client.

    Args:
        request: Incoming request whose application holds the OAuth settings.

    Returns:
        Client configured for GitHub's OAuth web flow.

    Raises:
        OAuthConfigurationError: If required OAuth settings are absent or invalid.
    """
    return GitHubOAuthClient(request.app.state.settings)


def get_browser_session_service(
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory, Depends(get_unit_of_work_factory)
    ],
) -> BrowserSessionService:
    """Build browser session operations for one request.

    Args:
        unit_of_work_factory: Callable that opens a database transaction.

    Returns:
        Service that signs browsers in and out and describes their sessions.
    """
    return BrowserSessionService(unit_of_work_factory)


@router.get(
    "/auth/github/login",
    response_class=RedirectResponse,
    status_code=status.HTTP_302_FOUND,
    include_in_schema=False,
    responses={
        status.HTTP_302_FOUND: {"headers": _REDIRECT_HEADERS},
        **error_responses(OAuthConfigurationError),
    },
)
def github_login(
    request: Request,
    github: Annotated[GitHubOAuthClient, Depends(get_github_oauth_client)],
    next_path: Annotated[str | None, Query(alias="next")] = None,
) -> RedirectResponse:
    """Start GitHub sign-in and remember the page to return to afterwards.

    The destination is kept only when it is a plain path on SABE. It is stored
    percent-encoded, so any path fits in a cookie value. Both cookies use
    `SameSite=Lax`, because GitHub returns the browser through a cross-site
    redirect, and a `Strict` cookie would not be sent with it.
    """
    state, _digest = generate_secret("sabe_oauth_")
    destination = quote(sign_in_destination(next_path), safe="")
    response = RedirectResponse(
        github.authorization_url(state), status_code=status.HTTP_302_FOUND
    )
    for name, value in ((OAUTH_STATE_COOKIE, state), (OAUTH_NEXT_COOKIE, destination)):
        response.set_cookie(
            name,
            value,
            max_age=OAUTH_STATE_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=secure_cookies(request),
            path="/",
        )
    return response


@router.get(
    "/auth/github/callback",
    response_class=RedirectResponse,
    status_code=status.HTTP_303_SEE_OTHER,
    include_in_schema=False,
    responses=error_responses(
        OAuthStateError,
        OAuthCallbackError,
        OAuthIdentityNotAllowedError,
        GitHubIdentityChangedError,
        OAuthUpstreamError,
        OAuthConfigurationError,
        CredentialPersistenceError,
        OAuthCallbackFailedError,
    ),
)
def github_callback(
    request: Request,
    github: Annotated[GitHubOAuthClient, Depends(get_github_oauth_client)],
    service: Annotated[BrowserSessionService, Depends(get_browser_session_service)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Verify browser state and GitHub identity, then set the session cookie.

    The browser returns to the destination remembered at login, checked again
    here, or to the token management page.
    """
    session = service.sign_in(
        github=github,
        code=code,
        state=state,
        expected_state=request.cookies.get(OAUTH_STATE_COOKIE),
        denied=error is not None,
    )
    remembered = request.cookies.get(OAUTH_NEXT_COOKIE)
    response = RedirectResponse(
        sign_in_destination(None if remembered is None else unquote(remembered)),
        status_code=status.HTTP_303_SEE_OTHER,
    )
    response.set_cookie(
        SESSION_COOKIE,
        session.raw_secret,
        max_age=int(BROWSER_SESSION_TTL.total_seconds()),
        expires=session.expires_at,
        httponly=True,
        samesite="strict",
        secure=secure_cookies(request),
        path="/",
    )
    return response


@router.get(
    "/auth/session",
    response_model=SessionResource,
    responses={
        status.HTTP_200_OK: {"headers": _SESSION_HEADERS},
        **error_responses(
            SessionRequiredError, CredentialPersistenceError, UnexpectedError
        ),
    },
    summary="Read the browser session",
    description=(
        "Return the signed-in user, their current grants, and the session's CSRF "
        "value. Sign in by sending the browser to `/auth/github/login`, "
        "optionally with `next`, a path on SABE to return to afterwards. A "
        "session lasts 24 hours from sign-in."
    ),
    response_description="The current session",
)
def read_session(
    request: Request,
    raw_session: Annotated[str | None, Depends(session_cookie)],
    service: Annotated[BrowserSessionService, Depends(get_browser_session_service)],
) -> SessionResource:
    """Describe the browser's current session, including its CSRF value."""
    if raw_session is None:
        raise SessionRequiredError
    description = service.describe(raw_session)
    return SessionResource.from_service(
        description,
        session_csrf_token(raw_session, request.app.state.settings.application_secret),
    )


@router.delete(
    "/auth/session",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf_if_session_cookie)],
    responses=error_responses(
        CsrfValidationError,
        CredentialPersistenceError,
        UnexpectedError,
    ),
    openapi_extra=CSRF_OPENAPI,
    summary="Sign out",
    description=(
        "End the browser session and clear its cookie. The session cannot be used "
        "again, even by a client that kept the cookie. Signing out a session that "
        "already expired or was revoked also succeeds and clears the cookie, as "
        "long as the request sends the session's CSRF value. A request with no "
        "session cookie also succeeds and needs no CSRF value."
    ),
)
def sign_out(
    request: Request,
    raw_session: Annotated[str | None, Depends(session_cookie)],
    service: Annotated[BrowserSessionService, Depends(get_browser_session_service)],
) -> Response:
    """Revoke the browser's session, if it is still current, and clear its cookie.

    The CSRF value is checked first when the request carries a session cookie. A
    session that already ended needs it too. A request with no session cookie
    succeeds without it, because there is no session to protect.
    """
    service.sign_out(raw_session)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        secure=secure_cookies(request),
        httponly=True,
        samesite="strict",
    )
    return response
