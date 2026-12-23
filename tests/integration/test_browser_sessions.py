"""Exercise GitHub sign-in, session routes, and session reads against PostgreSQL."""

import hashlib
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, quote, urlsplit
from uuid import UUID, uuid4

import httpx2
import pytest
from browser_sign_in import sign_in
from fastapi import status
from fastapi.testclient import TestClient
from request_contexts import real_authentication
from seeding import create_job
from source_provenance import github_provenance
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from standard_annotation_backend.domain.jobs import JobType
from standard_annotation_backend.persistence.models import BrowserSessionRecord
from standard_annotation_backend.persistence.repositories.auth import (
    SyncAuthorization,
    SyncUser,
)
from standard_annotation_backend.persistence.unit_of_work import UnitOfWorkFactory
from standard_annotation_backend.services import browser_session_service

PATH = "/reports/annotation-qc"
BEARER = "sabe_token_" + "c" * 43
MGI_READ = SyncAuthorization("read", "group", "MGI")
GLOBAL_READ = SyncAuthorization("read", "global", None)
OTHER = SyncUser("other", "Other", (SyncAuthorization("admin", "global", None),))


def _refresh(
    unit_of_work_factory: UnitOfWorkFactory, revision: str, *users: SyncUser
) -> None:
    """Replace every user and grant with `users`, as an authorization refresh does.

    Args:
        unit_of_work_factory: Callable that opens the refresh transaction.
        revision: One character that identifies the source document.
        users: The complete set of users and grants after the refresh.
    """
    with unit_of_work_factory() as uow:
        uow.auth.replace_authorizations(
            users=users,
            provenance=github_provenance(revision * 40, "test/repo"),
            summary={},
        )
        uow.commit()


@pytest.fixture
def curator(unit_of_work_factory: UnitOfWorkFactory) -> dict[str, UUID]:
    """Seed `curator` with MGI and global read grants, and `other` with an admin grant.

    Returns:
        The curator's `user_id`, and the grant IDs `mgi_grant`, `global_grant`, and
        `other_grant`.
    """
    _refresh(
        unit_of_work_factory,
        "a",
        SyncUser("curator", "Curator", (MGI_READ, GLOBAL_READ)),
        OTHER,
    )
    with unit_of_work_factory() as uow:
        user = uow.auth.get_user_by_github_login("curator")
        other = uow.auth.get_user_by_github_login("other")
        assert user is not None and other is not None
        grants = uow.auth.list_active_assignments(user.user_id)
        result = {
            "user_id": user.user_id,
            "mgi_grant": next(g.assignment_id for g in grants if g.group is not None),
            "global_grant": next(g.assignment_id for g in grants if g.group is None),
            "other_grant": uow.auth.list_active_assignments(other.user_id)[
                0
            ].assignment_id,
        }
        return result


@pytest.fixture
def reports(unit_of_work_factory: UnitOfWorkFactory) -> dict[str, UUID]:
    """Create an all-groups QC report and one report each for MGI and RGD.

    Returns:
        The report IDs `all_groups`, `mgi`, and `rgd`.
    """
    scopes: dict[str, dict[str, object]] = {
        "all_groups": {},
        "mgi": {"group_key": "MGI"},
        "rgd": {"group_key": "RGD"},
    }
    return {
        name: create_job(
            unit_of_work_factory,
            job_type=JobType.ANNOTATION_QC_REPORT,
            parameters=parameters,
        ).job_id
        for name, parameters in scopes.items()
    }


@pytest.fixture
def github_account(
    github_http_responses: list[httpx2.Response | Exception],
) -> Callable[[int], None]:
    """Return a function that makes the next sign-in come from one GitHub account.

    The login stays `Curator`. Only the numeric account ID changes.
    """
    token, profile = list(github_http_responses)
    assert isinstance(profile, httpx2.Response)

    def use(account_id: int) -> None:
        github_http_responses[:] = [
            token,
            httpx2.Response(200, json=profile.json() | {"id": account_id}),
        ]

    return use


