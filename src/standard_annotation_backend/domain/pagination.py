"""Encode and decode the page cursors that list endpoints hand to clients.

A cursor records the sort position of the last item on a page. A client sends
it back to ask for the page that follows. Clients must treat cursors as opaque
strings and never build or parse them. That way, the format can change by
bumping the version number stored inside the cursor.

A cursor is base64url text without padding, wrapping compact JSON shaped like
`{"v": 1, "k": <kind>, "p": [<values>]}`. Each cursor is tied to one kind of
list, so a cursor from one list is rejected by another.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from standard_annotation_backend.domain.errors import InvalidInputError

type SortValue = datetime | UUID | int
"""A value that a list can be ordered by and that a cursor can carry."""

_CURSOR_VERSION = 1
MAX_CURSOR_LENGTH = 512
"""The longest cursor text accepted, well above any cursor this module encodes."""

_BASE64URL = re.compile(r"[A-Za-z0-9_-]*")

_INTEGER_RANGE = range(-(2**31), 2**31)
"""The values a PostgreSQL `INTEGER` column holds. A cursor value outside it would
make the database reject the page query, so decoding rejects it first."""


class CursorKind(StrEnum):
    """Name the list that a cursor belongs to."""

    ANNOTATIONS = "annotations"
    ANNOTATION_VERSIONS = "annotation_versions"
    ANNOTATION_COMMENTS = "annotation_comments"
    JOBS = "jobs"
    QC_REPORTS = "qc_reports"
    QC_FINDINGS = "qc_findings"


CURSOR_LAYOUTS: Mapping[CursorKind, tuple[type, ...]] = {
    CursorKind.ANNOTATIONS: (datetime, UUID),
    CursorKind.ANNOTATION_VERSIONS: (int,),
    CursorKind.ANNOTATION_COMMENTS: (datetime, UUID),
    CursorKind.JOBS: (datetime, UUID),
    CursorKind.QC_REPORTS: (datetime, UUID),
    CursorKind.QC_FINDINGS: (UUID,),
}
"""The types of the sort values that a cursor of each kind carries, in order.

An `int` stands for a PostgreSQL `INTEGER` column, so it must fit in 32 bits."""


class InvalidCursorError(InvalidInputError):
    """Report a page cursor that is malformed or belongs to a different list.

    The message stays fixed so the client's cursor text is never echoed back.
    """

    code = "invalid_cursor"
    message = "Page cursor is not valid for this list"

    def issue_location(self) -> tuple[str | int, ...]:
        """Return the location of the cursor query parameter."""
        return ("query", "cursor")


def _encode_value(value: SortValue) -> str | int:
    """Convert one sort value to its JSON form."""
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def _decode_value(raw: object, expected: type) -> SortValue:
    """Convert one JSON value to `expected`, or raise `ValueError`."""
    if expected is int:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ValueError
        if raw not in _INTEGER_RANGE:
            raise ValueError
        return raw
    if not isinstance(raw, str):
        raise ValueError
    if expected is UUID:
        return UUID(raw)
    moment = datetime.fromisoformat(raw)
    if moment.tzinfo is None:
        raise ValueError
    return moment


def encode_cursor(kind: CursorKind, position: tuple[SortValue, ...]) -> str:
    """Encode a sort position as an opaque cursor string.

    Datetimes are stored as UTC, so a cursor keeps the instant and its
    microseconds but not the original time zone.

    Args:
        kind: The list the cursor is for.
        position: The sort values of the last item on the page, in the order
            that `CURSOR_LAYOUTS` gives for `kind`.

    Returns:
        URL-safe text containing only letters, digits, `-` and `_`.
    """
    payload = {
        "v": _CURSOR_VERSION,
        "k": kind.value,
        "p": [_encode_value(value) for value in position],
    }
    text = json.dumps(payload, separators=(",", ":")).encode("ascii")
    return base64.urlsafe_b64encode(text).rstrip(b"=").decode("ascii")


def decode_cursor(kind: CursorKind, cursor: str) -> tuple[SortValue, ...]:
    """Decode a cursor string into the sort position it carries.

    Args:
        kind: The list the cursor must belong to.
        cursor: Text a client sent back from an earlier response.

    Returns:
        The sort values, typed as `CURSOR_LAYOUTS` gives for `kind`. Datetimes
        are timezone-aware.

    Raises:
        InvalidCursorError: If the text is longer than `MAX_CURSOR_LENGTH`, is
            not valid base64url or JSON, has an unknown version, belongs to
            another kind of list, or carries values of the wrong count or type.
            The error never contains `cursor`.
    """
    if len(cursor) > MAX_CURSOR_LENGTH:
        raise InvalidCursorError
    try:
        if not _BASE64URL.fullmatch(cursor):
            raise ValueError
        padded = cursor + "=" * (-len(cursor) % 4)
        payload: Any = json.loads(base64.urlsafe_b64decode(padded))
        if (
            not isinstance(payload, dict)
            or payload.get("v") != _CURSOR_VERSION
            or payload.get("k") != kind.value
        ):
            raise ValueError
        raw_values = payload.get("p")
        layout = CURSOR_LAYOUTS[kind]
        if not isinstance(raw_values, list) or len(raw_values) != len(layout):
            raise ValueError
        return tuple(
            _decode_value(raw, expected)
            for raw, expected in zip(raw_values, layout, strict=True)
        )
    except (ValueError, TypeError, RecursionError, binascii.Error):
        raise InvalidCursorError from None


@dataclass(frozen=True, slots=True)
class PageRequest:
    """Describe which page of a list a caller wants.

    Attributes:
        limit: The maximum number of items to return.
        cursor: The cursor from the previous page, or `None` for the first page.
        include_total: Whether the response must include the exact total count.
    """

    limit: int
    cursor: str | None = None
    include_total: bool = False

    def after(self, kind: CursorKind) -> tuple[SortValue, ...] | None:
        """Return the sort position to continue after.

        Args:
            kind: The list being paged.

        Returns:
            `None` when there is no cursor, so the page starts at the
            beginning. Otherwise, the decoded cursor position.

        Raises:
            InvalidCursorError: If the cursor is not valid for `kind`.
        """
        if self.cursor is None:
            return None
        return decode_cursor(kind, self.cursor)
