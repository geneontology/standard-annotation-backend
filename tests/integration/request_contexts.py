"""Choose the identity that integration test requests authenticate as.

Data routes authenticate in one of two ways. Writes use `get_authenticated_context`,
which accepts only a bearer token. Reads use `get_reading_context`, which also
accepts a browser session. Tests that set a fixed identity must override both, so
that reads and writes act as the same caller.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from standard_annotation_backend.api.dependencies import (
    get_authenticated_context,
    get_reading_context,
)
from standard_annotation_backend.domain.auth import AuthorizationContext
from standard_annotation_backend.main import app

_AUTHENTICATION = (get_authenticated_context, get_reading_context)


def use_context(context: AuthorizationContext) -> None:
    """Make every data route treat requests as coming from `context`.

    The override lasts until it is replaced or the client fixture that installed
    the test database ends.

    Args:
        context: Identity and selected authorization for later requests.
    """
    for dependency in _AUTHENTICATION:
        app.dependency_overrides[dependency] = lambda: context


@contextmanager
def real_authentication() -> Iterator[None]:
    """Authenticate requests with real credentials until the block ends.

    Inside the block, a request needs a bearer token or a browser session. The test
    identity that was set before the block is restored afterwards.

    Yields:
        Control to the code that sends requests with real credentials.
    """
    removed: dict[Callable[..., Any], Callable[..., Any]] = {
        dependency: app.dependency_overrides.pop(dependency)
        for dependency in _AUTHENTICATION
        if dependency in app.dependency_overrides
    }
    try:
        yield
    finally:
        app.dependency_overrides.update(removed)
