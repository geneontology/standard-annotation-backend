"""Sign browsers in with GitHub, authenticate their reads, and sign them out."""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from standard_annotation_backend.auth.github_oauth import GitHubOAuthClient
from standard_annotation_backend.auth.secrets import (
    BROWSER_SESSION_PREFIX,
    digest_secret,
    generate_secret,
    secret_matches,
)
from standard_annotation_backend.domain.auth import (
    AuthenticationRequiredError,
    AuthorizationContext,
    AuthorizationRole,
    AuthorizationScope,
)
from standard_annotation_backend.domain.sessions import (
    BROWSER_SESSION_TTL,
    Grant,
    SessionRequiredError,
    select_grant,
)
from standard_annotation_backend.domain.tokens import (
    GitHubIdentityChangedError,
    OAuthCallbackError,
    OAuthIdentityNotAllowedError,
    OAuthStateError,
)
from standard_annotation_backend.persistence.models import BrowserSessionRecord
from standard_annotation_backend.persistence.unit_of_work import (
    SqlAlchemyUnitOfWork,
    UnitOfWorkFactory,
    credential_unit_of_work,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """Return a new session secret only to the code that sets the cookie.

    Attributes:
        raw_secret: Session secret to place in the session cookie. It is never
            stored.
        expires_at: Time after which the session cannot be used.
    """

    raw_secret: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class SessionUser:
    """Identify the user who owns a browser session.

    Attributes:
        user_id: Stable identifier of the SABE user.
        github_login: The user's GitHub login.
        display_name: The user's name, when the authorization source gives one.
    """

    user_id: UUID
    github_login: str
    display_name: str | None


@dataclass(frozen=True, slots=True)
class SessionDescription:
    """Describe a current browser session for the browser that holds it.

    Attributes:
        user: The session's owner.
        signed_in_at: Time of the GitHub sign-in that created the session.
        expires_at: Time after which the session cannot be used.
        grants: The owner's current active grants.
    """

    user: SessionUser
    signed_in_at: datetime
    expires_at: datetime
    grants: tuple[Grant, ...]


def utc_now() -> datetime:
    """Return the current UTC time used for session and credential lifetime checks."""
    return datetime.now(UTC)


def find_current_session(
    uow: SqlAlchemyUnitOfWork, raw_session: str | None, now: datetime
) -> BrowserSessionRecord | None:
    """Find the current session for an untrusted cookie value.

    Every check of a session cookie goes through this lookup, including token
    management's. That way, one place decides which values can identify a session.

    Args:
        uow: Active unit of work used for the lookup.
        raw_session: Session cookie value, when supplied.
        now: Current time used to enforce expiration.

    Returns:
        The unexpired, unrevoked session of an active user, or `None` when the
        value identifies no such session.
    """
    if not raw_session or not raw_session.startswith(BROWSER_SESSION_PREFIX):
        return None
    return uow.auth.get_active_browser_session(digest_secret(raw_session), now=now)


def _current_session(
    uow: SqlAlchemyUnitOfWork, raw_session: str | None, now: datetime
) -> BrowserSessionRecord:
    """Find the current session for an untrusted cookie value, or refuse it.

    Args:
        uow: Active unit of work used for the lookup.
        raw_session: Session cookie value, when supplied.
        now: Current time used to enforce expiration.

    Returns:
        The unexpired, unrevoked session of an active user.

    Raises:
        SessionRequiredError: If the value identifies no such session.
    """
    session = find_current_session(uow, raw_session, now)
    if session is None:
        raise SessionRequiredError
    return session


def _grants(uow: SqlAlchemyUnitOfWork, user_id: UUID) -> tuple[Grant, ...]:
    """Return a user's current active grants.

    Args:
        uow: Active unit of work used for the lookup.
        user_id: Identifier of the user whose grants are returned.

    Returns:
        The grants, with each group grant's group key as its `group_id`.
    """
    return tuple(
        Grant(
            grant_id=assignment.assignment_id,
            role=AuthorizationRole(assignment.role),
            scope=AuthorizationScope(assignment.scope),
            group_id=None if assignment.group is None else assignment.group.group_key,
        )
        for assignment in uow.auth.list_active_assignments(user_id)
    )


class BrowserSessionService:
    """Create, use, describe, and end the browser sessions that GitHub sign-in issues.

    Every operation runs in a credential transaction, so a database failure never
    discloses credential values.
    """

    def __init__(self, unit_of_work_factory: UnitOfWorkFactory) -> None:
        self._unit_of_work_factory = unit_of_work_factory

    def sign_in(
        self,
        *,
        github: GitHubOAuthClient,
        code: str | None,
        state: str | None,
        expected_state: str | None,
        denied: bool = False,
    ) -> IssuedSession:
        """Verify a GitHub sign-in and issue a 24-hour browser session.

        Neither GitHub credentials nor the raw session secret are stored. The
        state is compared through fixed-length digests in constant time before
        any code is exchanged or any user is looked up. The current GitHub login
        must belong to an active synchronized user.

        The first sign-in with a login records the GitHub account's numeric ID. A
        later sign-in from a different account is refused and logged as a warning,
        because GitHub may have given the login to someone else. The recorded ID
        commits together with the new session.

        Args:
            github: Client used to exchange the code and read the GitHub profile.
            code: Authorization code returned by GitHub, when supplied.
            state: State value returned by GitHub, when supplied.
            expected_state: State value stored in the initiating browser's cookie.
            denied: Whether GitHub returned an OAuth error instead of a code.

        Returns:
            The new session secret and its expiration time.

        Raises:
            OAuthStateError: If the callback is not bound to the initiating browser.
            OAuthCallbackError: If GitHub denied or omitted the authorization code.
            OAuthIdentityNotAllowedError: If the GitHub user is not active in SABE.
            GitHubIdentityChangedError: If a different GitHub account first signed
                in with this login.
            OAuthUpstreamError: If GitHub cannot verify the user.
            CredentialPersistenceError: If credential storage fails.
        """
        if (
            not state
            or not expected_state
            or not secret_matches(state, digest_secret(expected_state))
        ):
            raise OAuthStateError
        if denied or not code:
            raise OAuthCallbackError
        identity = github.get_user(github.exchange_code(code))
        now = utc_now()
        with credential_unit_of_work(self._unit_of_work_factory) as uow:
            owner = uow.auth.get_user_by_github_login(identity.github_login)
            if owner is None:
                raise OAuthIdentityNotAllowedError
            recorded = uow.auth.record_github_user_id(
                owner.user_id, identity.github_user_id
            )
            if recorded is None:
                raise OAuthIdentityNotAllowedError
            if recorded != identity.github_user_id:
                logger.warning(
                    "GitHub sign-in refused for an account other than the one "
                    "recorded: login=%s recorded_github_user_id=%s "
                    "presented_github_user_id=%s. To let the new account in, remove "
                    "the login from users.yaml, refresh, add it back, and refresh "
                    "again.",
                    identity.github_login,
                    recorded,
                    identity.github_user_id,
                )
                raise GitHubIdentityChangedError
            raw, digest = generate_secret(BROWSER_SESSION_PREFIX)
            expires_at = now + BROWSER_SESSION_TTL
            uow.auth.create_browser_session(
                user_id=owner.user_id,
                digest=digest,
                created_at=now,
                expires_at=expires_at,
            )
            result = IssuedSession(raw, expires_at)
            uow.commit()
            return result

    def describe(self, raw_session: str | None) -> SessionDescription:
        """Describe the current session, its owner, and the owner's grants.

        Args:
            raw_session: Untrusted session cookie value.

        Returns:
            The session's owner, sign-in and expiration times, and current grants.

        Raises:
            SessionRequiredError: If the value identifies no current session.
            CredentialPersistenceError: If credential storage fails.
        """
        with credential_unit_of_work(self._unit_of_work_factory) as uow:
            session = _current_session(uow, raw_session, utc_now())
            owner = session.owner
            return SessionDescription(
                user=SessionUser(
                    user_id=owner.user_id,
                    github_login=owner.github_login,
                    display_name=owner.display_name,
                ),
                signed_in_at=session.created_at,
                expires_at=session.expires_at,
                grants=_grants(uow, owner.user_id),
            )

    def authenticate(
        self, raw_session: str, requested_grant: str | None
    ) -> AuthorizationContext:
        """Authenticate a read request by its browser session and chosen grant.

        The grant comes from the `SABE-Grant` header. A user who holds exactly one
        grant may leave it out. The grant is checked against the user's grants at
        the time of the request, so a grant removed by a refresh stops working at
        once. Unlike bearer authentication, it records no last use and commits
        nothing.

        Args:
            raw_session: Untrusted session cookie value.
            requested_grant: Untrusted `SABE-Grant` header value, or `None` when
                the header is absent.

        Returns:
            The session's user and the chosen grant's role, scope, and group.

        Raises:
            AuthenticationRequiredError: If the value identifies no current session.
            GrantRequiredError: If no grant was requested and the user does not
                hold exactly one.
            GrantNotAvailableError: If the requested grant is not one the user
                holds.
            CredentialPersistenceError: If credential storage fails.
        """
        with credential_unit_of_work(self._unit_of_work_factory) as uow:
            session = find_current_session(uow, raw_session, utc_now())
            if session is None:
                raise AuthenticationRequiredError
            grant = select_grant(requested_grant, _grants(uow, session.user_id))
            return AuthorizationContext(
                actor_id=str(session.user_id),
                role=grant.role,
                scope=grant.scope,
                group_id=grant.group_id,
            )

    def sign_out(self, raw_session: str | None) -> None:
        """Revoke the current session so its secret can no longer be used.

        Signing out is idempotent. A value that identifies no current session,
        such as one that expired or was already revoked, is left as it is. The
        caller can then clear the browser's cookie either way.

        Args:
            raw_session: Untrusted session cookie value.

        Raises:
            CredentialPersistenceError: If credential storage fails.
        """
        now = utc_now()
        with credential_unit_of_work(self._unit_of_work_factory) as uow:
            session = find_current_session(uow, raw_session, now)
            if session is None:
                return
            uow.auth.revoke_browser_session(session.session_id, revoked_at=now)
            uow.commit()
