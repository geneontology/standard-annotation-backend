"""Define typed request and response models for SABE's HTTP APIs.

Each resource that represents a service result converts it through `from_service`.
Conversion reads only the attributes the resource declares, so fields added to a
service result do not appear in API responses until the resource declares them.
Page constructors convert each item through its resource constructor.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from fastapi import Body
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    WithJsonSchema,
    model_serializer,
)

from standard_annotation_backend.api.dependencies import (
    IncludeTotal,
    PageCursor,
    PageLimit,
)
from standard_annotation_backend.api.examples import CHANGE_SET_PROPOSAL_EXAMPLES
from standard_annotation_backend.domain.annotation_search import AnnotationFilter
from standard_annotation_backend.domain.annotations import (
    Annotation,
    AnnotationExtension,
    AnnotationProperties,
)
from standard_annotation_backend.domain.auth import (
    AuthorizationRole,
    AuthorizationScope,
)
from standard_annotation_backend.domain.change_sets import (
    ChangeSetOperation,
    ChangeSetState,
)
from standard_annotation_backend.domain.jobs import JobFilters, JobStatus, JobType
from standard_annotation_backend.domain.pagination import PageRequest
from standard_annotation_backend.domain.qc_reports import (
    ISSUE_TYPES,
    IssueTypeEntry,
    QcFinding,
)
from standard_annotation_backend.domain.semantic_validation.details import (
    IssueDetails,
)
from standard_annotation_backend.domain.snapshots import ReferenceDataVersions
from standard_annotation_backend.domain.tokens import TokenMetadata
from standard_annotation_backend.refresh.sources import SourceKey
from standard_annotation_backend.services.annotation_service import (
    AnnotationVersion,
    CurrentAnnotation,
)
from standard_annotation_backend.services.browser_session_service import (
    SessionDescription,
)
from standard_annotation_backend.services.change_set_service import (
    AcceptedChangeSet,
    ChangeSet,
    ChangeSetPreview,
)
from standard_annotation_backend.services.comment_service import AnnotationComment
from standard_annotation_backend.services.job_service import Job
from standard_annotation_backend.services.pagination import ResultPage
from standard_annotation_backend.services.qc_report_service import (
    QcReportListing,
    QcReportSummary,
)
from standard_annotation_backend.services.token_service import (
    CreatedToken,
    TokenContext,
    TokenCreateInput,
)
from standard_annotation_backend.validation_types import (
    ExactNonBlankString,
    NonBlankString,
)


class ChangeSetCreateRequest(BaseModel):
    """Propose raw annotation data whose validity will be assessed during review."""

    model_config = ConfigDict(extra="forbid")

    operation: Literal["create"]
    owning_group_id: Annotated[
        NonBlankString | None,
        Field(
            examples=["GO_Central"],
            description="Uses the token's selected group when omitted; global tokens must supply an explicit group.",
        ),
    ] = None
    annotation: dict[str, object]
    reason: NonBlankString


class ChangeSetUpdateRequest(BaseModel):
    """Propose a nonempty JSON Patch against a saved annotation version."""

    model_config = ConfigDict(extra="forbid")

    operation: Literal["update"]
    annotation_id: UUID
    base_version: Annotated[int, Field(gt=0, strict=True)]
    patch_format: Literal["application/json-patch+json"] = "application/json-patch+json"
    patch: Annotated[list[object], Field(min_length=1)]
    reason: NonBlankString


class ChangeSetDeleteRequest(BaseModel):
    """Propose deletion of an annotation based on a saved version."""

    model_config = ConfigDict(extra="forbid")

    operation: Literal["delete"]
    annotation_id: UUID
    base_version: Annotated[int, Field(gt=0, strict=True)]
    reason: NonBlankString


type ChangeSetProposalRequest = Annotated[
    ChangeSetCreateRequest | ChangeSetUpdateRequest | ChangeSetDeleteRequest,
    Body(
        discriminator="operation",
        openapi_examples=CHANGE_SET_PROPOSAL_EXAMPLES,
    ),
]


class ChangeSetAcceptRequest(BaseModel):
    """Supply optional reviewer text when accepting a proposal."""

    model_config = ConfigDict(extra="forbid")

    review_reason: str | None = None


class ChangeSetRejectRequest(BaseModel):
    """Require a nonblank explanation when rejecting a proposal."""

    model_config = ConfigDict(extra="forbid")

    review_reason: NonBlankString


class AnnotationCreateRequest(BaseModel):
    """Describe a request to create an annotation through the API.

    Attributes:
        owning_group_id: Identifier of the group responsible for the annotation.
        annotation: Validated Standard Annotation data to create.
    """

    model_config = ConfigDict(extra="forbid")

    owning_group_id: Annotated[
        NonBlankString | None,
        Field(
            examples=["GO_Central"],
            description="Uses the token's selected group when omitted; global tokens must supply an explicit group.",
        ),
    ] = None
    annotation: Annotation


class AnnotationPatchRequest(BaseModel):
    """Hold the annotation fields supplied in a partial update.

    A field is changed only when it appears in the request. A supplied list replaces
    the complete existing list rather than adding or removing individual entries.
    """

    model_config = ConfigDict(extra="forbid")

    db_object_id: str | None = None
    negation: bool | None = None
    relation: str | None = None
    ontology_class_id: str | None = None
    references: list[str] | None = None
    evidence_type: str | None = None
    with_or_from: list[str] | None = None
    interacting_taxon_id: list[str] | None = None
    annotation_date: date | None = None
    assigned_by: str | None = None
    annotation_extensions: list[AnnotationExtension] | None = None
    annotation_properties: AnnotationProperties | None = None

    def changes(self) -> dict[str, object]:
        """Return only the fields that the client included in the request.

        Returns:
            Top-level field names mapped to their JSON-compatible replacement values.
        """
        return self.model_dump(mode="json", exclude_unset=True)


class AnnotationSearchQuery(BaseModel):
    """Describe the query parameters that filter an annotation search.

    Each scalar parameter must match exactly. Repeating a list-valued parameter
    requires every supplied value to be present. Unknown parameter names are not
    rejected here; the search route reports them with its own error codes.

    Attributes:
        db_object_id: Database object identifier to match.
        negation: Negation value to match.
        relation: Relation identifier to match.
        ontology_class_id: Ontology class identifier to match.
        ontology_class_id_closure: Loaded predicate for descendant-or-self matching.
        references: Reference identifiers that must all be present.
        evidence_type: Evidence type identifier to match.
        with_or_from: Supporting identifiers that must all be present.
        interacting_taxon_id: Taxon identifiers that must all be present.
        annotation_date: Annotation date to match.
        assigned_by: Assigning organization to match.
        owning_group_id: Owning group identifier to match.
    """

    db_object_id: str | None = None
    negation: bool | None = None
    relation: str | None = None
    ontology_class_id: str | None = None
    ontology_class_id_closure: Annotated[
        str | None,
        Field(
            description=(
                "Return annotations whose ontology class is a descendant-or-self "
                "of `ontology_class_id` through this loaded predicate."
            )
        ),
    ] = None
    references: list[str] | None = None
    evidence_type: str | None = None
    with_or_from: list[str] | None = None
    interacting_taxon_id: list[str] | None = None
    annotation_date: date | None = None
    assigned_by: str | None = None
    owning_group_id: Annotated[
        NonBlankString | None,
        Field(description="Only annotations owned by this group."),
    ] = None

    def to_filter(self) -> AnnotationFilter:
        """Return these parameters as annotation search criteria.

        Call this from the route body rather than during query parsing so that
        an invalid combination is reported with its own error code instead of as
        a generic request-validation failure.

        Returns:
            Criteria with omitted list parameters represented as empty tuples.

        Raises:
            ClosureTermRequiredError: If `ontology_class_id_closure` is supplied
                without `ontology_class_id`.
        """
        return AnnotationFilter(
            db_object_id=self.db_object_id,
            negation=self.negation,
            relation=self.relation,
            ontology_class_id=self.ontology_class_id,
            ontology_class_id_closure=self.ontology_class_id_closure,
            references=tuple(self.references or ()),
            evidence_type=self.evidence_type,
            with_or_from=tuple(self.with_or_from or ()),
            interacting_taxon_id=tuple(self.interacting_taxon_id or ()),
            annotation_date=self.annotation_date,
            assigned_by=self.assigned_by,
            owning_group_id=self.owning_group_id,
        )


class PageQuery(BaseModel):
    """Describe the query parameters that request one page of a list.

    A client reads a list from the start, then passes each page's `next_cursor`
    back as `cursor` until `next_cursor` is null.

    Attributes:
        limit: Maximum number of items to return.
        cursor: The previous page's `next_cursor`, or `None` for the first page.
        include_total: Whether to count every matching item.
    """

    limit: PageLimit = 50
    cursor: PageCursor = None
    include_total: IncludeTotal = False

    def to_page_request(self) -> PageRequest:
        """Return these parameters as the page request that services accept."""
        return PageRequest(
            limit=self.limit, cursor=self.cursor, include_total=self.include_total
        )


class AnnotationListQuery(AnnotationSearchQuery, PageQuery):
    """Describe every query parameter accepted by the annotation search route.

    FastAPI documents a query-parameter model as individual parameters only when
    it is the route's sole query input, so the pagination parameters are part of
    this model rather than separate route arguments.
    """


class AnnotationResource(BaseModel):
    """Represent the latest active state of an annotation in an API response."""

    annotation_id: UUID
    version: int
    owning_group_id: str
    record_origin: str
    source_import_job_id: UUID | None
    created_at: datetime
    updated_at: datetime
    annotation: Annotation

    @classmethod
    def from_service(cls, result: CurrentAnnotation) -> Self:
        """Build an API response from the service's current annotation data.

        Args:
            result: Current annotation returned by the application service.

        Returns:
            The same data represented as a validated API response model.
        """
        return cls.model_validate(result, from_attributes=True)


class JobResource(BaseModel):
    """Represent job status and results returned by the API."""

    job_id: UUID
    job_type: JobType
    status: JobStatus
    requested_by: str
    parameters: dict[str, object] = Field(
        description=(
            "What the job covers. Refresh and cutover jobs have a source_key. A "
            "term replacement or QC report job for one group has a group_key. A "
            "job for all groups has no parameters."
        ),
        examples=[{"source_key": "go"}],
    )
    progress: dict[str, object] = Field(
        description=(
            "Type-specific progress. Failed refresh jobs include phase='failed', "
            "a failure_code, and, when available, failure_details describing the "
            "problem, such as a message for an invalid header, or, for "
            "no_valid_rows and cutover_rejected, a rejection report with "
            "issue_count, by_code, and issues, which lists up to 100 rejected rows "
            "with their line_number, code, and reason. Completed refresh jobs "
            "include unchanged, which is true when the source document was "
            "already active so nothing was applied. Term "
            "replacement and QC report jobs include a phase and running counts; "
            "when they fail, they include phase='failed' and a failure_code."
        ),
        examples=[
            {
                "phase": "failed",
                "failure_code": "no_valid_rows",
                "failure_details": {
                    "issue_count": 1,
                    "by_code": {"validation": 1},
                    "issues": [
                        {
                            "line_number": 412,
                            "code": "validation",
                            "reason": (
                                "db_object_symbol: Value error, Invalid "
                                "db_object_symbol format: A raw rejected symbol"
                            ),
                        }
                    ],
                },
            }
        ],
    )
    warnings: tuple[str, ...]
    result: dict[str, object] | None = Field(
        description=(
            "Type-specific durable result. Successful results of every refresh "
            "job include unchanged, true when nothing was applied. Entity and "
            "annotation refresh results that loaded a file also include "
            "records_rejected, the number of rows that were not loaded, and "
            "rejection_report, which lists up to 100 of them. An unchanged "
            "entity result includes snapshot_job_id, and an unchanged annotation "
            "result includes import_job_id; each names the job whose result "
            "holds the rejection report."
        ),
        examples=[
            {
                "unchanged": False,
                "records_rejected": 0,
                "rejection_report": {"issue_count": 0, "by_code": {}, "issues": []},
            }
        ],
    )
    error: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    sent_at: datetime | None = Field(
        description=(
            "When the job was first sent to a worker successfully. It is null if "
            "no send has succeeded."
        )
    )
    queued_by: list[UUID] = Field(
        description=(
            "The jobs that queued this job or joined it as a follow-up, oldest first."
        )
    )
    follow_ups: list[UUID] = Field(
        description="The jobs this job queued or joined, oldest first."
    )

    @classmethod
    def from_service(cls, job: Job) -> Self:
        """Convert a `JobService` result to a response.

        The job's links must be loaded. Without them, the response would show empty
        `queued_by` and `follow_ups` lists and wrongly say that the job has no links.

        Args:
            job: A job whose links were loaded, as `JobService.get`,
                `JobService.list`, and `JobService.send` return it.

        Raises:
            ValueError: If the job's links were not loaded.
        """
        if job.links is None:
            raise ValueError("A job response needs the job's links to be loaded")
        return cls(
            job_id=job.job_id,
            job_type=job.job_type,
            status=job.status,
            requested_by=job.requested_by,
            parameters=job.parameters,
            progress=job.progress,
            warnings=job.warnings,
            result=job.result,
            error=job.error,
            created_at=job.created_at,
            updated_at=job.updated_at,
            started_at=job.started_at,
            completed_at=job.completed_at,
            sent_at=job.sent_at,
            queued_by=list(job.links.queued_by),
            follow_ups=list(job.links.follow_ups),
        )


class RefreshRequest(BaseModel):
    """Request a refresh of one configured source, or of every source of a kind."""

    model_config = ConfigDict(extra="forbid")

    source_key: Annotated[
        SourceKey | None,
        Field(
            description=(
                "Key of a source configured in config/sources.yaml. Omit it to "
                "refresh every configured source of this kind. Refreshing every "
                "ontology or entity source also retires the sources that "
                "config/sources.yaml no longer lists."
            ),
        ),
    ] = None


class AnnotationCutoverRequest(BaseModel):
    """Request the final GPAD import that moves one group to SABE management."""

    model_config = ConfigDict(extra="forbid")

    source_key: Annotated[
        SourceKey,
        Field(
            description=(
                "Key of an annotation source configured in config/sources.yaml. Its "
                "group moves to SABE management permanently if the import succeeds."
            ),
            examples=["mgi"],
        ),
    ]


class RefreshJobsResource(BaseModel):
    """List the jobs created or reused by a refresh request."""

    jobs: list[JobResource]


class AnnotationCommentRequest(BaseModel):
    """Supply the text for a new or edited annotation comment."""

    model_config = ConfigDict(extra="forbid")

    body: NonBlankString


class AnnotationCommentResource(BaseModel):
    """Represent a comment attached to a specific annotation version."""

    comment_id: UUID
    annotation_id: UUID
    annotation_version: int
    body: str
    created_by: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_service(cls, result: AnnotationComment) -> Self:
        """Build a response from a comment service result.

        Args:
            result: Comment returned by the application service.

        Returns:
            Serialized public comment resource.
        """
        return cls.model_validate(result, from_attributes=True)


class PageResource[T](BaseModel):
    """Represent one requested page of API resources.

    Each paginated endpoint declares its own subclass with a concrete item type, so
    every page keeps its own name and description in the OpenAPI document.
    """

    items: list[T] = Field(description="Resources included in this page, in order.")
    limit: int = Field(
        description="Maximum number of resources requested for this page."
    )
    next_cursor: str | None = Field(
        description=(
            "Pass this back as `cursor` to read the next page. It is null when no "
            "more resources follow this page."
        )
    )
    total: int | None = Field(
        description=(
            "Number of matching resources across all pages. It is null unless the "
            "request set `include_total=true`."
        )
    )

    @classmethod
    def from_result_page[S](
        cls, result: ResultPage[S], convert: Callable[[S], T]
    ) -> Self:
        """Build a response page by converting each service result.

        Args:
            result: Page returned by an application service.
            convert: Resource constructor applied to each result in order.

        Returns:
            A validated page with the converted items and the service's pagination
            values.
        """
        return cls(
            items=[convert(item) for item in result.items],
            limit=result.limit,
            next_cursor=result.next_cursor,
            total=result.total,
        )


class AnnotationCommentPageResponse(PageResource[AnnotationCommentResource]):
    """Represent one requested page of visible annotation comments."""

    @classmethod
    def from_service(cls, result: ResultPage[AnnotationComment]) -> Self:
        """Build a response page from a comment service result.

        Args:
            result: Page returned by the application service.

        Returns:
            Serialized public comment page.
        """
        return cls.from_result_page(result, AnnotationCommentResource.from_service)


class AnnotationVersionResource(BaseModel):
    """Represent one saved annotation version in an API response."""

    annotation_id: UUID
    version: int
    is_deleted: bool
    actor_id: str
    change_source: str
    created_at: datetime
    annotation: Annotation

    @classmethod
    def from_service(cls, result: AnnotationVersion) -> Self:
        """Build an API response from one saved annotation version.

        Args:
            result: Saved version returned by the application service.

        Returns:
            The saved version represented as a validated API response model.
        """
        return cls.model_validate(result, from_attributes=True)


class AnnotationPageResponse(PageResource[AnnotationResource]):
    """Represent one requested page of active annotations."""

    @classmethod
    def from_service(cls, result: ResultPage[CurrentAnnotation]) -> Self:
        """Build an API response from a page of current annotations.

        Args:
            result: Current annotations and pagination data from the service.

        Returns:
            A validated page suitable for an API response.
        """
        return cls.from_result_page(result, AnnotationResource.from_service)


class AnnotationVersionPageResponse(PageResource[AnnotationVersionResource]):
    """Represent one requested page of saved annotation versions."""

    @classmethod
    def from_service(cls, result: ResultPage[AnnotationVersion]) -> Self:
        """Build an API response from a page of saved annotation versions.

        Args:
            result: Saved versions and pagination data from the service.

        Returns:
            A validated page suitable for an API response.
        """
        return cls.from_result_page(result, AnnotationVersionResource.from_service)


class ApiValidationIssue(BaseModel):
    """Describe one invalid value in a request or annotation.

    `details` gives more information about the problem, such as the suggested
    replacements for an obsolete term or the IDs of duplicate annotations. It is
    omitted when there is none.
    """

    location: tuple[str | int, ...]
    message: str
    type: str
    details: IssueDetails | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description=(
            "Facts that help fix the problem. The issue's `type` decides which "
            "shape they have; the issue-type catalog of the QC report findings "
            "route names the shape for each type. Absent when there are none, "
            "and always absent for request issues."
        ),
    )


class ChangeSetPreviewResource(BaseModel):
    """Show the candidate annotation and current obstacles to acceptance.

    A preview is advisory. Acceptance repeats validation and concurrency checks.
    """

    change_set_id: UUID
    operation: ChangeSetOperation
    annotation_id: UUID | None
    base_version: int | None
    current_version: int | None
    before_annotation: dict[str, object] | None
    annotation: dict[str, object] | None
    is_deleted: bool
    validation_errors: tuple[ApiValidationIssue, ...]
    is_stale: bool
    can_accept: bool

    @classmethod
    def from_service(cls, result: ChangeSetPreview) -> Self:
        """Convert a service preview to the public response model."""
        return cls.model_validate(result, from_attributes=True)


class ChangeSetResource(BaseModel):
    """Expose a proposal, its last stored preview, and its review outcome."""

    change_set_id: UUID
    operation: ChangeSetOperation
    state: ChangeSetState
    owning_group_id: str
    annotation_id: UUID | None
    base_version: int | None
    annotation_payload: dict[str, object] | None
    patch: list[dict[str, object]] | None
    reason: str
    preview: ChangeSetPreviewResource | None
    previewed_at: datetime | None
    proposed_by: str
    proposed_at: datetime
    reviewed_by: str | None
    reviewed_at: datetime | None
    review_reason: str | None
    result_annotation_version: int | None

    @classmethod
    def from_service(cls, result: ChangeSet) -> Self:
        """Convert a service proposal and its stored preview to an API resource."""
        return cls.model_validate(result, from_attributes=True)


class AcceptedChangeSetResource(BaseModel):
    """Identify an accepted proposal and its resulting annotation version."""

    change_set: ChangeSetResource
    annotation_id: UUID
    version: int
    is_deleted: bool
    annotation: Annotation

    @classmethod
    def from_service(cls, result: AcceptedChangeSet) -> Self:
        """Convert acceptance data, including deletion results, to an API response."""
        return cls.model_validate(result, from_attributes=True)


class StaleAnnotationVersionDetails(BaseModel):
    """Explain that an annotation changed after the client last read it."""

    annotation_id: UUID
    expected_version: int
    current_version: int


class StaleChangeSetDetails(BaseModel):
    """Identify a stale proposal and the annotation versions that conflicted."""

    change_set_id: UUID
    annotation_id: UUID
    expected_version: int
    current_version: int


type ApiErrorDetails = (
    list[ApiValidationIssue] | StaleAnnotationVersionDetails | StaleChangeSetDetails
)


class ApiErrorBody(BaseModel):
    """Provide machine-readable and human-readable information about an error."""

    code: str
    message: str
    details: ApiErrorDetails | None = None


class ApiErrorResponse(BaseModel):
    """Wrap every expected API error in a consistent top-level object."""

    error: ApiErrorBody


class TokenCreateRequest(TokenCreateInput):
    """Name a token, choose an owned context, and provide its expiration timestamp."""


class TokenContextResource(BaseModel):
    """Expose one current context available to the authenticated user."""

    assignment_id: UUID
    role: AuthorizationRole
    scope: AuthorizationScope
    group_id: str | None

    @classmethod
    def from_service(cls, context: TokenContext) -> Self:
        """Build a response from a context the user may select for a token."""
        return cls.model_validate(context, from_attributes=True)


class TokenContextListResponse(BaseModel):
    """List the user's active authorization choices."""

    items: list[TokenContextResource]


