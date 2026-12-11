"""FastAPI application entry point."""

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from standard_annotation_backend.api.errors import (
    OAuthCallbackFailedError,
    UnexpectedError,
    install_exception_handlers,
    sabe_error_response,
)
from standard_annotation_backend.api.pages import (
    DEFAULT_CONTENT_SECURITY_POLICY,
)
from standard_annotation_backend.api.routes.admin import router as admin_router
from standard_annotation_backend.api.routes.annotation_comments import (
    router as annotation_comments_router,
)
from standard_annotation_backend.api.routes.annotation_versions import (
    router as annotation_versions_router,
)
from standard_annotation_backend.api.routes.annotations import (
    router as annotations_router,
)
from standard_annotation_backend.api.routes.api_docs import router as api_docs_router
from standard_annotation_backend.api.routes.change_sets import (
    router as change_sets_router,
)
from standard_annotation_backend.api.routes.qc_reports_page import (
    router as qc_reports_page_router,
)
from standard_annotation_backend.api.routes.reports import router as reports_router
from standard_annotation_backend.api.routes.sessions import (
    OAUTH_NEXT_COOKIE,
    OAUTH_STATE_COOKIE,
    secure_cookies,
)
from standard_annotation_backend.api.routes.sessions import router as sessions_router
from standard_annotation_backend.api.routes.token_management import (
    router as token_management_router,
)
from standard_annotation_backend.api.routes.tokens import router as tokens_router
from standard_annotation_backend.config import get_settings
from standard_annotation_backend.domain.schema_artifacts import load_json_schema
from standard_annotation_backend.persistence.database import (
    create_database_engine,
    create_session_factory,
)
from standard_annotation_backend.persistence.unit_of_work import (
    create_unit_of_work_factory,
)
from standard_annotation_backend.version import get_application_version

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize application state before accepting API requests.

    Args:
        app: FastAPI application whose state is initialized.

    Yields:
        Control while the application is running.
    """
    settings = get_settings()
    app.state.settings = settings
    app.state.standard_annotation_json_schema = load_json_schema()
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    app.state.unit_of_work_factory = create_unit_of_work_factory(session_factory)
    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(
    title="Standard Annotation Backend",
    description="- [Token Management](/token-management)\n- [QC Reports](/qc-reports)",
    openapi_tags=[
        {
            "name": "annotations",
            "description": "Create, read, search, update, and delete Standard "
            "Annotations, and read their version history.",
        },
        {
            "name": "annotations versions",
            "description": "Read annotation version history.",
        },
        {
            "name": "annotation comments",
            "description": "Discuss annotations without changing them.",
        },
        {
            "name": "change-sets",
            "description": "Propose annotation changes for review, preview them, "
            "and accept or reject them.",
        },
        {
            "name": "admin operations",
            "description": "Global-admin operations: refresh authorization, "
            "ontologies, and entity catalogs from config/sources.yaml, and read "
            "job status.",
        },
        {
            "name": "reports",
            "description": "Annotation QC reports: start and list them, and read "
            "their summaries and findings.",
        },
        {
            "name": "browser sessions",
            "description": "Read and end the browser session that GitHub sign-in "
            "creates.",
        },
    ],
    version=get_application_version(),
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)
install_exception_handlers(app)
app.include_router(admin_router)
app.include_router(api_docs_router)
app.include_router(annotation_comments_router)
app.include_router(annotation_versions_router)
app.include_router(annotations_router)
app.include_router(change_sets_router)
app.include_router(qc_reports_page_router)
app.include_router(reports_router)
app.include_router(sessions_router)
app.include_router(token_management_router)
app.include_router(tokens_router)
app.mount(
    "/assets",
    StaticFiles(packages=[("standard_annotation_backend", "static")]),
    name="assets",
)


@app.middleware("http")
async def protect_browser_responses(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Return safe responses for unexpected failures and protect browser responses.

    An unexpected exception becomes a JSON `500 internal_error` response. Only the
    request method, the path without its query string, and the exception's type
    name are logged, because exception messages and tracebacks can carry secrets.
    The exception is not re-raised, so the server does not log it either.

    Browser responses are those for sign-in, the session route, token management,
    the QC report pages, `/docs`, and static assets. They are not cacheable. They
    supply no referrer data and cannot be sniffed as another content type. Each
    carries a Content Security Policy. A page that computes its own policy keeps
    it, and every other response gets the default policy. OAuth callbacks also
    consume the browser's state and destination cookies, including when an
    unexpected error occurs.

    Args:
        request: Incoming HTTP request.
        call_next: Callable that runs the remaining middleware and route handler.

    Returns:
        Response with security headers and callback cleanup applied.
    """
    path = request.url.path
    try:
        response = await call_next(request)
    except Exception as error:
        if path == "/auth/github/callback":
            # Callback failures must still consume browser state. Do not render
            # or log the exception: even unexpected failures may retain OAuth
            # secrets.
            response = sabe_error_response(OAuthCallbackFailedError())
        else:
            logger.error(
                "Unexpected request failure: method=%s path=%s failure_type=%s",
                request.method,
                path,
                type(error).__name__,
            )
            response = sabe_error_response(UnexpectedError())
    if (
        path.startswith("/auth/github/")
        or path == "/auth/session"
        or path.startswith("/assets/")
        or path == "/docs"
        or path.startswith("/token-management")
        or path.startswith("/qc-reports")
        or path == "/tokens"
        or path.startswith("/tokens/")
    ):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # A page that computes its own policy keeps it.
        response.headers.setdefault(
            "Content-Security-Policy", DEFAULT_CONTENT_SECURITY_POLICY
        )
    if path == "/auth/github/callback":
        for cookie in (OAUTH_STATE_COOKIE, OAUTH_NEXT_COOKIE):
            response.delete_cookie(
                cookie,
                path="/",
                secure=secure_cookies(request),
                httponly=True,
                samesite="lax",
            )
    return response


@app.get("/health")
def health() -> dict[str, str]:
    """Return the process health status without requiring dependencies."""
    return {"status": "ok"}
