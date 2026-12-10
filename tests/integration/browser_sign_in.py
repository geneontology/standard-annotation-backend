"""Sign a test client in through SABE's real GitHub sign-in routes."""

from urllib.parse import parse_qs, urlsplit

import httpx2
from fastapi import status
from fastapi.testclient import TestClient


def sign_in(client: TestClient, next_path: str | None = None) -> httpx2.Response:
    """Complete GitHub sign-in for a test client and return the callback response.

    The calling test must use the `github_http_responses` fixture, which answers
    the requests SABE makes to GitHub. On success the client's cookie jar holds the
    new session cookie.

    Args:
        client: Client that starts sign-in and receives the cookies.
        next_path: Value sent as the `next` query parameter, or `None` to send none.

    Returns:
        The callback response. Its redirect is not followed.
    """
    params = {} if next_path is None else {"next": next_path}
    login = client.get("/auth/github/login", params=params, follow_redirects=False)
    assert login.status_code == status.HTTP_302_FOUND
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    return client.get(
        "/auth/github/callback",
        params={"code": "test-oauth-code", "state": state},
        follow_redirects=False,
    )
