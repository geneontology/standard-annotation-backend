"""Verify the global-admin refresh and job routes."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from annotation_refresh_helpers import seed_group_import
from fastapi import status
from fastapi.testclient import TestClient
from refresh_helpers import (
    TEST_SOURCES,
    FakeFetchers,
    OboTerm,
    build_runner,
    obo,
    sources_with_entities,
)
from seeding import create_job
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from standard_annotation_backend.api.dependencies import get_authenticated_context
from standard_annotation_backend.api.routes import admin
from standard_annotation_backend.domain.annotation_management import (
    AnnotationManagementMode,
)
from standard_annotation_backend.domain.auth import (
    AuthorizationRole,
    AuthorizationScope,
    RequestContext,
)
from standard_annotation_backend.domain.jobs import JobType
from standard_annotation_backend.main import app
from standard_annotation_backend.persistence.models import (
    JobFollowUpRecord,
    JobRecord,
)
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.job_service import Job
from standard_annotation_backend.workers import tasks

ROUTES = {
    "/admin/authorization-refreshes": ("authorization_refresh", ["go-site"], "go-site"),
    "/admin/rules-refreshes": ("rules_refresh", ["go-site"], "go-site"),
    "/admin/ontology-refreshes": ("ontology_refresh", ["go"], "go"),
    "/admin/entity-refreshes": ("entity_refresh", ["mgi", "rgd"], "rgd"),
    "/admin/annotation-refreshes": (
        "annotation_refresh",
        ["mgi-gpad", "rgd-gpad"],
        "rgd-gpad",
    ),
}
CUTOVER_ROUTE = "/admin/annotation-cutovers"
AUTHORIZATION_ROUTE = "/admin/authorization-refreshes"
RULES_ROUTE = "/admin/rules-refreshes"
SINGLE_SOURCE_ROUTES = (AUTHORIZATION_ROUTE, RULES_ROUTE)
SOURCE_KEY_ROUTES = sorted(path for path in ROUTES if path not in SINGLE_SOURCE_ROUTES)


def _refresh_all_body(path: str) -> dict[str, object] | None:
    """Return the body that refreshes every source; single-source routes take none."""
    return None if path in SINGLE_SOURCE_ROUTES else {}


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[Job]:
    """Use test sources and record dispatched jobs instead of using Celery."""
    sent: list[Job] = []
    monkeypatch.setattr(
        admin, "get_settings", lambda: SimpleNamespace(sources=TEST_SOURCES)
    )
    monkeypatch.setattr(tasks, "dispatch_job", sent.append)
    return sent


def _context(role: AuthorizationRole, scope: AuthorizationScope) -> RequestContext:
    return RequestContext(
        actor_id="someone",
        token_id=UUID("00000000-0000-0000-0000-000000000777"),
        token_name="Denied",
        role=role,
        scope=scope,
        group_id=None if scope is AuthorizationScope.GLOBAL else "MGI",
    )


@pytest.mark.parametrize("path", sorted(ROUTES))
def test_refresh_all_returns_202_with_one_job_per_source(
    integration_api_client: TestClient, dispatched: list[Job], path: str
) -> None:
    """An empty body refreshes every configured source of the route's kind."""
    job_type, keys, _ = ROUTES[path]

    response = integration_api_client.post(path, json=_refresh_all_body(path))

    assert response.status_code == status.HTTP_202_ACCEPTED
    jobs = response.json()["jobs"]
    assert [job["job_type"] for job in jobs] == [job_type] * len(keys)
    assert [job["status"] for job in jobs] == ["queued"] * len(keys)
    assert sorted(job["parameters"]["source_key"] for job in jobs) == sorted(keys)
    assert all(set(job["parameters"]) == {"source_key"} for job in jobs)
    assert jobs[0]["sent_at"] is not None
    assert (jobs[0]["queued_by"], jobs[0]["follow_ups"]) == ([], [])
    assert len(dispatched) == len(keys)


@pytest.mark.parametrize("path", SOURCE_KEY_ROUTES)
def test_refresh_one_source_and_reuse_its_unfinished_job(
    integration_api_client: TestClient, dispatched: list[Job], path: str
) -> None:
    """A named source gets one job; asking again returns the same job."""
    _, _, key = ROUTES[path]

    first = integration_api_client.post(path, json={"source_key": key})
    second = integration_api_client.post(path, json={"source_key": key})

    assert first.status_code == second.status_code == status.HTTP_202_ACCEPTED
    assert [job["job_id"] for job in first.json()["jobs"]] == [
        job["job_id"] for job in second.json()["jobs"]
    ]


