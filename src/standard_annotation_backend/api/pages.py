"""Render SABE's browser pages with their third-party files and security policies.

A Content Security Policy tells the browser which sources a page may load scripts,
styles, and other content from. SABE's default policy allows only its own origin.
Each page declares the third-party files it needs. This module writes the markup
that loads them and builds a policy that allows exactly those files.
"""

import base64
import hashlib
import html
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.resources import files
from string import Template

from standard_annotation_backend.api.third_party import (
    HTM_MODULE,
    PREACT_HOOKS_MODULE,
    PREACT_MODULE,
    CdnFile,
)

DEFAULT_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src 'self'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)


@dataclass(frozen=True, slots=True)
class PageAssets:
    """The third-party files that one page loads.

    Attributes:
        stylesheets: Stylesheets, loaded with `<link>` elements.
        scripts: Classic scripts, loaded with deferred `<script src>` elements.
        modules: Module files by import specifier, loaded through an import map.
        extra_sources: Further policy sources to allow, keyed by directive name.
    """

    stylesheets: tuple[CdnFile, ...] = ()
    scripts: tuple[CdnFile, ...] = ()
    modules: Mapping[str, CdnFile] = field(default_factory=dict)
    extra_sources: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


# SABE's own pages are written with Preact and htm, and every one of them loads the same
# pinned packages through its import map.
PREACT_PAGE_ASSETS = PageAssets(
    modules={
        "preact": PREACT_MODULE,
        "preact/hooks": PREACT_HOOKS_MODULE,
        "htm": HTM_MODULE,
    }
)


@dataclass(frozen=True, slots=True)
class RenderedPage:
    """A page's HTML and the Content Security Policy that goes with it.

    Attributes:
        html: The page's HTML.
        policy: The policy to send with the page.
    """

    html: str
    policy: str


def _attribute(value: str) -> str:
    """Escape a value for use inside a double-quoted HTML attribute."""
    return html.escape(value, quote=True)


def render_page(template_name: str, assets: PageAssets) -> RenderedPage:
    """Render a page template and build the policy for its third-party files.

    The template must contain the `$third_party` placeholder. It is replaced with, in
    order, a stylesheet link for each stylesheet, an import map when the page has
    modules, and a deferred script element for each script. A literal dollar sign in
    a template must be written as `$$`. A missing placeholder raises an error.

    The policy is the default policy with each distinct package of the page's scripts
    and modules added to `script-src`, followed by the import map's hash. Each
    distinct stylesheet package is added to `style-src`. The `extra_sources` come
    last.

    Args:
        template_name: File name of the template in the `templates` directory.
        assets: The third-party files the page loads.

    Returns:
        The page's HTML and policy.
    """
    markup: list[str] = [
        f'<link rel="stylesheet" href="{_attribute(f.url)}" '
        f'integrity="{_attribute(f.integrity)}" crossorigin="anonymous">'
        for f in assets.stylesheets
    ]
    import_map: str | None = None
    if assets.modules:
        import_map = json.dumps(
            {
                "imports": {
                    specifier: file.url for specifier, file in assets.modules.items()
                },
                "integrity": {
                    file.url: file.integrity for file in assets.modules.values()
                },
            }
        )
        markup.append(f'<script type="importmap">{import_map}</script>')
    markup.extend(
        f'<script src="{_attribute(f.url)}" '
        f'integrity="{_attribute(f.integrity)}" crossorigin="anonymous" defer></script>'
        for f in assets.scripts
    )

    template = (
        files("standard_annotation_backend")
        .joinpath("templates", template_name)
        .read_text(encoding="utf-8")
    )
    page_html = Template(template).substitute(third_party="\n  ".join(markup))

    sources: dict[str, list[str]] = {}
    for directive in DEFAULT_CONTENT_SECURITY_POLICY.split("; "):
        name, *values = directive.split(" ")
        sources[name] = list(values)
    for file in (*assets.scripts, *assets.modules.values()):
        _add_once(sources["script-src"], file.package.source)
    if import_map is not None:
        digest = hashlib.sha256(import_map.encode()).digest()
        sources["script-src"].append(f"'sha256-{base64.b64encode(digest).decode()}'")
    for file in assets.stylesheets:
        _add_once(sources["style-src"], file.package.source)
    for name, extra in assets.extra_sources.items():
        sources.setdefault(name, []).extend(extra)
    policy = "; ".join(" ".join((name, *values)) for name, values in sources.items())
    return RenderedPage(html=page_html, policy=policy)


def _add_once(values: list[str], value: str) -> None:
    """Append `value` to `values` unless it is already there."""
    if value not in values:
        values.append(value)
