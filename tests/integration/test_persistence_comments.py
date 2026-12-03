"""Tests for storing comments on specific annotation versions."""

from collections.abc import Callable
from uuid import UUID, uuid4

import pytest
from seeding import insert_annotation
from sqlalchemy import Engine, event, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from standard_annotation_backend.domain.annotations import (
    Annotation,
    AnnotationDeletedError,
    AnnotationNotFoundError,
    AnnotationOrigin,
    ChangeSource,
)
from standard_annotation_backend.domain.auth import (
    AuthorizationRole,
    AuthorizationScope,
    RequestContext,
)
from standard_annotation_backend.domain.comments import (
    CommentNotFoundError,
    InvalidCommentError,
)
from standard_annotation_backend.domain.pagination import PageRequest
from standard_annotation_backend.persistence.database import (
    create_database_engine,
    create_session_factory,
)
from standard_annotation_backend.persistence.locks import (
    acquire_global_annotation_write_lock,
)
from standard_annotation_backend.persistence.models import (
    AnnotationCommentRecord,
    AnnotationRecord,
)
from standard_annotation_backend.persistence.repositories import (
    AnnotationCommentRepository,
    AnnotationRepository,
)
from standard_annotation_backend.persistence.unit_of_work import (
    SqlAlchemyUnitOfWork,
    create_unit_of_work_factory,
)
from standard_annotation_backend.services.comment_service import CommentService

UnitOfWorkFactory = Callable[[], SqlAlchemyUnitOfWork]


def _create_annotation(
    unit_of_work_factory: UnitOfWorkFactory,
    annotation: Annotation,
) -> UUID:
    with unit_of_work_factory() as unit_of_work:
        record = insert_annotation(
            unit_of_work.annotations.session,
            annotation=annotation,
            actor_id="creator",
            change_source=ChangeSource.API,
            owning_group_id="group-1",
            record_origin=AnnotationOrigin.DIRECT,
        )
        unit_of_work.commit()
        return record.annotation_id


def test_comment_page_total_and_items_share_one_database_snapshot(
    unit_of_work_factory: UnitOfWorkFactory,
    validated_annotation: Annotation,
) -> None:
    """A concurrent insert cannot make a comment page contradict its total."""
    annotation_id = _create_annotation(unit_of_work_factory, validated_annotation)
    with unit_of_work_factory() as unit_of_work:
        first = unit_of_work.comments.create(
            annotation_id,
            body="First comment",
            created_by="reviewer",
        )
        unit_of_work.commit()
        first_id = first.comment_id

    writer_calls = 0
    with unit_of_work_factory() as reader:
        reader.use_read_only_snapshot()

        def insert_after_page_statement(
            _connection: object,
            _cursor: object,
            statement: str,
            *_args: object,
        ) -> None:
            nonlocal writer_calls
            # Only the page query has a `LIMIT`. Committing right after it
            # leaves the count as the only read that could see the new comment.
            if writer_calls or "LIMIT" not in statement:
                return
            writer_calls += 1
            with unit_of_work_factory() as writer:
                writer.comments.create(
                    annotation_id,
                    body="Concurrent comment",
                    created_by="other-reviewer",
                )
                writer.commit()

        event.listen(
            reader.comments.session.connection(),
            "after_cursor_execute",
            insert_after_page_statement,
        )
        page = reader.comments.list(
            annotation_id, after=None, limit=10, include_total=True
        )
        page_ids = [record.comment_id for record in page.items]

    assert writer_calls == 1
    assert page.total == 1
    assert page_ids == [first_id]

    with unit_of_work_factory() as unit_of_work:
        stored_count = unit_of_work.comments.session.scalar(
            select(func.count())
            .select_from(AnnotationCommentRecord)
            .where(AnnotationCommentRecord.annotation_id == annotation_id)
        )
    assert stored_count == 2


@pytest.mark.parametrize("body", ["", "   ", "\t\n"])
def test_blank_create_body_raises_before_database_work(
    unit_of_work_factory: UnitOfWorkFactory,
    body: str,
) -> None:
    with unit_of_work_factory() as unit_of_work, pytest.raises(InvalidCommentError):
        unit_of_work.comments.create(
            uuid4(),
            body=body,
            created_by="reviewer",
        )


def test_blank_edit_body_is_rejected_without_changing_comment(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
    validated_annotation: Annotation,
) -> None:
    annotation_id = _create_annotation(unit_of_work_factory, validated_annotation)
    with unit_of_work_factory() as unit_of_work:
        comment = unit_of_work.comments.create(
            annotation_id,
            body="Retained body",
            created_by="reviewer",
        )
        unit_of_work.commit()
        comment_id = comment.comment_id

    with unit_of_work_factory() as unit_of_work, pytest.raises(InvalidCommentError):
        unit_of_work.comments.edit(annotation_id, comment_id, body=" \n ")

    with session_factory() as session:
        retained = session.get(AnnotationCommentRecord, comment_id)
        assert retained is not None
        assert retained.deleted_at is None
        retained_body = retained.body
    assert retained_body == "Retained body"