@pytest.mark.parametrize("path", SOURCE_KEY_ROUTES)
def test_unknown_source_is_422_unknown_source(
    integration_api_client: TestClient,
    dispatched: list[Job],
    session_factory: sessionmaker[Session],
    path: str,
) -> None:
    """An unconfigured key is reported at the body's `source_key` and creates no job."""
    response = integration_api_client.post(path, json={"source_key": "missing"})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == {
        "error": {
            "code": "unknown_source",
            "message": "Source is not configured",
            "details": [
                {
                    "location": ["body", "source_key"],
                    "message": "Source is not configured",
                    "type": "unknown_source",
                }
            ],
        }
    }
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(JobRecord)) == 0


@pytest.mark.parametrize("path", SOURCE_KEY_ROUTES)
@pytest.mark.parametrize(
    "body", [{"source_key": "go", "extra": 1}, {"source_key": "Bad"}]
)
def test_invalid_bodies_are_rejected(
    integration_api_client: TestClient,
    dispatched: list[Job],
    path: str,
    body: dict[str, object],
) -> None:
    """Unexpected fields and malformed keys fail request validation."""
    response = integration_api_client.post(path, json=body)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


@pytest.mark.parametrize("path", SINGLE_SOURCE_ROUTES)
def test_single_source_refresh_needs_no_body_and_reuses_its_unfinished_job(
    integration_api_client: TestClient, dispatched: list[Job], path: str
) -> None:
    """A kind with one source is refreshed without naming it.

    A second request while the first job is unfinished returns that same job.
    """
    job_type, _, key = ROUTES[path]

    first = integration_api_client.post(path)
    second = integration_api_client.post(path)

    assert first.status_code == second.status_code == status.HTTP_202_ACCEPTED
    [job] = first.json()["jobs"]
    assert job["job_type"] == job_type
    assert [job["job_id"] for job in second.json()["jobs"]] == [job["job_id"]]
    assert [sent.parameters for sent in dispatched] == [
        {"source_key": key},
        {"source_key": key},
    ]


DENIED = [
    (AuthorizationRole.ADMIN, AuthorizationScope.GROUP),
    (AuthorizationRole.EDIT, AuthorizationScope.GLOBAL),
    (AuthorizationRole.READ, AuthorizationScope.GLOBAL),
    (AuthorizationRole.EDIT, AuthorizationScope.GROUP),
    (AuthorizationRole.EDIT, AuthorizationScope.SELF),
]


@pytest.mark.parametrize("path", [*sorted(ROUTES), CUTOVER_ROUTE])
@pytest.mark.parametrize(("role", "scope"), DENIED)
def test_only_global_admins_can_refresh_and_denial_precedes_lookup(
    integration_api_client: TestClient,
    dispatched: list[Job],
    session_factory: sessionmaker[Session],
    path: str,
    role: AuthorizationRole,
    scope: AuthorizationScope,
) -> None:
    """Every other context gets 403, even for an unknown key, and no job."""
    app.dependency_overrides[get_authenticated_context] = lambda: _context(role, scope)

    body = None if path in SINGLE_SOURCE_ROUTES else {"source_key": "missing"}

    response = integration_api_client.post(path, json=body)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert dispatched == []
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(JobRecord)) == 0


def test_global_admin_reads_a_job_and_unknown_job_is_404(
    integration_api_client: TestClient, dispatched: list[Job]
) -> None:
    """A global admin reads a job by id; an unknown job id is a 404."""
    created = integration_api_client.post(
        "/admin/ontology-refreshes", json={"source_key": "go"}
    ).json()["jobs"][0]

    found = integration_api_client.get(f"/admin/jobs/{created['job_id']}")
    missing = integration_api_client.get(f"/admin/jobs/{uuid4()}")

    assert found.status_code == status.HTTP_200_OK
    assert found.json()["job_id"] == created["job_id"]
    assert missing.status_code == status.HTTP_404_NOT_FOUND
    assert missing.json() == {
        "error": {"code": "job_not_found", "message": "Job was not found"}
    }


@pytest.mark.parametrize("path", sorted(ROUTES))
def test_dispatch_failure_returns_failed_job_without_broker_details(
    integration_api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
) -> None:
    """A job that cannot be sent to the broker is returned as failed."""
    _, _, key = ROUTES[path]
    monkeypatch.setattr(
        admin, "get_settings", lambda: SimpleNamespace(sources=TEST_SOURCES)
    )

    def fail(_job: Job) -> None:
        raise ConnectionError("redis://user:secret@broker")

    monkeypatch.setattr(tasks, "dispatch_job", fail)

    body = None if path in SINGLE_SOURCE_ROUTES else {"source_key": key}

    response = integration_api_client.post(path, json=body)

    assert response.status_code == status.HTTP_202_ACCEPTED
    job = response.json()["jobs"][0]
    assert job["status"] == "failed"
    assert job["error"].endswith("refresh could not be dispatched")
    assert job["progress"] == {"phase": "failed", "failure_code": "dispatch_failed"}
    assert "secret" not in response.text


