"""Issue and revoke bearer tokens for users who signed in within 15 minutes."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    StringConstraints,
    ValidationError,
)

from standard_annotation_backend.auth.secrets import (
    API_TOKEN_PREFIX,
    generate_secret,
)
from standard_annotation_backend.domain.auth import (
    AuthorizationRole,
    AuthorizationScope,
)
from standard_annotation_backend.domain.tokens import (
    TOKEN_MANAGEMENT_SIGN_IN_MAX_AGE,
    InvalidExpirationError,
    InvalidTokenError,
    ManagementSessionRequiredError,
    TokenContextNotFoundError,
    TokenMetadata,
    TokenNotFoundError,
    resolve_expiration,
)
from standard_annotation_backend.domain.validation import (
    ValidationIssue,
    validation_issues,
)
from standard_annotation_backend.persistence.models import ApiTokenRecord
from standard_annotation_backend.persistence.unit_of_work import (
    SqlAlchemyUnitOfWork,
    UnitOfWorkFactory,
    credential_unit_of_work,
)
from standard_annotation_backend.services.audit_service import AuditService
from standard_annotation_backend.services.browser_session_service import (
    find_current_session,
    utc_now,
)


class TokenCreateInput(BaseModel):
    """Validate an untrusted token name, context, and expiration timestamp."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    assignment_id: UUID
    expires_at: AwareDatetime


@dataclass(frozen=True, slots=True)
class TokenContext:
    """Describe one current authorization that the user may select for a token.

    Attributes:
        assignment_id: Stable identifier for the authorization assignment.
        role: Kind of action the assignment permits.
        scope: Ownership boundary for the assignment.
        group_id: Selected group, or `None` for global scope.
    """

    assignment_id: UUID
    role: AuthorizationRole
    scope: AuthorizationScope
    group_id: str | None


@dataclass(frozen=True, slots=True)
class CreatedToken:
    """Return the raw credential once, alongside safely listable metadata.

    Attributes:
        raw_token: Newly generated bearer credential.
        metadata: Token details that are safe to retrieve later.
    """

    raw_token: str = field(repr=False)
    metadata: TokenMetadata


def _token_metadata(
    record: ApiTokenRecord, *, assignment_is_active: bool
) -> TokenMetadata:
    """Build safe token metadata from a token record, without its digest."""
    return TokenMetadata(
        token_id=record.token_id,
        user_id=record.user_id,
        assignment_id=record.assignment_id,
        name=record.name,
        created_at=record.created_at,
        expires_at=record.expires_at,
        last_used_at=record.last_used_at,
        revoked_at=record.revoked_at,
        role=AuthorizationRole(record.selected_role),
        scope=AuthorizationScope(record.selected_scope),
        group_id=record.selected_group_id,
        assignment_is_active=assignment_is_active,
    )


