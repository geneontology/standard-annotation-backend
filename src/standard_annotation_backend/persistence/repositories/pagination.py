"""Load pages of SQLAlchemy records by sort position."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, func, literal, select, tuple_
from sqlalchemy.orm import InstrumentedAttribute, Session

from standard_annotation_backend.domain.pagination import SortValue


@dataclass(frozen=True, slots=True)
class Page[T]:
    """Hold one page of records and where the next page starts.

    Attributes:
        items: Records included in the requested page.
        next_after: Sort values of the page's last record, in ordering-column
            order, to pass as `after` for the next page. `None` when no more
            matching records follow the page.
        total: Number of records matching the query, or `None` when the caller
            did not ask for it.
    """

    items: tuple[T, ...]
    next_after: tuple[SortValue, ...] | None
    total: int | None


def load_page[T](
    session: Session,
    statement: Select[tuple[T]],
    *,
    order_by: Sequence[InstrumentedAttribute[Any]],
    descending: bool = False,
    after: tuple[SortValue, ...] | None,
    limit: int,
    include_total: bool,
) -> Page[T]:
    """Load the records that follow a sort position, and optionally their total.

    This is keyset pagination. The page starts right after the sort position
    `after` rather than after a number of skipped rows. That way, PostgreSQL
    can read the page from an index on the ordering columns, and records added
    or removed before the position do not shift later pages.

    The ordering columns must together give every record a unique position, so
    the order is stable and no record is skipped or repeated between pages.

    The count runs as its own query only when asked for. A common table
    expression (CTE) shared by the page and the count would be materialized,
    which reads every matching row on every request (issue #103).

    The page and the count are two statements. They agree only when both read
    one PostgreSQL transaction snapshot. A caller arranges that by calling
    `SqlAlchemyUnitOfWork.use_read_only_snapshot` before its first query. Under
    the default `READ COMMITTED` level, each statement sees the data committed
    when it starts. As a result, a write committed between them can make the
    total disagree with the page.

    Args:
        session: Database session used to execute the queries.
        statement: Query selecting the complete filtered result set.
        order_by: Columns that give the stable result order.
        descending: Order from largest to smallest instead of smallest to
            largest.
        after: Sort values of the last record on the previous page, in
            `order_by` order, or `None` for the first page.
        limit: Maximum number of records to return.
        include_total: Whether to count every record matching `statement`.

    Returns:
        Up to `limit` records after `after`, the sort position to continue
        from when more follow, and the total when requested. The total ignores
        `after`. Because the position is read from `order_by`, callers never
        restate the ordering to build the next cursor.
    """
    ordering = tuple(column.desc() if descending else column for column in order_by)
    page_statement = statement
    if after is not None:
        position = tuple_(*order_by)
        bound = tuple_(
            *(
                literal(value, column.type)
                for value, column in zip(after, order_by, strict=True)
            )
        )
        page_statement = page_statement.where(
            position < bound if descending else position > bound
        )
    rows = session.scalars(page_statement.order_by(*ordering).limit(limit + 1)).all()
    total = (
        session.scalar(
            select(func.count()).select_from(statement.order_by(None).subquery())
        )
        if include_total
        else None
    )
    items = tuple(rows[:limit])
    next_after = (
        tuple(getattr(items[-1], column.key) for column in order_by)
        if len(rows) > limit
        else None
    )
    return Page(items=items, next_after=next_after, total=total)
