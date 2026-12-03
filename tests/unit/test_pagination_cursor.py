"""Unit tests for page cursor encoding and decoding."""

from __future__ import annotations

import base64
import json
import re
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from standard_annotation_backend.domain.pagination import (
    MAX_CURSOR_LENGTH,
    CursorKind,
    InvalidCursorError,
    PageRequest,
    decode_cursor,
    encode_cursor,
)


def _raw_cursor(payload: Any) -> str:
    """Encode `payload` as JSON in the cursor's base64url wrapper."""
    text = json.dumps(payload, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(text).rstrip(b"=").decode("ascii")


@pytest.mark.parametrize(
    ("kind", "position"),
    [
        (
            CursorKind.ANNOTATIONS,
            (datetime(2026, 11, 20, 23, 49, 36, 811357, tzinfo=UTC), uuid4()),
        ),
        (CursorKind.ANNOTATION_VERSIONS, (7,)),
        (CursorKind.QC_FINDINGS, (uuid4(),)),
    ],
)
def test_cursor_round_trips_its_position(kind, position):
    assert decode_cursor(kind, encode_cursor(kind, position)) == position


def test_cursor_keeps_microseconds_and_the_instant_across_time_zones():
    zone = timezone(timedelta(hours=-8))
    moment = datetime(2026, 11, 20, 15, 49, 36, 811357, tzinfo=zone)
    key = uuid4()

    decoded = decode_cursor(
        CursorKind.QC_REPORTS, encode_cursor(CursorKind.QC_REPORTS, (moment, key))
    )

    assert decoded == (moment, key)
    decoded_moment = decoded[0]
    assert isinstance(decoded_moment, datetime)
    assert decoded_moment.microsecond == 811357


def test_cursor_is_url_safe():
    cursor = encode_cursor(
        CursorKind.ANNOTATIONS, (datetime(2026, 1, 1, tzinfo=UTC), uuid4())
    )

    assert re.fullmatch(r"[A-Za-z0-9_-]+", cursor)


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "not base64!",
        "e30",
        _raw_cursor(
            {
                "v": 2,
                "k": "annotations",
                "p": ["2026-01-01T00:00:00+00:00", str(uuid4())],
            }
        ),
        _raw_cursor({"v": 1, "k": "annotations", "p": ["2026-01-01T00:00:00+00:00"]}),
        _raw_cursor({"v": 1, "k": "annotations", "p": [1, str(uuid4())]}),
        _raw_cursor(
            {"v": 1, "k": "annotations", "p": ["2026-01-01T00:00:00", str(uuid4())]}
        ),
        _raw_cursor(
            {
                "v": 1,
                "k": "annotations",
                "p": ["2026-01-01T00:00:00+00:00", "not-a-uuid"],
            }
        ),
        _raw_cursor([1, 2]),
        _raw_cursor({"v": 1, "k": "annotations", "p": "nope"}),
    ],
)
def test_decode_cursor_rejects_malformed_cursors(cursor):
    with pytest.raises(InvalidCursorError):
        decode_cursor(CursorKind.ANNOTATIONS, cursor)


@pytest.mark.parametrize("value", [True, "7", 7.5])
def test_decode_cursor_rejects_a_non_integer_in_an_integer_position(value):
    cursor = _raw_cursor({"v": 1, "k": "annotation_versions", "p": [value]})

    with pytest.raises(InvalidCursorError):
        decode_cursor(CursorKind.ANNOTATION_VERSIONS, cursor)


@pytest.mark.parametrize("value", [-(2**31) - 1, 2**31])
def test_decode_cursor_rejects_an_integer_outside_the_postgresql_integer_range(
    value,
):
    """An integer that a PostgreSQL `INTEGER` column cannot hold is not valid."""
    cursor = _raw_cursor({"v": 1, "k": "annotation_versions", "p": [value]})

    with pytest.raises(InvalidCursorError):
        decode_cursor(CursorKind.ANNOTATION_VERSIONS, cursor)


@pytest.mark.parametrize("value", [-(2**31), 2**31 - 1])
def test_decode_cursor_accepts_integers_at_the_postgresql_integer_limits(value):
    """The smallest and largest PostgreSQL `INTEGER` values decode unchanged."""
    cursor = _raw_cursor({"v": 1, "k": "annotation_versions", "p": [value]})

    assert decode_cursor(CursorKind.ANNOTATION_VERSIONS, cursor) == (value,)


def _padded_cursor(position: list[str], length: int) -> str:
    """Return a valid annotation cursor of exactly `length` characters.

    The cursor carries an extra `pad` member, which decoding ignores.
    """
    payload: dict[str, Any] = {"v": 1, "k": "annotations", "p": position, "pad": ""}
    while len(_raw_cursor(payload)) < length:
        payload["pad"] += "x"
    cursor = _raw_cursor(payload)
    assert len(cursor) == length
    return cursor


def test_decode_cursor_accepts_a_cursor_at_the_length_limit():
    moment = datetime(2026, 1, 1, tzinfo=UTC)
    key = uuid4()
    cursor = _padded_cursor([moment.isoformat(), str(key)], MAX_CURSOR_LENGTH)

    assert decode_cursor(CursorKind.ANNOTATIONS, cursor) == (moment, key)


def test_decode_cursor_rejects_a_cursor_longer_than_the_limit():
    """Length alone makes a cursor invalid, even when its content is well formed."""
    position = [datetime(2026, 1, 1, tzinfo=UTC).isoformat(), str(uuid4())]
    cursor = _padded_cursor(position, MAX_CURSOR_LENGTH + 2)

    with pytest.raises(InvalidCursorError):
        decode_cursor(CursorKind.ANNOTATIONS, cursor)


def test_decode_cursor_rejects_a_cursor_from_another_list():
    cursor = encode_cursor(CursorKind.ANNOTATION_COMMENTS, (datetime.now(UTC), uuid4()))

    with pytest.raises(InvalidCursorError):
        decode_cursor(CursorKind.ANNOTATIONS, cursor)


def test_invalid_cursor_error_does_not_echo_the_cursor():
    error = None
    try:
        decode_cursor(CursorKind.ANNOTATIONS, "secret-text!")
    except InvalidCursorError as exc:
        error = exc

    assert error is not None
    assert error.code == "invalid_cursor"
    assert error.issue_location() == ("query", "cursor")
    assert "secret-text" not in str(error)


def test_page_request_without_cursor_starts_at_the_beginning():
    assert PageRequest(limit=10).after(CursorKind.ANNOTATIONS) is None


def test_page_request_decodes_its_cursor():
    position = (7,)
    request = PageRequest(
        limit=10, cursor=encode_cursor(CursorKind.ANNOTATION_VERSIONS, position)
    )

    assert request.after(CursorKind.ANNOTATION_VERSIONS) == position
    assert request.include_total is False


def test_decode_cursor_rejects_deeply_nested_json():
    text = b"[" * 100000
    cursor = base64.urlsafe_b64encode(text).rstrip(b"=").decode("ascii")

    with pytest.raises(InvalidCursorError):
        decode_cursor(CursorKind.ANNOTATIONS, cursor)
