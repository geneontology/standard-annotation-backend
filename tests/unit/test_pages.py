"""Verify how SABE's pages and the modules and stylesheets they load are served."""

import re
from collections.abc import Mapping
from urllib.parse import urljoin

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from page_markup import script_sources, stylesheet_sources

from standard_annotation_backend.api.pages import DEFAULT_CONTENT_SECURITY_POLICY

# The QC report list, a report, a report's findings, and the API tokens page. A
# malformed report ID still gets its page, which then shows the API's error message.
PAGES = [
    "/qc-reports",
    "/qc-reports/1b2a2c7e-0000-0000-0000-000000000000",
    "/qc-reports/not-a-uuid",
    "/qc-reports/not-a-uuid/findings",
    "/token-management",
]

# A static `import ... from "./x.mjs"` or `"../x.mjs"` in one of SABE's modules.
_RELATIVE_IMPORT = re.compile(r"""\bfrom\s+["'](\.{1,2}/[^"']+)["']""")


def _assert_asset_headers_protect(headers: Mapping[str, str], src: str) -> None:
    """Check that a static asset is uncacheable, sends no referrer, and has the CSP."""
    assert headers["cache-control"] == "no-store", src
    assert headers["referrer-policy"] == "no-referrer", src
    assert headers["x-content-type-options"] == "nosniff", src
    assert headers["content-security-policy"] == DEFAULT_CONTENT_SECURITY_POLICY, src


@pytest.mark.parametrize("path", PAGES)
def test_each_page_is_served_with_protected_headers(
    client: TestClient, path: str
) -> None:
    """Each page is HTML that browsers may not cache, and it sends no referrer."""
    page = client.get(path)
    assert page.status_code == status.HTTP_200_OK
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("path", PAGES)
def test_each_pages_own_modules_are_served_as_javascript(
    client: TestClient, path: str
) -> None:
    """Each module a page loads from SABE, and each module those import, is JavaScript.

    Browsers run a module script only when it has a JavaScript type, and a module
    whose import fails stops the whole page. Each module is also served with the
    protected headers and the default Content Security Policy.
    """
    page = client.get(path)
    pending = [urljoin(path, s) for s, _defer in script_sources(page.text)]
    pending = [src for src in pending if src.startswith("/")]
    assert pending
    seen: set[str] = set()
    while pending:
        src = pending.pop()
        if src in seen:
            continue
        seen.add(src)
        response = client.get(src)
        assert response.status_code == status.HTTP_200_OK, src
        assert response.headers["content-type"].startswith("text/javascript"), src
        _assert_asset_headers_protect(response.headers, src)
        pending.extend(
            urljoin(src, target) for target in _RELATIVE_IMPORT.findall(response.text)
        )


@pytest.mark.parametrize("path", PAGES)
def test_each_pages_own_stylesheets_are_served_as_css(
    client: TestClient, path: str
) -> None:
    """Each stylesheet a page loads from SABE is CSS with the protected asset headers.

    That way the page never shows unstyled, and the stylesheet is not cached.
    """
    page = client.get(path)
    own = [href for href in stylesheet_sources(page.text) if href.startswith("/")]
    assert "/assets/common/base.css" in own
    for href in own:
        response = client.get(href)
        assert response.status_code == status.HTTP_200_OK, href
        assert response.headers["content-type"].startswith("text/css"), href
        _assert_asset_headers_protect(response.headers, href)
