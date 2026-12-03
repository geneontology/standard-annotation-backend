"""Define pagination results shared by application services."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from standard_annotation_backend.domain.pagination import CursorKind, encode_cursor
from standard_annotation_backend.persistence.repositories import Page


@dataclass(frozen=True, slots=True)
class ResultPage[T]:
    """Hold one requested portion of a larger result set.

    Attributes:
        items: Results included in this page.
        limit: Maximum number of results requested for this page.
        next_cursor: Opaque text that requests the following page, or `None`
            when no results follow this page.
        total: Number of results across all pages, or `None` when the caller
            did not ask for it.
    """

    items: tuple[T, ...]
    limit: int
    next_cursor: str | None
    total: int | None

    @staticmethod
    def from_page[S, R](
        page: Page[S],
        convert: Callable[[S], R],
        *,
        limit: int,
        kind: CursorKind,
    ) -> "ResultPage[R]":
        """Build a result page from a repository page.

        Args:
            page: Records loaded by a repository.
            convert: Function turning one record into an application result.
            limit: Maximum number of results requested for this page.
            kind: The list being paged, which the next cursor is tied to.

        Returns:
            The converted results, in record order, with the repository total.
            The next cursor holds the position the repository reported for the
            next page and is set only when more records follow.
        """
        next_cursor = (
            encode_cursor(kind, page.next_after)
            if page.next_after is not None
            else None
        )
        return ResultPage(
            items=tuple(convert(item) for item in page.items),
            limit=limit,
            next_cursor=next_cursor,
            total=page.total,
        )

    @staticmethod
    def empty(*, limit: int, include_total: bool) -> "ResultPage[Any]":
        """Build a page for a request that matches nothing.

        Args:
            limit: Maximum number of results requested for this page.
            include_total: Whether the caller asked for the total.

        Returns:
            A page with no items and no next cursor. Its total is `0` when
            requested and `None` otherwise.
        """
        return ResultPage(
            items=(),
            limit=limit,
            next_cursor=None,
            total=0 if include_total else None,
        )
