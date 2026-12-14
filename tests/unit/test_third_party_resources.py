"""Verify that pages load third-party code only from pinned, checked sources."""

import json
import re

import pytest
from fastapi.testclient import TestClient
from page_markup import (
    external_resources,
    inline_scripts,
    policy_sources,
    script_sources,
    sha256_source,
)

from standard_annotation_backend.api.third_party import (
    HTM,
    HTM_MODULE,
    PREACT,
    PREACT_HOOKS_MODULE,
    PREACT_MODULE,
    SWAGGER_UI,
    SWAGGER_UI_BUNDLE,
    SWAGGER_UI_STYLESHEET,
    CdnFile,
)

_SRI = re.compile(r"^sha256-[A-Za-z0-9+/]{43}=$")


# Each page written with Preact declares the same modules. The paths include a
# malformed report ID, whose page is served like any other.
_PREACT_PAGES = (
    "/qc-reports",
    "/qc-reports/1b2a2c7e-0000-0000-0000-000000000000",
    "/qc-reports/not-a-uuid",
    "/qc-reports/not-a-uuid/findings",
    "/token-management",
)

DECLARED: dict[str, tuple[tuple[CdnFile, ...], set[str], set[str]]] = {
    "/docs": (
        (SWAGGER_UI_STYLESHEET, SWAGGER_UI_BUNDLE),
        {SWAGGER_UI.source},
        {SWAGGER_UI.source},
    ),
    **{
        path: (
            (PREACT_MODULE, PREACT_HOOKS_MODULE, HTM_MODULE),
            {PREACT.source, HTM.source},
            set(),
        )
        for path in _PREACT_PAGES
    },
}


@pytest.mark.parametrize("path", DECLARED)
def test_outside_code_is_allowed_by_policy_and_checked_by_hash(
    client: TestClient, path: str
) -> None:
    """Each outside file is on an allowed path and carries an integrity hash."""
    page = client.get(path)
    policy = page.headers["content-security-policy"]

    resources = external_resources(page.text)
    assert resources
    for resource in resources:
        allowed = policy_sources(policy, resource.directive)
        assert any(
            source.startswith("https://") and resource.url.startswith(source)
            for source in allowed
        ), resource.url
        assert resource.integrity is not None, resource.url
        assert _SRI.fullmatch(resource.integrity), resource.url
        if resource.is_element:
            assert resource.crossorigin == "anonymous", resource.url
    assert "unsafe-" not in policy
    assert "https://cdn.jsdelivr.net" not in policy.split()
    assert "https://cdn.jsdelivr.net/" not in policy.split()


@pytest.mark.parametrize("path", DECLARED)
def test_each_page_loads_exactly_its_declared_files(
    client: TestClient, path: str
) -> None:
    """A page loads the registry's files for its declaration, with their hashes."""
    files, _scripts, _styles = DECLARED[path]
    page = client.get(path)
    assert {(r.url, r.integrity) for r in external_resources(page.text)} == {
        (f.url, f.integrity) for f in files
    }


@pytest.mark.parametrize("path", DECLARED)
def test_policies_allow_exactly_the_declared_packages_and_inline_scripts(
    client: TestClient, path: str
) -> None:
    """Each policy lists each declared package once and hashes only inline scripts."""
    _files, script_packages, style_packages = DECLARED[path]
    page = client.get(path)
    policy = page.headers["content-security-policy"]
    script_src = policy_sources(policy, "script-src")
    style_src = policy_sources(policy, "style-src")
    assert {s for s in script_src if s.startswith("https://")} == script_packages
    assert len(script_src) == len(set(script_src))
    assert {s for s in style_src if s.startswith("https://")} == style_packages
    assert {s for s in script_src if s.startswith("'sha256-")} == {
        sha256_source(script) for script in inline_scripts(page.text)
    }


@pytest.mark.parametrize("path", _PREACT_PAGES)
def test_each_preact_page_maps_preact_to_one_copy(
    client: TestClient, path: str
) -> None:
    """`preact/hooks` imports bare `preact`, which resolves to the page's own copy."""
    page = client.get(path)
    [import_map] = inline_scripts(page.text)
    assert json.loads(import_map)["imports"] == {
        "preact": PREACT_MODULE.url,
        "preact/hooks": PREACT_HOOKS_MODULE.url,
        "htm": HTM_MODULE.url,
    }


def test_swagger_ui_scripts_run_in_order_after_parsing(client: TestClient) -> None:
    """The bundle runs before SABE's start-up script, both after the page is parsed."""
    page = client.get("/docs")
    assert script_sources(page.text) == [
        (SWAGGER_UI_BUNDLE.url, True),
        ("assets/swagger-ui-init.js", True),
    ]