@pytest.fixture
def session_client(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
) -> Iterator[TestClient]:
    """Sign `curator` in and send requests with only real credentials.

    Yields:
        A client that holds the curator's session cookie and has no test identity.
    """
    with real_authentication():
        sign_in(integration_api_client)
        yield integration_api_client


@pytest.fixture
def bearer(unit_of_work_factory: UnitOfWorkFactory, curator: dict[str, UUID]) -> str:
    """Create an API token bound to the curator's MGI grant.

    Returns:
        The token's raw value.
    """
    with unit_of_work_factory() as uow:
        uow.auth.create_token(
            user_id=curator["user_id"],
            assignment_id=curator["mgi_grant"],
            name="Notebook",
            digest=hashlib.sha256(BEARER.encode()).hexdigest(),
            created_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        uow.commit()
    return BEARER


def ids(response: httpx2.Response) -> set[str]:
    """Return the report IDs listed in a QC report page."""
    assert response.status_code == status.HTTP_200_OK, response.text
    return {item["report_id"] for item in response.json()["items"]}


def test_sign_in_sets_a_24_hour_session_cookie_and_returns_to_the_requested_page(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
) -> None:
    """The callback sets a 24-hour session cookie and returns to a path on SABE.

    Every cookie the callback sets is hidden from scripts. A page gets the CSRF value
    from `GET /auth/session` instead.
    """
    response = sign_in(integration_api_client, "/qc-reports")

    assert response.status_code == status.HTTP_303_SEE_OTHER
    assert response.headers["location"] == "/qc-reports"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    cookies = response.headers.get_list("set-cookie")
    assert all("HttpOnly" in cookie for cookie in cookies)
    session_cookie = next(c for c in cookies if c.startswith("sabe_session="))
    for attribute in ("SameSite=strict", "Path=/", "Max-Age=86400"):
        assert attribute in session_cookie
    assert "Domain" not in session_cookie and "Secure" not in session_cookie
    assert "sabe_oauth_state" not in integration_api_client.cookies
    assert "sabe_oauth_next" not in integration_api_client.cookies
    assert integration_api_client.cookies["sabe_session"].startswith("sabe_session_")


@pytest.mark.parametrize(
    ("next_path", "location"),
    [
        (
            "/qc-reports?status=succeeded&group=MGI",
            "/qc-reports?status=succeeded&group=MGI",
        ),
        ("/qc-reports?group=\N{SNOWMAN}", "/qc-reports?group=%E2%98%83"),
    ],
)
def test_sign_in_returns_to_any_plain_path_on_sabe(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
    next_path: str,
    location: str,
) -> None:
    """Queries and non-ASCII characters survive the round trip through GitHub."""
    response = sign_in(integration_api_client, next_path)

    assert response.status_code == status.HTTP_303_SEE_OTHER
    assert response.headers["location"] == location


@pytest.mark.parametrize(
    "next_path", ["//example.org", "https://example.org", "/\\example.org", "/a\r\nb"]
)
def test_sign_in_ignores_destinations_outside_sabe(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
    next_path: str,
) -> None:
    """Sign-in never redirects off SABE."""
    response = sign_in(integration_api_client, next_path)

    assert response.status_code == status.HTTP_303_SEE_OTHER
    assert response.headers["location"] == "/token-management"


def test_sign_in_ignores_a_planted_destination_cookie(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
) -> None:
    """The callback checks the remembered destination again before redirecting.

    A destination cookie planted between login and callback, for example by a
    sibling subdomain, cannot send the signed-in browser off SABE.
    """
    login = integration_api_client.get(
        "/auth/github/login", params={"next": "/qc-reports"}, follow_redirects=False
    )
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    integration_api_client.cookies.delete("sabe_oauth_next")
    integration_api_client.cookies.set(
        "sabe_oauth_next", quote("//example.org", safe="")
    )

    response = integration_api_client.get(
        "/auth/github/callback",
        params={"code": "test-oauth-code", "state": state},
        follow_redirects=False,
    )

    assert response.status_code == status.HTTP_303_SEE_OTHER
    assert response.headers["location"] == "/token-management"


def test_a_different_github_account_for_a_recorded_login_is_refused_and_logged(
    integration_api_client: TestClient,
    github_account: Callable[[int], None],
    curator: dict[str, UUID],
    session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A login's first account is recorded, and another account is refused with 403.

    The refusal creates no session and is logged with the login and both account
    IDs. The recorded account can still sign in afterwards.
    """
    # Alembic's logging setup disables loggers that already exist.
    monkeypatch.setattr(browser_session_service.logger, "disabled", False)
    github_account(123)
    assert sign_in(integration_api_client).status_code == status.HTTP_303_SEE_OTHER
    integration_api_client.cookies.clear()

    github_account(456)
    with caplog.at_level(logging.WARNING, logger=browser_session_service.__name__):
        refused = sign_in(integration_api_client)

    assert refused.status_code == status.HTTP_403_FORBIDDEN
    assert refused.json()["error"]["code"] == "github_identity_changed"
    assert "sabe_session" not in integration_api_client.cookies
    with session_factory() as session:
        assert len(session.scalars(select(BrowserSessionRecord)).all()) == 1
    assert "login=curator" in caplog.text
    assert "recorded_github_user_id=123" in caplog.text
    assert "presented_github_user_id=456" in caplog.text

    github_account(123)
    assert sign_in(integration_api_client).status_code == status.HTTP_303_SEE_OTHER


def test_the_session_route_describes_the_user_grants_and_csrf_value(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
) -> None:
    """A signed-in browser learns who it is, what it may choose, and its CSRF value."""
    sign_in(integration_api_client)

    response = integration_api_client.get("/auth/session")

    assert response.status_code == status.HTTP_200_OK
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["user"] == {
        "user_id": str(curator["user_id"]),
        "github_login": "curator",
        "display_name": "Curator",
    }
    assert {
        (g["grant_id"], g["role"], g["scope"], g["group_id"]) for g in body["grants"]
    } == {
        (str(curator["mgi_grant"]), "read", "group", "MGI"),
        (str(curator["global_grant"]), "read", "global", None),
    }
    assert body["csrf_token"].startswith("sabe_csrf_")
    expires = datetime.fromisoformat(body["expires_at"])
    assert expires - datetime.fromisoformat(body["signed_in_at"]) == timedelta(hours=24)


@pytest.mark.parametrize(
    "state", ["missing", "unknown", "expired", "revoked", "inactive"]
)
def test_the_session_route_requires_a_current_session(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
    session_factory: sessionmaker[Session],
    state: str,
) -> None:
    """Absent, unknown, expired, revoked, and deactivated sessions are refused."""
    sign_in(integration_api_client)
    if state == "missing":
        integration_api_client.cookies.clear()
    elif state == "unknown":
        integration_api_client.cookies.clear()
        integration_api_client.cookies.set("sabe_session", "sabe_session_unknown")
    else:
        with session_factory() as session:
            record = session.scalars(select(BrowserSessionRecord)).one()
            if state == "expired":
                record.created_at = datetime.now(UTC) - timedelta(hours=25)
                record.expires_at = datetime.now(UTC) - timedelta(minutes=1)
            elif state == "revoked":
                record.revoked_at = datetime.now(UTC)
            else:
                record.owner.is_active = False
            session.commit()

    response = integration_api_client.get("/auth/session")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json()["error"] == {
        "code": "session_required",
        "message": "A current browser session is required",
    }


def test_sign_out_requires_the_csrf_value_and_ends_the_session(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
) -> None:
    """Sign-out refuses a wrong CSRF value; afterwards the old cookie is useless."""
    sign_in(integration_api_client)
    raw = integration_api_client.cookies["sabe_session"]
    csrf = integration_api_client.get("/auth/session").json()["csrf_token"]

    refused = integration_api_client.delete(
        "/auth/session", headers={"X-CSRF-Token": "sabe_csrf_wrong"}
    )
    assert refused.status_code == status.HTTP_403_FORBIDDEN
    assert refused.json()["error"] == {
        "code": "invalid_csrf_token",
        "message": "Browser request could not be verified",
    }

    ended = integration_api_client.delete(
        "/auth/session", headers={"X-CSRF-Token": csrf}
    )
    assert ended.status_code == status.HTTP_204_NO_CONTENT
    assert "sabe_session" not in integration_api_client.cookies
    integration_api_client.cookies.set("sabe_session", raw)
    assert (
        integration_api_client.get("/auth/session").status_code
        == status.HTTP_401_UNAUTHORIZED
    )


def test_sign_out_without_a_session_cookie_succeeds(
    integration_api_client: TestClient,
) -> None:
    """A browser whose session cookie is already gone can still sign out."""
    response = integration_api_client.delete("/auth/session")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert "sabe_session" not in integration_api_client.cookies


@pytest.mark.parametrize("state", ["expired", "revoked"])
def test_sign_out_of_an_ended_session_clears_its_cookie(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
    session_factory: sessionmaker[Session],
    state: str,
) -> None:
    """A request that still carries the cookie of an ended session needs the CSRF
    value. Once it has it, signing out succeeds and clears the cookie.
    """
    sign_in(integration_api_client)
    csrf = integration_api_client.get("/auth/session").json()["csrf_token"]
    with session_factory() as session:
        record = session.scalars(select(BrowserSessionRecord)).one()
        if state == "expired":
            record.created_at = datetime.now(UTC) - timedelta(hours=25)
            record.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        else:
            record.revoked_at = datetime.now(UTC)
        session.commit()

    refused = integration_api_client.delete(
        "/auth/session", headers={"X-CSRF-Token": "sabe_csrf_wrong"}
    )
    assert refused.status_code == status.HTTP_403_FORBIDDEN
    assert refused.json()["error"]["code"] == "invalid_csrf_token"
    assert "sabe_session" in integration_api_client.cookies

    ended = integration_api_client.delete(
        "/auth/session", headers={"X-CSRF-Token": csrf}
    )
    assert ended.status_code == status.HTTP_204_NO_CONTENT
    assert "sabe_session" not in integration_api_client.cookies


def test_sign_out_refuses_a_csrf_header_that_is_not_ascii(
    integration_api_client: TestClient,
    github_http_responses: list[httpx2.Response | Exception],
    curator: dict[str, UUID],
) -> None:
    """A non-ASCII CSRF header is refused as unverified, and the session stays."""
    sign_in(integration_api_client)

    response = integration_api_client.delete(
        "/auth/session", headers={b"X-CSRF-Token": "é".encode("latin-1")}
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["error"] == {
        "code": "invalid_csrf_token",
        "message": "Browser request could not be verified",
    }
    assert integration_api_client.get("/auth/session").status_code == status.HTTP_200_OK


def test_a_session_reads_reports_within_the_chosen_grant(
    session_client: TestClient,
    curator: dict[str, UUID],
    reports: dict[str, UUID],
) -> None:
    """The grant header decides the scope, exactly as a token bound to it would."""
    group = session_client.get(PATH, headers={"SABE-Grant": str(curator["mgi_grant"])})
    everything = session_client.get(
        PATH, headers={"SABE-Grant": str(curator["global_grant"])}
    )

    assert ids(group) == {str(reports["all_groups"]), str(reports["mgi"])}
    assert ids(everything) == {str(v) for v in reports.values()}


def test_a_user_with_one_grant_reads_without_choosing(
    session_client: TestClient,
    unit_of_work_factory: UnitOfWorkFactory,
    reports: dict[str, UUID],
) -> None:
    """A user left with one grant by a refresh reads with it without choosing."""
    _refresh(
        unit_of_work_factory, "b", SyncUser("curator", "Curator", (MGI_READ,)), OTHER
    )

    response = session_client.get(PATH)

    assert ids(response) == {str(reports["all_groups"]), str(reports["mgi"])}


def test_a_user_with_several_grants_must_choose(
    session_client: TestClient, reports: dict[str, UUID]
) -> None:
    """Without the grant header, a user with two grants is asked to choose one."""
    response = session_client.get(PATH)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["error"]["code"] == "grant_required"


@pytest.mark.parametrize(
    "requested", ["other", "unknown", "malformed", "empty", "repeated"]
)
def test_grants_the_user_does_not_hold_are_not_available(
    session_client: TestClient, curator: dict[str, UUID], requested: str
) -> None:
    """Grants the user does not hold are all refused alike.

    These are another user's grant, an unknown or malformed ID, an empty header, and a
    repeated header.
    """
    headers = {
        "other": [("SABE-Grant", str(curator["other_grant"]))],
        "unknown": [("SABE-Grant", str(uuid4()))],
        "malformed": [("SABE-Grant", "MGI")],
        "empty": [("SABE-Grant", "")],
        "repeated": [("SABE-Grant", str(curator["mgi_grant"]))] * 2,
    }[requested]

    response = session_client.get(PATH, headers=headers)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["error"]["code"] == "grant_not_available"


def test_a_grant_removed_by_a_refresh_stops_working(
    session_client: TestClient,
    unit_of_work_factory: UnitOfWorkFactory,
    curator: dict[str, UUID],
    reports: dict[str, UUID],
) -> None:
    """A grant that a refresh removes is refused with `grant_not_available`."""
    headers = {"SABE-Grant": str(curator["mgi_grant"])}
    assert session_client.get(PATH, headers=headers).status_code == status.HTTP_200_OK
    _refresh(
        unit_of_work_factory, "b", SyncUser("curator", "Curator", (GLOBAL_READ,)), OTHER
    )

    response = session_client.get(PATH, headers=headers)

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["error"]["code"] == "grant_not_available"


def test_removing_the_user_ends_their_session(
    session_client: TestClient,
    unit_of_work_factory: UnitOfWorkFactory,
    curator: dict[str, UUID],
    reports: dict[str, UUID],
) -> None:
    """A refresh that removes the user ends their session for good.

    Afterwards `/auth/session` and reads return 401. Adding the user back in a later
    refresh does not restore the session.
    """
    headers = {"SABE-Grant": str(curator["global_grant"])}
    assert session_client.get(PATH, headers=headers).status_code == status.HTTP_200_OK

    for revision, users in (
        ("b", (OTHER,)),
        ("c", (SyncUser("curator", "Curator", (MGI_READ, GLOBAL_READ)), OTHER)),
    ):
        _refresh(unit_of_work_factory, revision, *users)

        described = session_client.get("/auth/session")
        read = session_client.get(PATH, headers=headers)

        assert described.status_code == status.HTTP_401_UNAUTHORIZED
        assert described.json()["error"]["code"] == "session_required"
        assert read.status_code == status.HTTP_401_UNAUTHORIZED
        assert read.json()["error"]["code"] == "authentication_required"


def test_writes_refuse_a_session_without_a_bearer_token(
    session_client: TestClient,
) -> None:
    """A browser session alone cannot change data."""
    response = session_client.post("/annotations", json={})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json()["error"]["code"] == "authentication_required"


def test_a_bearer_token_takes_precedence_over_the_session(
    session_client: TestClient,
    curator: dict[str, UUID],
    reports: dict[str, UUID],
    bearer: str,
) -> None:
    """With both, the token's MGI grant applies and the grant header is ignored."""
    response = session_client.get(
        PATH,
        headers={
            "Authorization": f"Bearer {bearer}",
            "SABE-Grant": str(curator["global_grant"]),
        },
    )

    assert ids(response) == {str(reports["all_groups"]), str(reports["mgi"])}


@pytest.mark.parametrize(
    "authorization", ["Bearer sabe_token_" + "b" * 43, "Basic YTpi"]
)
def test_a_failing_authorization_header_never_falls_back_to_the_session(
    session_client: TestClient, authorization: str
) -> None:
    """A rejected `Authorization` header is refused even with a valid session."""
    response = session_client.get(PATH, headers={"Authorization": authorization})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json()["error"]["code"] == "authentication_required"


@pytest.mark.parametrize("value", ["token", "sabe_session_tampered", ""])
def test_cookies_that_are_not_current_sessions_do_not_authenticate_reads(
    session_client: TestClient, bearer: str, value: str
) -> None:
    """An API token, a tampered value, or an empty value in the cookie is refused."""
    session_client.cookies.clear()
    session_client.cookies.set("sabe_session", bearer if value == "token" else value)

    response = session_client.get(PATH)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json()["error"]["code"] == "authentication_required"
