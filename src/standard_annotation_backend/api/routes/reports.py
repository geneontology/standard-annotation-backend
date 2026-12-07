"""List and read annotation QC reports and their findings."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from standard_annotation_backend.api.dependencies import (
    get_authenticated_context,
    get_unit_of_work_factory,
    only_query_parameters,
)
from standard_annotation_backend.api.errors import (
    BEARER_ERRORS,
    RequestValidationFailedError,
    error_responses,
)
from standard_annotation_backend.api.models import (
    QcFindingPageResponse,
    QcFindingQuery,
    QcReportListQuery,
    QcReportPageResponse,
    QcReportResource,
)
from standard_annotation_backend.domain.annotation_search import (
    UnknownQueryParameterError,
)
from standard_annotation_backend.domain.auth import RequestContext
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
    dependencies=[Depends(get_authenticated_context)],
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
    dependencies=[Depends(only_query_parameters(QcReportListQuery))],
    responses=error_responses(
        UnknownQueryParameterError, InvalidCursorError, RequestValidationFailedError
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
    context: Annotated[RequestContext, Depends(get_authenticated_context)],
    query: Annotated[QcReportListQuery, Query()],
) -> QcReportPageResponse:
    """Return one page of the reports covering the caller's group."""
    return QcReportPageResponse.from_service(
        service.list(context, status=query.status, page=query.to_page_request())
    )


@router.get(
    "/annotation-qc/{report_id}",
    response_model=QcReportResource,
    responses=error_responses(QcReportNotFoundError, RequestValidationFailedError),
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
    context: Annotated[RequestContext, Depends(get_authenticated_context)],
) -> QcReportResource:
    """Return a report's summary within the caller's groups."""
    return QcReportResource.from_service(service.summary(context, report_id))


@router.get(
    "/annotation-qc/{report_id}/findings",
    response_model=QcFindingPageResponse,
    dependencies=[Depends(only_query_parameters(QcFindingQuery))],
    responses=error_responses(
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
        "next page, pass `next_cursor` back as `cursor`. Requires the read role."
    ),
    response_description="One page of findings",
)
def list_qc_findings(
    report_id: UUID,
    service: Annotated[QcReportService, Depends(get_qc_report_service)],
    context: Annotated[RequestContext, Depends(get_authenticated_context)],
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
        )
    )
