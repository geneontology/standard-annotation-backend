"""Provide internal bearer-token management operations for signed-in browsers."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from standard_annotation_backend.api.csrf import (
    CsrfValidationError,
    require_session_csrf,
)
from standard_annotation_backend.api.dependencies import (
    get_unit_of_work_factory,
    session_cookie,
)
from standard_annotation_backend.api.errors import (
    RequestValidationFailedError,
    error_responses,
)
from standard_annotation_backend.api.models import (
    TokenContextListResponse,
    TokenContextResource,
    TokenCreatedResponse,
    TokenCreateRequest,
    TokenListResponse,
    TokenResource,
)
from standard_annotation_backend.domain.tokens import (
    InvalidTokenError,
    ManagementSessionRequiredError,
    TokenContextNotFoundError,
    TokenNotFoundError,
)
from standard_annotation_backend.persistence.repositories.auth import (
    CredentialPersistenceError,
)
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.token_service import TokenService

router = APIRouter(tags=["token-management"], include_in_schema=False)

_PRIVATE_HEADERS = {
    "Cache-Control": {
        "description": "Prevents storing credentials or identity in caches.",
        "schema": {"type": "string"},
    },
    "Referrer-Policy": {
        "description": "Always `no-referrer`, as on every token management response.",
        "schema": {"type": "string"},
    },
}


def get_token_service(
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory, Depends(get_unit_of_work_factory)
    ],
) -> TokenService:
    """Build token-management operations for one request.

    Args:
        unit_of_work_factory: Callable that opens a database transaction.

    Returns:
        Service configured to manage the current user's tokens.
    """
    return TokenService(unit_of_work_factory)


@router.get(
    "/tokens/contexts",
    response_model=TokenContextListResponse,
    responses=error_responses(
        ManagementSessionRequiredError, CredentialPersistenceError
    ),
)
def list_token_contexts(
    raw_session: Annotated[str | None, Depends(session_cookie)],
    service: Annotated[TokenService, Depends(get_token_service)],
) -> TokenContextListResponse:
    """List the current authorization choices owned by the signed-in user."""
    return TokenContextListResponse(
        items=[
            TokenContextResource.from_service(item)
            for item in service.current_contexts(raw_session)
        ]
    )


@router.get(
    "/tokens",
    response_model=TokenListResponse,
    responses=error_responses(
        ManagementSessionRequiredError, CredentialPersistenceError
    ),
)
def list_tokens(
    raw_session: Annotated[str | None, Depends(session_cookie)],
    service: Annotated[TokenService, Depends(get_token_service)],
) -> TokenListResponse:
    """List your current and historical tokens without their secrets or digests."""
    return TokenListResponse(
        items=[
            TokenResource.from_service(item)
            for item in service.list_tokens(raw_session)
        ]
    )


@router.post(
    "/tokens",
    response_model=TokenCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_201_CREATED: {"headers": _PRIVATE_HEADERS},
        **error_responses(
            ManagementSessionRequiredError,
            CsrfValidationError,
            TokenContextNotFoundError,
            InvalidTokenError,
            RequestValidationFailedError,
            CredentialPersistenceError,
        ),
    },
    dependencies=[Depends(require_session_csrf)],
)
def create_token(
    body: TokenCreateRequest,
    raw_session: Annotated[str | None, Depends(session_cookie)],
    service: Annotated[TokenService, Depends(get_token_service)],
) -> TokenCreatedResponse:
    """Create an expiring token and return its bearer secret exactly once."""
    result = service.create_token(raw_session, body)
    return TokenCreatedResponse.from_service(result)


@router.delete(
    "/tokens/{token_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(
        ManagementSessionRequiredError,
        CsrfValidationError,
        TokenNotFoundError,
        RequestValidationFailedError,
        CredentialPersistenceError,
    ),
    dependencies=[Depends(require_session_csrf)],
)
def revoke_token(
    token_id: UUID,
    raw_session: Annotated[str | None, Depends(session_cookie)],
    service: Annotated[TokenService, Depends(get_token_service)],
) -> Response:
    """Revoke an owned token without revealing whether another user owns the ID."""
    service.revoke_token(raw_session, token_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
