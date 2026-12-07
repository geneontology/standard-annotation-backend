"""Verify job state changes and their audit events."""

import socket
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier, Event
from uuid import UUID

import pytest
from seeding import create_job
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from test_entity_refresh_concurrency import TIMEOUT, wait_for_lock

from standard_annotation_backend.domain.audit import AuditAction
from standard_annotation_backend.domain.jobs import JobFailureCode, JobStatus, JobType
from standard_annotation_backend.persistence.models import AuditEventRecord, JobRecord
from standard_annotation_backend.persistence.unit_of_work import (
    SqlAlchemyUnitOfWork,
    UnitOfWorkFactory,
    create_unit_of_work_factory,
)
from standard_annotation_backend.services.job_service import (
    InvalidJobTransitionError,
    Job,
    JobService,
)
from standard_annotation_backend.workers.celery_app import celery_app


def _service(factory: UnitOfWorkFactory) -> JobService:
    return JobService(factory)


def _audit_actions(session_factory: sessionmaker[Session]) -> list[str]:
    with session_factory() as session:
        return list(
            session.scalars(
                select(AuditEventRecord.action).order_by(AuditEventRecord.created_at)
            )
        )


def _succeed(
    unit_of_work_factory: UnitOfWorkFactory, job_id: UUID, result: dict[str, object]
) -> Job:
    """Record a running job's success in its own transaction."""
    with unit_of_work_factory() as uow:
        job = JobService(unit_of_work_factory).record_success(
            uow, job_id, result=result, progress={"phase": "completed"}
        )
        uow.commit()
    return job


def test_job_lifecycle_commits_state_and_audit_together(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
) -> None:
    """Queue, start, and success transitions retain matching audit history."""
    service = _service(unit_of_work_factory)
    created = create_job(
        unit_of_work_factory,
        job_type=JobType.AUTHORIZATION_REFRESH,
        requested_by="scheduler",
        parameters={
            "source_repository": "geneontology/go-site",
            "source_ref": "master",
        },
    )
    assert created.status is JobStatus.QUEUED
    assert created.progress == {}
    assert created.warnings == ()
    assert created.result is None

    running = service.start(created.job_id)
    assert running.status is JobStatus.RUNNING
    assert running.started_at is not None

    completed = _succeed(
        unit_of_work_factory,
        created.job_id,
        {"sync_id": "00000000-0000-0000-0000-000000000027"},
    )
    assert completed.status is JobStatus.SUCCEEDED
    assert completed.result == {"sync_id": "00000000-0000-0000-0000-000000000027"}
    assert completed.completed_at is not None
    assert _audit_actions(session_factory) == [
        "job.queued",
        "job.started",
        "job.succeeded",
    ]
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(JobRecord)) == 1
        assert {
            event.job_id for event in session.scalars(select(AuditEventRecord)).all()
        } == {created.job_id}


