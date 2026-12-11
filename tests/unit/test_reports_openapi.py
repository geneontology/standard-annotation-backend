"""Verify the OpenAPI contract of the QC report routes."""

import pytest

from standard_annotation_backend.domain.qc_reports import ISSUE_TYPES
from standard_annotation_backend.main import app

LIST = "/reports/annotation-qc"
SUMMARY = "/reports/annotation-qc/{report_id}"
FINDINGS = "/reports/annotation-qc/{report_id}/findings"


@pytest.fixture(scope="module")
def schema() -> dict:
    return app.openapi()


@pytest.mark.parametrize(
    ("path", "statuses"),
    [
        (SUMMARY, {"200", "400", "401", "403", "404", "422", "500", "503"}),
        (
            FINDINGS,
            {"200", "400", "401", "403", "404", "409", "410", "422", "500", "503"},
        ),
    ],
)
def test_read_routes_document_their_errors(
    schema: dict, path: str, statuses: set[str]
) -> None:
    """The summary and findings routes list exactly the statuses they can return."""
    responses = schema["paths"][path]["get"]["responses"]

    assert set(responses) == statuses
    assert "`report_not_found`" in responses["404"]["description"]


def test_findings_document_expired_and_unfinished_reports(schema: dict) -> None:
    """Clients can tell expired findings from a report that has not finished."""
    responses = schema["paths"][FINDINGS]["get"]["responses"]

    assert "`report_findings_expired`" in responses["410"]["description"]
    assert "`report_not_completed`" in responses["409"]["description"]
    assert "`unknown_query_parameter`" in responses["422"]["description"]
    assert "`invalid_cursor`" in responses["422"]["description"]


def test_findings_are_listed_with_filter_and_paging_parameters(schema: dict) -> None:
    """The findings route documents its filters and keyset paging parameters."""
    operation = schema["paths"][FINDINGS]["get"]

    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/QcFindingPageResponse"
    }
    assert {
        parameter["name"]
        for parameter in operation["parameters"]
        if parameter["in"] == "query"
    } == {
        "issue_type",
        "owning_group_id",
        "include_annotation",
        "limit",
        "cursor",
        "include_total",
    }


def test_the_issue_type_filter_is_an_enum_with_titles_and_links(schema: dict) -> None:
    """Every issue type is listed with a description a view can show."""
    parameters = schema["paths"][FINDINGS]["get"]["parameters"]
    issue_type = next(
        parameter for parameter in parameters if parameter["name"] == "issue_type"
    )
    enum_schema = next(
        option for option in issue_type["schema"]["anyOf"] if "enum" in option
    )

    assert enum_schema["enum"] == [entry.issue_type for entry in ISSUE_TYPES]
    descriptions = enum_schema["x-enum-descriptions"]
    assert len(descriptions) == len(ISSUE_TYPES)
    assert (
        "gorule-0000002.md" in descriptions[enum_schema["enum"].index("gorule_0000002")]
    )
    assert descriptions[enum_schema["enum"].index("structural")] == (
        "Annotation fails the Standard Annotation schema"
    )


def test_reports_are_listed_with_status_and_paging_parameters(schema: dict) -> None:
    """The list route documents its parameters, page schema, and errors."""
    operation = schema["paths"][LIST]["get"]

    assert operation["tags"] == ["reports"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/QcReportPageResponse"
    }
    assert set(operation["responses"]) == {
        "200",
        "400",
        "401",
        "403",
        "422",
        "500",
        "503",
    }
    assert "`unknown_query_parameter`" in operation["responses"]["422"]["description"]
    assert "`invalid_cursor`" in operation["responses"]["422"]["description"]
    assert {parameter["name"] for parameter in operation["parameters"]} == {
        "SABE-Grant",
        "status",
        "limit",
        "cursor",
        "include_total",
    }
    item = schema["components"]["schemas"]["QcReportListItemResource"]
    assert "findings_available" in item["required"]


