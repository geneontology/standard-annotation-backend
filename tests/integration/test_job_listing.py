"""Verify which jobs each job list filter selects, and the order they come in.

`test_job_list_api.py` covers the route itself: paging, links, errors, and access.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from seeding import store_job
from sqlalchemy.orm import Session, sessionmaker

from standard_annotation_backend.domain.auth import (
    AuthorizationRole,
    AuthorizationScope,
    RequestContext,
)
from standard_annotation_backend.domain.jobs import (
    JobFilters,
    JobStatus,
    JobType,
)
from standard_annotation_backend.domain.pagination import PageRequest
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.job_service import JobService

BASE = datetime(2026, 12, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)

ADMIN = RequestContext(
    actor_id="admin",
    token_id=UUID("00000000-0000-0000-0000-000000000801"),
    token_name="Admin",
    role=AuthorizationRole.ADMIN,
    scope=AuthorizationScope.GLOBAL,
    group_id=None,
)

ALL_AT_ONCE = PageRequest(limit=50)


def _listed(
    unit_of_work_factory: UnitOfWorkFactory, filters: JobFilters | None = None
) -> list[UUID]:
    """Return the IDs of every job the filters match, in listed order."""
    page = JobService(unit_of_work_factory).list(
        ADMIN, filters or JobFilters(), ALL_AT_ONCE
    )
    return [job.job_id for job in page.items]


def _link(
    unit_of_work_factory: UnitOfWorkFactory, parent: UUID, *follow_ups: UUID
) -> None:
    with unit_of_work_factory() as unit_of_work:
        unit_of_work.jobs.add_follow_ups(parent, follow_ups)
        unit_of_work.commit()


def test_jobs_are_listed_newest_first_and_ties_by_descending_id(
    session_factory: sessionmaker[Session], unit_of_work_factory: UnitOfWorkFactory
) -> None:
    """Jobs come newest first, and jobs created together come larger ID first."""
    oldest = store_job(session_factory, created_at=BASE)
    first_tied = store_job(session_factory, created_at=BASE + HOUR)
    second_tied = store_job(session_factory, created_at=BASE + HOUR)

    assert _listed(unit_of_work_factory) == [
        *sorted([first_tied, second_tied], reverse=True),
        oldest,
    ]


def test_status_and_type_filters_match_any_of_their_values(
    session_factory: sessionmaker[Session], unit_of_work_factory: UnitOfWorkFactory
) -> None:
    """Each filter that names several values matches a job with any one of them.

    A job must match every filter that is set.
    """
    queued = store_job(session_factory, created_at=BASE)
    running = store_job(
        session_factory, created_at=BASE + HOUR, status=JobStatus.RUNNING
    )
    succeeded = store_job(
        session_factory, created_at=BASE + 2 * HOUR, status=JobStatus.SUCCEEDED
    )
    replacement = store_job(
        session_factory, created_at=BASE + 3 * HOUR, job_type=JobType.TERM_REPLACEMENT
    )
    entity = store_job(
        session_factory, created_at=BASE + 4 * HOUR, job_type=JobType.ENTITY_REFRESH
    )
    succeeded_replacement = store_job(
        session_factory,
        created_at=BASE + 5 * HOUR,
        job_type=JobType.TERM_REPLACEMENT,
        status=JobStatus.SUCCEEDED,
    )
    active = frozenset({JobStatus.QUEUED, JobStatus.RUNNING})
    wanted = frozenset({JobType.ONTOLOGY_REFRESH, JobType.TERM_REPLACEMENT})

    assert _listed(unit_of_work_factory, JobFilters(statuses=active)) == [
        entity,
        replacement,
        running,
        queued,
    ]
    assert _listed(unit_of_work_factory, JobFilters(job_types=wanted)) == [
        succeeded_replacement,
        replacement,
        succeeded,
        running,
        queued,
    ]
    assert _listed(
        unit_of_work_factory, JobFilters(statuses=active, job_types=wanted)
    ) == [replacement, running, queued]


def test_source_group_and_requester_filters_match_exactly(
    session_factory: sessionmaker[Session], unit_of_work_factory: UnitOfWorkFactory
) -> None:
    """The source, group, and requester filters match their values exactly.

    A term replacement over all groups has no `group_key`, so a group filter
    never matches it.
    """
    go = store_job(session_factory, created_at=BASE, parameters={"source_key": "go"})
    mondo = store_job(
        session_factory, created_at=BASE + HOUR, parameters={"source_key": "mondo"}
    )
    mgi = store_job(
        session_factory,
        created_at=BASE + 2 * HOUR,
        job_type=JobType.TERM_REPLACEMENT,
        parameters={"group_key": "MGI"},
    )
    all_groups = store_job(
        session_factory,
        created_at=BASE + 3 * HOUR,
        job_type=JobType.TERM_REPLACEMENT,
        parameters={},
    )
    cli = store_job(session_factory, created_at=BASE + 4 * HOUR, requested_by="cli")

    assert _listed(unit_of_work_factory, JobFilters(source_key="go")) == [go]
    assert _listed(unit_of_work_factory, JobFilters(group_key="MGI")) == [mgi]
    assert _listed(unit_of_work_factory, JobFilters(requested_by="scheduler")) == [
        all_groups,
        mgi,
        mondo,
        go,
    ]
    assert _listed(unit_of_work_factory, JobFilters(requested_by="cli")) == [cli]


def test_queued_by_returns_a_shared_follow_up_for_each_parent(
    session_factory: sessionmaker[Session], unit_of_work_factory: UnitOfWorkFactory
) -> None:
    """A follow-up that two jobs joined is listed under each of them."""
    first = store_job(session_factory, created_at=BASE)
    second = store_job(session_factory, created_at=BASE + HOUR)
    child = store_job(
        session_factory, created_at=BASE + 2 * HOUR, job_type=JobType.TERM_REPLACEMENT
    )
    _link(unit_of_work_factory, first, child)
    _link(unit_of_work_factory, second, child)

    assert _listed(unit_of_work_factory, JobFilters(queued_by=first)) == [child]
    assert _listed(unit_of_work_factory, JobFilters(queued_by=second)) == [child]


def test_time_windows_include_after_and_exclude_before(
    session_factory: sessionmaker[Session], unit_of_work_factory: UnitOfWorkFactory
) -> None:
    """A window includes its `after` instant and excludes its `before` instant.

    A job that has not completed matches no completion window.
    """
    queued = store_job(session_factory, created_at=BASE)
    succeeded = store_job(
        session_factory,
        created_at=BASE,
        status=JobStatus.SUCCEEDED,
        completed_at=BASE + HOUR,
    )

    assert _listed(unit_of_work_factory, JobFilters(created_after=BASE)) == sorted(
        [queued, succeeded], reverse=True
    )
    assert _listed(unit_of_work_factory, JobFilters(created_before=BASE)) == []
    assert _listed(unit_of_work_factory, JobFilters(completed_after=BASE)) == [
        succeeded
    ]
    assert _listed(unit_of_work_factory, JobFilters(completed_before=BASE + HOUR)) == []
    assert _listed(
        unit_of_work_factory,
        JobFilters(completed_after=BASE + HOUR, completed_before=BASE + 2 * HOUR),
    ) == [succeeded]
