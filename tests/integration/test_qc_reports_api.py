"""Verify starting QC reports and reading them within each reader's scope."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from refresh_helpers import build_scan_runner
from request_contexts import use_context
from seeding import create_job, insert_annotation, unvalidated_update
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from standard_annotation_backend.domain.annotations import Annotation
from standard_annotation_backend.domain.auth import (
    AuthorizationContext,
    AuthorizationRole,
    AuthorizationScope,
)
from standard_annotation_backend.domain.jobs import JobStatus, JobType
from standard_annotation_backend.domain.pagination import CursorKind, encode_cursor
from standard_annotation_backend.domain.qc_reports import ISSUE_TYPES
from standard_annotation_backend.persistence.models import (
    AnnotationRecord,
    AnnotationVersionRecord,
    JobRecord,
)
from standard_annotation_backend.persistence.repositories import QcReportRepository
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.job_service import Job
from standard_annotation_backend.workers import tasks

PATH = "/reports/annotation-qc"
START_PATH = "/admin/annotation-qc-reports"


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[UUID]:
    """Record dispatched report jobs instead of sending them to Celery."""
    jobs: list[UUID] = []

    def record(job: Job) -> None:
        jobs.append(job.job_id)

    monkeypatch.setattr(tasks, "dispatch_job", record)
    return jobs


def _use(role: str, scope: str, *, actor: str = "someone", group: str = "MGI") -> None:
    """Send the client's requests with a token of this role and scope.

    `integration_api_client` restores its own identity when the test ends.
    """
    context = AuthorizationContext(
        actor_id=actor,
        role=AuthorizationRole(role),
        scope=AuthorizationScope(scope),
        group_id=None if scope == "global" else group,
    )
    use_context(context)


def _annotation(**changes: object) -> Annotation:
    return Annotation.model_validate(
        {
            "db_object_id": "UniProtKB:NOPE",
            "relation": "RO:0002331",
            "ontology_class_id": "GO:0006915",
            "references": ["PMID:1"],
            "evidence_type": "ECO:0000314",
            "annotation_date": "2026-11-12",
            "assigned_by": "MGI",
            **changes,
        }
    )


def _run(
    unit_of_work_factory: UnitOfWorkFactory, database_engine: Engine, report_id: UUID
) -> None:
    build_scan_runner(database_engine, unit_of_work_factory).run(report_id)


def _start(client: TestClient, body: dict[str, object]) -> UUID:
    """Start a report as the client's identity and return its ID."""
    response = client.post(START_PATH, json=body)
    assert response.status_code == status.HTTP_202_ACCEPTED
    return UUID(response.json()["job_id"])


@pytest.fixture
def completed_report(
    integration_api_client: TestClient,
    sent: list[UUID],
    active_annotation_subjects: None,
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
    database_engine: Engine,
) -> UUID:
    """Run an all-groups report over three annotations with issues in two groups.

    Two MGI annotations, one created by `someone` and one by `curator`, and one
    RGD annotation all name an unknown entity.
    """
    with session_factory() as session:
        insert_annotation(
            session, _annotation(), owning_group_id="MGI", actor_id="someone"
        )
        insert_annotation(
            session,
            _annotation(references=["PMID:2"]),
            owning_group_id="MGI",
            actor_id="curator",
        )
        insert_annotation(
            session,
            _annotation(references=["PMID:3"]),
            owning_group_id="RGD",
            actor_id="curator",
        )
        session.commit()
    response = integration_api_client.post(START_PATH, json={})
    assert response.status_code == status.HTTP_202_ACCEPTED
    report_id = UUID(response.json()["job_id"])
    _run(unit_of_work_factory, database_engine, report_id)
    return report_id


def test_the_summary_counts_issue_types_within_each_group(
    integration_api_client: TestClient, completed_report: UUID
) -> None:
    """Each group's counts break down by issue type, limited to the reader's groups."""
    everything = integration_api_client.get(f"{PATH}/{completed_report}").json()
    _use("read", "group")
    mine = integration_api_client.get(f"{PATH}/{completed_report}").json()

    assert {g: c["by_issue_type"] for g, c in everything["by_group"].items()} == {
        "MGI": {"unknown_entity": 2},
        "RGD": {"unknown_entity": 1},
    }
    assert {g: c["by_issue_type"] for g, c in mine["by_group"].items()} == {
        "MGI": {"unknown_entity": 2}
    }