class TokenResource(BaseModel):
    """Expose token metadata without a bearer secret or lookup digest."""

    token_id: UUID
    user_id: UUID
    assignment_id: UUID
    name: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    role: AuthorizationRole
    scope: AuthorizationScope
    group_id: str | None
    assignment_is_active: bool

    @classmethod
    def from_service(cls, metadata: TokenMetadata) -> Self:
        """Build a response from token metadata, which never includes the secret."""
        return cls.model_validate(metadata, from_attributes=True)


class TokenCreatedResponse(TokenResource):
    """Return a bearer secret exactly once, when its token is created."""

    token: str = Field(
        repr=False, description="Copy this secret now; it cannot be retrieved again."
    )

    @classmethod
    def from_service(  # ty: ignore[invalid-method-override] -- Creation has its own result type.
        cls, created: CreatedToken
    ) -> Self:
        """Build the creation response, the only one to include the secret."""
        return cls.model_validate(
            {
                "token": created.raw_token,
                **TokenResource.from_service(created.metadata).model_dump(),
            }
        )


class TokenListResponse(BaseModel):
    """List the user's token history with safe metadata only."""

    items: list[TokenResource]


class SessionUserResource(BaseModel):
    """Identify the user who signed in."""

    user_id: UUID
    github_login: str
    display_name: str | None


