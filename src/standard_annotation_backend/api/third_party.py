"""The third-party browser files that SABE's pages load.

Third-party browser code loads from jsDelivr at pinned versions. A page's policy
allows only the package paths below, never the whole jsDelivr origin. As a result,
a page cannot run other code from jsDelivr.

Every third-party file carries a subresource integrity (SRI) hash. The hash is the
`integrity` attribute of the element that loads the file, or an entry in the
`integrity` section of the page's import map. The browser refuses a file whose
content does not match its hash.

Browsers older than Chrome 127, Firefox 138, and Safari 18 ignore import-map
integrity. They load the Preact and htm modules without checking them.

To update a package:

1. Choose the new version.
2. Take the SHA-256 hash of each file from the package's npm tarball, after checking
   the tarball against the registry's `dist.integrity`. Confirm that it equals the
   hash that jsDelivr publishes for the same file.
3. Update the constants in this module.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CdnPackage:
    """An npm package at a pinned version, served by jsDelivr.

    Attributes:
        name: The npm package name.
        version: The exact package version.
    """

    name: str
    version: str

    @property
    def source(self) -> str:
        """The URL prefix of the package, which a policy can allow."""
        return f"https://cdn.jsdelivr.net/npm/{self.name}@{self.version}/"


@dataclass(frozen=True, slots=True)
class CdnFile:
    """A file in a pinned package, with the hash the browser must check.

    Attributes:
        package: The package that contains the file.
        path: The file's path inside the package.
        integrity: The file's SRI hash, such as `sha256-<base64>`.
    """

    package: CdnPackage
    path: str
    integrity: str

    @property
    def url(self) -> str:
        """The absolute URL of the file."""
        return self.package.source + self.path


PREACT = CdnPackage("preact", "11.3.0")
HTM = CdnPackage("htm", "3.1.1")
SWAGGER_UI = CdnPackage("swagger-ui-dist", "5.36.0")

PREACT_MODULE = CdnFile(
    PREACT, "dist/preact.mjs", "sha256-lIsyLBny/m8Omoun+JP+UzZmbyxzGAnxCNzv5Pi4SRE="
)
PREACT_HOOKS_MODULE = CdnFile(
    PREACT,
    "hooks/dist/hooks.mjs",
    "sha256-sdtBQJ2B5SF94q0gTJy+258snSXpiTiwjPpDx1lmo1Q=",
)
HTM_MODULE = CdnFile(
    HTM, "dist/htm.mjs", "sha256-qzPdPzgFm5vk1fU1ASju+yNWY5xOC76dnos7p1hH6eQ="
)
SWAGGER_UI_STYLESHEET = CdnFile(
    SWAGGER_UI,
    "swagger-ui.css",
    "sha256-frn1oSXkvJs/C3GGm2bRo9fFAfly9T1E75HCrmxb2l4=",
)
SWAGGER_UI_BUNDLE = CdnFile(
    SWAGGER_UI,
    "swagger-ui-bundle.js",
    "sha256-sWTFoiU15A2uCMACcWdKZ+Q37BlQmMVfzt+P+sesPIg=",
)