def test_create_rejects_missing_and_deleted_annotations(
    unit_of_work_factory: UnitOfWorkFactory,
    validated_annotation: Annotation,
) -> None:
    with unit_of_work_factory() as unit_of_work, pytest.raises(AnnotationNotFoundError):
        unit_of_work.comments.create(
            uuid4(),
            body="No target",
            created_by="reviewer",
        )

    annotation_id = _create_annotation(unit_of_work_factory, validated_annotation)
    with unit_of_work_factory() as unit_of_work:
        unit_of_work.annotations.soft_delete(
            annotation_id,
            expected_version=1,
            actor_id="deleter",
            change_source=ChangeSource.API,
        )
        unit_of_work.commit()

    with unit_of_work_factory() as unit_of_work, pytest.raises(AnnotationDeletedError):
        unit_of_work.comments.create(
            annotation_id,
            body="Deleted target",
            created_by="reviewer",
        )


def test_missing_and_already_deleted_comment_transitions_raise_not_found(
    unit_of_work_factory: UnitOfWorkFactory,
    validated_annotation: Annotation,
) -> None:
    annotation_id = _create_annotation(unit_of_work_factory, validated_annotation)
    missing_id = uuid4()
    with unit_of_work_factory() as unit_of_work:
        with pytest.raises(CommentNotFoundError):
            unit_of_work.comments.edit(annotation_id, missing_id, body="Missing")
        with pytest.raises(CommentNotFoundError):
            unit_of_work.comments.soft_delete(annotation_id, missing_id)

    with unit_of_work_factory() as unit_of_work:
        comment = unit_of_work.comments.create(
            annotation_id,
            body="Delete once",
            created_by="reviewer",
        )
        unit_of_work.commit()
        comment_id = comment.comment_id

    with unit_of_work_factory() as unit_of_work:
        unit_of_work.comments.soft_delete(annotation_id, comment_id)
        unit_of_work.commit()

    with unit_of_work_factory() as unit_of_work:
        with pytest.raises(CommentNotFoundError):
            unit_of_work.comments.edit(
                annotation_id,
                comment_id,
                body="Cannot revive",
            )
        with pytest.raises(CommentNotFoundError):
            unit_of_work.comments.soft_delete(annotation_id, comment_id)


@pytest.mark.parametrize("operation", ["create", "edit", "delete"])
def test_comment_mutations_wait_for_the_global_annotation_write_lock(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
    validated_annotation: Annotation,
    operation: str,
) -> None:
    """Every comment mutation waits while the global exclusive lock is held."""
    annotation_id = _create_annotation(unit_of_work_factory, validated_annotation)
    comment_id: UUID | None = None
    if operation != "create":
        with unit_of_work_factory() as unit_of_work:
            comment = unit_of_work.comments.create(
                annotation_id,
                body="Original body",
                created_by="reviewer",
            )
            unit_of_work.commit()
            comment_id = comment.comment_id

    with session_factory() as holder, session_factory() as contender:
        acquire_global_annotation_write_lock(holder, exclusive=True)
        contender.execute(text("SET LOCAL lock_timeout = '100ms'"))
        repository = AnnotationCommentRepository(contender)

        with pytest.raises(DBAPIError, match="lock timeout"):
            if operation == "create":
                repository.create(
                    annotation_id,
                    body="Created after waiting",
                    created_by="reviewer",
                )
            elif operation == "edit":
                assert comment_id is not None
                repository.edit(
                    annotation_id,
                    comment_id,
                    body="Edited after waiting",
                )
            else:
                assert comment_id is not None
                repository.soft_delete(annotation_id, comment_id)
        contender.rollback()

    with unit_of_work_factory() as unit_of_work:
        if operation == "create":
            changed = unit_of_work.comments.create(
                annotation_id,
                body="Created after waiting",
                created_by="reviewer",
            )
        elif operation == "edit":
            assert comment_id is not None
            changed = unit_of_work.comments.edit(
                annotation_id,
                comment_id,
                body="Edited after waiting",
            )
        else:
            assert comment_id is not None
            changed = unit_of_work.comments.soft_delete(annotation_id, comment_id)
        changed_body = changed.body
        changed_deleted_at = changed.deleted_at
        unit_of_work.commit()

    if operation == "delete":
        assert changed_deleted_at is not None
    else:
        assert changed_body.endswith("after waiting")