def test_the_summary_says_whether_findings_are_still_kept(
    integration_api_client: TestClient,
    completed_report: UUID,
    sent: list[UUID],
    unit_of_work_factory: UnitOfWorkFactory,
    database_engine: Engine,
) -> None:
    """Only the latest succeeded report of a scope keeps its findings."""
    assert (
        integration_api_client.get(f"{PATH}/{completed_report}").json()[
            "findings_available"
        ]
        is True
    )
    newer = _start(integration_api_client, {})
    assert (
        integration_api_client.get(f"{PATH}/{newer}").json()["findings_available"]
        is False
    )
    _run(unit_of_work_factory, database_engine, newer)
    assert (
        integration_api_client.get(f"{PATH}/{completed_report}").json()[
            "findings_available"
        ]
        is False
    )
    assert (
        integration_api_client.get(f"{PATH}/{newer}").json()["findings_available"]
        is True
    )


def test_a_global_admin_starts_reports_that_join_the_queued_one(
    integration_api_client: TestClient, sent: list[UUID]
) -> None:
    """Starting twice for one scope returns the same queued job; another scope is new."""
    first = integration_api_client.post(START_PATH, json={})
    again = integration_api_client.post(START_PATH, json={})
    group = integration_api_client.post(START_PATH, json={"owning_group_id": "MGI"})

    assert first.status_code == status.HTTP_202_ACCEPTED
    assert first.json()["job_type"] == "annotation_qc_report"
    assert first.json()["status"] == "queued"
    assert (first.json()["queued_by"], first.json()["follow_ups"]) == ([], [])
    assert again.json()["job_id"] == first.json()["job_id"]
    assert group.json()["job_id"] != first.json()["job_id"]
    scope = integration_api_client.get(f"{PATH}/{group.json()['job_id']}").json()
    assert scope["owning_group_id"] == "MGI"
    assert sent == [
        UUID(first.json()["job_id"]),
        UUID(first.json()["job_id"]),
        UUID(group.json()["job_id"]),
    ]


@pytest.mark.parametrize(
    ("role", "scope", "body"),
    [
        ("admin", "group", {}),
        ("admin", "group", {"owning_group_id": "MGI"}),
        ("admin", "self", {"owning_group_id": "MGI"}),
        ("edit", "global", {}),
        ("read", "global", {}),
    ],
)
def test_only_global_admins_start_reports(
    integration_api_client: TestClient,
    sent: list[UUID],
    role: str,
    scope: str,
    body: dict[str, object],
) -> None:
    """Only a global admin may start a report, even for the caller's own group.

    A refused request sends nothing to a worker.
    """
    _use(role, scope)
    response = integration_api_client.post(START_PATH, json=body)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["error"]["code"] == "permission_denied"
    assert sent == []


def test_the_summary_reports_versions_and_counts_by_type_and_group(
    integration_api_client: TestClient,
    completed_report: UUID,
    session_factory: sessionmaker[Session],
) -> None:
    """A global reader sees every group's counts and the reference data recorded."""
    response = integration_api_client.get(f"{PATH}/{completed_report}")

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert body["report_id"] == str(completed_report)
    assert body["status"] == "succeeded"
    assert body["owning_group_id"] is None
    assert body["completed_at"] is not None
    assert (body["annotations_checked"], body["annotations_with_issues"]) == (3, 3)
    assert body["by_issue_type"] == {"unknown_entity": 3}
    assert body["by_group"] == {
        "MGI": {
            "annotations_checked": 2,
            "annotations_with_issues": 2,
            "by_issue_type": {"unknown_entity": 2},
        },
        "RGD": {
            "annotations_checked": 1,
            "annotations_with_issues": 1,
            "by_issue_type": {"unknown_entity": 1},
        },
    }
    assert body["sabe_version"]
    assert body["schema_version"]
    (versions,) = body["reference_data"]
    assert {use["ontology_key"] for use in versions["ontologies"]} >= {"go"}
    assert versions["go_site_revision"]
    with session_factory() as session:
        stored = session.get_one(JobRecord, completed_report).result
    assert stored is not None
    assert body["reference_data"] == stored["reference_data"]