def test_refresh_all_entities_with_no_sources_returns_no_jobs(
    integration_api_client: TestClient,
    dispatched: list[Job],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing configured and nothing active yields an empty job list."""
    monkeypatch.setattr(
        admin,
        "get_settings",
        lambda: SimpleNamespace(sources=sources_with_entities({})),
    )

    response = integration_api_client.post("/admin/entity-refreshes", json={})

    assert response.status_code == status.HTTP_202_ACCEPTED
    assert response.json() == {"jobs": []}


@pytest.mark.parametrize("path", [*sorted(ROUTES), CUTOVER_ROUTE])
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}])
def test_missing_and_invalid_bearer_credentials_are_rejected(
    integration_api_client: TestClient,
    dispatched: list[Job],
    path: str,
    headers: dict[str, str],
) -> None:
    """Refresh routes require bearer authentication."""
    app.dependency_overrides.pop(get_authenticated_context)

    response = integration_api_client.post(
        path, json=_refresh_all_body(path), headers=headers
    )

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert dispatched == []


def test_job_read_returns_every_public_field(
    integration_api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """A global admin reads another requester's job with every public field."""
    job_id = UUID("00000000-0000-0000-0000-000000000901")
    parent_id = UUID("00000000-0000-0000-0000-000000000902")
    created = datetime(2026, 9, 24, 12, 0, tzinfo=UTC)

    with session_factory.begin() as session:
        session.add(
            JobRecord(
                job_id=job_id,
                job_type="authorization_refresh",
                status="succeeded",
                requested_by="scheduler",
                parameters={"source_key": "go-site"},
                progress={"processed": 3, "total": 3},
                warnings=["One unknown team was ignored"],
                result={"applied": True},
                error=None,
                created_at=created,
                updated_at=created + timedelta(minutes=2),
                started_at=created + timedelta(minutes=1),
                completed_at=created + timedelta(minutes=2),
                sent_at=created + timedelta(seconds=30),
            )
        )
        session.add(
            JobRecord(
                job_id=parent_id,
                job_type="ontology_refresh",
                status="queued",
                requested_by="scheduler",
                parameters={"source_key": "go"},
                created_at=created,
                updated_at=created,
            )
        )
        session.flush()
        session.add(JobFollowUpRecord(job_id=parent_id, follow_up_job_id=job_id))

    response = integration_api_client.get(f"/admin/jobs/{job_id}")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "job_id": str(job_id),
        "job_type": "authorization_refresh",
        "status": "succeeded",
        "requested_by": "scheduler",
        "parameters": {"source_key": "go-site"},
        "progress": {"processed": 3, "total": 3},
        "warnings": ["One unknown team was ignored"],
        "result": {"applied": True},
        "error": None,
        "created_at": "2026-09-24T12:00:00Z",
        "updated_at": "2026-09-24T12:02:00Z",
        "started_at": "2026-09-24T12:01:00Z",
        "completed_at": "2026-09-24T12:02:00Z",
        "sent_at": "2026-09-24T12:00:30Z",
        "queued_by": [str(parent_id)],
        "follow_ups": [],
    }


def test_a_refresh_and_its_follow_up_are_linked_when_read_by_id(
    integration_api_client: TestClient,
    unit_of_work_factory: UnitOfWorkFactory,
    database_engine: Engine,
) -> None:
    """After a refresh succeeds, it lists its replacement job as a follow-up.

    Reading the replacement job by ID lists the refresh in `queued_by`.
    """
    refresh = create_job(
        unit_of_work_factory,
        job_type=JobType.ONTOLOGY_REFRESH,
        parameters={"source_key": "go"},
    )
    build_runner(
        database_engine,
        unit_of_work_factory,
        FakeFetchers({"go": obo(OboTerm("GO:0000001"))}),
        dispatch_follow_up=lambda _job: None,
    ).run(refresh.job_id)

    refresh_response = integration_api_client.get(
        f"/admin/jobs/{refresh.job_id}"
    ).json()
    follow_up = integration_api_client.get(
        f"/admin/jobs/{refresh_response['follow_ups'][0]}"
    ).json()

    assert follow_up["job_type"] == "term_replacement"
    assert follow_up["queued_by"] == [str(refresh.job_id)]