@pytest.mark.parametrize("operation", ["edit", "delete"])
def test_comment_access_waits_for_an_in_progress_parent_deletion(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
    validated_annotation: Annotation,
    operation: str,
) -> None:
    """Comment access waits until an in-progress parent deletion finishes."""
    annotation_id = _create_annotation(unit_of_work_factory, validated_annotation)
    with unit_of_work_factory() as unit_of_work:
        comment = unit_of_work.comments.create(
            annotation_id,
            body="Original body",
            created_by="reviewer",
        )
        unit_of_work.commit()
        comment_id = comment.comment_id

    with session_factory() as holder, session_factory() as contender:
        AnnotationRepository(holder).soft_delete(
            annotation_id,
            expected_version=1,
            actor_id="deleter",
            change_source=ChangeSource.API,
        )
        contender.execute(text("SET LOCAL lock_timeout = '100ms'"))
        repository = AnnotationCommentRepository(contender)

        with pytest.raises(DBAPIError, match="lock timeout"):
            if operation == "edit":
                repository.edit(
                    annotation_id,
                    comment_id,
                    body="Edited after waiting",
                )
            else:
                repository.soft_delete(annotation_id, comment_id)
        contender.rollback()

    with unit_of_work_factory() as unit_of_work:
        if operation == "edit":
            edited = unit_of_work.comments.edit(
                annotation_id,
                comment_id,
                body="Edited after waiting",
            )
            assert edited.body == "Edited after waiting"
        else:
            deleted = unit_of_work.comments.soft_delete(annotation_id, comment_id)
            assert deleted.deleted_at is not None


def test_comment_list_does_not_wait_for_an_uncommitted_parent_deletion(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
    database_engine: Engine,
    validated_annotation: Annotation,
) -> None:
    """Listing comments reads past an uncommitted parent deletion without waiting.

    The list sees the annotation as it was before the deletion, so it returns
    the comment instead of waiting for the deleting transaction to finish.
    """
    annotation_id = _create_annotation(unit_of_work_factory, validated_annotation)
    with unit_of_work_factory() as unit_of_work:
        comment = unit_of_work.comments.create(
            annotation_id,
            body="Original body",
            created_by="reviewer",
        )
        unit_of_work.commit()
        comment_id = comment.comment_id

    # Every session of this engine gives up on a lock after 100 ms, so a list
    # that waits for the deletion's row lock fails quickly. A later `-c` option
    # overrides an earlier one.
    options = database_engine.url.query.get("options", ())
    if isinstance(options, str):
        options = (options,)
    impatient_url = database_engine.url.update_query_dict(
        {"options": " ".join((*options, "-c lock_timeout=100ms"))}
    )
    impatient_engine = create_database_engine(
        impatient_url.render_as_string(hide_password=False)
    )
    service = CommentService(
        create_unit_of_work_factory(create_session_factory(impatient_engine))
    )
    context = RequestContext(
        actor_id="reader",
        token_id=uuid4(),
        token_name="reader token",
        role=AuthorizationRole.READ,
        scope=AuthorizationScope.GLOBAL,
        group_id=None,
    )
    try:
        with session_factory() as holder:
            AnnotationRepository(holder).soft_delete(
                annotation_id,
                expected_version=1,
                actor_id="deleter",
                change_source=ChangeSource.API,
            )
            page = service.list(
                annotation_id,
                context=context,
                page=PageRequest(limit=50, include_total=True),
            )
            holder.rollback()
    finally:
        impatient_engine.dispose()

    assert [listed.comment_id for listed in page.items] == [comment_id]
    assert page.total == 1


@pytest.mark.parametrize("operation", ["edit", "delete"])
def test_comment_access_refreshes_a_parent_deleted_after_an_earlier_read(
    unit_of_work_factory: UnitOfWorkFactory,
    session_factory: sessionmaker[Session],
    validated_annotation: Annotation,
    operation: str,
) -> None:
    """A committed parent deletion invalidates a previously loaded active record."""
    annotation_id = _create_annotation(unit_of_work_factory, validated_annotation)
    with unit_of_work_factory() as unit_of_work:
        comment = unit_of_work.comments.create(
            annotation_id,
            body="Original body",
            created_by="reviewer",
        )
        unit_of_work.commit()
        comment_id = comment.comment_id

    with session_factory() as holder, session_factory() as contender:
        preloaded_parent = contender.get(AnnotationRecord, annotation_id)
        assert preloaded_parent is not None

        AnnotationRepository(holder).soft_delete(
            annotation_id,
            expected_version=1,
            actor_id="deleter",
            change_source=ChangeSource.API,
        )
        holder.commit()

        repository = AnnotationCommentRepository(contender)
        with pytest.raises(AnnotationDeletedError):
            if operation == "edit":
                repository.edit(
                    annotation_id,
                    comment_id,
                    body="Disallowed edit",
                )
            else:
                repository.soft_delete(annotation_id, comment_id)
        contender.rollback()

    with session_factory() as session:
        retained = session.get(AnnotationCommentRecord, comment_id)
        assert retained is not None
        assert retained.body == "Original body"
        assert retained.deleted_at is None