@pytest.mark.parametrize(
    ("scope", "visible"),
    [("self", 1), ("group", 2), ("global", 3)],
)
def test_readers_see_findings_within_their_scope_and_counts_by_group(
    integration_api_client: TestClient,
    completed_report: UUID,
    scope: str,
    visible: int,
) -> None:
    """Each reader lists only the findings its scope can read.

    A self reader sees findings for annotations it created, a group reader its
    group's, and a global reader all. Restricted readers' counts cover only
    their group.
    """
    _use("read", scope)
    summary = integration_api_client.get(f"{PATH}/{completed_report}").json()
    findings = integration_api_client.get(
        f"{PATH}/{completed_report}/findings", params={"include_total": "true"}
    ).json()

    assert findings["total"] == visible
    if scope == "global":
        assert set(summary["by_group"]) == {"MGI", "RGD"}
    else:
        assert set(summary["by_group"]) == {"MGI"}
        assert summary["annotations_with_issues"] == 2


def test_a_reader_of_another_group_sees_no_counts_or_findings(
    integration_api_client: TestClient, completed_report: UUID
) -> None:
    """A group with no annotations in the report sees an empty summary and page."""
    _use("read", "group", group="ZFIN")
    summary = integration_api_client.get(f"{PATH}/{completed_report}").json()
    findings = integration_api_client.get(
        f"{PATH}/{completed_report}/findings",
        params={"owning_group_id": "MGI", "include_total": "true"},
    ).json()

    assert summary["status"] == "succeeded"
    assert (summary["annotations_checked"], summary["by_group"]) == (0, {})
    assert summary["by_issue_type"] == {}
    assert findings["total"] == 0


def test_findings_filter_by_issue_type_and_group_and_page(
    integration_api_client: TestClient, completed_report: UUID
) -> None:
    """Filters combine with paging; an issue type with no findings lists nothing."""
    page = integration_api_client.get(
        f"{PATH}/{completed_report}/findings",
        params={
            "owning_group_id": "MGI",
            "issue_type": "unknown_entity",
            "limit": 1,
            "include_total": "true",
        },
    ).json()
    none = integration_api_client.get(
        f"{PATH}/{completed_report}/findings",
        params={"issue_type": "gorule_0000002", "include_total": "true"},
    ).json()

    assert (page["total"], len(page["items"]), page["limit"]) == (2, 1, 1)
    (finding,) = page["items"]
    assert finding["owning_group_id"] == "MGI"
    assert finding["annotation_version"] == 1
    assert finding["issues"][0]["type"] == "unknown_entity"
    assert finding["issues"][0]["location"] == ["annotation", "db_object_id"]
    assert "created_by" not in finding
    assert none["total"] == 0


def test_findings_include_issue_details(
    integration_api_client: TestClient,
    sent: list[UUID],
    active_annotation_subjects: None,
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
    database_engine: Engine,
) -> None:
    """A finding's issues keep their details, such as a duplicate's peer IDs."""
    with session_factory() as session:
        first = insert_annotation(session, _annotation()).annotation_id
        second = insert_annotation(session, _annotation()).annotation_id
        session.commit()
    report_id = _start(integration_api_client, {})
    _run(unit_of_work_factory, database_engine, report_id)

    response = integration_api_client.get(
        f"{PATH}/{report_id}/findings", params={"issue_type": "duplicate_annotation"}
    )

    assert response.status_code == status.HTTP_200_OK
    assert {
        item["annotation_id"]: [
            issue["details"]
            for issue in item["issues"]
            if issue["type"] == "duplicate_annotation"
        ]
        for item in response.json()["items"]
    } == {
        str(first): [{"peer_ids": [str(second)]}],
        str(second): [{"peer_ids": [str(first)]}],
    }


