"""Serve the SABE-owned browser pages for reading QC reports.

There are three pages: the report list, one report, and one report's findings. Each
page is static HTML whose script reads the report ID and any filters from the page's
own URL and then calls the JSON API. A route therefore returns its page whatever the
path holds. A report ID that names no report gets the API's error message on the
page, not a JSON error document.
"""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from standard_annotation_backend.api.pages import PageAssets, RenderedPage, render_page
from standard_annotation_backend.api.third_party import (
    HTM_MODULE,
    PREACT_HOOKS_MODULE,
    PREACT_MODULE,
)

router = APIRouter(include_in_schema=False)

# Every page loads the same pinned Preact and htm packages through its import map.
_ASSETS = PageAssets(
    modules={
        "preact": PREACT_MODULE,
        "preact/hooks": PREACT_HOOKS_MODULE,
        "htm": HTM_MODULE,
    }
)

# The pages are static, so each is rendered once.
_LIST_PAGE = render_page("qc_reports.html", _ASSETS)
_REPORT_PAGE = render_page("qc_report.html", _ASSETS)
_FINDINGS_PAGE = render_page("qc_report_findings.html", _ASSETS)


def _page_response(page: RenderedPage) -> HTMLResponse:
    """Return a rendered page with the Content Security Policy that goes with it."""
    return HTMLResponse(page.html, headers={"Content-Security-Policy": page.policy})


@router.get("/qc-reports", response_class=HTMLResponse)
def qc_reports_page() -> HTMLResponse:
    """Return the page where a signed-in user lists QC reports for a chosen grant."""
    return _page_response(_LIST_PAGE)


@router.get("/qc-reports/{report_id}", response_class=HTMLResponse)
def qc_report_page(report_id: str) -> HTMLResponse:
    """Return the page that shows one report's counts and reference data.

    Args:
        report_id: The report the page shows. The page reads it from its URL.
    """
    return _page_response(_REPORT_PAGE)


@router.get("/qc-reports/{report_id}/findings", response_class=HTMLResponse)
def qc_report_findings_page(report_id: str) -> HTMLResponse:
    """Return the page that lists one report's findings.

    Args:
        report_id: The report whose findings the page lists. The page reads it from
            its URL.
    """
    return _page_response(_FINDINGS_PAGE)
