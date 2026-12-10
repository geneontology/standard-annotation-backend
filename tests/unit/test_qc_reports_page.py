"""Verify how the QC reports page and its modules are served."""

from fastapi import status
from fastapi.testclient import TestClient
from page_markup import script_sources


def test_the_page_is_served_with_protected_headers(client: TestClient) -> None:
    """The page is HTML that browsers may not cache, and it sends no referrer."""
    page = client.get("/qc-reports")
    assert page.status_code == status.HTTP_200_OK
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["x-content-type-options"] == "nosniff"


def test_the_pages_own_module_is_served_as_javascript(client: TestClient) -> None:
    """Each script the page loads from SABE is served with the JavaScript type.

    Browsers run a module script only when it has a JavaScript type.
    """
    page = client.get("/qc-reports")
    own = [src for src, _defer in script_sources(page.text) if src.startswith("/")]
    assert own
    for src in own:
        response = client.get(src)
        assert response.status_code == status.HTTP_200_OK, src
        assert response.headers["content-type"].startswith("text/javascript"), src
