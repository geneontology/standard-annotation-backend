"""Expose HTTP operations for annotation comments."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Response, status

from standard_annotation_backend.api.dependencies import (
    get_authenticated_context,
    get_comment_service,
    get_reading_context,
    only_query_parameters,
)
from standard_annotation_backend.api.errors import (
    BEARER_ERRORS,
    READ_ERRORS,
    RequestValidationFailedError,
    error_responses,
)
from standard_annotation_backend.api.examples import (
    ANNOTATION_COMMENT_CREATE_EXAMPLES,
    ANNOTATION_COMMENT_EDIT_EXAMPLES,
)
from standard_annotation_backend.api.models import (
    AnnotationCommentPageResponse,
    AnnotationCommentRequest,
    AnnotationCommentResource,
    PageQuery,
)
from standard_annotation_backend.domain.annotation_search import (
    UnknownQueryParameterError,
)
from standard_annotation_backend.domain.annotations import AnnotationNotFoundError
from standard_annotation_backend.domain.auth import AuthorizationContext
from standard_annotation_backend.domain.comments import CommentNotFoundError
from standard_annotation_backend.domain.pagination import InvalidCursorError
from standard_annotation_backend.services.comment_service import CommentService

router = APIRouter(
    prefix="/annotations/{annotation_id}/comments",
    tags=["annotation comments"],
    responses=error_responses(
        *BEARER_ERRORS,
        AnnotationNotFoundError,
        RequestValidationFailedError,
    ),
)


@router.get(
    "",
    response_model=AnnotationCommentPageResponse,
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
        UnknownQueryParameterError,
        InvalidCursorError,
        RequestValidationFailedError,
    ),
)
def list_annotation_comments(
    annotation_id: UUID,
    service: Annotated[CommentService, Depends(get_comment_service)],
    context: Annotated[AuthorizationContext, Depends(get_reading_context)],
    query: Annotated[PageQuery, Query()],
) -> AnnotationCommentPageResponse:
    """Return visible comments for an accessible annotation, oldest first.

    To read the next page, a client passes the response's `next_cursor` back
    as `cursor`.

    Args:
        annotation_id: Identifier of the annotation whose comments are requested.
        service: Comment operations for this request.
        context: Authenticated identity and ownership scope for this read.
        query: Pagination parameters.

    Returns:
        The requested comments and pagination information.
    """
    return AnnotationCommentPageResponse.from_service(
        service.list(
            annotation_id,
            context=context,
            page=query.to_page_request(),
        )
    )


@router.post(
    "",
    response_model=AnnotationCommentResource,
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_201_CREATED: {
            "headers": {
                "Location": {
                    "description": "Path to the created annotation comment.",
                    "schema": {"type": "string"},
                }
            }
        }
    },
)
def create_annotation_comment(
    annotation_id: UUID,
    request: Annotated[
        AnnotationCommentRequest,
        Body(openapi_examples=ANNOTATION_COMMENT_CREATE_EXAMPLES),
    ],
    response: Response,
    service: Annotated[CommentService, Depends(get_comment_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> AnnotationCommentResource:
    """Create a comment against the annotation's current version.

    Args:
        annotation_id: Identifier of the annotation being discussed.
        request: Comment text supplied by the client.
        response: HTTP response whose `Location` header is set.
        service: Comment operations for this request.
        context: Authenticated identity recorded as the comment author.

    Returns:
        The created version-pinned comment.
    """
    result = service.create(annotation_id, body=request.body, context=context)
    response.headers["Location"] = (
        f"/annotations/{annotation_id}/comments/{result.comment_id}"
    )
    return AnnotationCommentResource.from_service(result)


@router.patch(
    "/{comment_id}",
    response_model=AnnotationCommentResource,
    responses=error_responses(AnnotationNotFoundError, CommentNotFoundError),
)
def edit_annotation_comment(
    annotation_id: UUID,
    comment_id: UUID,
    request: Annotated[
        AnnotationCommentRequest,
        Body(openapi_examples=ANNOTATION_COMMENT_EDIT_EXAMPLES),
    ],
    service: Annotated[CommentService, Depends(get_comment_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> AnnotationCommentResource:
    """Edit an annotation comment as its author or an administrator.

    Args:
        annotation_id: Identifier of the parent annotation.
        comment_id: Identifier of the comment to edit.
        request: Replacement comment text supplied by the client.
        service: Comment operations for this request.
        context: Authenticated identity and selected authorization.

    Returns:
        The updated comment.
    """
    return AnnotationCommentResource.from_service(
        service.edit(
            annotation_id,
            comment_id,
            body=request.body,
            context=context,
        )
    )


@router.delete(
    "/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(AnnotationNotFoundError, CommentNotFoundError),
)
def delete_annotation_comment(
    annotation_id: UUID,
    comment_id: UUID,
    service: Annotated[CommentService, Depends(get_comment_service)],
    context: Annotated[AuthorizationContext, Depends(get_authenticated_context)],
) -> Response:
    """Soft-delete an annotation comment as its author or an administrator.

    Args:
        annotation_id: Identifier of the parent annotation.
        comment_id: Identifier of the comment to delete.
        service: Comment operations for this request.
        context: Authenticated identity and selected authorization.

    Returns:
        An empty HTTP 204 response after the deletion is saved.
    """
    service.delete(annotation_id, comment_id, context=context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
