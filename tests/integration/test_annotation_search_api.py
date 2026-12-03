"""Test the public annotation search API against PostgreSQL data."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from standard_annotation_backend.domain.pagination import CursorKind, encode_cursor


@pytest.fixture(autouse=True)
def active_search_subjects(
    seed_active_subjects: Callable[..., None], reference_data: Callable[..., None]
) -> None:
    """Seed the exact subjects used by the successful search examples."""
    seed_active_subjects(
        "UniProtKB:P00001",
        "UniProtKB:P00002",
        "UniProtKB:P00003",
        "UniProtKB:F1001",
        "UniProtKB:F1002",
        "UniProtKB:C1001",
        "UniProtKB:C1002",
        "UniProtKB:C1003",
        "UniProtKB:M1001",
        "UniProtKB:M1002",
        "UniProtKB:M1003",
        "UniProtKB:U1001",
    )


def _annotation(db_object_id: str) -> dict[str, object]:
    return {
        "db_object_id": db_object_id,
        "relation": "RO:0002331",
        "ontology_class_id": "GO:0006915",
        "references": [f"PMID:{db_object_id.rsplit(':', 1)[-1]}"],
        "evidence_type": "ECO:0000314",
        "annotation_date": "2026-09-11",
        "assigned_by": "GO_Central",
    }


def _create_annotation(
    client: TestClient,
    db_object_id: str,
    **changes: object,
) -> str:
    annotation = _annotation(db_object_id)
    annotation.update(changes)
    response = client.post(
        "/annotations",
        json={
            "owning_group_id": "group-1",
            "annotation": annotation,
        },
    )
    assert response.status_code == status.HTTP_201_CREATED
    return str(response.json()["annotation_id"])


def _walk(client: TestClient, params: dict[str, str | int]) -> list[dict[str, Any]]:
    """Follow `next_cursor` from the first page to the last and return every page."""
    pages = [client.get("/annotations", params=params).json()]
    while pages[-1]["next_cursor"] is not None:
        response = client.get(
            "/annotations", params={**params, "cursor": pages[-1]["next_cursor"]}
        )
        assert response.status_code == status.HTTP_200_OK
        pages.append(response.json())
    return pages


def _ids(page: dict[str, Any]) -> list[str]:
    return [item["annotation_id"] for item in page["items"]]


def test_annotation_search_api_pagination_defaults_and_stable_order(
    integration_api_client: TestClient,
) -> None:
    """Search uses documented pagination defaults and a stable result order."""
    annotation_ids = [
        _create_annotation(integration_api_client, f"UniProtKB:P0000{index}")
        for index in range(1, 4)
    ]

    response = integration_api_client.get("/annotations")

    assert response.status_code == status.HTTP_200_OK
    body = response.json()
    assert set(body) == {"items", "limit", "next_cursor", "total"}
    assert body["limit"] == 50
    assert body["next_cursor"] is None
    assert body["total"] is None
    assert _ids(body) == annotation_ids


def test_annotation_search_api_cursor_walk_returns_each_annotation_once(
    integration_api_client: TestClient,
) -> None:
    """Following `next_cursor` returns every annotation once, in order."""
    annotation_ids = [
        _create_annotation(
            integration_api_client, "UniProtKB:P00001", references=[f"PMID:{index}"]
        )
        for index in range(5)
    ]

    pages = _walk(integration_api_client, {"limit": 2})

    assert [_ids(page) for page in pages] == [
        annotation_ids[0:2],
        annotation_ids[2:4],
        annotation_ids[4:5],
    ]
    assert all(page["limit"] == 2 for page in pages)
    assert pages[-1]["next_cursor"] is None


def test_annotation_search_api_exactly_full_last_page_has_no_cursor(
    integration_api_client: TestClient,
) -> None:
    """A last page that holds exactly `limit` items ends the walk.

    A filter that matches nothing returns an empty page with a total of zero.
    """
    annotation_ids = [
        _create_annotation(
            integration_api_client, "UniProtKB:P00001", references=[f"PMID:{index}"]
        )
        for index in range(4)
    ]

    pages = _walk(integration_api_client, {"limit": 2})
    empty = integration_api_client.get(
        "/annotations",
        params={"db_object_id": "UniProtKB:P00002", "include_total": "true"},
    ).json()

    assert [_ids(page) for page in pages] == [annotation_ids[0:2], annotation_ids[2:4]]
    assert pages[-1]["next_cursor"] is None
    assert empty["items"] == []
    assert empty["total"] == 0
    assert empty["next_cursor"] is None


def test_annotation_search_api_include_total_counts_every_match_on_every_page(
    integration_api_client: TestClient,
) -> None:
    """With `include_total`, each page reports the number of all matches."""
    for index in range(3):
        _create_annotation(
            integration_api_client, "UniProtKB:P00001", references=[f"PMID:{index}"]
        )
    _create_annotation(integration_api_client, "UniProtKB:P00002")

    first = integration_api_client.get(
        "/annotations",
        params={
            "db_object_id": "UniProtKB:P00001",
            "limit": 1,
            "include_total": "true",
        },
    ).json()
    second = integration_api_client.get(
        "/annotations",
        params={
            "db_object_id": "UniProtKB:P00001",
            "limit": 1,
            "include_total": "true",
            "cursor": first["next_cursor"],
        },
    ).json()

    assert first["total"] == 3
    assert second["total"] == 3
    assert len(first["items"]) == len(second["items"]) == 1
    assert _ids(first) != _ids(second)


def test_annotation_search_api_walk_survives_concurrent_creates_and_deletes(
    integration_api_client: TestClient,
) -> None:
    """Changes between page requests neither repeat nor skip unchanged annotations.

    An annotation deleted after the first page is not returned later, and an
    annotation created after the first page appears at the end of the walk.
    """
    annotation_ids = [
        _create_annotation(
            integration_api_client, "UniProtKB:P00001", references=[f"PMID:{index}"]
        )
        for index in range(4)
    ]
    first = integration_api_client.get("/annotations", params={"limit": 2}).json()

    deleted = integration_api_client.delete(
        f"/annotations/{annotation_ids[2]}", headers={"If-Match": '"1"'}
    )
    assert deleted.status_code == status.HTTP_204_NO_CONTENT
    created_id = _create_annotation(
        integration_api_client, "UniProtKB:P00001", references=["PMID:new"]
    )

    later_ids: list[str] = []
    cursor = first["next_cursor"]
    while cursor is not None:
        page = integration_api_client.get(
            "/annotations", params={"limit": 2, "cursor": cursor}
        ).json()
        later_ids.extend(_ids(page))
        cursor = page["next_cursor"]

    assert _ids(first) == annotation_ids[0:2]
    assert later_ids == [annotation_ids[3], created_id]


@pytest.mark.parametrize(
    "cursor",
    [
        "!!!",
        "e30",
        encode_cursor(CursorKind.ANNOTATION_VERSIONS, (1,)),
        "A" * 513,
    ],
)
def test_annotation_search_api_rejects_invalid_cursor(
    integration_api_client: TestClient,
    cursor: str,
) -> None:
    """A malformed, overlong, or other-list cursor is rejected as an invalid cursor."""
    response = integration_api_client.get("/annotations", params={"cursor": cursor})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    error = response.json()["error"]
    assert error["code"] == "invalid_cursor"
    assert [issue["location"] for issue in error["details"]] == [["query", "cursor"]]


def test_annotation_search_api_rejects_offset(
    integration_api_client: TestClient,
) -> None:
    """Search rejects `offset` as an unknown query parameter."""
    response = integration_api_client.get("/annotations", params={"offset": 0})

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"]["code"] == "unknown_query_parameter"


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 201},
    ],
)
def test_annotation_search_api_pagination_rejects_out_of_range_values(
    integration_api_client: TestClient,
    params: dict[str, int],
) -> None:
    """Search rejects limits outside 1 through 200."""
    response = integration_api_client.get("/annotations", params=params)

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json()["error"]["code"] == "request_validation_error"


@pytest.mark.parametrize(
    ("query", "matching_changes", "excluded_changes"),
    [
        (
            {"db_object_id": "UniProtKB:F1001"},
            {},
            {},
        ),
        (
            {"negation": "true"},
            {"negation": True},
            {"negation": False},
        ),
        (
            {"relation": "RO:0002331"},
            {"relation": "RO:0002331"},
            {"relation": "RO:0002264"},
        ),
        (
            {"ontology_class_id": "GO:0006915"},
            {"ontology_class_id": "GO:0006915"},
            {"ontology_class_id": "GO:0044419"},
        ),
        (
            {"evidence_type": "ECO:0000314"},
            {"evidence_type": "ECO:0000314"},
            {"evidence_type": "ECO:0000315"},
        ),
        (
            {"annotation_date": "2026-09-11"},
            {"annotation_date": "2026-09-11"},
            {"annotation_date": "2026-09-10"},
        ),
        (
            {"assigned_by": "GO_Central"},
            {"assigned_by": "GO_Central"},
            {"assigned_by": "MGI"},
        ),
    ],
)
def test_annotation_search_api_filter_supports_each_scalar_field(
    integration_api_client: TestClient,
    query: dict[str, str],
    matching_changes: dict[str, object],
    excluded_changes: dict[str, object],
) -> None:
    """Each single-valued search field excludes annotations that do not match."""
    matching_id = _create_annotation(
        integration_api_client,
        "UniProtKB:F1001",
        **matching_changes,
    )
    _create_annotation(
        integration_api_client,
        "UniProtKB:F1002",
        **excluded_changes,
    )

    response = integration_api_client.get(
        "/annotations", params={**query, "include_total": "true"}
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["total"] == 1
    assert [item["annotation_id"] for item in response.json()["items"]] == [matching_id]


@pytest.mark.parametrize(
    ("field_name", "first_value", "second_value", "context"),
    [
        ("references", "PMID:first", "DOI:10.1000/second", {}),
        (
            "with_or_from",
            "UniProtKB:FROM1",
            "UniProtKB:FROM2",
            {"evidence_type": "ECO:0000353"},
        ),
        (
            "interacting_taxon_id",
            "NCBITaxon:9606",
            "NCBITaxon:10090",
            {"ontology_class_id": "GO:0044419"},
        ),
    ],
)
def test_annotation_search_api_filter_supports_each_multivalued_field(
    integration_api_client: TestClient,
    field_name: str,
    first_value: str,
    second_value: str,
    context: dict[str, object],
) -> None:
    """A list-valued filter finds annotations containing the value; repeating it requires all.

    `context` makes the annotations valid for the field: `with_or_from` values
    need IPI evidence, and interacting taxa need an interspecies interaction term.
    """
    only_first_id = _create_annotation(
        integration_api_client,
        "UniProtKB:M1001",
        **context,
        **{field_name: [first_value]},
    )
    _create_annotation(
        integration_api_client,
        "UniProtKB:M1002",
        **context,
        **{field_name: [second_value]},
    )
    both_id = _create_annotation(
        integration_api_client,
        "UniProtKB:M1003",
        **context,
        **{field_name: [first_value, second_value]},
    )

    single = integration_api_client.get(
        "/annotations", params={field_name: first_value, "include_total": "true"}
    )
    repeated = integration_api_client.get(
        "/annotations",
        params=[
            (field_name, first_value),
            (field_name, second_value),
            ("include_total", "true"),
        ],
    )

    assert single.status_code == status.HTTP_200_OK
    assert single.json()["total"] == 2
    assert [item["annotation_id"] for item in single.json()["items"]] == [
        only_first_id,
        both_id,
    ]
    assert repeated.status_code == status.HTTP_200_OK
    assert repeated.json()["total"] == 1
    assert [item["annotation_id"] for item in repeated.json()["items"]] == [both_id]


def test_annotation_search_api_filter_combines_fields_with_and(
    integration_api_client: TestClient,
) -> None:
    """Annotations must satisfy every filter supplied in one request."""
    matching_id = _create_annotation(
        integration_api_client,
        "UniProtKB:C1001",
        assigned_by="MGI",
        references=["PMID:shared"],
    )
    _create_annotation(
        integration_api_client,
        "UniProtKB:C1002",
        assigned_by="MGI",
        references=["PMID:other"],
    )
    _create_annotation(
        integration_api_client,
        "UniProtKB:C1003",
        assigned_by="GO_Central",
        references=["PMID:shared"],
    )

    response = integration_api_client.get(
        "/annotations",
        params={
            "assigned_by": "MGI",
            "references": "PMID:shared",
            "include_total": "true",
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["total"] == 1
    assert [item["annotation_id"] for item in response.json()["items"]] == [matching_id]


_UNKNOWN_PARAMETER_MESSAGE = "Query parameter is not recognized"
_UNSUPPORTED_FILTER_MESSAGE = "Annotation filter is not supported"


def _located_error(code: str, message: str, parameter: str) -> dict[str, object]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": [
                {"location": ["query", parameter], "message": message, "type": code}
            ],
        }
    }


@pytest.mark.parametrize(
    ("parameter", "expected_code", "expected_message"),
    [
        ("annotation_extensions", "unsupported_filter", _UNSUPPORTED_FILTER_MESSAGE),
        ("annotation_properties", "unsupported_filter", _UNSUPPORTED_FILTER_MESSAGE),
        ("unexpected", "unknown_query_parameter", _UNKNOWN_PARAMETER_MESSAGE),
        ("referneces", "unknown_query_parameter", _UNKNOWN_PARAMETER_MESSAGE),
        ("colour", "unknown_query_parameter", _UNKNOWN_PARAMETER_MESSAGE),
    ],
)
def test_annotation_search_api_filter_rejects_unsupported_and_unknown_names(
    integration_api_client: TestClient,
    parameter: str,
    expected_code: str,
    expected_message: str,
) -> None:
    """Search distinguishes unsupported filters from unknown parameter names.

    The response locates the offending parameter in its details and keeps the
    message fixed, so the client-supplied name never appears in the message.
    """
    _create_annotation(integration_api_client, "UniProtKB:U1001")

    response = integration_api_client.get(
        "/annotations",
        params={parameter: "red"},
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == _located_error(expected_code, expected_message, parameter)
    assert parameter not in response.json()["error"]["message"]


def test_annotation_search_api_unknown_name_precedes_known_value_validation(
    integration_api_client: TestClient,
) -> None:
    """An unknown parameter is reported before invalid known values are parsed."""
    response = integration_api_client.get(
        "/annotations",
        params={"unexpected": "x", "limit": 0},
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == _located_error(
        "unknown_query_parameter", _UNKNOWN_PARAMETER_MESSAGE, "unexpected"
    )


def test_annotation_search_api_unsupported_name_precedes_all_other_validation(
    integration_api_client: TestClient,
) -> None:
    """An unsupported filter is reported before other query errors."""
    response = integration_api_client.get(
        "/annotations",
        params=[
            ("unexpected", "x"),
            ("annotation_extensions", "x"),
            ("limit", "0"),
        ],
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert response.json() == _located_error(
        "unsupported_filter", _UNSUPPORTED_FILTER_MESSAGE, "annotation_extensions"
    )
