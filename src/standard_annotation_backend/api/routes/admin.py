"""Expose the operations that only global admins may perform.

These routes refresh reference data, start annotation QC reports, and read and
list jobs.
"""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, status

from standard_annotation_backend.api.dependencies import (
    get_authenticated_context,
    get_job_service,
    get_reading_context,
    get_unit_of_work_factory,
    only_query_parameters,
)
from standard_annotation_backend.api.errors import (
    BEARER_ERRORS,
    READ_ERRORS,
    RequestValidationFailedError,
    error_responses,
)
from standard_annotation_backend.api.examples import (
    ANNOTATION_REFRESH_EXAMPLES,
    ENTITY_REFRESH_EXAMPLES,
    ONTOLOGY_REFRESH_EXAMPLES,
    QC_REPORT_EXAMPLES,
)
from standard_annotation_backend.api.models import (
    AnnotationCutoverRequest,
    JobListQuery,
    JobPageResponse,
    JobResource,
    QcReportRequest,
    RefreshJobsResource,
    RefreshRequest,
)
from standard_annotation_backend.config import get_settings
from standard_annotation_backend.domain.annotation_management import (
    AnnotationJobInProgressError,
    GroupSabeManagedError,
)
from standard_annotation_backend.domain.annotation_search import (
    UnknownQueryParameterError,
)
from standard_annotation_backend.domain.auth import (
    AuthorizationContext,
)
from standard_annotation_backend.domain.jobs import JobNotFoundError
from standard_annotation_backend.domain.pagination import InvalidCursorError
from standard_annotation_backend.domain.refresh import (
    RefreshKindName,
    UnknownSourceError,
)
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.job_service import JobService
from standard_annotation_backend.services.qc_report_start_service import (
    QcReportStartService,
)
from standard_annotation_backend.services.refresh_start_service import (
    RefreshStartService,
)
from standard_annotation_backend.workers import tasks

router = APIRouter(
    prefix="/admin",
    tags=["admin operations"],
    responses=error_responses(*BEARER_ERRORS),
)

_SHARED_DESCRIPTION = (
    "Queued or running jobs for the same source are returned instead of "
    "duplicated. Requires the admin role with global scope."
)
_RETIREMENT_DESCRIPTION = (
    "Refreshing every source also retires sources removed from the sources "
    "file; their data stops being used at once. The response lists only "
    "refresh jobs."
)
_RESPONSE_DESCRIPTION = "The created or reused refresh jobs"


def get_refresh_start_service(
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory, Depends(get_unit_of_work_factory)
    ],
) -> RefreshStartService:
    """Create the service that starts refresh jobs for one request."""
    return RefreshStartService(
        unit_of_work_factory,
        get_settings().sources,
        lambda job: tasks.dispatch_job(job),
    )


def get_qc_report_start_service(
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory, Depends(get_unit_of_work_factory)
    ],
) -> QcReportStartService:
    """Create the service that starts QC reports for one request."""
    return QcReportStartService(
        unit_of_work_factory, lambda job: tasks.dispatch_job(job)
    )


def _start(
    service: RefreshStartService,
    context: AuthorizationContext,
    kind: RefreshKindName,
    source_key: str | None,
) -> RefreshJobsResource:
    """Start the refresh and build the response."""
    started = service.start(kind, context=context, source_key=source_key)
    return RefreshJobsResource(
        jobs=[JobResource.from_service(job) for job in started.jobs]
    )


