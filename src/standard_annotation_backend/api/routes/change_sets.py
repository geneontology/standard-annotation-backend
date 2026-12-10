"""Expose HTTP operations for proposing and reviewing annotation changes."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Response, status

from standard_annotation_backend.api.dependencies import (
    get_authenticated_context,
    get_change_set_service,
    get_reading_context,
)
from standard_annotation_backend.api.errors import (
    BEARER_ERRORS,
    READ_ERRORS,
    RequestValidationFailedError,
    error_responses,
)
from standard_annotation_backend.api.examples import (
    CHANGE_SET_ACCEPT_EXAMPLES,
    CHANGE_SET_REJECT_EXAMPLES,
)
from standard_annotation_backend.api.models import (
    AcceptedChangeSetResource,
    ChangeSetAcceptRequest,
    ChangeSetCreateRequest,
    ChangeSetPreviewResource,
    ChangeSetProposalRequest,
    ChangeSetRejectRequest,
    ChangeSetResource,
    ChangeSetUpdateRequest,
)
from standard_annotation_backend.domain.annotations import (
    AnnotationNotFoundError,
)
from standard_annotation_backend.domain.auth import AuthorizationContext
from standard_annotation_backend.domain.change_sets import (
    ChangeSetNotFoundError,
    ChangeSetStateError,
    InvalidChangeSetError,
    StaleChangeSetError,
)
from standard_annotation_backend.domain.semantic_validation.facts import (
    ReferenceDataUnavailableError,
)
from standard_annotation_backend.services.change_set_service import ChangeSetService

router = APIRouter(
    prefix="/change-sets",
    tags=["change-sets"],
    responses=error_responses(*BEARER_ERRORS),
)


@router.post(
    "",
    response_model=ChangeSetResource,
    status_code=status.HTTP_201_CREATED,
    responses={
        **error_responses(
            AnnotationNotFoundError,
            InvalidChangeSetError,
            RequestValidationFailedError,
        ),
        status.HTTP_201_CREATED: {
            "headers": {
                "Location": {
                    "description": "Path to the proposed change set.",
                    "schema": {"type": "string"},
                }
            }
        },
    },
)
def propose_change_set(
    body: ChangeSetProposalRequest,
    response: Response,
    service: Annotated[ChangeSetService, Depends(get_change_set_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> ChangeSetResource:
    """Store a proposal without changing an annotation.

    Create proposals carry raw annotation data for validation during review.
    Update and delete proposals identify a saved base version.
    """
    if isinstance(body, ChangeSetCreateRequest):
        result = service.propose_create(
            payload=body.annotation,
            owning_group_id=body.owning_group_id,
            reason=body.reason,
            context=context,
        )
    elif isinstance(body, ChangeSetUpdateRequest):
        result = service.propose_update(
            body.annotation_id,
            base_version=body.base_version,
            patch=body.patch,
            reason=body.reason,
            context=context,
        )
    else:
        result = service.propose_delete(
            body.annotation_id,
            base_version=body.base_version,
            reason=body.reason,
            context=context,
        )
    response.headers["Location"] = f"/change-sets/{result.change_set_id}"
    return ChangeSetResource.from_service(result)


@router.get(
    "/{change_set_id}",
    response_model=ChangeSetResource,
    # Route-level entries replace the router's entries for the same status, so
    # the bearer errors are listed again here, within the read errors.
    responses=error_responses(
        *READ_ERRORS, ChangeSetNotFoundError, RequestValidationFailedError
    ),
)
def get_change_set(
    change_set_id: UUID,
    service: Annotated[ChangeSetService, Depends(get_change_set_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
) -> ChangeSetResource:
    """Read a proposal, its stored preview, and any completed review."""
    return ChangeSetResource.from_service(service.get(change_set_id, context=context))


@router.post(
    "/{change_set_id}/preview",
    response_model=ChangeSetPreviewResource,
    # Route-level entries replace the router's entries for the same status, so
    # the bearer errors are listed again here.
    responses=error_responses(
        *BEARER_ERRORS,
        ChangeSetNotFoundError,
        ChangeSetStateError,
        RequestValidationFailedError,
        ReferenceDataUnavailableError,
    ),
)
def preview_change_set(
    change_set_id: UUID,
    service: Annotated[ChangeSetService, Depends(get_change_set_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> ChangeSetPreviewResource:
    """Validate and store an advisory preview without accepting the proposal."""
    return ChangeSetPreviewResource.from_service(
        service.preview(change_set_id, context=context)
    )


@router.post(
    "/{change_set_id}/accept",
    response_model=AcceptedChangeSetResource,
    # Route-level entries replace the router's entries for the same status, so
    # the bearer errors are listed again here.
    responses=error_responses(
        *BEARER_ERRORS,
        ChangeSetNotFoundError,
        ChangeSetStateError,
        StaleChangeSetError,
        InvalidChangeSetError,
        RequestValidationFailedError,
        ReferenceDataUnavailableError,
    ),
)
def accept_change_set(
    change_set_id: UUID,
    service: Annotated[ChangeSetService, Depends(get_change_set_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
    body: Annotated[
        ChangeSetAcceptRequest | None,
        Body(openapi_examples=CHANGE_SET_ACCEPT_EXAMPLES),
    ] = None,
) -> AcceptedChangeSetResource:
    """Accept an eligible proposal and return the resulting annotation version.

    Deletions also return a resource, with `is_deleted` set to true.
    """
    return AcceptedChangeSetResource.from_service(
        service.accept(
            change_set_id,
            context=context,
            review_reason=body.review_reason if body is not None else None,
        )
    )


@router.post(
    "/{change_set_id}/reject",
    response_model=ChangeSetResource,
    responses=error_responses(
        ChangeSetNotFoundError,
        ChangeSetStateError,
        InvalidChangeSetError,
        RequestValidationFailedError,
    ),
)
def reject_change_set(
    change_set_id: UUID,
    body: Annotated[
        ChangeSetRejectRequest,
        Body(openapi_examples=CHANGE_SET_REJECT_EXAMPLES),
    ],
    service: Annotated[ChangeSetService, Depends(get_change_set_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> ChangeSetResource:
    """Reject a proposal with a required explanation from the reviewer."""
    return ChangeSetResource.from_service(
        service.reject(
            change_set_id,
            review_reason=body.review_reason,
            context=context,
        )
    )