class GrantResource(BaseModel):
    """Describe one of the signed-in user's current grants."""

    grant_id: UUID = Field(description="Identifier of the authorization assignment.")
    role: AuthorizationRole
    scope: AuthorizationScope
    group_id: str | None = Field(
        description="The grant's group, or `null` for a global grant."
    )


class SessionResource(BaseModel):
    """Describe the browser's current session."""

    user: SessionUserResource
    signed_in_at: datetime = Field(
        description="Time of the GitHub sign-in that created the session."
    )
    expires_at: datetime = Field(
        description="Time after which the session ends. Use does not extend it."
    )
    grants: list[GrantResource]
    csrf_token: str = Field(
        description=(
            "Send this value in the `X-CSRF-Token` header of each request that "
            "changes state through the session, such as `DELETE /auth/session`."
        )
    )

    @classmethod
    def from_service(cls, description: SessionDescription, csrf_token: str) -> Self:
        """Build a response from a session description and its CSRF value.

        Args:
            description: Current session returned by the application service.
            csrf_token: CSRF value bound to the same session.

        Returns:
            The session represented as an API response model.
        """
        return cls(
            user=SessionUserResource.model_validate(
                description.user, from_attributes=True
            ),
            signed_in_at=description.signed_in_at,
            expires_at=description.expires_at,
            grants=[
                GrantResource.model_validate(grant, from_attributes=True)
                for grant in description.grants
            ],
            csrf_token=csrf_token,
        )


