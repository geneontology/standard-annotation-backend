"""Provide annotation operations shared by HTTP and other entry points."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from standard_annotation_backend.domain.annotation_search import (
    AnnotationFilter,
    OntologyUnavailableError,
    UnsupportedClosurePredicateError,
)
from standard_annotation_backend.domain.annotations import (
    Annotation,
    AnnotationVersionNotFoundError,
    ChangeSource,
    EmptyAnnotationPatchError,
    StaleAnnotationVersionError,
)
from standard_annotation_backend.domain.audit import AuditAction
from standard_annotation_backend.domain.auth import (
    AuthorizationContext,
    PermissionAction,
    authorize_role,
    derive_creation_group,
)
from standard_annotation_backend.domain.ontology import (
    GO_ONTOLOGY_KEY,
    OntologyCatalog,
)
from standard_annotation_backend.domain.pagination import CursorKind, PageRequest
from standard_annotation_backend.domain.snapshots import SnapshotKind
from standard_annotation_backend.persistence.models import (
    AnnotationRecord,
    AnnotationVersionRecord,
)
from standard_annotation_backend.persistence.repositories import AuditRepository
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services.annotation_validator import (
    AnnotationValidator,
)
from standard_annotation_backend.services.audit_service import AuditService
from standard_annotation_backend.services.pagination import ResultPage
from standard_annotation_backend.services.resource_authorization import (
    load_authorized_annotation,
    ownership_scope,
)


@dataclass(frozen=True, slots=True)
class CurrentAnnotation:
    """Describe the latest active state of an annotation.

    Attributes:
        annotation_id: Unique identifier for the annotation across all versions.
        version: Number of the latest saved version.
        owning_group_id: Identifier of the group responsible for the annotation.
        record_origin: How the annotation entered the system.
        source_import_job_id: Import job that created the annotation, if any.
        created_at: Time when the annotation was first created.
        updated_at: Time when the current version was saved.
        annotation: Validated Standard Annotation data.
    """

    annotation_id: UUID
    version: int
    owning_group_id: str
    record_origin: str
    source_import_job_id: UUID | None
    created_at: datetime
    updated_at: datetime
    annotation: Annotation


@dataclass(frozen=True, slots=True)
class AnnotationVersion:
    """Describe one saved state in an annotation's history.

    Attributes:
        annotation_id: Identifier shared by every version of the annotation.
        version: Number of this saved version.
        is_deleted: Whether this version records the annotation's deletion.
        actor_id: Identifier for the person or process that made the change.
        change_source: Workflow through which the change was made.
        created_at: Time when this version was saved.
        annotation: Validated annotation data saved in this version.
    """

    annotation_id: UUID
    version: int
    is_deleted: bool
    actor_id: str
    change_source: ChangeSource
    created_at: datetime
    annotation: Annotation


class AnnotationService:
    """Validate requests and complete each annotation operation atomically.

    Args:
        unit_of_work_factory: Callable that opens a transaction containing the
            annotation repositories used by each operation.
        ontologies: The configured ontologies and the identifier prefixes each owns.
    """

    def __init__(
        self, unit_of_work_factory: UnitOfWorkFactory, ontologies: OntologyCatalog
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._validator = AnnotationValidator(ontologies)

    def create(
        self,
        *,
        payload: object,
        context: AuthorizationContext,
        owning_group_id: str | None = None,
    ) -> CurrentAnnotation:
        """Validate and create an annotation submitted through the API.

        Args:
            payload: Untrusted annotation data to validate.
            owning_group_id: Explicit ownership for global tokens; otherwise the
                selected group is used and a supplied group must match it.
            context: Authenticated identity and selected authorization.

        Returns:
            The newly created annotation at version 1.

        Raises:
            InvalidAnnotationPayloadError: If the annotation fails structural
                (schema) validation, or passes it and fails semantic validation.
                The error lists every issue that the failing check found.
            ReferenceDataUnavailableError: If reference data needed for
                validation has never been loaded.
            PermissionDeniedError: If the role or requested creation group is denied.
        """
        group = derive_creation_group(
            context,
            owning_group_id,
            action=PermissionAction.ANNOTATION_CREATE,
        )
        with self._unit_of_work_factory() as unit_of_work:
            validated = self._validator.prepare_create(unit_of_work, payload)
            record = unit_of_work.annotations.create(
                validated,
                actor_id=context.actor_id,
                owning_group_id=group,
            )
            result = _current_annotation(record)
            _record_annotation_audit(
                unit_of_work.audit,
                action=AuditAction.ANNOTATION_CREATED,
                context=context,
                annotation=result,
            )
            unit_of_work.commit()
        return result

    def get(
        self, annotation_id: UUID, *, context: AuthorizationContext
    ) -> CurrentAnnotation:
        """Return the latest state of an active annotation.

        Args:
            annotation_id: Identifier of the annotation to retrieve.
            context: Authenticated identity and ownership scope for this read.

        Returns:
            The annotation's current active state.

        Raises:
            AnnotationNotFoundError: If the annotation is missing, deleted, or
                outside the selected ownership scope.
        """
        authorize_role(context, PermissionAction.ANNOTATION_READ)
        with self._unit_of_work_factory() as unit_of_work:
            record = load_authorized_annotation(
                unit_of_work.annotations,
                context,
                PermissionAction.ANNOTATION_READ,
                annotation_id,
            )
            result = _current_annotation(record)
        return result

    def patch(
        self,
        annotation_id: UUID,
        *,
        changes: dict[str, object],
        expected_version: int,
        context: AuthorizationContext,
    ) -> CurrentAnnotation:
        """Replace selected fields and save a new annotation version.

        Fields absent from `changes` keep their current values. Fields present in
        `changes` replace the corresponding top-level values completely.

        Args:
            annotation_id: Identifier of the annotation to update.
            changes: Top-level annotation fields and their replacement values.
            expected_version: Version that must still be current when saving.
            context: Authenticated identity and selected authorization.

        Returns:
            The updated annotation with its new version number.

        Raises:
            EmptyAnnotationPatchError: If `changes` contains no fields.
            AnnotationNotFoundError: If the annotation is missing or deleted.
            AnnotationDeletedError: If it is deleted after the initial read.
            InvalidAnnotationPayloadError: If the annotation fails structural
                (schema) validation, or passes it and fails semantic validation.
                The error lists every issue that the failing check found.
            ReferenceDataUnavailableError: If reference data needed for
                validation has never been loaded.
            StaleAnnotationVersionError: If `expected_version` is no longer current.
        """
        authorize_role(context, PermissionAction.ANNOTATION_EDIT)
        if not changes:
            raise EmptyAnnotationPatchError()

        with self._unit_of_work_factory() as unit_of_work:
            current = load_authorized_annotation(
                unit_of_work.annotations,
                context,
                PermissionAction.ANNOTATION_EDIT,
                annotation_id,
            )
            if current.current_version != expected_version:
                raise StaleAnnotationVersionError(
                    annotation_id,
                    expected_version,
                    current.current_version,
                )

            merged = current.annotation_data.copy()
            merged.update(changes)
            validated = self._validator.prepare_update(
                unit_of_work,
                annotation_id,
                merged,
                expected_version=expected_version,
            )
            updated = unit_of_work.annotations.update(
                validated, actor_id=context.actor_id
            )
            result = _current_annotation(updated)
            _record_annotation_audit(
                unit_of_work.audit,
                action=AuditAction.ANNOTATION_UPDATED,
                context=context,
                annotation=result,
            )
            unit_of_work.commit()
        return result

    def delete(
        self,
        annotation_id: UUID,
        *,
        expected_version: int,
        context: AuthorizationContext,
    ) -> None:
        """Mark an annotation as deleted while preserving its version history.

        Args:
            annotation_id: Identifier of the annotation to delete.
            expected_version: Version that must still be current when deleting.
            context: Authenticated identity and selected authorization.

        Raises:
            AnnotationNotFoundError: If the annotation does not exist.
            AnnotationDeletedError: If the annotation has already been deleted.
            StaleAnnotationVersionError: If `expected_version` is no longer current.
        """
        authorize_role(context, PermissionAction.ANNOTATION_DELETE)
        with self._unit_of_work_factory() as unit_of_work:
            load_authorized_annotation(
                unit_of_work.annotations,
                context,
                PermissionAction.ANNOTATION_DELETE,
                annotation_id,
                include_deleted=True,
            )
            record = unit_of_work.annotations.soft_delete(
                annotation_id,
                expected_version=expected_version,
                actor_id=context.actor_id,
            )
            _record_annotation_audit(
                unit_of_work.audit,
                action=AuditAction.ANNOTATION_DELETED,
                context=context,
                annotation=_current_annotation(record),
            )
            unit_of_work.commit()

    def list(
        self,
        *,
        context: AuthorizationContext,
        criteria: AnnotationFilter,
        page: PageRequest,
    ) -> ResultPage[CurrentAnnotation]:
        """Find active annotations whose stored fields match every supplied filter.

        Results are limited to the caller's ownership scope. They are ordered by
        creation time, then by ID, so a cursor walk returns each annotation once.

        Args:
            context: Authenticated identity and ownership scope for the query.
            criteria: Field values that matching annotations must have.
            page: The page size, the cursor to continue from, and whether to
                count every match.

        Returns:
            The requested annotations and pagination information.

        Raises:
            InvalidCursorError: If the cursor is not one this list returned.
            OntologyUnavailableError: If closure search is requested while no GO
                ontology is active.
            UnsupportedClosurePredicateError: If the closure predicate is not
                loaded for the active GO ontology.
        """
        authorize_role(context, PermissionAction.ANNOTATION_READ)
        scope = ownership_scope(context)
        after = page.after(CursorKind.ANNOTATIONS)
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.use_read_only_snapshot()
            closure_snapshot_id: UUID | None = None
            if criteria.ontology_class_id_closure is not None:
                # No lock against pruning is needed. Pruning deletes closure
                # rows rather than dropping tables. This transaction's
                # PostgreSQL transaction snapshot keeps seeing them even if a
                # refresh job prunes them while the search runs.
                go = unit_of_work.snapshots.active(
                    SnapshotKind.ONTOLOGY, GO_ONTOLOGY_KEY
                )
                if go is None:
                    raise OntologyUnavailableError
                detail = unit_of_work.ontologies.detail(go.snapshot_id)
                if (
                    detail is None
                    or criteria.ontology_class_id_closure
                    not in detail.loaded_predicates
                ):
                    raise UnsupportedClosurePredicateError("ontology_class_id_closure")
                closure_snapshot_id = go.snapshot_id
            records = unit_of_work.annotations.list_active(
                criteria,
                scope,
                after=after,
                limit=page.limit,
                include_total=page.include_total,
                closure_snapshot_id=closure_snapshot_id,
            )
            result = ResultPage.from_page(
                records,
                _current_annotation,
                limit=page.limit,
                kind=CursorKind.ANNOTATIONS,
            )
        return result

    def list_versions(
        self,
        annotation_id: UUID,
        *,
        context: AuthorizationContext,
        page: PageRequest,
    ) -> ResultPage[AnnotationVersion]:
        """Return saved versions of an annotation from oldest to newest.

        Deleted annotations remain available through this history operation.

        Args:
            annotation_id: Identifier of the annotation whose history is requested.
            context: Authenticated identity and current annotation ownership scope.
            page: The page size, the cursor to continue from, and whether to
                count every version.

        Returns:
            The requested versions and pagination information.

        Raises:
            InvalidCursorError: If the cursor is not one this list returned.
            AnnotationNotFoundError: If the annotation does not exist or is
                outside the selected ownership scope.
        """
        authorize_role(context, PermissionAction.ANNOTATION_READ)
        after = page.after(CursorKind.ANNOTATION_VERSIONS)
        with self._unit_of_work_factory() as unit_of_work:
            unit_of_work.use_read_only_snapshot()
            load_authorized_annotation(
                unit_of_work.annotations,
                context,
                PermissionAction.ANNOTATION_READ,
                annotation_id,
                include_deleted=True,
            )
            records = unit_of_work.annotations.list_versions_page(
                annotation_id,
                after=after,
                limit=page.limit,
                include_total=page.include_total,
            )
            result = ResultPage.from_page(
                records,
                _annotation_version,
                limit=page.limit,
                kind=CursorKind.ANNOTATION_VERSIONS,
            )
        return result

    def get_version(
        self,
        annotation_id: UUID,
        version: int,
        *,
        context: AuthorizationContext,
    ) -> AnnotationVersion:
        """Return one previously saved state of an annotation.

        Args:
            annotation_id: Identifier of the annotation to inspect.
            version: Positive version number to retrieve.
            context: Authenticated identity and current annotation ownership scope.

        Returns:
            The annotation data and change information saved for that version.

        Raises:
            AnnotationNotFoundError: If the annotation does not exist or is
                outside the selected ownership scope.
            AnnotationVersionNotFoundError: If the annotation has no such version.
        """
        authorize_role(context, PermissionAction.ANNOTATION_READ)
        with self._unit_of_work_factory() as unit_of_work:
            load_authorized_annotation(
                unit_of_work.annotations,
                context,
                PermissionAction.ANNOTATION_READ,
                annotation_id,
                include_deleted=True,
            )
            record = unit_of_work.annotations.get_version(annotation_id, version)
            if record is None:
                raise AnnotationVersionNotFoundError(annotation_id, version)
            result = _annotation_version(record)
        return result


def _record_annotation_audit(
    repository: AuditRepository,
    *,
    action: AuditAction,
    context: AuthorizationContext,
    annotation: CurrentAnnotation,
) -> None:
    AuditService(repository).record_annotation_mutation(
        action=action,
        context=context,
        annotation_id=annotation.annotation_id,
        annotation_version=annotation.version,
    )


def _current_annotation(record: AnnotationRecord) -> CurrentAnnotation:
    return CurrentAnnotation(
        annotation_id=record.annotation_id,
        version=record.current_version,
        owning_group_id=record.owning_group_id,
        record_origin=record.record_origin,
        source_import_job_id=record.source_import_job_id,
        created_at=record.created_at,
        updated_at=record.updated_at,
        annotation=Annotation.model_validate(record.annotation_data),
    )


def _annotation_version(record: AnnotationVersionRecord) -> AnnotationVersion:
    return AnnotationVersion(
        annotation_id=record.annotation_id,
        version=record.version,
        is_deleted=record.is_deleted,
        actor_id=record.actor_id,
        change_source=record.change_source,
        created_at=record.created_at,
        annotation=Annotation.model_validate(record.annotation_data),
    )
