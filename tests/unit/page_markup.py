"""Helpers that read a served page's scripts, stylesheets, outside code, and policy.

SABE generates each page's third-party markup and Content Security Policy from its
registry of outside files. These helpers read the served page with the standard
library's HTML parser instead, independently of that registry. That way, a mistake
in how SABE renders a page is not repeated in the tests that check it.
"""

import base64
import hashlib
import json
from dataclasses import dataclass
from html.parser import HTMLParser


class _InlineScriptParser(HTMLParser):
    """Collect the text of each `<script>` element that has no `src` attribute.

    The parser hands a script's content to `handle_data` without decoding
    character references. The collected text is therefore exactly as written.

    Attributes:
        scripts: Text of each inline script found so far, in document order.
    """

    def __init__(self) -> None:
        super().__init__()
        self.scripts: list[str] = []
        self._text: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Start collecting text when a script element without `src` opens."""
        if tag == "script":
            has_source = any(name == "src" for name, _value in attrs)
            self._text = None if has_source else []

    def handle_data(self, data: str) -> None:
        """Keep text that belongs to the inline script being collected."""
        if self._text is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        """Finish the inline script being collected when its element closes."""
        if tag == "script":
            if self._text is not None:
                self.scripts.append("".join(self._text))
            self._text = None


def inline_scripts(html: str) -> list[str]:
    """Return the exact text of each script element that has no `src` attribute.

    Args:
        html: HTML document text.

    Returns:
        The script texts, in document order.
    """
    parser = _InlineScriptParser()
    parser.feed(html)
    parser.close()
    return parser.scripts


def sha256_source(script: str) -> str:
    """Return the Content Security Policy source expression that allows `script`.

    Args:
        script: Exact script text.

    Returns:
        The quoted `'sha256-<base64>'` source.
    """
    digest = hashlib.sha256(script.encode()).digest()
    return f"'sha256-{base64.b64encode(digest).decode()}'"


@dataclass(frozen=True, slots=True)
class ExternalResource:
    """A file outside SABE that a page loads.

    Attributes:
        url: Absolute URL of the file.
        directive: Policy directive that governs this kind of file.
        integrity: The SRI value the page declares for `url`, or `None`.
        crossorigin: The element's `crossorigin` attribute, or `None`. Import-map
            targets are not elements, so they always have `None`.
        is_element: Whether the page loads the file with a `script` or `link` element.
    """

    url: str
    directive: str
    integrity: str | None
    crossorigin: str | None
    is_element: bool


class _ResourceParser(HTMLParser):
    """Collect script sources, stylesheet links, and import maps."""

    def __init__(self) -> None:
        super().__init__()
        self.elements: list[tuple[str, str, dict[str, str | None]]] = []
        self.import_maps: list[str] = []
        self._import_map: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record script sources and stylesheet links, and start any import map."""
        attributes = dict(attrs)
        if tag == "script" and attributes.get("type") == "importmap":
            self._import_map = []
        elif tag == "script" and attributes.get("src"):
            self.elements.append(("script-src", attributes["src"] or "", attributes))
        elif tag == "link" and attributes.get("rel") == "stylesheet":
            self.elements.append(
                ("style-src", attributes.get("href") or "", attributes)
            )

    def handle_data(self, data: str) -> None:
        """Keep the text of the import map being read."""
        if self._import_map is not None:
            self._import_map.append(data)

    def handle_endtag(self, tag: str) -> None:
        """Finish the import map being read."""
        if tag == "script" and self._import_map is not None:
            self.import_maps.append("".join(self._import_map))
            self._import_map = None


def external_resources(html: str) -> list[ExternalResource]:
    """Return every file outside SABE that the page loads.

    Those are script sources, stylesheet links, and import-map targets whose URL
    starts with `http://` or `https://`.

    Args:
        html: HTML document text.

    Returns:
        The files, with the integrity each one declares.
    """
    parser = _ResourceParser()
    parser.feed(html)
    parser.close()
    integrity: dict[str, str] = {}
    targets: list[str] = []
    for text in parser.import_maps:
        document = json.loads(text)
        integrity.update(document.get("integrity", {}))
        targets.extend(document.get("imports", {}).values())
    found = [
        ExternalResource(
            url=url,
            directive=directive,
            integrity=attributes.get("integrity"),
            crossorigin=attributes.get("crossorigin"),
            is_element=True,
        )
        for directive, url, attributes in parser.elements
        if url.startswith(("http://", "https://"))
    ]
    found.extend(
        ExternalResource(
            url=url,
            directive="script-src",
            integrity=integrity.get(url),
            crossorigin=None,
            is_element=False,
        )
        for url in targets
        if url.startswith(("http://", "https://"))
    )
    return found


def stylesheet_sources(html: str) -> list[str]:
    """Return the `href` of each `<link rel="stylesheet">` element.

    Args:
        html: HTML document text.

    Returns:
        The stylesheet URLs, in document order.
    """
    parser = _ResourceParser()
    parser.feed(html)
    parser.close()
    return [
        url
        for directive, url, _attributes in parser.elements
        if directive == "style-src"
    ]


def policy_sources(policy: str, directive: str) -> list[str]:
    """Return the sources a Content Security Policy lists for one directive.

    Args:
        policy: The policy header value.
        directive: Directive name, such as `script-src`.

    Returns:
        The directive's sources, or an empty list when it is absent.
    """
    for part in policy.split(";"):
        if not part.strip():
            continue
        name, *sources = part.split()
        if name == directive:
            return sources
    return []


class _ScriptSourceParser(HTMLParser):
    """Collect the `src` of each script element, and whether it has `defer`."""

    def __init__(self) -> None:
        super().__init__()
        self.sources: list[tuple[str, bool]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record a script element that has a `src` attribute."""
        attributes = dict(attrs)
        if tag == "script" and attributes.get("src"):
            self.sources.append((attributes["src"] or "", "defer" in attributes))


def script_sources(html: str) -> list[tuple[str, bool]]:
    """Return the `src` of each script element, paired with whether it has `defer`.

    Args:
        html: HTML document text.

    Returns:
        One pair for each `<script src>` element, in document order.
    """
    parser = _ScriptSourceParser()
    parser.feed(html)
    parser.close()
    return parser.sources
