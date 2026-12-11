"""Test browser session domain rules."""

from uuid import UUID

import pytest

from standard_annotation_backend.domain.auth import (
    AuthorizationRole,
    AuthorizationScope,
)
from standard_annotation_backend.domain.sessions import (
    Grant,
    GrantRequiredError,
    select_grant,
    sign_in_destination,
)

MGI = Grant(UUID(int=1), AuthorizationRole.READ, AuthorizationScope.GROUP, "MGI")
EVERYTHING = Grant(UUID(int=2), AuthorizationRole.READ, AuthorizationScope.GLOBAL, None)


@pytest.mark.parametrize(
    "requested",
    [
        None,
        "",
        "qc-reports",
        "//example.org",
        "/\\example.org",
        "/qc\\reports",
        "https://example.org/qc-reports",
        "/qc-reports\r\nSet-Cookie: a=b",
        "/qc\x7freports",
        "/" + "a" * 1024,
    ],
)
def test_destinations_outside_sabe_fall_back_to_token_management(requested):
    """Missing, external, malformed, or over-long destinations use the default page."""
    assert sign_in_destination(requested) == "/token-management"


@pytest.mark.parametrize(
    "requested", ["/qc-reports", "/token-management", "/qc-reports?status=succeeded"]
)
def test_paths_on_sabe_are_kept(requested):
    """A plain path on SABE, with or without a query, is where sign-in returns."""
    assert sign_in_destination(requested) == requested


@pytest.mark.parametrize("grants", [(), (MGI, EVERYTHING)])
def test_any_other_number_of_grants_requires_a_choice(grants):
    """Without a header, zero or several grants require the client to choose."""
    with pytest.raises(GrantRequiredError):
        select_grant(None, grants)
