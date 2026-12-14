"""Serve the SABE-owned browser page where signed-in users manage bearer tokens."""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from standard_annotation_backend.api.pages import PREACT_PAGE_ASSETS, render_page

router = APIRouter(include_in_schema=False)

# The page is static, so it is rendered once.
_PAGE = render_page("token_management.html", PREACT_PAGE_ASSETS)


@router.get("/token-management", response_class=HTMLResponse)
def token_management_page() -> HTMLResponse:
    """Return the page that creates, lists, and revokes the signed-in user's tokens.

    The page is sent with the Content Security Policy that allows its own modules.
    """
    return HTMLResponse(_PAGE.html, headers={"Content-Security-Policy": _PAGE.policy})
