"""Serve the SABE-owned browser page that lists QC reports."""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from standard_annotation_backend.api.pages import PageAssets, render_page
from standard_annotation_backend.api.third_party import (
    HTM_MODULE,
    PREACT_HOOKS_MODULE,
    PREACT_MODULE,
)

router = APIRouter(include_in_schema=False)

# The page is static, so it is rendered once. Its import map points at the pinned
# Preact and htm packages.
_PAGE = render_page(
    "qc_reports.html",
    PageAssets(
        modules={
            "preact": PREACT_MODULE,
            "preact/hooks": PREACT_HOOKS_MODULE,
            "htm": HTM_MODULE,
        }
    ),
)


@router.get("/qc-reports", response_class=HTMLResponse)
def qc_reports_page() -> HTMLResponse:
    """Return the page where a signed-in user lists QC reports for a chosen grant."""
    return HTMLResponse(_PAGE.html, headers={"Content-Security-Policy": _PAGE.policy})