@pytest.mark.parametrize("job_exists", [True, False])
@pytest.mark.parametrize(("role", "scope"), DENIED)
def test_job_read_denial_does_not_reveal_whether_the_job_exists(
    integration_api_client: TestClient,
    dispatched: list[Job],
    role: AuthorizationRole,
    scope: AuthorizationScope,
    job_exists: bool,
) -> None:
    """Callers without access get the same 403 for an existing or unknown job."""
    job_id = uuid4()
    if job_exists:
        job_id = integration_api_client.post(
            "/admin/ontology-refreshes", json={"source_key": "go"}
        ).json()["jobs"][0]["job_id"]
    app.dependency_overrides[get_authenticated_context] = lambda: _context(role, scope)

    response = integration_api_client.get(f"/admin/jobs/{job_id}")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json() == {
        "error": {"code": "permission_denied", "message": "Permission denied"}
    }


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer invalid"}])
def test_job_read_requires_valid_bearer_authentication(
    integration_api_client: TestClient, headers: dict[str, str]
) -> None:
    """A job identifier does not bypass missing or invalid credentials."""
    app.dependency_overrides.pop(get_authenticated_context)

    response = integration_api_client.get(f"/admin/jobs/{uuid4()}", headers=headers)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_cutover_starts_one_cutover_job(
    integration_api_client: TestClient, dispatched: list[Job]
) -> None:
    """A cutover request returns 202 with one queued cutover job."""
    response = integration_api_client.post(
        CUTOVER_ROUTE, json={"source_key": "mgi-gpad"}
    )

    assert response.status_code == status.HTTP_202_ACCEPTED
    [job] = response.json()["jobs"]
    assert (job["job_type"], job["status"]) == ("annotation_cutover", "queued")
    assert [item.job_type.value for item in dispatched] == ["annotation_cutover"]


@pytest.mark.parametrize(
    ("body", "code"),
    [({}, "request_validation_error"), ({"source_key": "zfin"}, "unknown_source")],
)
def test_cutover_requires_a_configured_source(
    integration_api_client: TestClient,
    dispatched: list[Job],
    body: dict[str, object],
    code: str,
) -> None:
    """A cutover without a configured source key returns 422 and starts nothing."""
    response = integration_api_client.post(CUTOVER_ROUTE, json=body)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"]["code"] == code
    assert dispatched == []


@pytest.mark.parametrize("path", ["/admin/annotation-refreshes", CUTOVER_ROUTE])
def test_sabe_managed_group_is_409_and_creates_no_job(
    integration_api_client: TestClient,
    dispatched: list[Job],
    session_factory: sessionmaker[Session],
    path: str,
) -> None:
    """GPAD requests for a SABE-managed group return 409 and create no job."""
    seed_group_import(
        session_factory,
        group_key="MGI",
        source_key="mgi-gpad",
        mode=AnnotationManagementMode.SABE_MANAGED,
    )

    with session_factory() as session:
        jobs_before = session.scalar(select(func.count()).select_from(JobRecord))

    response = integration_api_client.post(path, json={"source_key": "mgi-gpad"})

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json() == {
        "error": {
            "code": "group_sabe_managed",
            "message": (
                "The source's group is managed in SABE, so GPAD can no longer "
                "replace its annotations"
            ),
        }
    }
    assert dispatched == []
    with session_factory() as session:
        assert (
            session.scalar(select(func.count()).select_from(JobRecord)) == jobs_before
        )


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("/admin/annotation-refreshes", CUTOVER_ROUTE),
        (CUTOVER_ROUTE, "/admin/annotation-refreshes"),
    ],
)
def test_an_overlapping_gpad_job_is_409_and_creates_no_job(
    integration_api_client: TestClient,
    dispatched: list[Job],
    session_factory: sessionmaker[Session],
    first: str,
    second: str,
) -> None:
    """A GPAD request while the group has an unfinished job of the other type is 409."""
    assert (
        integration_api_client.post(first, json={"source_key": "mgi-gpad"}).status_code
        == status.HTTP_202_ACCEPTED
    )
    with session_factory() as session:
        jobs_before = session.scalar(select(func.count()).select_from(JobRecord))

    response = integration_api_client.post(second, json={"source_key": "mgi-gpad"})

    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["error"]["code"] == "annotation_job_in_progress"
    with session_factory() as session:
        assert (
            session.scalar(select(func.count()).select_from(JobRecord)) == jobs_before
        )
