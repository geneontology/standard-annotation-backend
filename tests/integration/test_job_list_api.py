"""Verify that global admins can list and filter jobs over HTTP."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from seeding import store_job
from sqlalchemy.orm import Session, sessionmaker

from standard_annotation_backend.api.dependencies import get_authenticated_context
from standard_annotation_backend.domain.auth import (
    AuthorizationRole,
    AuthorizationScope,
    RequestContext,
)
from standard_annotation_backend.domain.jobs import JobStatus, JobType
from standard_annotation_backend.domain.pagination import CursorKind, encode_cursor
from standard_annotation_backend.main import app
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory

PATH = "/admin/jobs"
HOUR = timedelta(hours=1)

DENIED = [
    (AuthorizationRole.ADMIN, AuthorizationScope.GROUP),
    (AuthorizationRole.EDIT, AuthorizationScope.GLOBAL),
    (AuthorizationRole.READ, AuthorizationScope.GLOBAL),
    (AuthorizationRole.EDIT, AuthorizationScope.GROUP),
    (AuthorizationRole.EDIT, AuthorizationScope.SELF),
]


def _context(role: AuthorizationRole, scope: AuthorizationScope) -> RequestContext:
    return RequestContext(
        actor_id="someone",
        token_id=UUID("00000000-0000-0000-0000-000000000777"),
        token_name="Denied",
        role=role,
        scope=scope,
        group_id=None if scope is AuthorizationScope.GLOBAL else "MGI",
    )


def _listed_ids(client: TestClient, params: dict[str, str]) -> list[str]:
    """Return the IDs the list route returns for these parameters, in order."""
    response = client.get(PATH, params=params)

    assert response.status_code == status.HTTP_200_OK
    return [item["job_id"] for item in response.json()["items"]]


def test_active_jobs_are_listed_newest_first(
    integration_api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """Repeating `status` lists queued and running jobs, newest first."""
    now = datetime.now(UTC)
    oldest = store_job(session_factory, created_at=now - 3 * HOUR)
    middle = store_job(
        session_factory, created_at=now - 2 * HOUR, status=JobStatus.RUNNING
    )
    newest = store_job(session_factory, created_at=now - HOUR)
    store_job(session_factory, created_at=now - 30 * HOUR, status=JobStatus.SUCCEEDED)

    response = integration_api_client.get(
        PATH, params=[("status", "queued"), ("status", "running")]
    )

    assert response.status_code == status.HTTP_200_OK
    assert [item["job_id"] for item in response.json()["items"]] == [
        str(newest),
        str(middle),
        str(oldest),
    ]


def test_recent_failures_are_selected_by_a_duration_or_its_timestamp(
    integration_api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """A duration and the timestamp it stands for select the same recent failures."""
    now = datetime.now(UTC)
    store_job(
        session_factory,
        created_at=now - 5 * HOUR,
        status=JobStatus.FAILED,
        completed_at=now - 2 * HOUR,
    )
    recent = store_job(
        session_factory,
        created_at=now - 5 * HOUR,
        status=JobStatus.FAILED,
        completed_at=now - timedelta(minutes=10),
    )

    by_duration = _listed_ids(
        integration_api_client, {"status": "failed", "completed_after": "PT1H"}
    )
    by_timestamp = _listed_ids(
        integration_api_client,
        {"status": "failed", "completed_after": (now - HOUR).isoformat()},
    )

    assert by_duration == by_timestamp == [str(recent)]


def test_queued_by_lists_follow_ups_and_listed_jobs_show_their_links(
    integration_api_client: TestClient,
    session_factory: sessionmaker[Session],
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """`queued_by` lists one job's follow-ups, and every listed job shows its links.

    An unknown job ID lists nothing.
    """
    now = datetime.now(UTC)
    parent = store_job(session_factory, created_at=now - 2 * HOUR)
    child = store_job(
        session_factory, created_at=now - HOUR, job_type=JobType.TERM_REPLACEMENT
    )
    unlinked = store_job(session_factory, created_at=now - HOUR)
    with unit_of_work_factory() as unit_of_work:
        unit_of_work.jobs.add_follow_ups(parent, [child])
        unit_of_work.commit()

    follow_ups = _listed_ids(integration_api_client, {"queued_by": str(parent)})
    unknown = _listed_ids(integration_api_client, {"queued_by": str(uuid4())})
    links = {
        item["job_id"]: (item["queued_by"], item["follow_ups"])
        for item in integration_api_client.get(PATH).json()["items"]
    }

    assert follow_ups == [str(child)]
    assert unknown == []
    assert links == {
        str(parent): ([], [str(child)]),
        str(child): ([str(parent)], []),
        str(unlinked): ([], []),
    }


def test_links_are_listed_oldest_first(
    integration_api_client: TestClient,
    session_factory: sessionmaker[Session],
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """A job's follow-ups, and the jobs that queued it, are listed oldest first.

    The jobs' IDs sort in a different order from their creation times.
    """
    now = datetime.now(UTC)
    parent = store_job(
        session_factory, created_at=now - 5 * HOUR, job_id=UUID(int=0xF0)
    )
    second_parent = store_job(
        session_factory, created_at=now - 4 * HOUR, job_id=UUID(int=0xE0)
    )
    earliest = store_job(session_factory, created_at=now - 3 * HOUR, job_id=UUID(int=3))
    middle = store_job(session_factory, created_at=now - 2 * HOUR, job_id=UUID(int=1))
    latest = store_job(session_factory, created_at=now - HOUR, job_id=UUID(int=2))
    with unit_of_work_factory() as unit_of_work:
        unit_of_work.jobs.add_follow_ups(parent, [latest, earliest, middle])
        unit_of_work.jobs.add_follow_ups(second_parent, [earliest])
        unit_of_work.commit()

    follow_ups = integration_api_client.get(f"{PATH}/{parent}").json()["follow_ups"]
    queued_by = integration_api_client.get(f"{PATH}/{earliest}").json()["queued_by"]

    assert follow_ups == [str(earliest), str(middle), str(latest)]
    assert queued_by == [str(parent), str(second_parent)]


def test_a_group_key_with_url_characters_is_matched(
    integration_api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """A group key such as a URL is matched as the exact text the client sent."""
    group_key = "http://informatics.jax.org"
    now = datetime.now(UTC)
    match = store_job(
        session_factory,
        created_at=now - HOUR,
        job_type=JobType.TERM_REPLACEMENT,
        parameters={"group_key": group_key},
    )
    store_job(
        session_factory,
        created_at=now - HOUR,
        job_type=JobType.TERM_REPLACEMENT,
        parameters={"group_key": "http://other.example.org"},
    )

    assert _listed_ids(integration_api_client, {"group_key": group_key}) == [str(match)]


def test_a_very_long_duration_matches_everything_after_and_nothing_before(
    integration_api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """A duration longer than the time since year 1 does not cause an error.

    `created_after` then matches every job, and `created_before` matches none.
    """
    now = datetime.now(UTC)
    stored = {
        str(store_job(session_factory, created_at=now - hours * HOUR))
        for hours in (1, 2, 3)
    }

    after = _listed_ids(integration_api_client, {"created_after": "P5000Y"})
    before = _listed_ids(integration_api_client, {"created_before": "P5000Y"})

    assert set(after) == stored
    assert before == []


def test_following_next_cursor_lists_each_matching_job_once(
    integration_api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """Following `next_cursor` lists every matching job once, in single-page order.

    Every page reports the same total. Some of the jobs share a creation time.
    """
    now = datetime.now(UTC)
    shared = now - HOUR
    for created_at in (now, shared, shared, shared, now - 2 * HOUR, now - 3 * HOUR):
        store_job(session_factory, created_at=created_at)
    for created_at in (shared, now - 2 * HOUR):
        store_job(session_factory, created_at=created_at, requested_by="cli")
    query = {"requested_by": "scheduler", "include_total": "true"}
    expected = _listed_ids(integration_api_client, {**query, "limit": "200"})
    assert len(expected) == 6

    walked: list[str] = []
    totals: list[int] = []
    params = {**query, "limit": "2"}
    for _ in range(len(expected) + 1):
        response = integration_api_client.get(PATH, params=params)
        assert response.status_code == status.HTTP_200_OK
        page = response.json()
        walked.extend(item["job_id"] for item in page["items"])
        totals.append(page["total"])
        if page["next_cursor"] is None:
            break
        params = {**query, "limit": "2", "cursor": page["next_cursor"]}

    assert walked == expected
    assert totals == [6, 6, 6]


@pytest.mark.parametrize(
    ("params", "expected_code"),
    [
        ({"offset": 0}, "unknown_query_parameter"),
        (
            {
                "cursor": encode_cursor(
                    CursorKind.QC_REPORTS, (datetime.now(UTC), uuid4())
                )
            },
            "invalid_cursor",
        ),
        ({"cursor": "!!!"}, "invalid_cursor"),
        ({"created_after": "2026-12-07T00:00:00"}, "request_validation_error"),
        ({"completed_after": "PT0S"}, "request_validation_error"),
        ({"created_before": "-P1D"}, "request_validation_error"),
        ({"queued_by": "not-a-uuid"}, "request_validation_error"),
        ({"status": "paused"}, "request_validation_error"),
    ],
)
def test_unknown_parameters_invalid_cursors_and_bad_values_are_rejected(
    integration_api_client: TestClient,
    params: dict[str, str | int],
    expected_code: str,
) -> None:
    """The route refuses unknown parameters, bad cursors, and bad filter values."""
    response = integration_api_client.get(PATH, params=params)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"]["code"] == expected_code


@pytest.mark.parametrize(("role", "scope"), DENIED)
def test_only_global_admins_list_jobs(
    integration_api_client: TestClient,
    role: AuthorizationRole,
    scope: AuthorizationScope,
) -> None:
    """Every caller other than a global admin gets 403."""
    app.dependency_overrides[get_authenticated_context] = lambda: _context(role, scope)

    response = integration_api_client.get(PATH)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["error"]["code"] == "permission_denied"
