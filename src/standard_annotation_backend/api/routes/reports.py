"""List and read annotation QC reports and their findings."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from standard_annotation_backend.api.dependencies import (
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
from standard_annotation_backend.api.models import (
    QcFindingPageResponse,
    QcFindingQuery,
    QcIssueTypeListResponse,
    QcIssueTypeQuery,
    QcReportListQuery,
    QcReportPageResponse,
    QcReportResource,
)
from standard_annotation_backend.domain.annotation_search import (
    UnknownQueryParameterError,
)
from standard_annotation_backend.domain.auth import AuthorizationContext
from standard_annotation_backend.domain.pagination import InvalidCursorError
from standard_annotation_backend.domain.qc_reports import (
    QcReportFindingsExpiredError,
    QcReportNotCompletedError,
    QcReportNotFoundError,
)
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.qc_report_service import QcReportService

router = APIRouter(
    prefix="/reports",
    tags=["reports"],
    responses=error_responses(*BEARER_ERRORS),
)


def get_qc_report_service(
    unit_of_work_factory: Annotated[
        UnitOfWorkFactory, Depends(get_unit_of_work_factory)
    ],
) -> QcReportService:
    """Create the QC report service for one request."""
    return QcReportService(unit_of_work_factory)


@router.get(
    "/annotation-qc",
    response_model=QcReportPageResponse,
    # Authenticate before checking query parameters, so a request without
    # credentials always gets 401. FastAPI caches the dependency for the
    # request, so the `context` parameter reuses this result.
    dependencies=[
        Depends(get_reading_context),
        Depends(only_query_parameters(QcReportListQuery)),
    ],
    # Route-level entries replace the router's entries for the same status, so
    # the bearer errors are listed again here, within the read errors.
    responses=error_responses(
        *READ_ERRORS,
        UnknownQueryParameterError,
        InvalidCursorError,
        RequestValidationFailedError,
    ),
    summary="List QC reports",
    description=(
        "List QC reports newest first, with whether each report's findings can "
        "still be read. A global reader sees every report; other readers see "
        "all-groups reports and their own group's reports. This limit applies "
        "only to the list: any report can be read by ID, with counts and "
        "findings limited to the reader's scope. To read the next page, pass "
        "`next_cursor` back as `cursor`. Requires the read role."
    ),
    response_description="One page of reports",
)
def list_qc_reports(
    service: Annotated[QcReportService, Depends(get_qc_report_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
    query: Annotated[QcReportListQuery, Query()],
) -> QcReportPageResponse:
    """Return one page of the reports covering the caller's group."""
    return QcReportPageResponse.from_service(
        service.list(context, status=query.status, page=query.to_page_request())
    )


@router.get(
    "/annotation-qc/issue-types",
    response_model=QcIssueTypeListResponse,
    # Authenticate before checking query parameters, so a request without
    # credentials always gets 401.
    dependencies=[
        Depends(get_reading_context),
        Depends(only_query_parameters(QcIssueTypeQuery)),
    ],
    responses=error_responses(*READ_ERRORS, UnknownQueryParameterError),
    summary="List QC issue types",
    description=(
        "List every issue type a QC report counts, in a stable order, with its "
        "title. A GO Rule type also links to the rule's go-site page. Requires "
        "the read role."
    ),
    response_description="Every issue type",
)
def list_qc_issue_types(
    service: Annotated[QcReportService, Depends(get_qc_report_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
) -> QcIssueTypeListResponse:
    """Return every issue type with its title and link."""
    return QcIssueTypeListResponse.from_service(service.issue_types(context))


@router.get(
    "/annotation-qc/{report_id}",
    response_model=QcReportResource,
    # Route-level entries replace the router's entries for the same status, so
    # the bearer errors are listed again here, within the read errors.
    responses=error_responses(
        *READ_ERRORS, QcReportNotFoundError, RequestValidationFailedError
    ),
    summary="Read a QC report",
    description=(
        "Return a report's status, scope, timing, the reference data versions "
        "it used, and its counts by issue type and by group. Counts cover the "
        "caller's group, or every group for global scope. Requires the read role."
    ),
    response_description="The report's summary",
)
def read_qc_report(
    report_id: UUID,
    service: Annotated[QcReportService, Depends(get_qc_report_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
) -> QcReportResource:
    """Return a report's summary within the caller's groups."""
    return QcReportResource.from_service(service.summary(context, report_id))


@router.get(
    "/annotation-qc/{report_id}/findings",
    response_model=QcFindingPageResponse,
    # Authenticate before checking query parameters, so a request without
    # credentials always gets 401. FastAPI caches the dependency for the
    # request, so the `context` parameter reuses this result.
    dependencies=[
        Depends(get_reading_context),
        Depends(only_query_parameters(QcFindingQuery)),
    ],
    # Route-level entries replace the router's entries for the same status, so
    # the bearer errors are listed again here, within the read errors.
    responses=error_responses(
        *READ_ERRORS,
        QcReportNotFoundError,
        QcReportNotCompletedError,
        QcReportFindingsExpiredError,
        UnknownQueryParameterError,
        InvalidCursorError,
        RequestValidationFailedError,
    ),
    summary="List a QC report's findings",
    description=(
        "List the findings of a succeeded report, in annotation ID order, within "
        "the caller's ownership scope as in annotation search. Findings are kept "
        "only for the most recent succeeded report of each scope. To read the "
        "next page, pass `next_cursor` back as `cursor`. With "
        "`include_annotation=true`, each finding also carries its annotation as "
        "it was checked. Requires the read role."
    ),
    response_description="One page of findings",
)
def list_qc_findings(
    report_id: UUID,
    service: Annotated[QcReportService, Depends(get_qc_report_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
    query: Annotated[QcFindingQuery, Query()],
) -> QcFindingPageResponse:
    """Return one page of findings within the caller's ownership scope."""
    return QcFindingPageResponse.from_service(
        service.findings(
            context,
            report_id,
            issue_type=query.issue_type,
            owning_group_id=query.owning_group_id,
            page=query.to_page_request(),
            include_annotation=query.include_annotation,
        )
    )
