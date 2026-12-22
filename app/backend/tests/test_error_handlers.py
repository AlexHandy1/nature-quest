from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app
from services.error_handlers import INTERNAL_ERROR_MESSAGE, INVALID_REQUEST_MESSAGE

client = TestClient(app, raise_server_exceptions=False)

RETIRO_POLYGON = (
    "POLYGON((-3.68876 40.4199,-3.689 40.40777,-3.67912 40.4076,"
    "-3.676 40.41148,-3.68002 40.42163,-3.68876 40.4199))"
)


def test_unhandled_exception_returns_a_structured_500_without_leaking_details(caplog):
    with (
        caplog.at_level("ERROR"),
        patch(
            "routers.query._resolve_taxon_filters",
            side_effect=RuntimeError("secret internal detail"),
        ),
    ):
        response = client.post(
            "/api/query",
            json={"query": "birds", "distinctId": "anon-1", "polygon": RETIRO_POLYGON},
        )

    assert response.status_code == 500
    assert response.json() == {"error": "internal_error", "message": INTERNAL_ERROR_MESSAGE}
    assert "secret internal detail" not in response.text
    assert any(
        r.exc_info and "secret internal detail" in str(r.exc_info[1]) for r in caplog.records
    )


def test_unhandled_exception_logs_an_internal_error_query_outcome():
    with (
        patch("routers.query._resolve_taxon_filters", side_effect=RuntimeError("boom")),
        patch("services.error_handlers.log_query_outcome") as mock_log,
    ):
        client.post(
            "/api/query",
            json={"query": "birds", "distinctId": "anon-1", "polygon": RETIRO_POLYGON},
        )

    # The route has already consumed the request body by the time the catch-all
    # runs, so only the outcome is recorded here; the request's earlier
    # query_submitted log line carries the query and distinct_id.
    mock_log.assert_called_once()
    assert mock_log.call_args.args[1] == "internal_error"


def test_validation_error_on_narrate_returns_the_same_structured_422():
    response = client.post("/api/narrate", json={"species": [], "distinctId": "anon-1"})

    assert response.status_code == 422
    assert response.json() == {"error": "invalid_request", "message": INVALID_REQUEST_MESSAGE}


def test_validation_error_logs_an_invalid_request_query_outcome():
    with patch("services.error_handlers.log_query_outcome") as mock_log:
        client.post("/api/query", json={"query": "", "distinctId": "anon-1", "polygon": RETIRO_POLYGON})

    mock_log.assert_called_once_with("", "invalid_request", distinct_id="anon-1")


def test_non_json_request_body_gets_a_structured_422_without_crashing():
    response = client.post(
        "/api/query", content="not json at all", headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 422
    assert response.json() == {"error": "invalid_request", "message": INVALID_REQUEST_MESSAGE}