class QcReportRequest(BaseModel):
    """Choose the scope of a QC report."""

    model_config = ConfigDict(extra="forbid")

    owning_group_id: Annotated[
        ExactNonBlankString | None,
        Field(
            description="Report on this group only. Omit it to report on all groups.",
        ),
    ] = None


def _issue_type_description(entry: IssueTypeEntry) -> str:
    """Return an issue type's title, GO Rule link, and details shape, if any."""
    notes = [] if entry.link is None else [entry.link]
    if entry.details is not None:
        shape = f"details: {entry.details.__name__}"
        when = entry.partial_details
        notes.append(shape if when is None else f"{shape}, {when}")
    return entry.title if not notes else f"{entry.title} ({'; '.join(notes)})"


def _cataloged_issue_type(value: str) -> str:
    """Return `value` if it is an issue type a QC report counts."""
    if value not in {entry.issue_type for entry in ISSUE_TYPES}:
        raise ValueError("Unknown issue type")
    return value


IssueTypeParameter = Annotated[
    str,
    AfterValidator(_cataloged_issue_type),
    WithJsonSchema(
        {
            "type": "string",
            "title": "IssueType",
            "enum": [entry.issue_type for entry in ISSUE_TYPES],
            "x-enum-descriptions": [
                _issue_type_description(entry) for entry in ISSUE_TYPES
            ],
            "description": (
                "An issue type a QC report counts. `structural` covers every "
                "issue found by Standard Annotation schema validation; GO Rule "
                "types link to the rule."
            ),
        }
    ),
]
"""An issue type, documented with each value's title and GO Rule link."""