class TokenService:
    """Keep token ownership, management authentication, and audit commits together."""

    def __init__(self, unit_of_work_factory: UnitOfWorkFactory) -> None:
        self._unit_of_work_factory = unit_of_work_factory

    @staticmethod
    def _user_id(
        uow: SqlAlchemyUnitOfWork,
        raw_session: str | None,
        now: datetime,
    ) -> UUID:
        """Authenticate a recent browser session and return its active user.

        Managing tokens issues and revokes credentials, so it requires a GitHub
        sign-in within `TOKEN_MANAGEMENT_SIGN_IN_MAX_AGE`, even though the session
        itself lasts longer.

        Args:
            uow: Active unit of work used for the credential lookup.
            raw_session: Untrusted cookie value, when supplied.
            now: Current time used to enforce expiration and sign-in age.

        Returns:
            Identifier of the active user who owns the session.

        Raises:
            ManagementSessionRequiredError: If the session cannot authenticate or
                its sign-in is too old.
        """
        session = find_current_session(uow, raw_session, now)
        if (
            session is None
            or session.created_at <= now - TOKEN_MANAGEMENT_SIGN_IN_MAX_AGE
        ):
            raise ManagementSessionRequiredError
        return session.user_id

    def current_contexts(self, raw_session: str | None) -> tuple[TokenContext, ...]:
        """List current assignments belonging to the session's active user.

        Args:
            raw_session: Untrusted browser session cookie value.

        Returns:
            Current authorization choices available for new tokens.

        Raises:
            ManagementSessionRequiredError: If the session cannot authenticate or
                its sign-in is too old.
            CredentialPersistenceError: If credential storage fails.
        """
        with credential_unit_of_work(self._unit_of_work_factory) as uow:
            user_id = self._user_id(uow, raw_session, utc_now())
            return tuple(
                TokenContext(
                    grant.assignment_id,
                    AuthorizationRole(grant.role),
                    AuthorizationScope(grant.scope),
                    None if grant.group is None else grant.group.group_key,
                )
                for grant in uow.auth.list_active_assignments(user_id)
            )

    def create_token(self, raw_session: str | None, payload: object) -> CreatedToken:
        """Create a token and commit its digest with its audit event atomically.

        Args:
            raw_session: Untrusted browser session cookie value.
            payload: Untrusted token name, assignment, and expiration values.

        Returns:
            Raw bearer token and its safe metadata. The raw value cannot be
            retrieved again.

        Raises:
            ManagementSessionRequiredError: If the session cannot authenticate or
                its sign-in is too old.
            InvalidTokenError: If the creation values or expiration are invalid.
            TokenContextNotFoundError: If the selected assignment is not owned and
                active.
            CredentialPersistenceError: If credential or audit storage fails.
        """
        now = utc_now()
        with credential_unit_of_work(self._unit_of_work_factory) as uow:
            user_id = self._user_id(uow, raw_session, now)
            try:
                data = TokenCreateInput.model_validate(payload)
            except ValidationError as error:
                raise InvalidTokenError(
                    validation_issues(error, root=("body",))
                ) from None
            try:
                expires_at = resolve_expiration(data.expires_at, now)
            except InvalidExpirationError:
                issue = ValidationIssue(
                    location=("body", "expires_at"),
                    message="Token expiration is outside the allowed range",
                    type=InvalidTokenError.code,
                )
                raise InvalidTokenError((issue,)) from None
            assignment = uow.auth.get_active_assignment(user_id, data.assignment_id)
            if assignment is None:
                raise TokenContextNotFoundError
            raw, digest = generate_secret(API_TOKEN_PREFIX)
            record = uow.auth.create_token(
                user_id=user_id,
                assignment_id=assignment.assignment_id,
                name=data.name,
                digest=digest,
                created_at=now,
                expires_at=expires_at,
            )
            metadata = _token_metadata(record, assignment_is_active=True)
            AuditService(uow.audit).record_token_created(
                user_id=user_id,
                token_id=record.token_id,
                assignment_id=assignment.assignment_id,
                expires_at=expires_at,
            )
            uow.commit()
            return CreatedToken(raw, metadata)

    def list_tokens(self, raw_session: str | None) -> tuple[TokenMetadata, ...]:
        """List the session owner's token history without loading token digests.

        Args:
            raw_session: Untrusted browser session cookie value.

        Returns:
            Current and historical token metadata ordered by creation time.

        Raises:
            ManagementSessionRequiredError: If the session cannot authenticate or
                its sign-in is too old.
            CredentialPersistenceError: If credential storage fails.
        """
        with credential_unit_of_work(self._unit_of_work_factory) as uow:
            user_id = self._user_id(uow, raw_session, utc_now())
            return tuple(
                _token_metadata(record, assignment_is_active=is_active)
                for record, is_active in uow.auth.list_tokens(user_id)
            )

    def revoke_token(self, raw_session: str | None, token_id: UUID) -> None:
        """Revoke an owned token and commit its audit event in the same transaction.

        Args:
            raw_session: Untrusted browser session cookie value.
            token_id: Identifier of the token to revoke.

        Raises:
            ManagementSessionRequiredError: If the session cannot authenticate or
                its sign-in is too old.
            TokenNotFoundError: If the user does not own a token with the identifier.
            CredentialPersistenceError: If credential or audit storage fails.
        """
        now = utc_now()
        with credential_unit_of_work(self._unit_of_work_factory) as uow:
            user_id = self._user_id(uow, raw_session, now)
            if not uow.auth.revoke_token(user_id, token_id, revoked_at=now):
                raise TokenNotFoundError
            AuditService(uow.audit).record_token_revoked(
                user_id=user_id, token_id=token_id
            )
            uow.commit()