def test_progress_replaces_counts_and_warnings_for_a_running_job(
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """Progress updates replace the public snapshot without changing state."""
    service = _service(unit_of_work_factory)
    job = create_job(
        unit_of_work_factory,
        job_type=JobType.AUTHORIZATION_REFRESH,
        requested_by="curator",
        parameters={},
    )
    service.start(job.job_id)
    updated = service.update_progress(
        job.job_id,
        progress={"processed": 8, "accepted": 7},
        warnings=("One row was skipped",),
    )
    assert updated.status is JobStatus.RUNNING
    assert updated.progress == {"processed": 8, "accepted": 7}
    assert updated.warnings == ("One row was skipped",)


@pytest.mark.parametrize("start_first", [False, True])
def test_job_can_fail_before_or_after_worker_start(
    unit_of_work_factory: UnitOfWorkFactory,
    start_first: bool,
) -> None:
    """Dispatch and execution failures both become valid terminal job records."""
    service = _service(unit_of_work_factory)
    job = create_job(
        unit_of_work_factory,
        job_type=JobType.AUTHORIZATION_REFRESH,
        requested_by="scheduler",
        parameters={},
    )
    if start_first:
        service.start(job.job_id)
    failed = service.fail(
        job.job_id,
        error="Authorization synchronization failed",
        failure_code=JobFailureCode.SOURCE_ERROR,
    )
    assert failed.status is JobStatus.FAILED
    assert failed.started_at is not None if start_first else failed.started_at is None
    assert failed.completed_at is not None
    assert failed.error == "Authorization synchronization failed"


def test_blank_failure_is_rejected_before_state_changes(
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """A job cannot persist a blank or whitespace-only public failure summary."""
    service = _service(unit_of_work_factory)
    job = create_job(
        unit_of_work_factory,
        job_type=JobType.AUTHORIZATION_REFRESH,
        requested_by="scheduler",
        parameters={},
    )
    with pytest.raises(ValueError, match="nonblank"):
        service.fail(job.job_id, error="  ", failure_code=JobFailureCode.SOURCE_ERROR)
    assert service.start(job.job_id).status is JobStatus.RUNNING


def test_repeated_transitions_are_idempotent_but_terminal_state_cannot_change(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
) -> None:
    """Repeated transitions add no audit event and cannot change a final result."""
    service = _service(unit_of_work_factory)
    job = create_job(
        unit_of_work_factory,
        job_type=JobType.AUTHORIZATION_REFRESH,
        requested_by="scheduler",
        parameters={},
    )
    first_running = service.start(job.job_id)
    repeated_running = service.start(job.job_id)
    assert repeated_running == first_running

    result: dict[str, object] = {"sync_id": str(UUID(int=27))}
    first_success = _succeed(unit_of_work_factory, job.job_id, result)
    repeated_success = _succeed(unit_of_work_factory, job.job_id, result)
    assert repeated_success == first_success
    assert service.start(job.job_id) == first_success
    assert _audit_actions(session_factory) == [
        "job.queued",
        "job.started",
        "job.succeeded",
    ]

    with pytest.raises(InvalidJobTransitionError):
        service.fail(
            job.job_id, error="Too late", failure_code=JobFailureCode.SOURCE_ERROR
        )


def test_conflicting_repeated_success_is_rejected(
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """A terminal success cannot be replayed with different public output."""
    service = _service(unit_of_work_factory)
    job = create_job(
        unit_of_work_factory,
        job_type=JobType.AUTHORIZATION_REFRESH,
        requested_by="scheduler",
        parameters={},
    )
    service.start(job.job_id)
    _succeed(unit_of_work_factory, job.job_id, {"value": 1})
    with pytest.raises(InvalidJobTransitionError):
        _succeed(unit_of_work_factory, job.job_id, {"value": 2})


def test_concurrent_start_records_one_transition(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
) -> None:
    """Concurrent start requests change and audit the job exactly once."""
    service = _service(unit_of_work_factory)
    job = create_job(
        unit_of_work_factory,
        job_type=JobType.AUTHORIZATION_REFRESH,
        requested_by="scheduler",
        parameters={},
    )
    barrier = Barrier(2)

    def start() -> JobStatus:
        barrier.wait()
        return service.start(job.job_id).status

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(executor.map(lambda _: start(), range(2)))

    assert results == (JobStatus.RUNNING, JobStatus.RUNNING)
    assert _audit_actions(session_factory).count("job.started") == 1


def _running_refresh(factory: UnitOfWorkFactory) -> UUID:
    service = _service(factory)
    job = create_job(
        factory,
        job_type=JobType.ENTITY_REFRESH,
        requested_by="scheduler",
        parameters={"source_key": "mgi"},
    )
    service.start(job.job_id)
    return job.job_id


def _failure_audits(session_factory: sessionmaker[Session]) -> list[AuditEventRecord]:
    with session_factory() as session:
        return list(
            session.scalars(
                select(AuditEventRecord).where(
                    AuditEventRecord.action == AuditAction.JOB_FAILED
                )
            )
        )


def test_failed_refresh_records_code_and_details_with_truncated_audit(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
) -> None:
    """A failed job keeps every reported issue; its audit event keeps the first 10."""
    service = _service(unit_of_work_factory)
    job_id = _running_refresh(unit_of_work_factory)
    issues = [{"line_number": line} for line in range(12)]

    failed = service.fail(
        job_id,
        error="Entity refresh failed",
        failure_code=JobFailureCode.NO_VALID_ROWS,
        failure_details={"issue_count": 12, "issues": issues},
    )

    assert failed.status is JobStatus.FAILED
    assert failed.error == "Entity refresh failed"
    assert failed.progress == {
        "phase": "failed",
        "failure_code": "no_valid_rows",
        "failure_details": {"issue_count": 12, "issues": issues},
    }
    [audit] = _failure_audits(session_factory)
    assert audit.details["failure_code"] == "no_valid_rows"
    assert audit.details["failure_details"] == {
        "issue_count": 12,
        "issues": issues[:10],
    }


def test_failed_refresh_without_details_records_only_the_code(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
) -> None:
    """A failure without details stores just the phase and failure code."""
    service = _service(unit_of_work_factory)
    job_id = _running_refresh(unit_of_work_factory)

    failed = service.fail(
        job_id, error="Entity refresh failed", failure_code=JobFailureCode.TIMEOUT
    )

    assert failed.progress == {"phase": "failed", "failure_code": "timeout"}
    [audit] = _failure_audits(session_factory)
    assert "failure_details" not in audit.details


def test_failed_refresh_cleanup_commits_with_the_failure(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
) -> None:
    """Cleanup runs in the failure's transaction, so a cleanup error records nothing."""
    service = _service(unit_of_work_factory)
    job_id = _running_refresh(unit_of_work_factory)
    cleaned: list[UUID] = []

    def broken_cleanup(_uow: SqlAlchemyUnitOfWork) -> None:
        raise RuntimeError("cleanup storage unavailable")

    with pytest.raises(RuntimeError):
        service.fail(
            job_id,
            error="Entity refresh failed",
            failure_code=JobFailureCode.SOURCE_ERROR,
            cleanup=broken_cleanup,
        )

    assert service.find(job_id).status is JobStatus.RUNNING
    assert _failure_audits(session_factory) == []

    service.fail(
        job_id,
        error="Entity refresh failed",
        failure_code=JobFailureCode.SOURCE_ERROR,
        cleanup=lambda _uow: cleaned.append(job_id),
    )

    assert service.find(job_id).status is JobStatus.FAILED
    assert cleaned == [job_id]
    assert len(_failure_audits(session_factory)) == 1


def test_success_recorded_in_a_callers_transaction_commits_only_with_it(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
) -> None:
    """A success recorded in a transaction that rolls back leaves the job running.

    Committed, the same call stores the result, final progress, warnings, and one
    `job.succeeded` audit event.
    """
    job_id = _running_refresh(unit_of_work_factory)
    service = _service(unit_of_work_factory)
    with unit_of_work_factory() as uow:
        service.record_success(
            uow, job_id, result={"done": True}, progress={"phase": "completed"}
        )

    assert service.find(job_id).status is JobStatus.RUNNING
    assert "job.succeeded" not in _audit_actions(session_factory)

    with unit_of_work_factory() as uow:
        service.record_success(
            uow,
            job_id,
            result={"done": True},
            progress={"phase": "completed"},
            warnings=("one warning",),
        )
        uow.commit()

    stored = service.find(job_id)
    assert stored.status is JobStatus.SUCCEEDED
    assert stored.result == {"done": True}
    assert stored.progress == {"phase": "completed"}
    assert stored.warnings == ("one warning",)
    assert _audit_actions(session_factory).count("job.succeeded") == 1


def _qc_report(factory: UnitOfWorkFactory) -> Job:
    return create_job(factory, job_type=JobType.ANNOTATION_QC_REPORT, parameters={})


def _broken(_job: Job) -> None:
    raise ConnectionError("broker down")


def test_a_failed_send_fails_a_job_no_send_has_reached(
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """A job no send has reached fails with `dispatch_failed` when sending fails."""
    service = _service(unit_of_work_factory)
    job = _qc_report(unit_of_work_factory)

    returned = service.send(job, dispatch=_broken)

    assert returned.status is JobStatus.FAILED
    assert returned.error == "QC report could not be dispatched"
    assert returned.progress == {"phase": "failed", "failure_code": "dispatch_failed"}
    assert service.find(job.job_id) == replace(returned, links=None)


@contextmanager
def _broker_that_never_answers() -> Iterator[str]:
    """Listen on a local port that accepts connections and never replies.

    The operating system completes each connection without the socket accepting
    it, so a client can connect and write but never reads an answer, as with a
    hung Redis. Closing the socket resets those connections.

    Yields:
        A Redis URL for the port.
    """
    listener = socket.create_server(("127.0.0.1", 0))
    try:
        yield f"redis://127.0.0.1:{listener.getsockname()[1]}/0"
    finally:
        listener.close()


def test_a_send_to_a_broker_that_never_answers_fails_the_job_within_seconds(
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """A send to a broker that never answers ends within seconds.

    The queued job is failed with `dispatch_failed`, instead of the send holding the
    job's row lock and its transaction until the broker recovers. The job is
    published with the Celery app's broker settings, as `dispatch_job` publishes it.
    """
    service = _service(unit_of_work_factory)
    job = _qc_report(unit_of_work_factory)

    # The broker closes before the pool waits for its thread, so a send that never
    # returns on its own ends when the broker resets its connection.
    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        _broker_that_never_answers() as broker_url,
    ):

        def publish(sent: Job) -> None:
            with celery_app.connection_for_write(broker_url) as connection:
                celery_app.send_task(
                    "sabe.job.run", args=[str(sent.job_id)], connection=connection
                )

        returned = pool.submit(service.send, job, dispatch=publish).result(timeout=15)

    assert returned.status is JobStatus.FAILED
    assert returned.progress == {"phase": "failed", "failure_code": "dispatch_failed"}


def test_a_failed_send_leaves_queued_a_job_another_send_reached(
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """After one successful send, a later failed send leaves the job queued.

    The earlier send's message may already be in the broker, and a worker that
    receives it must find the job queued.
    """
    service = _service(unit_of_work_factory)
    job = _qc_report(unit_of_work_factory)
    service.send(job, dispatch=lambda _job: None)

    returned = service.send(job, dispatch=_broken)

    assert returned.status is JobStatus.QUEUED
    assert service.find(job.job_id).status is JobStatus.QUEUED


def test_a_job_another_send_failed_is_not_sent_again(
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """A send of a job that already failed returns it without sending it."""
    service = _service(unit_of_work_factory)
    job = _qc_report(unit_of_work_factory)
    service.send(job, dispatch=_broken)
    sent: list[Job] = []

    returned = service.send(job, dispatch=sent.append)

    assert returned.status is JobStatus.FAILED
    assert sent == []


def test_a_job_a_worker_started_is_not_failed_when_sending_errors(
    unit_of_work_factory: UnitOfWorkFactory,
) -> None:
    """A send error for a job a worker already started leaves it running.

    A broker can raise after it has accepted the message, for example when a
    publish confirmation times out, so only a queued job is failed with
    `dispatch_failed`.
    """
    service = _service(unit_of_work_factory)
    job = _qc_report(unit_of_work_factory)
    service.start(job.job_id)

    returned = service.send(job, dispatch=_broken)

    assert returned.status is JobStatus.RUNNING
    assert service.find(job.job_id).status is JobStatus.RUNNING


def test_a_send_waits_for_a_send_in_progress_and_sees_that_it_succeeded(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
    database_engine: Engine,
) -> None:
    """A send that fails while another send of the job is in progress leaves it queued.

    The second send, on its own connection, waits on the job's row lock until the
    first has recorded its successful send, and only then tries to send.
    """
    job = _qc_report(unit_of_work_factory)
    dispatching = Event()
    release = Event()
    second_ready = Event()
    second_pid: list[int] = []
    order: list[str] = []

    def first_dispatch(_job: Job) -> None:
        dispatching.set()
        assert release.wait(TIMEOUT)
        order.append("first")

    def second_dispatch(_job: Job) -> None:
        order.append("second")
        raise ConnectionError("broker down")

    def first() -> Job:
        return _service(unit_of_work_factory).send(job, dispatch=first_dispatch)

    def second() -> Job:
        assert dispatching.wait(TIMEOUT)
        with session_factory() as session:
            pid = session.scalar(text("SELECT pg_backend_pid()"))
            assert pid is not None
            second_pid.append(pid)
            second_ready.set()
            service = JobService(create_unit_of_work_factory(lambda: session))
            return service.send(job, dispatch=second_dispatch)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_send = pool.submit(first)
        second_send = pool.submit(second)
        assert second_ready.wait(TIMEOUT)
        try:
            wait_for_lock(database_engine, second_pid[0])
        finally:
            release.set()
        results = (first_send.result(TIMEOUT), second_send.result(TIMEOUT))

    assert order == ["first", "second"]
    assert [result.status for result in results] == [JobStatus.QUEUED] * 2
    assert _service(unit_of_work_factory).find(job.job_id).status is JobStatus.QUEUED