def test_findings_reject_unknown_query_parameters_and_issue_types(
    integration_api_client: TestClient, completed_report: UUID
) -> None:
    """Misspelled parameters and unknown issue types are invalid input."""
    unknown = integration_api_client.get(
        f"{PATH}/{completed_report}/findings", params={"issue": "unknown_entity"}
    )
    bad_type = integration_api_client.get(
        f"{PATH}/{completed_report}/findings", params={"issue_type": "nonsense"}
    )

    assert unknown.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert unknown.json()["error"]["code"] == "unknown_query_parameter"
    assert bad_type.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert bad_type.json()["error"]["code"] == "request_validation_error"
    assert bad_type.json()["error"]["details"][0]["location"] == ["query", "issue_type"]


def test_a_newer_report_expires_older_findings_of_its_scope_only(
    integration_api_client: TestClient,
    completed_report: UUID,
    unit_of_work_factory: UnitOfWorkFactory,
    database_engine: Engine,
) -> None:
    """After a newer all-groups report, the older one's findings return 410.

    The older report's summary keeps its counts, and a report of one group,
    which is a different scope, keeps its findings.
    """
    group = _start(integration_api_client, {"owning_group_id": "MGI"})
    _run(unit_of_work_factory, database_engine, group)
    newer = _start(integration_api_client, {})
    _run(unit_of_work_factory, database_engine, newer)

    expired = integration_api_client.get(f"{PATH}/{completed_report}/findings")
    summary = integration_api_client.get(f"{PATH}/{completed_report}")
    current = integration_api_client.get(
        f"{PATH}/{newer}/findings", params={"include_total": "true"}
    )
    group_findings = integration_api_client.get(
        f"{PATH}/{group}/findings", params={"include_total": "true"}
    )

    assert expired.status_code == status.HTTP_410_GONE
    assert expired.json()["error"]["code"] == "report_findings_expired"
    assert summary.status_code == status.HTTP_200_OK
    assert summary.json()["annotations_with_issues"] == 3
    assert current.json()["total"] == 3
    assert group_findings.status_code == status.HTTP_200_OK
    assert group_findings.json()["total"] == 2