class QcFindingQuery(PageQuery):
    """Filter and page a report's findings."""

    model_config = ConfigDict(extra="forbid")

    issue_type: Annotated[
        IssueTypeParameter | None,
        Field(description="Only findings with at least one issue of this type."),
    ] = None
    owning_group_id: Annotated[
        NonBlankString | None,
        Field(description="Only findings for this group's annotations."),
    ] = None
    include_annotation: Annotated[
        bool,
        Field(description="Also return each finding's annotation as it was checked."),
    ] = False


class QcGroupCountsResource(BaseModel):
    """Count one group's annotations in a report."""

    annotations_checked: int
    annotations_with_issues: int
    by_issue_type: dict[str, int] = Field(
        description="The number of the group's annotations with each issue type, by type."
    )


class QcOntologySnapshotResource(BaseModel):
    """Identify one ontology snapshot a report read."""

    ontology_key: str
    version_id: UUID
    document_version: str | None
    source_revision: str | None


class QcEntityCatalogResource(BaseModel):
    """Identify one entity catalog snapshot a report read."""

    source_key: str
    snapshot_id: UUID


class QcReferenceDataResource(BaseModel):
    """Identify one set of reference data a report validated against."""

    ontologies: list[QcOntologySnapshotResource]
    go_site_revision: str | None
    entity_catalogs: list[QcEntityCatalogResource]

    @classmethod
    def from_versions(cls, versions: ReferenceDataVersions) -> Self:
        """Convert one recorded set of reference data to the public resource."""
        return cls(
            ontologies=[
                QcOntologySnapshotResource(
                    ontology_key=use.ontology_key,
                    version_id=use.version_id,
                    document_version=use.document_version,
                    source_revision=use.source_revision,
                )
                for use in versions.ontologies
            ],
            go_site_revision=versions.go_site_revision,
            entity_catalogs=[
                QcEntityCatalogResource(
                    source_key=use.source_key, snapshot_id=use.snapshot_id
                )
                for use in versions.entity_catalogs
            ],
        )