@router.post(
    "/authorization-refreshes",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RefreshJobsResource,
    summary="Refresh authorization",
    description=(
        "Refresh users and authorizations from the configured go-site users.yaml "
        f"source. There is one authorization source, so no body is needed. "
        f"{_SHARED_DESCRIPTION}"
    ),
    response_description=_RESPONSE_DESCRIPTION,
)
def refresh_authorization(
    service: Annotated[RefreshStartService, Depends(get_refresh_start_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> RefreshJobsResource:
    """Start a refresh of the single authorization source."""
    return _start(service, context, RefreshKindName.AUTHORIZATION, None)


@router.post(
    "/rules-refreshes",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RefreshJobsResource,
    summary="Refresh GO Rule data",
    description=(
        "Refresh the go-site metadata files that GO Rules read (db-xrefs.yaml, "
        "gorefs.yaml, groups.yaml, retracted-publications.txt, "
        "eco-usage-constraints.yaml, and extensions-constraints.yaml) from one "
        "commit of the configured repository, and activate them together. There is "
        f"one rules source, so no body is needed. {_SHARED_DESCRIPTION}"
    ),
    response_description=_RESPONSE_DESCRIPTION,
)
def refresh_rules(
    service: Annotated[RefreshStartService, Depends(get_refresh_start_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> RefreshJobsResource:
    """Start a refresh of the single GO Rule data source."""
    return _start(service, context, RefreshKindName.RULES, None)


@router.post(
    "/ontology-refreshes",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RefreshJobsResource,
    responses=error_responses(RequestValidationFailedError, UnknownSourceError),
    summary="Refresh ontologies",
    description=(
        "Refresh configured ontologies from their OBO sources, activating a new "
        "snapshot. Activation changes no annotations; it queues a term "
        "replacement job that replaces obsolete terms and alternative IDs in "
        "annotations. Send {} to refresh every configured ontology or "
        '{"source_key": "<key>"} for one. '
        f"{_RETIREMENT_DESCRIPTION} {_SHARED_DESCRIPTION}"
    ),
    response_description=_RESPONSE_DESCRIPTION,
)
def refresh_ontologies(
    request: Annotated[
        RefreshRequest, Body(openapi_examples=ONTOLOGY_REFRESH_EXAMPLES)
    ],
    service: Annotated[RefreshStartService, Depends(get_refresh_start_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> RefreshJobsResource:
    """Start refreshes of one or every configured ontology source."""
    return _start(service, context, RefreshKindName.ONTOLOGY, request.source_key)


@router.post(
    "/entity-refreshes",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RefreshJobsResource,
    responses=error_responses(RequestValidationFailedError, UnknownSourceError),
    summary="Refresh entity catalogs",
    description=(
        "Refresh configured entity catalogs from their GPI sources. Send {} to "
        'refresh every configured source, or {"source_key": "<key>"} for one. '
        f"{_RETIREMENT_DESCRIPTION} {_SHARED_DESCRIPTION}"
    ),
    response_description=_RESPONSE_DESCRIPTION,
)
def refresh_entities(
    request: Annotated[RefreshRequest, Body(openapi_examples=ENTITY_REFRESH_EXAMPLES)],
    service: Annotated[RefreshStartService, Depends(get_refresh_start_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> RefreshJobsResource:
    """Start refreshes of one or every configured entity source."""
    return _start(service, context, RefreshKindName.ENTITY, request.source_key)


@router.post(
    "/annotation-refreshes",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RefreshJobsResource,
    responses=error_responses(
        RequestValidationFailedError,
        UnknownSourceError,
        GroupSabeManagedError,
        AnnotationJobInProgressError,
    ),
    summary="Replace groups' annotations from GPAD",
    description=(
        "Replace a group's annotations with the contents of its configured GPAD "
        "file. Every successful refresh deletes all of the group's annotations, "
        "including edits made in SABE, and imports the file. A refresh is "
        "skipped when the file and SABE's Standard Annotation schema version are "
        "unchanged since the group's last import and the group has had no edits, "
        "comments, or change sets since then. Each published import queues a "
        "term replacement job for the group. Send {} to refresh "
        "every group that GPAD still manages, skipping any group with an "
        'unfinished cutover, or {"source_key": "<key>"} for one. '
        "A group has one unfinished GPAD job at a time; a request naming a source "
        "whose group has an unfinished cutover returns 409 "
        "`annotation_job_in_progress`. "
        f"{_SHARED_DESCRIPTION}"
    ),
    response_description=_RESPONSE_DESCRIPTION,
)
def refresh_annotations(
    request: Annotated[
        RefreshRequest, Body(openapi_examples=ANNOTATION_REFRESH_EXAMPLES)
    ],
    service: Annotated[RefreshStartService, Depends(get_refresh_start_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> RefreshJobsResource:
    """Start GPAD refreshes of one or every GPAD-managed group."""
    return _start(service, context, RefreshKindName.ANNOTATION, request.source_key)


@router.post(
    "/annotation-cutovers",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=RefreshJobsResource,
    responses=error_responses(
        RequestValidationFailedError,
        UnknownSourceError,
        GroupSabeManagedError,
        AnnotationJobInProgressError,
    ),
    summary="Move a group to SABE management",
    description=(
        "Run the final GPAD import for one annotation source. It publishes only if "
        "every record is imported, and then moves the source's group to SABE "
        "management permanently: GPAD can never replace that group's annotations "
        "again. A queued or running cutover for the same source is returned "
        "instead of duplicated. A group has one unfinished GPAD job at a time; a "
        "request while a job of the other type is unfinished returns 409 "
        "`annotation_job_in_progress`. Requires the admin role with global scope."
    ),
    response_description="The created or reused cutover job",
)
def cut_over_annotations(
    request: AnnotationCutoverRequest,
    service: Annotated[RefreshStartService, Depends(get_refresh_start_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> RefreshJobsResource:
    """Start the cutover job for one annotation source."""
    job = service.start_cutover(context=context, source_key=request.source_key)
    return RefreshJobsResource(jobs=[JobResource.from_service(job)])


@router.post(
    "/annotation-qc-reports",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=JobResource,
    responses=error_responses(RequestValidationFailedError),
    summary="Start an annotation QC report",
    description=(
        "Validate every active annotation in the report's scope with the same "
        "checks as writes, and keep one finding for each annotation with issues. "
        "Send {} to report on all groups, or "
        '{"owning_group_id": "<group>"} for one group. If a report of the same '
        "scope is already queued, that report is returned instead of a new one. "
        "If the report cannot be sent to a worker and no earlier send of it "
        "succeeded, it is returned failed with failure code `dispatch_failed`. "
        "Requires the admin role with global scope."
    ),
    response_description="The created or reused report job",
)
def start_qc_report(
    request: Annotated[QcReportRequest, Body(openapi_examples=QC_REPORT_EXAMPLES)],
    service: Annotated[QcReportStartService, Depends(get_qc_report_start_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> JobResource:
    """Start a QC report, or return the queued report of the same scope."""
    return JobResource.from_service(service.start(context, request.owning_group_id))


@router.get(
    "/jobs",
    response_model=JobPageResponse,
    # Authenticate before checking query parameters, so a request without
    # credentials always gets 401. FastAPI caches the dependency for the
    # request, so the `context` parameter reuses this result.
    dependencies=[
        Depends(get_reading_context),
        Depends(only_query_parameters(JobListQuery)),
    ],
    # Route-level entries replace the router's entries for the same status, so
    # the bearer errors are listed again here, within the read errors.
    responses=error_responses(
        *READ_ERRORS,
        UnknownQueryParameterError,
        InvalidCursorError,
        RequestValidationFailedError,
    ),
    summary="List jobs",
    description=(
        "List jobs newest first. Filters combine with AND. Repeat `status` or "
        "`job_type` to match any of several values. To read the next page, pass "
        "`next_cursor` back as `cursor`. Requires the admin role with global "
        "scope."
    ),
    response_description="One page of jobs",
)
def list_jobs(
    service: Annotated[JobService, Depends(get_job_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
    query: Annotated[JobListQuery, Query()],
) -> JobPageResponse:
    """Return one page of matching jobs, newest first, to a global admin."""
    return JobPageResponse.from_service(
        service.list(
            context, query.to_filters(datetime.now(UTC)), query.to_page_request()
        )
    )


@router.get(
    "/jobs/{job_id}",
    response_model=JobResource,
    # Route-level entries replace the router's entries for the same status, so
    # the bearer errors are listed again here, within the read errors.
    responses=error_responses(
        *READ_ERRORS, JobNotFoundError, RequestValidationFailedError
    ),
    summary="Read a job",
    description=(
        "Return a job's status, parameters, progress, warnings, and result. Also "
        "return when it was sent to a worker, the jobs that queued it, and its "
        "follow-ups. Requires the admin role with global scope."
    ),
    response_description="The job's current state",
)
def get_job(
    job_id: UUID,
    service: Annotated[JobService, Depends(get_job_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
) -> JobResource:
    """Return job status to an administrator with global scope."""
    return JobResource.from_service(service.get(context, job_id))
