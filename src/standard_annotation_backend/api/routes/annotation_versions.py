"""Expose HTTP operations for reading saved annotation versions."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query

from standard_annotation_backend.api.dependencies import (
    get_annotation_service,
    get_reading_context,
    only_query_parameters,
)
from standard_annotation_backend.api.errors import (
    BEARER_ERRORS,
    READ_ERRORS,
    RequestValidationFailedError,
    error_responses,
)
from standard_annotation_backend.api.models import (
    AnnotationVersionPageResponse,
    AnnotationVersionResource,
    PageQuery,
)
from standard_annotation_backend.domain.annotation_search import (
    UnknownQueryParameterError,
)
from standard_annotation_backend.domain.annotations import (
    AnnotationNotFoundError,
    AnnotationVersionNotFoundError,
)
from standard_annotation_backend.domain.auth import AuthorizationContext
from standard_annotation_backend.domain.pagination import InvalidCursorError
from standard_annotation_backend.services.annotation_service import AnnotationService

router = APIRouter(
    prefix="/annotations",
    tags=["annotations versions"],
    responses=error_responses(*BEARER_ERRORS, RequestValidationFailedError),
)


@router.get(
    "/{annotation_id}/versions",
    response_model=AnnotationVersionPageResponse,
    # Authenticate before checking query parameters, so a request without
    # credentials always gets 401. FastAPI caches the dependency for the
    # request, so the `context` parameter reuses this result.
    dependencies=[
        Depends(get_reading_context),
        Depends(only_query_parameters(PageQuery)),
    ],
    # Route-level entries replace the router's entries for the same status, so
    # the bearer and request-validation errors are listed again here.
    responses=error_responses(
        *READ_ERRORS,
        AnnotationNotFoundError,
        UnknownQueryParameterError,
        InvalidCursorError,
        RequestValidationFailedError,
    ),
)
def list_annotation_versions(
    annotation_id: UUID,
    service: Annotated[AnnotationService, Depends(get_annotation_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
    query: Annotated[PageQuery, Query()],
) -> AnnotationVersionPageResponse:
    """Return saved annotation versions from oldest to newest.

    To read the next page, a client passes the response's `next_cursor` back
    as `cursor`.

    Args:
        annotation_id: Identifier of the annotation whose history is requested.
        service: Annotation operations for this request.
        context: Authenticated identity and current annotation ownership scope.
        query: Pagination parameters.

    Returns:
        The requested versions and pagination information.
    """
    return AnnotationVersionPageResponse.from_service(
        service.list_versions(
            annotation_id, context=context, page=query.to_page_request()
        )
    )


@router.get(
    "/{annotation_id}/versions/{version}",
    response_model=AnnotationVersionResource,
    # Route-level entries replace the router's entries for the same status, so
    # the bearer errors are listed again here, within the read errors.
    responses=error_responses(
        *READ_ERRORS, AnnotationNotFoundError, AnnotationVersionNotFoundError
    ),
)
def get_annotation_version(
    annotation_id: UUID,
    version: Annotated[int, Path(ge=1)],
    service: Annotated[AnnotationService, Depends(get_annotation_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
) -> AnnotationVersionResource:
    """Return the annotation data and change information saved in one version.

    Args:
        annotation_id: Identifier of the annotation to inspect.
        version: Positive version number to retrieve.
        service: Annotation operations for this request.
        context: Authenticated identity and current annotation ownership scope.

    Returns:
        The requested saved annotation version.
    """
    return AnnotationVersionResource.from_service(
        service.get_version(annotation_id, version, context=context)
    )