class QcReportResource(BaseModel):
    """Describe a QC report: status, scope, timing, versions, and counts.

    Counts cover only the groups the reader may see. While a report runs, they
    are the counts recorded so far.
    """

    report_id: UUID
    status: JobStatus
    owning_group_id: str | None = Field(
        description="The group the report covers, or null for all groups."
    )
    requested_by: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    error: str | None
    annotations_checked: int
    annotations_with_issues: int
    by_issue_type: dict[str, int] = Field(
        description="The number of annotations with each issue type, by type."
    )
    by_group: dict[str, QcGroupCountsResource]
    findings_available: bool = Field(
        description=(
            "True when the report succeeded and no later report of its scope has "
            "replaced its findings."
        )
    )
    reference_data: list[QcReferenceDataResource] = Field(
        description=(
            "Every set of reference data the report's batches used, in the order "
            "first used. Empty until the report succeeds, and empty for a report "
            "that had no annotations to check."
        )
    )
    sabe_version: str | None = Field(
        description="The SABE release that ran the report, once it succeeds."
    )
    schema_version: str | None = Field(
        description="The Standard Annotation schema version, once it succeeds."
    )

    @classmethod
    def from_service(cls, summary: QcReportSummary) -> Self:
        """Convert a service summary to the public resource."""
        result = summary.result
        return cls.model_validate(
            {
                "report_id": summary.job.job_id,
                "status": summary.job.status,
                "owning_group_id": summary.owning_group_id,
                "requested_by": summary.job.requested_by,
                "created_at": summary.job.created_at,
                "started_at": summary.job.started_at,
                "completed_at": summary.job.completed_at,
                "error": summary.job.error,
                "annotations_checked": summary.annotations_checked,
                "annotations_with_issues": summary.annotations_with_issues,
                "by_issue_type": dict(summary.by_issue_type),
                "by_group": {
                    group: {
                        "annotations_checked": counts.annotations_checked,
                        "annotations_with_issues": counts.annotations_with_issues,
                        "by_issue_type": dict(counts.by_issue_type),
                    }
                    for group, counts in summary.by_group.items()
                },
                "findings_available": summary.findings_available,
                "reference_data": (
                    []
                    if result is None
                    else [
                        QcReferenceDataResource.from_versions(versions)
                        for versions in result.reference_data
                    ]
                ),
                "sabe_version": None if result is None else result.sabe_version,
                "schema_version": None if result is None else result.schema_version,
            }
        )


