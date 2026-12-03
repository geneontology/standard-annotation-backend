"""Create request-specific objects used by API routes."""

import re
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from standard_annotation_backend.config import get_settings
from standard_annotation_backend.domain.annotation_search import (
    UnknownQueryParameterError,
)
from standard_annotation_backend.domain.auth import (
    AuthenticationRequiredError,
    RequestContext,
)
from standard_annotation_backend.domain.errors import (
    InvalidInputError,
    PreconditionRequiredError,
)
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.annotation_service import AnnotationService
from standard_annotation_backend.services.authentication_service import (
    AuthenticationService,
)
from standard_annotation_backend.services.change_set_service import ChangeSetService
from standard_annotation_backend.services.comment_service import CommentService
from standard_annotation_backend.services.job_service import JobService

PageLimit = Annotated[int, Query(ge=1, le=200)]
"""Query parameter for the maximum number of results in one page."""

PageCursor = Annotated[
    str | None,
    Query(
        description=(
            "Position returned as `next_cursor` by the previous page. Pass it back "
            "unchanged; its format is not part of the API."
        ),
    ),
]
"""Query parameter for the position after which a page starts."""

IncludeTotal = Annotated[
    bool,
    Query(
        description=(
            "Count every matching item and return it as `total`. Counting can be "
            "slow for large results."
        )
    ),
]
"""Query parameter that asks for the number of matching results across all pages."""


def only_query_parameters(model: type[BaseModel]) -> Callable[[Request], None]:
    """Return a dependency that rejects query parameters `model` does not define.

    FastAPI ignores unknown query parameters, so a misspelled name would
    silently fall back to its default. This dependency reports it instead.

    Args:
        model: The query-parameter model whose field names are allowed.

    Returns:
        A dependency that raises `UnknownQueryParameterError` for the first
        query parameter whose name is not a field of `model`.
    """
    allowed = frozenset(model.model_fields)

    def reject_unknown(request: Request) -> None:
        unknown_name = next(
            (
                name
                for name, _value in request.query_params.multi_items()
                if name not in allowed
            ),
            None,
        )
        if unknown_name is not None:
            raise UnknownQueryParameterError(unknown_name)

    return reject_unknown


_IF_MATCH_PATTERN = re.compile(r'^"([1-9][0-9]*)"$')

# The dependency reads raw headers so it can return 428 for an absent value
# and reject repeated physical lines. Declare the required public input explicitly.
IF_MATCH_OPENAPI = {
    "parameters": [
        {
            "name": "If-Match",
            "in": "header",
            "required": True,
            "description": (
                "Exactly one quoted, positive-integer annotation version. "
                "Missing values return 428; malformed or repeated values return 422."
            ),
            "schema": {
                "type": "string",
                "pattern": _IF_MATCH_PATTERN.pattern,
                "example": '"1"',
            },
        }
    ]
}


class IfMatchRequiredError(PreconditionRequiredError):
    """Report a versioned write sent without an `If-Match` header.

    Versioned writes must name the annotation version they expect, so a client
    cannot overwrite changes it has not seen.
    """

    code = "precondition_required"
    message = "If-Match is required"


class MalformedIfMatchError(InvalidInputError):
    """Report an `If-Match` header that is not exactly one quoted positive integer.

    Repeated headers, entity-tag lists, weak tags, and wildcards are all
    rejected this way.
    """

    code = "malformed_precondition"
    message = "If-Match must be one quoted positive integer"

    def issue_location(self) -> tuple[str | int, ...]:
        """Return the location of the `If-Match` header."""
        return ("header", "If-Match")


def parse_if_match(if_match: str | None) -> int:
    """Read an annotation version from an `If-Match` header value.

    The API represents versions as quoted positive integers, such as `"3"`.
    Weak entity tags and unquoted values are not accepted.

    Args:
        if_match: Raw header value, or `None` when the header is absent.

    Returns:
        The positive annotation version contained in the header.

    Raises:
        IfMatchRequiredError: If the header is missing.
        MalformedIfMatchError: If the header is not one quoted positive integer.
    """
    if if_match is None:
        raise IfMatchRequiredError

    match = _IF_MATCH_PATTERN.fullmatch(if_match)
    if match is None:
        raise MalformedIfMatchError
    try:
        return int(match.group(1))
    except ValueError as error:
        raise MalformedIfMatchError from error


def require_expected_version(request: Request) -> int:
    """Require exactly one valid `If-Match` version header.

    Args:
        request: Incoming HTTP request containing the header.

    Returns:
        The annotation version that the client expects to modify.

    Raises:
        IfMatchRequiredError: If the header is missing.
        MalformedIfMatchError: If the header is repeated or malformed.
    """
    values = request.headers.getlist("If-Match")
    if len(values) > 1:
        raise MalformedIfMatchError
    return parse_if_match(values[0] if values else None)


def get_unit_of_work_factory(request: Request) -> UnitOfWorkFactory:
    """Return the callable that opens a database transaction for a request.

    Args:
        request: Incoming request whose application holds the callable.

    Returns:
        A callable that creates the repositories and transaction for an operation.
    """
    factory: UnitOfWorkFactory = request.app.state.unit_of_work_factory
    return factory


_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="Bearer",
    description="An opaque API token created through token management.",
)


def get_authenticated_context(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory, Depends(get_unit_of_work_factory)
    ],
) -> RequestContext:
    """Authenticate a bearer token and return its current request context.

    Args:
        request: Incoming request used to reject repeated authorization headers.
        credentials: Bearer credential parsed by FastAPI, when supplied.
        unit_of_work_factory: Callable that opens the authentication transaction.

    Returns:
        Authenticated user, token identity, and selected authorization.

    Raises:
        AuthenticationRequiredError: If exactly one bearer credential is not supplied
            or the credential cannot authenticate.
        CredentialPersistenceError: If credential lookup or recording use fails.
    """
    if credentials is None or len(request.headers.getlist("Authorization")) != 1:
        raise AuthenticationRequiredError
    return AuthenticationService(unit_of_work_factory).authenticate(
        credentials.credentials
    )


def get_annotation_service(
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory,
        Depends(get_unit_of_work_factory),
    ],
) -> AnnotationService:
    """Create the annotation operations used by one request.

    Args:
        unit_of_work_factory: Callable that opens a database transaction.

    Returns:
        A service configured to run annotation operations.
    """
    return AnnotationService(
        unit_of_work_factory, get_settings().sources.ontology_catalog()
    )


def get_change_set_service(
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory,
        Depends(get_unit_of_work_factory),
    ],
) -> ChangeSetService:
    """Create proposal and review operations for one request.

    Args:
        unit_of_work_factory: Callable that opens a database transaction.

    Returns:
        Service configured to run change-set operations.
    """
    return ChangeSetService(
        unit_of_work_factory, get_settings().sources.ontology_catalog()
    )


def get_comment_service(
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory,
        Depends(get_unit_of_work_factory),
    ],
) -> CommentService:
    """Create annotation comment operations for one request.

    Args:
        unit_of_work_factory: Factory for transaction-scoped repositories.

    Returns:
        Service configured to run annotation comment operations.
    """
    return CommentService(unit_of_work_factory)


def get_job_service(
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory,
        Depends(get_unit_of_work_factory),
    ],
) -> JobService:
    """Create the job service used by an API request."""
    return JobService(unit_of_work_factory)