def test_unfinished_reports_have_no_findings_and_other_ids_are_not_found(
    integration_api_client: TestClient,
    sent: list[UUID],
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """Findings of a queued report return 409, and its summary shows it queued.

    An unknown ID and the ID of a job that is not a QC report both return 404.
    """
    queued = integration_api_client.post(START_PATH, json={}).json()["job_id"]
    other_job = create_job(
        unit_of_work_factory,
        job_type=JobType.RULES_REFRESH,
        parameters={"source_key": "go-site"},
    ).job_id

    not_completed = integration_api_client.get(f"{PATH}/{queued}/findings")
    queued_summary = integration_api_client.get(f"{PATH}/{queued}").json()
    unknown = integration_api_client.get(f"{PATH}/{uuid4()}")
    not_a_report = integration_api_client.get(f"{PATH}/{other_job}/findings")

    assert not_completed.status_code == status.HTTP_409_CONFLICT
    assert not_completed.json()["error"]["code"] == "report_not_completed"
    assert queued_summary["status"] == "queued"
    assert queued_summary["sabe_version"] is None
    assert queued_summary["reference_data"] == []
    assert unknown.status_code == status.HTTP_404_NOT_FOUND
    assert unknown.json()["error"]["code"] == "report_not_found"
    assert not_a_report.status_code == status.HTTP_404_NOT_FOUND
    assert not_a_report.json()["error"]["code"] == "report_not_found"


def test_a_report_finishing_during_a_read_never_yields_an_empty_page(
    integration_api_client: TestClient,
    completed_report: UUID,
    unit_of_work_factory: UnitOfWorkFactory,
    database_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A newer report finishing during a findings read never yields an empty page.

    The read returns the older report's findings or `410`.
    """
    newer = UUID(integration_api_client.post(START_PATH, json={}).json()["job_id"])
    original = QcReportRepository.has_newer_report
    finished: list[bool] = []

    def check_then_finish_newer(
        self: QcReportRepository,
        job_id: UUID,
        parameters: dict[str, object],
        completed_at: datetime,
    ) -> bool:
        found = original(self, job_id, parameters, completed_at)
        if not finished:
            finished.append(True)
            _run(unit_of_work_factory, database_engine, newer)
        return found

    monkeypatch.setattr(QcReportRepository, "has_newer_report", check_then_finish_newer)
    response = integration_api_client.get(
        f"{PATH}/{completed_report}/findings", params={"include_total": "true"}
    )

    assert finished
    if response.status_code == status.HTTP_200_OK:
        assert response.json()["total"] == 3
    else:
        assert response.status_code == status.HTTP_410_GONE


def test_reports_are_listed_newest_first_with_findings_availability(
    integration_api_client: TestClient,
    sent: list[UUID],
    active_annotation_subjects: None,
    unit_of_work_factory: UnitOfWorkFactory,
    database_engine: Engine,
) -> None:
    """The list is newest first; only a scope's latest succeeded report has findings.

    Each report's `findings_available` agrees with reading its findings: `200`
    for the latest report, `410` for the one it replaced.
    """
    older = _start(integration_api_client, {})
    _run(unit_of_work_factory, database_engine, older)
    newer = _start(integration_api_client, {})
    _run(unit_of_work_factory, database_engine, newer)
    queued = _start(integration_api_client, {"owning_group_id": "MGI"})

    body = integration_api_client.get(PATH, params={"include_total": "true"}).json()

    assert body["total"] == 3
    assert [item["report_id"] for item in body["items"]] == [
        str(queued),
        str(newer),
        str(older),
    ]
    assert [item["findings_available"] for item in body["items"]] == [
        False,
        True,
        False,
    ]
    assert [item["owning_group_id"] for item in body["items"]] == ["MGI", None, None]
    assert body["items"][0]["status"] == "queued"
    newer_findings = integration_api_client.get(f"{PATH}/{newer}/findings")
    older_findings = integration_api_client.get(f"{PATH}/{older}/findings")
    assert newer_findings.status_code == status.HTTP_200_OK
    assert older_findings.status_code == status.HTTP_410_GONE


def test_reports_created_at_the_same_time_are_listed_by_id(
    integration_api_client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """Reports created at the same moment are listed larger ID first.

    The order is the same on every request, so pages do not overlap or skip a
    report.
    """
    created = datetime(2026, 1, 1, tzinfo=UTC)
    with session_factory.begin() as session:
        for number, parameters in ((1, {}), (2, {"group_key": "MGI"})):
            session.add(
                JobRecord(
                    job_id=UUID(int=number),
                    job_type=JobType.ANNOTATION_QC_REPORT,
                    status=JobStatus.QUEUED,
                    requested_by="scheduler",
                    parameters=parameters,
                    progress={},
                    warnings=[],
                    created_at=created,
                    updated_at=created,
                )
            )

    response = integration_api_client.get(PATH)

    assert response.status_code == status.HTTP_200_OK
    assert [item["report_id"] for item in response.json()["items"]] == [
        str(UUID(int=2)),
        str(UUID(int=1)),
    ]


@pytest.mark.parametrize("scope", ["self", "group"])
def test_readers_list_all_groups_reports_and_their_own_groups(
    integration_api_client: TestClient, sent: list[UUID], scope: str
) -> None:
    """Restricted readers see reports that cover their group; global readers see all."""
    all_groups = _start(integration_api_client, {})
    mgi = _start(integration_api_client, {"owning_group_id": "MGI"})
    rgd = _start(integration_api_client, {"owning_group_id": "RGD"})

    everything = integration_api_client.get(PATH).json()["items"]
    _use("read", scope)
    visible = integration_api_client.get(PATH, params={"include_total": "true"}).json()

    assert {item["report_id"] for item in everything} == {
        str(all_groups),
        str(mgi),
        str(rgd),
    }
    assert {item["report_id"] for item in visible["items"]} == {
        str(all_groups),
        str(mgi),
    }
    assert visible["total"] == 2


def test_a_group_admin_reads_reports_exactly_as_a_group_reader_does(
    integration_api_client: TestClient, completed_report: UUID
) -> None:
    """An admin with group scope lists and reads reports like a reader of that group.

    Both see the all-groups report and their own group's, and nothing of another
    group's. Counts and findings cover only their own group.
    """
    mgi = _start(integration_api_client, {"owning_group_id": "MGI"})
    _start(integration_api_client, {"owning_group_id": "RGD"})

    def read_reports() -> dict[str, Any]:
        return {
            "listing": integration_api_client.get(
                PATH, params={"include_total": "true"}
            ).json(),
            "summary": integration_api_client.get(f"{PATH}/{completed_report}").json(),
            "findings": integration_api_client.get(
                f"{PATH}/{completed_report}/findings",
                params={"include_total": "true"},
            ).json(),
        }

    _use("read", "group")
    as_reader = read_reports()
    _use("admin", "group")
    as_admin = read_reports()

    assert as_admin == as_reader
    assert {item["report_id"] for item in as_admin["listing"]["items"]} == {
        str(completed_report),
        str(mgi),
    }
    assert as_admin["listing"]["total"] == 2
    assert set(as_admin["summary"]["by_group"]) == {"MGI"}
    assert as_admin["summary"]["annotations_with_issues"] == 2
    assert as_admin["findings"]["total"] == 2
    assert {item["owning_group_id"] for item in as_admin["findings"]["items"]} == {
        "MGI"
    }


def test_the_report_list_filters_by_status_and_pages(
    integration_api_client: TestClient, completed_report: UUID
) -> None:
    """A status filter and a page limit combine; unknown parameters are rejected."""
    _start(integration_api_client, {"owning_group_id": "MGI"})

    succeeded = integration_api_client.get(PATH, params={"status": "succeeded"}).json()
    first = integration_api_client.get(
        PATH, params={"limit": 1, "include_total": "true"}
    ).json()
    second = integration_api_client.get(
        PATH, params={"limit": 1, "cursor": first["next_cursor"]}
    ).json()
    unknown = integration_api_client.get(PATH, params={"scope": "MGI"})

    assert [item["report_id"] for item in succeeded["items"]] == [str(completed_report)]
    assert (first["total"], len(first["items"]), first["limit"]) == (2, 1, 1)
    assert second["items"][0]["report_id"] == str(completed_report)
    assert second["next_cursor"] is None
    assert first["items"][0]["report_id"] != second["items"][0]["report_id"]
    assert unknown.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert unknown.json()["error"]["code"] == "unknown_query_parameter"


def _walk(client: TestClient, path: str, key: str, *, limit: int) -> list[list[str]]:
    """Follow `next_cursor` through a list and return each page's `key` values."""
    pages: list[list[str]] = []
    params: dict[str, str | int] = {"limit": limit}
    while True:
        response = client.get(path, params=params)
        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        pages.append([item[key] for item in body["items"]])
        if body["next_cursor"] is None:
            return pages
        params = {"limit": limit, "cursor": body["next_cursor"]}


def test_a_report_list_walk_returns_each_report_once_newest_first(
    integration_api_client: TestClient, sent: list[UUID]
) -> None:
    """Following `next_cursor` returns every report once, newest first.

    A last page that holds exactly `limit` reports has no `next_cursor`.
    """
    oldest = _start(integration_api_client, {})
    middle = _start(integration_api_client, {"owning_group_id": "MGI"})
    newest = _start(integration_api_client, {"owning_group_id": "RGD"})
    expected = [str(newest), str(middle), str(oldest)]

    partial = _walk(integration_api_client, PATH, "report_id", limit=2)
    exactly_full = _walk(integration_api_client, PATH, "report_id", limit=3)

    assert partial == [expected[0:2], expected[2:3]]
    assert exactly_full == [expected]


def test_a_findings_walk_returns_each_finding_once_in_annotation_order(
    integration_api_client: TestClient, completed_report: UUID
) -> None:
    """Following `next_cursor` returns every finding once, in annotation ID order.

    A last page that holds exactly `limit` findings has no `next_cursor`.
    """
    path = f"{PATH}/{completed_report}/findings"
    everything = integration_api_client.get(path).json()["items"]
    expected = sorted(item["annotation_id"] for item in everything)

    partial = _walk(integration_api_client, path, "annotation_id", limit=2)
    exactly_full = _walk(integration_api_client, path, "annotation_id", limit=3)

    assert len(expected) == 3
    assert partial == [expected[0:2], expected[2:3]]
    assert exactly_full == [expected]


@pytest.mark.parametrize("findings", [False, True])
@pytest.mark.parametrize(
    ("params", "expected_code"),
    [
        ({"offset": 0}, "unknown_query_parameter"),
        (
            {"cursor": encode_cursor(CursorKind.ANNOTATION_VERSIONS, (1,))},
            "invalid_cursor",
        ),
        ({"cursor": "!!!"}, "invalid_cursor"),
    ],
)
def test_report_lists_reject_offset_and_invalid_cursors(
    integration_api_client: TestClient,
    completed_report: UUID,
    findings: bool,
    params: dict[str, str | int],
    expected_code: str,
) -> None:
    """The report and findings lists reject `offset` and foreign or malformed cursors."""
    path = f"{PATH}/{completed_report}/findings" if findings else PATH

    response = integration_api_client.get(path, params=params)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"]["code"] == expected_code


def test_a_findings_filter_outside_the_readers_group_counts_zero(
    integration_api_client: TestClient, completed_report: UUID
) -> None:
    """A group filter outside the reader's scope gives an empty page.

    The total is zero when requested and absent otherwise.
    """
    _use("read", "group", group="RGD")
    path = f"{PATH}/{completed_report}/findings"

    counted = integration_api_client.get(
        path, params={"owning_group_id": "MGI", "include_total": "true"}
    ).json()
    uncounted = integration_api_client.get(
        path, params={"owning_group_id": "MGI"}
    ).json()

    assert (counted["items"], counted["next_cursor"], counted["total"]) == ([], None, 0)
    assert (uncounted["items"], uncounted["total"]) == ([], None)


@pytest.mark.parametrize("group", ["MGI ", " MGI"])
def test_a_report_scope_with_surrounding_whitespace_is_rejected(
    integration_api_client: TestClient, sent: list[UUID], group: str
) -> None:
    """A padded group key is invalid input, so no unreadable report scope is stored."""
    response = integration_api_client.post(START_PATH, json={"owning_group_id": group})
    listing = integration_api_client.get(PATH, params={"include_total": "true"})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert sent == []
    assert listing.status_code == status.HTTP_200_OK
    assert listing.json()["total"] == 0


def test_a_new_report_that_cannot_be_sent_is_returned_failed(
    integration_api_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A report this request created fails with `dispatch_failed` if sending fails.

    The broker's error text is not exposed, and the next start queues a new
    report instead of joining the failed one.
    """

    def fail(_job: Job) -> None:
        raise ConnectionError("redis://user:secret@broker")

    monkeypatch.setattr(tasks, "dispatch_job", fail)

    response = integration_api_client.post(START_PATH, json={})

    assert response.status_code == status.HTTP_202_ACCEPTED
    failed = response.json()
    assert failed["status"] == "failed"
    assert failed["error"] == "QC report could not be dispatched"
    assert failed["progress"] == {"phase": "failed", "failure_code": "dispatch_failed"}
    assert "secret" not in response.text

    monkeypatch.setattr(tasks, "dispatch_job", lambda _job: None)
    again = integration_api_client.post(START_PATH, json={})

    assert again.json()["status"] == "queued"
    assert again.json()["job_id"] != failed["job_id"]


def test_a_joined_report_that_cannot_be_sent_stays_queued(
    integration_api_client: TestClient,
    sent: list[UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A report an earlier start sent is left queued when sending it again fails.

    The earlier send put it in the broker, so a worker will still run it.
    """
    first = integration_api_client.post(START_PATH, json={})

    def fail(_job: Job) -> None:
        raise ConnectionError("broker unavailable")

    monkeypatch.setattr(tasks, "dispatch_job", fail)
    again = integration_api_client.post(START_PATH, json={})

    assert again.json()["job_id"] == first.json()["job_id"]
    assert again.json()["status"] == "queued"


def test_issue_types_are_listed_in_catalog_order_with_titles_and_links(
    integration_api_client: TestClient,
) -> None:
    """Readers get every issue type's title, and GO Rules link to go-site."""
    response = integration_api_client.get(f"{PATH}/issue-types")
    assert response.status_code == status.HTTP_200_OK
    items = response.json()["items"]
    assert [item["issue_type"] for item in items] == [e.issue_type for e in ISSUE_TYPES]
    by_type = {item["issue_type"]: item for item in items}
    assert by_type["unknown_entity"] == {
        "issue_type": "unknown_entity",
        "title": "Subject is not an active entity",
        "link": None,
    }
    assert by_type["gorule_0000008"]["link"] == (
        "https://github.com/geneontology/go-site/blob/master/metadata/rules/gorule-0000008.md"
    )


def test_findings_include_the_annotation_as_it_was_checked(
    integration_api_client: TestClient,
    completed_report: UUID,
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """An edit after the report does not change the annotation a finding shows."""
    before = integration_api_client.get(
        f"{PATH}/{completed_report}/findings", params={"include_annotation": "true"}
    ).json()["items"][0]
    with unit_of_work_factory() as uow:
        # Make version 2 of the same annotation with a different reference.
        uow.annotations.update(
            unvalidated_update(
                uow.annotations,
                UUID(before["annotation_id"]),
                _annotation(references=["PMID:99"]),
                expected_version=1,
            ),
            actor_id="curator",
        )
        uow.commit()
    after = integration_api_client.get(
        f"{PATH}/{completed_report}/findings", params={"include_annotation": "true"}
    ).json()["items"][0]
    assert after["annotation_version"] == 1
    assert after["annotation"] == before["annotation"]
    assert after["annotation"]["db_object_id"] == "UniProtKB:NOPE"
    assert "PMID:99" not in after["annotation"]["references"]


def test_findings_show_null_for_an_annotation_that_no_longer_exists(
    integration_api_client: TestClient,
    completed_report: UUID,
    session_factory: sessionmaker[Session],
) -> None:
    """A finding whose annotation was removed, as a GPAD refresh removes it, has a null annotation."""
    params = {"include_annotation": "true"}
    items = integration_api_client.get(
        f"{PATH}/{completed_report}/findings", params=params
    ).json()["items"]
    removed = items[0]["annotation_id"]
    with session_factory.begin() as session:
        record = session.get(AnnotationRecord, UUID(removed))
        assert record is not None
        session.delete(record)

    after = {
        item["annotation_id"]: item
        for item in integration_api_client.get(
            f"{PATH}/{completed_report}/findings", params=params
        ).json()["items"]
    }

    assert len(after) == len(items)
    assert "annotation" in after[removed]
    assert after[removed]["annotation"] is None
    assert after[removed]["issues"]
    assert all(
        item["annotation"] is not None for key, item in after.items() if key != removed
    )


def test_findings_return_stored_data_that_fails_the_schema(
    integration_api_client: TestClient,
    sent: list[UUID],
    active_annotation_subjects: None,
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
    database_engine: Engine,
) -> None:
    """A structural finding still carries its stored annotation data."""
    with session_factory.begin() as session:
        broken = insert_annotation(session, _annotation()).annotation_id
    with session_factory.begin() as session:
        record = session.get(AnnotationRecord, broken)
        version = session.get(AnnotationVersionRecord, (broken, 1))
        assert record is not None
        assert version is not None
        record.annotation_data = {**record.annotation_data, "evidence_type": "nonsense"}
        version.annotation_data = {
            **version.annotation_data,
            "evidence_type": "nonsense",
        }
    report_id = _start(integration_api_client, {})
    _run(unit_of_work_factory, database_engine, report_id)

    (item,) = integration_api_client.get(
        f"{PATH}/{report_id}/findings", params={"include_annotation": "true"}
    ).json()["items"]

    assert item["annotation_id"] == str(broken)
    assert item["annotation"]["evidence_type"] == "nonsense"


def test_findings_leave_out_the_annotation_unless_asked(
    integration_api_client: TestClient, completed_report: UUID
) -> None:
    """Without `include_annotation`, no finding has an `annotation` key."""
    page = integration_api_client.get(
        f"{PATH}/{completed_report}/findings", params={"include_total": "true"}
    ).json()
    assert page["items"] and all("annotation" not in item for item in page["items"])
    assert page["total"] == 3
    assert all(item["issues"] for item in page["items"])