class QcFindingResource(BaseModel):
    """Describe one annotation's issues in a report, in the same format as writes."""

    annotation_id: UUID
    annotation_version: int = Field(description="The version that was checked.")
    owning_group_id: str
    issues: list[ApiValidationIssue]
    annotation: dict[str, Any] | None = Field(
        default=None,
        description=(
            "The annotation as it was checked. It is returned only with "
            "`include_annotation=true`. Its fields normally follow the Standard "
            "Annotation schema, but may not when the finding has structural "
            "issues. It is null when the annotation no longer exists."
        ),
    )

    @model_serializer(mode="wrap")
    def _leave_out_an_unrequested_annotation(
        self, handler: SerializerFunctionWrapHandler
    ):
        """Omit the `annotation` key unless the finding was built with one.

        This method has no return annotation on purpose. An annotation would
        replace the model's OpenAPI schema with a generic object.
        """
        data = handler(self)
        if "annotation" not in self.model_fields_set:
            data.pop("annotation", None)
        return data


class QcFindingPageResponse(PageResource[QcFindingResource]):
    """Represent one requested page of a report's findings."""

    @classmethod
    def from_service(cls, result: ResultPage[QcFinding]) -> Self:
        """Build a response page from a QC report service result."""
        return cls.from_result_page(
            result,
            lambda finding: QcFindingResource(
                annotation_id=finding.annotation_id,
                annotation_version=finding.annotation_version,
                owning_group_id=finding.owning_group_id,
                issues=[
                    ApiValidationIssue.model_validate(issue) for issue in finding.issues
                ],
                **(
                    {
                        "annotation": (
                            None
                            if finding.annotation is None
                            else dict(finding.annotation)
                        )
                    }
                    if finding.annotation_loaded
                    else {}
                ),
            ),
        )


class QcReportListQuery(PageQuery):
    """Filter and page the list of QC reports."""

    model_config = ConfigDict(extra="forbid")

    status: Annotated[
        JobStatus | None, Field(description="Only reports in this state.")
    ] = None


class QcReportListItemResource(BaseModel):
    """Identify one QC report in a list, and whether its findings can be read."""

    report_id: UUID
    status: JobStatus
    owning_group_id: str | None = Field(
        description="The group the report covers, or null for all groups."
    )
    requested_by: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    findings_available: bool = Field(
        description=(
            "True when the report succeeded and no later report of its scope has "
            "replaced its findings."
        )
    )


class QcReportPageResponse(PageResource[QcReportListItemResource]):
    """Represent one requested page of QC reports."""

    @classmethod
    def from_service(cls, result: ResultPage[QcReportListing]) -> Self:
        """Build a response page from a QC report service result."""
        return cls.from_result_page(
            result,
            lambda listing: QcReportListItemResource(
                report_id=listing.job.job_id,
                status=listing.job.status,
                owning_group_id=listing.owning_group_id,
                requested_by=listing.job.requested_by,
                created_at=listing.job.created_at,
                started_at=listing.job.started_at,
                completed_at=listing.job.completed_at,
                findings_available=listing.findings_available,
            ),
        )


TimeBound = AwareDatetime | Annotated[timedelta, Field(gt=timedelta(0))]
"""The value of a job list time filter, either a timestamp or a duration.

A timestamp must include a UTC offset. A duration must be positive, and it counts
back from when the request arrives.
"""


