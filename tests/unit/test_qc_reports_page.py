"""Verify how the QC report pages and their modules are served."""

import re
from urllib.parse import urljoin

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from page_markup import script_sources

# The list, a report, and a report's findings. A malformed report ID still gets its
# page, which then shows the API's error message.
PAGES = [
    "/qc-reports",
    "/qc-reports/1b2a2c7e-0000-0000-0000-000000000000",
    "/qc-reports/not-a-uuid",
    "/qc-reports/not-a-uuid/findings",
]

# A static `import ... from "./x.mjs"` or `"../x.mjs"` in one of SABE's modules.
_RELATIVE_IMPORT = re.compile(r"""\bfrom\s+["'](\.{1,2}/[^"']+)["']""")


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
    whose import fails stops the whole page.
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
        pending.extend(
            urljoin(src, target) for target in _RELATIVE_IMPORT.findall(response.text)
        )
