"""Serve the Swagger UI page that documents the API."""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from standard_annotation_backend.api.pages import PageAssets, render_page
from standard_annotation_backend.api.third_party import (
    SWAGGER_UI_BUNDLE,
    SWAGGER_UI_STYLESHEET,
)

router = APIRouter(include_in_schema=False)

# The page is static, so it is rendered once. Swagger UI's stylesheet embeds its
# icons as `data:` images, so the page must allow them.
_PAGE = render_page(
    "swagger_ui.html",
    PageAssets(
        stylesheets=(SWAGGER_UI_STYLESHEET,),
        scripts=(SWAGGER_UI_BUNDLE,),
        extra_sources={"img-src": ("data:",)},
    ),
)


@router.get("/docs", response_class=HTMLResponse)
def swagger_ui() -> HTMLResponse:
    """Return Swagger UI, loaded from a pinned jsDelivr package with integrity checks.

    The page uses relative URLs, so it works under any root path.
    """
    return HTMLResponse(_PAGE.html, headers={"Content-Security-Policy": _PAGE.policy})
