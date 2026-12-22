"""Persist user authorizations and credentials in caller-owned transactions."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import wraps
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, defer, joinedload
from sqlalchemy.orm.attributes import flag_modified

from standard_annotation_backend.domain.errors import UnavailableError
from standard_annotation_backend.domain.refresh import (
    RefreshKindName,
    SourceProvenance,
)
from standard_annotation_backend.domain.snapshots import (
    SourceContent,
    current_reader_version,
)
from standard_annotation_backend.persistence.models import (
    ApiTokenRecord,
    AuthorizationAssignmentRecord,
    AuthorizationRefreshRecord,
    BrowserSessionRecord,
    SabeGroupRecord,
    SabeUserRecord,
)


class CredentialPersistenceError(UnavailableError):
    """Hide credential parameters and database diagnostics from error consumers."""

    code = "credential_storage_unavailable"
    message = "Credential storage is unavailable"


def _protect_credential_errors[**P, T](operation: Callable[P, T]) -> Callable[P, T]:
    """Prevent database exceptions from disclosing credential lookup digests.

    Args:
        operation: Repository operation that reads or writes credential data.

    Returns:
        Wrapped operation that replaces SQLAlchemy errors with a safe error.
    """

    @wraps(operation)
    def protected(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return operation(*args, **kwargs)
        except SQLAlchemyError:
            # Driver diagnostics can contain a failing row as well as parameters.
            # Neither may cross this credential boundary or enter application logs.
            raise CredentialPersistenceError from None

    return protected


@dataclass(frozen=True, slots=True)
class SyncAuthorization:
    """Describe a validated grant using the external annotation ownership key.

    Attributes:
        role: Kind of action the grant permits.
        scope: Ownership boundary for the grant.
        group_id: External group key, or `None` for global scope.
    """

    role: str
    scope: str
    group_id: str | None


@dataclass(frozen=True, slots=True)
class SyncUser:
    """Supply a validated user and grants from the authorization document.

    Attributes:
        github_login: GitHub login used as the synchronized identity key.
        display_name: User's display name, when available.
        authorizations: Validated grants belonging to the user.
    """

    github_login: str
    display_name: str | None = None
    authorizations: tuple[SyncAuthorization, ...] = ()


def same_refresh_source(
    record: AuthorizationRefreshRecord, provenance: SourceProvenance
) -> bool:
    """Return whether a stored refresh holds the same content as `provenance`.

    The content is the source type, locator, and checksum, read with the same
    reader version. A new commit with identical bytes is the same content.
    """
    return SourceContent(
        source_type=record.source_type,
        source_locator=record.source_locator,
        source_checksum=record.source_checksum,
        reader_version=record.reader_version,
    ) == SourceContent.of(RefreshKindName.AUTHORIZATION, provenance)


class AuthRepository:
    """Keep synchronized grants and credentials in the shared transaction.

    Args:
        session: Session owned by the calling unit of work.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def replace_authorizations(
        self,
        *,
        users: Sequence[SyncUser],
        provenance: SourceProvenance,
        summary: dict[str, object],
    ) -> AuthorizationRefreshRecord:
        """Replace active grants atomically and retain removed grants as history.

        The caller decides whether the document is already applied (see
        `same_refresh_source`). Refreshes never overlap: a refresh runs only in an
        authorization refresh job, and at most one such job is unfinished at a
        time.

        Unchanged active assignments retain their IDs. Previously deactivated
        assignments are never reactivated, so regranting cannot revive old tokens.
        The caller validates source data before entering the transaction and owns
        the commit, including any audit event for this refresh.

        Browser sessions of users who are no longer in the document are revoked in
        the same transaction. So are the sessions of users who were inactive before
        this refresh and are added back by it. That second step matters because a
        sign-in can read a user as active, then store its session after a refresh
        has removed the user and revoked their sessions. Together, the two steps
        mean that a user who is added back never finds an earlier session working.

        GitHub logins are the identity keys supplied by the source document.
        Changing a login creates a new local user and deactivates the old one.

        A user the document removes also loses their recorded GitHub account ID.
        As a result, an administrator can let a different GitHub account use a
        login by removing the login, refreshing, then adding it back. A user the
        document keeps keeps their recorded account ID.

        Args:
            users: Complete set of validated GitHub users and active grants.
            provenance: Identifies the exact source document that was fetched.
            summary: Credential-free counts to retain with the refresh.

        Returns:
            The stored refresh record.
        """
        current_users = {
            user.github_login.lower(): user
            for user in self.session.scalars(select(SabeUserRecord)).all()
        }
        groups = {
            group.group_key: group
            for group in self.session.scalars(select(SabeGroupRecord)).all()
        }
        active = {
            (grant.user_id, grant.role, grant.scope, grant.group_id): grant
            for grant in self.session.scalars(
                select(AuthorizationAssignmentRecord).where(
                    AuthorizationAssignmentRecord.is_active
                )
            ).all()
        }
        retained: set[tuple[UUID, str, str, UUID | None]] = set()
        seen_users: set[UUID] = set()
        # Users whose sessions end: those removed, and those added back.
        ended_session_users: set[UUID] = set()
        now = datetime.now(UTC)
        for entry in users:
            login = entry.github_login.lower()
            owner = current_users.get(login)
            if owner is None:
                owner = SabeUserRecord(github_login=login)
                self.session.add(owner)
                self.session.flush([owner])
            elif not owner.is_active:
                ended_session_users.add(owner.user_id)
            seen_users.add(owner.user_id)
            owner.display_name = entry.display_name
            owner.is_active = True
            owner.updated_at = now
            for grant in entry.authorizations:
                group = None
                if grant.group_id is not None:
                    group = groups.get(grant.group_id)
                    if group is None:
                        group = SabeGroupRecord(group_key=grant.group_id)
                        self.session.add(group)
                        self.session.flush([group])
                        groups[grant.group_id] = group
                group_id = None if group is None else group.group_id
                key = (owner.user_id, grant.role, grant.scope, group_id)
                if key not in active and key not in retained:
                    self.session.add(
                        AuthorizationAssignmentRecord(
                            user_id=owner.user_id,
                            role=grant.role,
                            scope=grant.scope,
                            group_id=group_id,
                        )
                    )
                retained.add(key)
        for owner in current_users.values():
            if owner.user_id not in seen_users:
                owner.is_active = False
                owner.github_user_id = None
                # Write the null even when it was null when read. A sign-in may
                # have recorded an account since, and that row is the one the
                # update reaches once the sign-in's transaction ends.
                flag_modified(owner, "github_user_id")
                owner.updated_at = now
                ended_session_users.add(owner.user_id)
        if ended_session_users:
            self.session.execute(
                update(BrowserSessionRecord)
                .where(
                    BrowserSessionRecord.user_id.in_(ended_session_users),
                    BrowserSessionRecord.revoked_at.is_(None),
                )
                .values(revoked_at=now)
            )
        for key, assignment in active.items():
            if key not in retained:
                assignment.is_active = False
        record = AuthorizationRefreshRecord(
            source_type=provenance.source_type,
            source_locator=provenance.source_locator,
            source_revision=provenance.source_revision,
            source_checksum=provenance.source_checksum,
            fetched_at=provenance.fetched_at,
            reader_version=current_reader_version(RefreshKindName.AUTHORIZATION),
            # The clock at insert time, unlike `now()`, also orders several
            # refreshes applied in one transaction.
            refreshed_at=func.clock_timestamp(),
            summary=summary,
        )
        self.session.add(record)
        self.session.flush()
        return record

    def latest_refresh(self) -> AuthorizationRefreshRecord | None:
        """Return the most recent applied refresh, which describes current state."""
        return self.session.scalar(
            select(AuthorizationRefreshRecord)
            .order_by(
                AuthorizationRefreshRecord.refreshed_at.desc(),
                AuthorizationRefreshRecord.refresh_id.desc(),
            )
            .limit(1)
        )

    def get_user_by_github_login(self, github_login: str) -> SabeUserRecord | None:
        """Find an active user using GitHub's case-insensitive login.

        Args:
            github_login: Current GitHub login.

        Returns:
            Matching active user, or `None` when no match exists.
        """
        return self.session.scalar(
            select(SabeUserRecord).where(
                func.lower(SabeUserRecord.github_login) == github_login.lower(),
                SabeUserRecord.is_active,
            )
        )

    def record_github_user_id(self, user_id: UUID, github_user_id: int) -> int | None:
        """Record a user's first GitHub account ID and return the ID now recorded.

        The ID is stored only when the user has none, so the first account to sign
        in with a login keeps it. The check and the write are one statement. A
        concurrent call for the same user waits until the first call's transaction
        ends. If that transaction committed, the waiting call returns the ID it
        stored. If it rolled back, as a refused sign-in does, the waiting call
        records its own ID. Only an active user is updated. That way, a sign-in
        that races a refresh cannot record an account on a user the refresh just
        removed.

        Args:
            user_id: Identifier of the user who is signing in.
            github_user_id: Numeric ID of the GitHub account that is signing in.

        Returns:
            The account ID recorded for the user, as this transaction sees it. It
            differs from `github_user_id` when another account signed in first.
            `None` when the user is not active.
        """
        recorded = self.session.scalar(
            update(SabeUserRecord)
            .where(SabeUserRecord.user_id == user_id, SabeUserRecord.is_active)
            .values(
                github_user_id=func.coalesce(
                    SabeUserRecord.github_user_id, github_user_id
                )
            )
            .returning(SabeUserRecord.github_user_id)
        )
        self.session.flush()
        return recorded

    def list_active_assignments(
        self, user_id: UUID
    ) -> tuple[AuthorizationAssignmentRecord, ...]:
        """Return an active user's current grants with their group ownership keys.

        Args:
            user_id: Identifier of the user whose grants are requested.

        Returns:
            Active assignments when the user is active, otherwise an empty tuple.
        """
        return tuple(
            self.session.scalars(
                select(AuthorizationAssignmentRecord)
                .join(AuthorizationAssignmentRecord.owner)
                .options(
                    joinedload(AuthorizationAssignmentRecord.group),
                )
                .where(
                    AuthorizationAssignmentRecord.user_id == user_id,
                    AuthorizationAssignmentRecord.is_active,
                    SabeUserRecord.is_active,
                )
                .order_by(AuthorizationAssignmentRecord.assignment_id)
            ).all()
        )

    def get_active_assignment(
        self, user_id: UUID, assignment_id: UUID
    ) -> AuthorizationAssignmentRecord | None:
        """Find an active assignment belonging to an active user.

        Args:
            user_id: Identifier of the expected assignment owner.
            assignment_id: Identifier of the assignment to retrieve.

        Returns:
            Matching active assignment, or `None` when no match exists.
        """
        return self.session.scalar(
            select(AuthorizationAssignmentRecord)
            .join(AuthorizationAssignmentRecord.owner)
            .options(
                joinedload(AuthorizationAssignmentRecord.group),
                joinedload(AuthorizationAssignmentRecord.owner),
            )
            .where(
                AuthorizationAssignmentRecord.user_id == user_id,
                AuthorizationAssignmentRecord.assignment_id == assignment_id,
                AuthorizationAssignmentRecord.is_active,
                SabeUserRecord.is_active,
            )
        )

    @_protect_credential_errors
    def create_token(
        self,
        *,
        user_id: UUID,
        assignment_id: UUID,
        name: str,
        digest: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> ApiTokenRecord:
        """Store a digest and the selected grant after service validation.

        Copy the selected role, scope, and external group key so subsequent grant
        changes cannot silently change an issued token's authority.

        Args:
            user_id: Identifier of the token owner.
            assignment_id: Active authorization selected for the token.
            name: User-supplied token name.
            digest: SHA-256 digest used to look up the credential.
            created_at: Time when the token was created.
            expires_at: Time after which the token cannot authenticate.

        Returns:
            Newly stored token record.

        Raises:
            CredentialPersistenceError: If the assignment is invalid or storage fails.
        """
        assignment = self.get_active_assignment(user_id, assignment_id)
        if assignment is None:
            raise CredentialPersistenceError
        token = ApiTokenRecord(
            user_id=user_id,
            assignment_id=assignment_id,
            name=name,
            digest=digest,
            created_at=created_at,
            expires_at=expires_at,
            selected_role=assignment.role,
            selected_scope=assignment.scope,
            selected_group_id=None
            if assignment.group is None
            else assignment.group.group_key,
        )
        self.session.add(token)
        self.session.flush([token])
        return token

    @_protect_credential_errors
    def get_active_token(self, digest: str, *, now: datetime) -> ApiTokenRecord | None:
        """Load a live token while its owner and original grant remain active.

        Args:
            digest: SHA-256 digest of the presented bearer credential.
            now: Current time used to enforce expiration.

        Returns:
            Matching usable token, or `None` when it cannot authenticate.

        Raises:
            CredentialPersistenceError: If credential storage fails.
        """
        return self.session.scalar(
            select(ApiTokenRecord)
            .join(ApiTokenRecord.owner)
            .join(ApiTokenRecord.assignment)
            .options(
                joinedload(ApiTokenRecord.owner),
                joinedload(ApiTokenRecord.assignment).joinedload(
                    AuthorizationAssignmentRecord.group
                ),
            )
            .where(
                ApiTokenRecord.digest == digest,
                ApiTokenRecord.revoked_at.is_(None),
                ApiTokenRecord.expires_at > now,
                SabeUserRecord.is_active,
                AuthorizationAssignmentRecord.is_active,
            )
        )

    @_protect_credential_errors
    def record_token_use(self, token_id: UUID, *, used_at: datetime) -> None:
        """Record use without letting older requests move the timestamp backward.

        Args:
            token_id: Identifier of the token that authenticated.
            used_at: Successful authentication time.

        Raises:
            CredentialPersistenceError: If credential storage fails.
        """
        self.session.execute(
            update(ApiTokenRecord)
            .where(ApiTokenRecord.token_id == token_id)
            .values(last_used_at=func.greatest(ApiTokenRecord.last_used_at, used_at))
        )
        self.session.flush()

    def list_tokens(self, user_id: UUID) -> tuple[tuple[ApiTokenRecord, bool], ...]:
        """List an owner's token history without loading token digests.

        Args:
            user_id: Identifier of the token owner.

        Returns:
            Each token record, ordered by creation time and identifier, paired with
            whether its authorization assignment is still active. A record's digest
            is never loaded; reading it raises an error.
        """
        rows = self.session.execute(
            select(ApiTokenRecord, AuthorizationAssignmentRecord.is_active)
            .join(ApiTokenRecord.assignment)
            .where(ApiTokenRecord.user_id == user_id)
            .order_by(ApiTokenRecord.created_at, ApiTokenRecord.token_id)
            .options(defer(ApiTokenRecord.digest, raiseload=True))
        ).all()
        return tuple((record, is_active) for record, is_active in rows)

    @_protect_credential_errors
    def revoke_token(
        self, user_id: UUID, token_id: UUID, *, revoked_at: datetime
    ) -> bool:
        """Revoke an owned token, preserving the time of any earlier revocation.

        Args:
            user_id: Identifier of the expected token owner.
            token_id: Identifier of the token to revoke.
            revoked_at: Revocation time to store for an active token.

        Returns:
            Whether the owner has a token with this ID, including an already revoked one.

        Raises:
            CredentialPersistenceError: If credential storage fails.
        """
        found = self.session.scalar(
            update(ApiTokenRecord)
            .where(
                ApiTokenRecord.user_id == user_id, ApiTokenRecord.token_id == token_id
            )
            .values(revoked_at=func.coalesce(ApiTokenRecord.revoked_at, revoked_at))
            .returning(ApiTokenRecord.token_id)
        )
        self.session.flush()
        return found is not None

    @_protect_credential_errors
    def create_browser_session(
        self,
        *,
        user_id: UUID,
        digest: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> BrowserSessionRecord:
        """Store a browser session after the service validates its lifetime.

        Args:
            user_id: Identifier of the session owner.
            digest: SHA-256 digest used to look up the credential.
            created_at: Time when the session was created.
            expires_at: Time after which the session cannot authenticate.

        Returns:
            Newly stored browser-session record.

        Raises:
            CredentialPersistenceError: If credential storage fails.
        """
        record = BrowserSessionRecord(
            user_id=user_id, digest=digest, created_at=created_at, expires_at=expires_at
        )
        self.session.add(record)
        self.session.flush([record])
        return record

    @_protect_credential_errors
    def get_active_browser_session(
        self, digest: str, *, now: datetime
    ) -> BrowserSessionRecord | None:
        """Find a usable browser session belonging to an active user.

        Args:
            digest: SHA-256 digest of the presented session credential.
            now: Current time used to enforce expiration.

        Returns:
            Matching session, or `None` when it cannot authenticate.

        Raises:
            CredentialPersistenceError: If credential storage fails.
        """
        return self.session.scalar(
            select(BrowserSessionRecord)
            .join(BrowserSessionRecord.owner)
            .options(joinedload(BrowserSessionRecord.owner))
            .where(
                BrowserSessionRecord.digest == digest,
                BrowserSessionRecord.revoked_at.is_(None),
                BrowserSessionRecord.expires_at > now,
                SabeUserRecord.is_active,
            )
        )

    @_protect_credential_errors
    def revoke_browser_session(self, session_id: UUID, *, revoked_at: datetime) -> None:
        """End a browser session, keeping the time of any earlier revocation.

        Args:
            session_id: Identifier of the session to revoke.
            revoked_at: Revocation time to store when the session is still active.

        Raises:
            CredentialPersistenceError: If credential storage fails.
        """
        self.session.execute(
            update(BrowserSessionRecord)
            .where(
                BrowserSessionRecord.session_id == session_id,
                BrowserSessionRecord.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        self.session.flush()
