from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app
from models.query import QueryRequest

client = TestClient(app)

RETIRO_POLYGON = (
    "POLYGON((-3.68876 40.4199,-3.689 40.40777,-3.67912 40.4076,"
    "-3.676 40.41148,-3.68002 40.42163,-3.68876 40.4199))"
)


def test_consent_defaults_to_false_when_omitted():
    request = QueryRequest(query="birds", distinctId="anon-1", polygon=RETIRO_POLYGON)

    assert request.consent is False


def test_consent_true_is_preserved():
    request = QueryRequest(
        query="birds", distinctId="anon-1", consent=True, polygon=RETIRO_POLYGON
    )

    assert request.consent is True


def test_empty_query_returns_422():
    response = client.post(
        "/api/query",
        json={"query": "", "distinctId": "anon-123"},
    )

    assert response.status_code == 422


def test_whitespace_only_query_returns_422():
    response = client.post(
        "/api/query",
        json={"query": "   ", "distinctId": "anon-123"},
    )

    assert response.status_code == 422


def test_query_over_max_length_returns_422():
    response = client.post(
        "/api/query",
        json={"query": "a" * 301, "distinctId": "anon-123"},
    )

    assert response.status_code == 422


def test_missing_polygon_returns_422_before_any_llm_or_duckdb_call():
    with (
        patch("routers.query._resolve_taxon_filters") as mock_llm,
        patch("routers.query.query_species_for_filter") as mock_duckdb,
    ):
        response = client.post(
            "/api/query",
            json={"query": "birds", "distinctId": "anon-123"},
        )

    assert response.status_code == 422
    mock_llm.assert_not_called()
    mock_duckdb.assert_not_called()


def test_polygon_with_fewer_than_three_vertices_returns_422_before_any_llm_or_duckdb_call():
    two_vertex_polygon = "POLYGON((-3.68876 40.4199,-3.689 40.40777,-3.68876 40.4199))"
    with (
        patch("routers.query._resolve_taxon_filters") as mock_llm,
        patch("routers.query.query_species_for_filter") as mock_duckdb,
    ):
        response = client.post(
            "/api/query",
            json={"query": "birds", "distinctId": "anon-123", "polygon": two_vertex_polygon},
        )

    assert response.status_code == 422
    mock_llm.assert_not_called()
    mock_duckdb.assert_not_called()


def test_polygon_exceeding_area_cap_returns_422_before_any_llm_or_duckdb_call():
    oversized_polygon = "POLYGON((-4.0 40.0,-3.0 40.0,-3.0 41.0,-4.0 41.0,-4.0 40.0))"
    with (
        patch("routers.query._resolve_taxon_filters") as mock_llm,
        patch("routers.query.query_species_for_filter") as mock_duckdb,
    ):
        response = client.post(
            "/api/query",
            json={"query": "birds", "distinctId": "anon-123", "polygon": oversized_polygon},
        )

    assert response.status_code == 422
    mock_llm.assert_not_called()
    mock_duckdb.assert_not_called()



def test_out_of_range_polygon_returns_structured_422_before_any_llm_or_duckdb_call():
    toowoomba_on_a_world_copy = (
        "POLYGON((511.95 -27.56,511.96 -27.56,511.96 -27.55,511.95 -27.56))"
    )
    with (
        patch("routers.query._resolve_taxon_filters") as mock_llm,
        patch("routers.query.query_species_for_filter") as mock_duckdb,
        patch("routers.query.query_species_in_cells") as mock_area_lookup,
    ):
        response = client.post(
            "/api/query",
            json={"query": "birds", "distinctId": "anon-123", "polygon": toowoomba_on_a_world_copy},
        )

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_request"
    assert "detail" not in response.json()
    mock_llm.assert_not_called()
    mock_duckdb.assert_not_called()
    mock_area_lookup.assert_not_called()
