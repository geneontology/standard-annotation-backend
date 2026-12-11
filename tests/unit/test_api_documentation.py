"""Test the public API documentation entry points and metadata."""

from importlib.metadata import version as distribution_version

from fastapi import status
from fastapi.testclient import TestClient
from page_markup import policy_sources


def test_openapi_displays_installed_application_version(client: TestClient) -> None:
    """OpenAPI and Swagger identify the version installed in this environment."""
    response = client.get("/openapi.json")

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["info"]["version"] == distribution_version(
        "standard-annotation-backend"
    )


def test_openapi_description_links_the_browser_pages(client: TestClient) -> None:
    """The API description links the token and QC report pages as plain links."""
    description = client.get("/openapi.json").json()["info"]["description"]

    assert "(/token-management)" in description
    assert "(/qc-reports)" in description
    assert "·" not in description


def test_swagger_ui_remains_available(client: TestClient) -> None:
    """The application continues to expose its supported Swagger interface."""
    response = client.get("/docs")

    assert response.status_code == status.HTTP_200_OK
    assert "Swagger UI" in response.text
    assert 'href="assets/favicon.svg"' in response.text
    assert 'data-openapi-url="openapi.json"' in response.text


def test_redoc_is_not_exposed(client: TestClient) -> None:
    """The application does not expose the unused ReDoc interface."""
    response = client.get("/redoc")

    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_bearer_security_applies_only_to_data_operations(client: TestClient) -> None:
    """Data writes declare bearer tokens, and data reads also the session cookie.

    The session route declares only the session cookie. No other route declares a
    credential.
    """
    schema = client.get("/openapi.json").json()
    bearer = schema["components"]["securitySchemes"]["Bearer"]
    assert bearer["type"] == "http"
    assert bearer["scheme"] == "bearer"
    session = schema["components"]["securitySchemes"]["BrowserSession"]
    assert (session["type"], session["in"], session["name"]) == (
        "apiKey",
        "cookie",
        "sabe_session",
    )
    assert "security" not in schema
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            if path.startswith(("/admin", "/annotations", "/change-sets", "/reports")):
                expected = (
                    [{"Bearer": []}, {"BrowserSession": []}]
                    if method == "get"
                    else [{"Bearer": []}]
                )
                assert operation["security"] == expected, (method, path)
            elif path == "/auth/session":
                assert operation["security"] == [{"BrowserSession": []}]
            else:
                assert "security" not in operation, (method, path)


def test_read_routes_document_choosing_a_grant(client: TestClient) -> None:
    """Every data GET takes SABE-Grant and lists the grant errors; writes do not."""
    schema = client.get("/openapi.json").json()
    for path, operations in schema["paths"].items():
        if not path.startswith(("/admin", "/annotations", "/change-sets", "/reports")):
            continue
        for method, operation in operations.items():
            headers = {
                p["name"]
                for p in operation.get("parameters", [])
                if p["in"] == "header"
            }
            if method == "get":
                assert "SABE-Grant" in headers
                assert (
                    "`grant_required`" in operation["responses"]["400"]["description"]
                )
                forbidden = operation["responses"]["403"]["description"]
                assert "`grant_not_available`" in forbidden
                assert "`permission_denied`" in forbidden
            else:
                assert "SABE-Grant" not in headers


def test_session_routes_document_their_responses(client: TestClient) -> None:
    """Reading and ending a browser session list exactly the outcomes they can have."""
    schema = client.get("/openapi.json").json()
    read = schema["paths"]["/auth/session"]["get"]
    end = schema["paths"]["/auth/session"]["delete"]

    assert read["tags"] == end["tags"] == ["browser sessions"]
    assert set(read["responses"]) == {"200", "401", "500", "503"}
    assert set(end["responses"]) == {"204", "403", "500", "503"}
    assert read["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/SessionResource"
    }
    assert "Cache-Control" in read["responses"]["200"]["headers"]
    assert "`session_required`" in read["responses"]["401"]["description"]
    for operation in (read, end):
        assert (
            "`credential_storage_unavailable`"
            in operation["responses"]["503"]["description"]
        )
        assert "`internal_error`" in operation["responses"]["500"]["description"]
    assert "`invalid_csrf_token`" in end["responses"]["403"]["description"]
    assert {
        parameter["name"]
        for parameter in end["parameters"]
        if parameter["in"] == "header"
    } == {"X-CSRF-Token"}


def test_swagger_ui_is_served_with_protected_headers(client: TestClient) -> None:
    """The documentation page is HTML that browsers may not cache, sends no referrer,
    and may show the `data:` images Swagger UI uses.
    """
    page = client.get("/docs")

    assert page.status_code == status.HTTP_200_OK
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert page.headers["x-content-type-options"] == "nosniff"
    policy = page.headers["content-security-policy"]
    assert "data:" in policy_sources(policy, "img-src")


def test_swagger_ui_initializer_is_served_as_javascript(client: TestClient) -> None:
    """The script that starts Swagger UI is served as JavaScript."""
    response = client.get("/assets/swagger-ui-init.js")

    assert response.status_code == status.HTTP_200_OK
    assert response.headers["content-type"].startswith("text/javascript")
