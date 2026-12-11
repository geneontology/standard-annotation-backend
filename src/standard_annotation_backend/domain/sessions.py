"""Define browser session rules: lifetime, sign-in destination, and grant choice."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from uuid import UUID

from standard_annotation_backend.domain.auth import (
    AuthorizationRole,
    AuthorizationScope,
)
from standard_annotation_backend.domain.errors import (
    BadRequestError,
    ForbiddenError,
    UnauthenticatedError,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

BROWSER_SESSION_TTL = timedelta(hours=24)
DEFAULT_SIGN_IN_DESTINATION = "/token-management"
MAX_SIGN_IN_DESTINATION_LENGTH = 1024


class SessionRequiredError(UnauthenticatedError):
    """Require a current browser session for a request that has none."""

    code = "session_required"
    message = "A current browser session is required"


class GrantRequiredError(BadRequestError):
    """Require the client to choose which of the user's grants applies."""

    code = "grant_required"
    message = "Choose a grant with the SABE-Grant header"


class GrantNotAvailableError(ForbiddenError):
    """Refuse a grant the user does not hold.

    Malformed and unheld grant IDs get the same error so a client cannot probe
    which grants exist.
    """

    code = "grant_not_available"
    message = "The requested grant is not available"


@dataclass(frozen=True, slots=True)
class Grant:
    """Describe one authorization a user holds and may select for a request.

    Attributes:
        grant_id: Identifier of the authorization assignment.
        role: Kind of action the grant permits.
        scope: Ownership boundary of the grant.
        group_id: Group for group scope, or `None` for global scope.
    """

    grant_id: UUID
    role: AuthorizationRole
    scope: AuthorizationScope
    group_id: str | None


def sign_in_destination(requested: str | None) -> str:
    """Choose where sign-in returns the browser.

    Only a plain path on SABE is kept. This prevents a crafted link from sending a
    signed-in user to another site or injecting response headers.

    Args:
        requested: Destination asked for by the client, if any.

    Returns:
        `requested` when it is a plain path on SABE, otherwise the default page.
    """
    if (
        not requested
        or len(requested) > MAX_SIGN_IN_DESTINATION_LENGTH
        or not requested.startswith("/")
        or requested.startswith("//")
        or "\\" in requested
        or any(ord(char) < 0x20 or ord(char) == 0x7F for char in requested)
    ):
        return DEFAULT_SIGN_IN_DESTINATION
    parts = urlsplit(requested)
    if parts.scheme or parts.netloc:
        return DEFAULT_SIGN_IN_DESTINATION
    return requested


def select_grant(requested: str | None, grants: Sequence[Grant]) -> Grant:
    """Pick the grant that applies to a browser request.

    Args:
        requested: Grant ID from the `SABE-Grant` header, or `None` if absent.
        grants: Grants the user currently holds.

    Returns:
        The requested grant, or the user's only grant when none was requested.

    Raises:
        GrantRequiredError: If no grant was requested and the user does not hold
            exactly one.
        GrantNotAvailableError: If the requested value is not a UUID or does not
            match a grant the user holds.
    """
    if requested is None:
        if len(grants) == 1:
            return grants[0]
        raise GrantRequiredError
    try:
        grant_id = UUID(requested)
    except ValueError:
        raise GrantNotAvailableError from None
    for grant in grants:
        if grant.grant_id == grant_id:
            return grant
    raise GrantNotAvailableError