def _time_filter_description(
    event: Literal["created", "completed"], *, after: bool
) -> str:
    """Return the OpenAPI description of one job list time filter.

    Args:
        event: Whether the filter compares creation times or completion times.
        after: `True` for an `_after` filter, which includes the time it names, or
            `False` for a `_before` filter, which excludes it.
    """
    bound = "at or after" if after else "before"
    unfinished = (
        " A job that has not completed never matches." if event == "completed" else ""
    )
    return (
        f"Only jobs {event} {bound} this time.{unfinished} Give a timestamp with "
        "a UTC offset, such as `2026-12-07T00:00:00Z`, or an ISO 8601 duration, "
        "such as `P1D` or `PT1H`. A duration counts back from when the request "
        "arrives. A month counts as 30 days and a year as 365. A duration is "
        "resolved again on each page, so pass timestamps to read a fixed window "
        "across pages."
    )


def _resolve_time_bound(bound: TimeBound | None, now: datetime) -> datetime | None:
    """Return the time that a time filter value selects.

    A timestamp is returned unchanged, and `None` stays `None`. A duration is
    subtracted from `now`. Python cannot represent times before year 1, so a
    duration longer than the time since year 1 returns `datetime.min` in UTC.
    """
    if bound is None or isinstance(bound, datetime):
        return bound
    try:
        return now - bound
    except OverflowError:
        return datetime.min.replace(tzinfo=UTC)


class JobListQuery(PageQuery):
    """Describe the query parameters that filter and page `GET /admin/jobs`.

    The route turns them into `JobFilters` with `to_filters`, and into a
    `PageRequest` with `to_page_request`.
    """

    model_config = ConfigDict(extra="forbid")

    status: Annotated[
        list[JobStatus] | None,
        Field(
            description=(
                "Only jobs in this state. Repeat the parameter to match any of "
                "several states."
            )
        ),
    ] = None
    job_type: Annotated[
        list[JobType] | None,
        Field(
            description=(
                "Only jobs of this type. Repeat the parameter to match any of "
                "several types."
            )
        ),
    ] = None
    source_key: Annotated[
        str | None,
        Field(
            description=(
                "Only jobs whose `source_key` parameter is exactly this value. "
                "Refresh and cutover jobs have one."
            )
        ),
    ] = None
    group_key: Annotated[
        str | None,
        Field(
            description=(
                "Only jobs whose `group_key` parameter is exactly this value. A "
                "term replacement or QC report job for one group has one. A job "
                "for all groups never matches."
            )
        ),
    ] = None
    requested_by: Annotated[
        str | None,
        Field(description="Only jobs requested by exactly this actor."),
    ] = None
    queued_by: Annotated[
        UUID | None,
        Field(
            description="Only the jobs that this job queued or joined as follow-ups."
        ),
    ] = None
    created_after: Annotated[
        TimeBound | None,
        Field(description=_time_filter_description("created", after=True)),
    ] = None
    created_before: Annotated[
        TimeBound | None,
        Field(description=_time_filter_description("created", after=False)),
    ] = None
    completed_after: Annotated[
        TimeBound | None,
        Field(description=_time_filter_description("completed", after=True)),
    ] = None
    completed_before: Annotated[
        TimeBound | None,
        Field(description=_time_filter_description("completed", after=False)),
    ] = None

    def to_filters(self, now: datetime) -> JobFilters:
        """Return these parameters as the filters that `JobService` accepts.

        Args:
            now: The time a duration counts back from, normally when the request
                arrived.

        Returns:
            The filters, with each duration turned into the time it selects.
        """
        return JobFilters(
            statuses=frozenset(self.status or ()),
            job_types=frozenset(self.job_type or ()),
            source_key=self.source_key,
            group_key=self.group_key,
            requested_by=self.requested_by,
            queued_by=self.queued_by,
            created_after=_resolve_time_bound(self.created_after, now),
            created_before=_resolve_time_bound(self.created_before, now),
            completed_after=_resolve_time_bound(self.completed_after, now),
            completed_before=_resolve_time_bound(self.completed_before, now),
        )


class JobPageResponse(PageResource[JobResource]):
    """Represent one requested page of jobs."""

    @classmethod
    def from_service(cls, result: ResultPage[Job]) -> Self:
        """Build a response page from a job service result.

        Args:
            result: A page from `JobService.list`, with each job's links loaded.

        Returns:
            The public page of jobs.
        """
        return cls.from_result_page(result, JobResource.from_service)


class QcIssueTypeQuery(BaseModel):
    """Accept no query parameters when listing QC issue types."""

    model_config = ConfigDict(extra="forbid")


class QcIssueTypeResource(BaseModel):
    """Describe one issue type a QC report counts."""

    issue_type: str
    title: str
    link: str | None = Field(
        description="The GO Rule's go-site page, or null for other types."
    )


class QcIssueTypeListResponse(BaseModel):
    """List every issue type a QC report counts, in catalog order."""

    items: list[QcIssueTypeResource]

    @classmethod
    def from_service(cls, entries: tuple[IssueTypeEntry, ...]) -> Self:
        """Build the response from the issue-type catalog."""
        return cls(
            items=[
                QcIssueTypeResource(
                    issue_type=entry.issue_type, title=entry.title, link=entry.link
                )
                for entry in entries
            ]
        )