def test_issue_details_are_published_as_named_shapes(schema: dict) -> None:
    """Each rule's details shape is a named schema an issue's details may take."""
    details = schema["components"]["schemas"]["ApiValidationIssue"]["properties"][
        "details"
    ]
    referenced = {
        option["$ref"].rsplit("/", 1)[-1]
        for option in details["anyOf"]
        if "$ref" in option
    }

    assert referenced == {
        entry.details.__name__ for entry in ISSUE_TYPES if entry.details is not None
    }
    assert "type" in details["description"]


def test_issue_type_descriptions_name_their_details_shape(schema: dict) -> None:
    """A view can tell from the catalog which details shape each type sends."""
    parameters = schema["paths"][FINDINGS]["get"]["parameters"]
    issue_type = next(p for p in parameters if p["name"] == "issue_type")
    enum_schema = next(o for o in issue_type["schema"]["anyOf"] if "enum" in o)
    described = dict(
        zip(enum_schema["enum"], enum_schema["x-enum-descriptions"], strict=True)
    )

    assert described["obsolete_term"] == (
        "Term is obsolete (details: ObsoleteTermDetails)"
    )
    assert described["gorule_0000030"].endswith(
        "details: PrimaryIdDetails, only for an alternative GO_REF)"
    )
    assert described["alternate_term_id"] == (
        "Identifier is an alternative ID (details: PrimaryIdDetails)"
    )
    assert "details" not in described["unknown_term"]


def test_go_rule_titles_describe_what_sabe_checks(schema: dict) -> None:
    """A write-blocking GO Rule is not described as a warning."""
    parameters = schema["paths"][FINDINGS]["get"]["parameters"]
    issue_type = next(p for p in parameters if p["name"] == "issue_type")
    enum_schema = next(o for o in issue_type["schema"]["anyOf"] if "enum" in o)
    described = dict(
        zip(enum_schema["enum"], enum_schema["x-enum-descriptions"], strict=True)
    )

    assert described["gorule_0000065"].startswith(
        "No annotations to obsoletion candidate terms ("
    )


def test_summary_schema_lists_issue_counts_by_group_and_findings_availability(
    schema: dict,
) -> None:
    """The summary reports whether findings are kept and counts issues per group."""
    schemas = schema["components"]["schemas"]

    report = schemas["QcReportResource"]
    assert "findings_available" in report["required"]
    assert report["properties"]["findings_available"]["type"] == "boolean"
    by_issue_type = schemas["QcGroupCountsResource"]["properties"]["by_issue_type"]
    assert by_issue_type["type"] == "object"
    assert by_issue_type["additionalProperties"] == {"type": "integer"}
    assert "by_issue_type" in schemas["QcGroupCountsResource"]["required"]


def test_issue_types_are_listed_with_titles_and_links(schema: dict) -> None:
    """The issue-type list is a read route that returns each type's title and link."""
    operation = schema["paths"]["/reports/annotation-qc/issue-types"]["get"]

    assert operation["summary"] == "List QC issue types"
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/QcIssueTypeListResponse"
    }
    assert "400" in operation["responses"]
    item = schema["components"]["schemas"]["QcIssueTypeResource"]
    assert set(item["required"]) == {"issue_type", "title", "link"}


def test_findings_document_the_include_annotation_flag_and_a_free_form_annotation(
    schema: dict,
) -> None:
    """Clients can ask for each finding's annotation, which is not the strict model."""
    parameters = schema["paths"][FINDINGS]["get"]["parameters"]
    flag = next(p for p in parameters if p["name"] == "include_annotation")
    annotation = schema["components"]["schemas"]["QcFindingResource"]["properties"][
        "annotation"
    ]

    assert flag["in"] == "query"
    assert flag["schema"]["type"] == "boolean"
    assert "$ref" not in str(annotation)
    assert {option.get("type") for option in annotation["anyOf"]} == {"object", "null"}
