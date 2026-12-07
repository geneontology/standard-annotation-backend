"""Verify that each list operation reads one PostgreSQL transaction snapshot.

A list service reads a page and then, when asked, counts every match. Both
reads must describe the same moment. These tests commit a matching row from an
independent connection between the two reads and check that the returned total
still agrees with the page.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from refresh_helpers import TEST_ONTOLOGIES
from seeding import create_job, insert_annotation, unvalidated_update
from sqlalchemy import Engine, event

from standard_annotation_backend.domain.annotation_search import AnnotationFilter
from standard_annotation_backend.domain.annotations import Annotation, ChangeSource
from standard_annotation_backend.domain.auth import (
    AuthorizationRole,
    AuthorizationScope,
    RequestContext,
)
from standard_annotation_backend.domain.jobs import (
    JobFilters,
    JobStatus,
    JobType,
    scan_group_parameters,
)
from standard_annotation_backend.domain.pagination import PageRequest
from standard_annotation_backend.domain.qc_reports import QcFinding
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.annotation_service import AnnotationService
from standard_annotation_backend.services.comment_service import CommentService
from standard_annotation_backend.services.job_service import JobService
from standard_annotation_backend.services.pagination import ResultPage
from standard_annotation_backend.services.qc_report_service import QcReportService

pytestmark = pytest.mark.usefixtures("active_annotation_subjects")

READER = RequestContext(
    actor_id="reader",
    token_id=UUID("00000000-0000-0000-0000-000000000701"),
    token_name="Reader",
    role=AuthorizationRole.ADMIN,
    scope=AuthorizationScope.GLOBAL,
    group_id=None,
)

FIRST_PAGE = PageRequest(limit=10, include_total=True)


def _changed(annotation: Annotation, **changes: object) -> Annotation:
    data = annotation.model_dump(mode="json")
    data.update(changes)
    return Annotation.model_validate(data)


def _insert_annotation(factory: UnitOfWorkFactory, annotation: Annotation) -> UUID:
    with factory() as unit_of_work:
        record = insert_annotation(unit_of_work.annotations.session, annotation)
        unit_of_work.commit()
        return record.annotation_id


def _finding(annotation_number: int) -> QcFinding:
    return QcFinding(
        annotation_id=UUID(int=annotation_number),
        annotation_version=1,
        owning_group_id="MGI",
        created_by="curator",
        issues=({"location": ("annotation",), "message": "x", "type": "structural"},),
        issue_types=("structural",),
    )


@dataclass(frozen=True, slots=True)
class ListCase:
    """Describe one list operation and how to add an item it would list.

    Attributes:
        seed: Commits one listed item and returns the ID the list is read for.
        add_concurrently: Commits a second item that the list would include.
        read: Runs the list service for the first page with a total.
    """

    seed: Callable[[UnitOfWorkFactory, Annotation], UUID]
    add_concurrently: Callable[[UnitOfWorkFactory, Annotation, UUID], None]
    read: Callable[[UnitOfWorkFactory, UUID], ResultPage[Any]]


def _seed_annotation(factory: UnitOfWorkFactory, annotation: Annotation) -> UUID:
    return _insert_annotation(factory, annotation)


def _add_annotation(
    factory: UnitOfWorkFactory, annotation: Annotation, _seeded: UUID
) -> None:
    _insert_annotation(factory, _changed(annotation, db_object_id="UniProtKB:Q99999"))


def _list_annotations(factory: UnitOfWorkFactory, _seeded: UUID) -> ResultPage[Any]:
    return AnnotationService(factory, TEST_ONTOLOGIES).list(
        context=READER, criteria=AnnotationFilter(), page=FIRST_PAGE
    )


def _add_version(
    factory: UnitOfWorkFactory, annotation: Annotation, annotation_id: UUID
) -> None:
    with factory() as writer:
        writer.annotations.update(
            unvalidated_update(
                writer.annotations,
                annotation_id,
                _changed(annotation, assigned_by="MGI"),
                expected_version=1,
            ),
            actor_id="concurrent-editor",
            change_source=ChangeSource.API,
        )
        writer.commit()


def _list_versions(factory: UnitOfWorkFactory, annotation_id: UUID) -> ResultPage[Any]:
    return AnnotationService(factory, TEST_ONTOLOGIES).list_versions(
        annotation_id, context=READER, page=FIRST_PAGE
    )


def _seed_comment(factory: UnitOfWorkFactory, annotation: Annotation) -> UUID:
    annotation_id = _insert_annotation(factory, annotation)
    _add_comment(factory, annotation, annotation_id)
    return annotation_id


def _add_comment(
    factory: UnitOfWorkFactory, _annotation: Annotation, annotation_id: UUID
) -> None:
    with factory() as writer:
        writer.comments.create(annotation_id, body="A comment", created_by="reviewer")
        writer.commit()


def _list_comments(factory: UnitOfWorkFactory, annotation_id: UUID) -> ResultPage[Any]:
    return CommentService(factory).list(annotation_id, context=READER, page=FIRST_PAGE)


def _seed_job(factory: UnitOfWorkFactory, _annotation: Annotation) -> UUID:
    return create_job(factory, job_type=JobType.TERM_REPLACEMENT, parameters={}).job_id


def _add_job(
    factory: UnitOfWorkFactory, _annotation: Annotation, _seeded: UUID
) -> None:
    create_job(
        factory,
        job_type=JobType.TERM_REPLACEMENT,
        parameters=scan_group_parameters("MGI"),
    )


def _list_jobs(factory: UnitOfWorkFactory, _seeded: UUID) -> ResultPage[Any]:
    # The module's reference data fixtures also leave refresh jobs behind.
    only_term_replacements = JobFilters(job_types=frozenset({JobType.TERM_REPLACEMENT}))
    return JobService(factory).list(READER, only_term_replacements, FIRST_PAGE)


def _seed_report(factory: UnitOfWorkFactory, _annotation: Annotation) -> UUID:
    return create_job(
        factory,
        job_type=JobType.ANNOTATION_QC_REPORT,
        parameters=scan_group_parameters(None),
    ).job_id


def _add_report(
    factory: UnitOfWorkFactory, _annotation: Annotation, _seeded: UUID
) -> None:
    create_job(
        factory,
        job_type=JobType.ANNOTATION_QC_REPORT,
        parameters=scan_group_parameters("MGI"),
    )


def _list_reports(factory: UnitOfWorkFactory, _seeded: UUID) -> ResultPage[Any]:
    return QcReportService(factory).list(READER, status=None, page=FIRST_PAGE)


def _seed_finding(factory: UnitOfWorkFactory, annotation: Annotation) -> UUID:
    report_id = _seed_report(factory, annotation)
    completed_at = datetime.now(UTC)
    with factory() as unit_of_work:
        unit_of_work.qc_reports.record_batch(report_id, [_finding(1)], {"MGI": 1})
        job = unit_of_work.jobs.get(report_id)
        assert job is not None
        job.status = JobStatus.SUCCEEDED
        job.started_at = completed_at
        job.completed_at = completed_at
        job.result = {}
        unit_of_work.commit()
    return report_id


def _add_finding(
    factory: UnitOfWorkFactory, _annotation: Annotation, report_id: UUID
) -> None:
    with factory() as writer:
        writer.qc_reports.record_batch(report_id, [_finding(2)], {"MGI": 1})
        writer.commit()


def _list_findings(factory: UnitOfWorkFactory, report_id: UUID) -> ResultPage[Any]:
    return QcReportService(factory).findings(
        READER,
        report_id,
        issue_type=None,
        owning_group_id=None,
        page=FIRST_PAGE,
    )


@pytest.fixture
def commit_after_page_query(
    database_engine: Engine,
) -> Iterator[Callable[[Callable[[], None]], None]]:
    """Run a write once, right after the next page query on the services' engine.

    The write runs after the first statement that contains `LIMIT`. In a list
    operation, only the page query has one. The count runs after the page
    query, so the write lands between the page and its total. The write uses
    its own pooled connection and commits before the list operation goes on.

    Yields:
        A function that arms the listener with the write to run.
    """
    armed: list[Callable[[], None]] = []

    def after_cursor_execute(
        _connection: object, _cursor: object, statement: str, *_args: object
    ) -> None:
        if not armed or "LIMIT" not in statement:
            return
        armed.pop()()

    event.listen(database_engine, "after_cursor_execute", after_cursor_execute)
    try:
        yield armed.append
    finally:
        event.remove(database_engine, "after_cursor_execute", after_cursor_execute)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            ListCase(_seed_annotation, _add_annotation, _list_annotations),
            id="annotations",
        ),
        pytest.param(
            ListCase(_seed_annotation, _add_version, _list_versions),
            id="annotation_versions",
        ),
        pytest.param(
            ListCase(_seed_comment, _add_comment, _list_comments),
            id="annotation_comments",
        ),
        pytest.param(ListCase(_seed_job, _add_job, _list_jobs), id="jobs"),
        pytest.param(
            ListCase(_seed_report, _add_report, _list_reports), id="qc_reports"
        ),
        pytest.param(
            ListCase(_seed_finding, _add_finding, _list_findings), id="qc_findings"
        ),
    ],
)
def test_list_total_ignores_an_item_committed_after_its_page_query(
    case: ListCase,
    unit_of_work_factory: UnitOfWorkFactory,
    validated_annotation: Annotation,
    commit_after_page_query: Callable[[Callable[[], None]], None],
) -> None:
    """A list's total counts the same items its page was read from.

    Another transaction commits a matching item after the page query and
    before the count. The total still reports one item, as the page does. A
    later read sees both items, so the concurrent item does match the list.
    """
    seeded = case.seed(unit_of_work_factory, validated_annotation)
    writer_calls = 0

    def write() -> None:
        nonlocal writer_calls
        writer_calls += 1
        case.add_concurrently(unit_of_work_factory, validated_annotation, seeded)

    commit_after_page_query(write)
    page = case.read(unit_of_work_factory, seeded)

    assert writer_calls == 1
    assert len(page.items) == 1
    assert page.total == 1

    later = case.read(unit_of_work_factory, seeded)
    assert len(later.items) == 2
    assert later.total == 2
