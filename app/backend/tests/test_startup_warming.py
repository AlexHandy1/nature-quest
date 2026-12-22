from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from main import create_app, warm_caches
from routers.query import (
    DIMENSION_PARQUET_PATH,
    EMBEDDINGS_PARQUET_PATH,
    FACT_PARQUET_PATH,
)


@pytest.fixture(autouse=True)
def no_real_embedding_model_or_index_reads():
    with (
        patch("main.query_embedding.get_model"),
        patch("main.species_index.warm_index_files"),
        patch("main.species_index.ensure_embeddings_table"),
    ):
        yield


def test_warm_caches_does_nothing_locally():
    with (
        patch.dict("os.environ", {}, clear=True),
        patch("main.species_index.get_shared_connection") as mock_connection,
        patch("main.tts.resolve_api_key") as mock_resolve_key,
        patch("main.ai_observability.build_openrouter_client") as mock_build_client,
    ):
        warm_caches()

    mock_connection.assert_not_called()
    mock_resolve_key.assert_not_called()
    mock_build_client.assert_not_called()


def test_warm_caches_builds_the_shared_db_connection_on_cloud_run():
    with (
        patch.dict("os.environ", {"K_SERVICE": "nature-quest-backend"}),
        patch("main.species_index.get_shared_connection") as mock_connection,
        patch("main.tts.resolve_api_key", return_value="sk-or-test-key"),
        patch("main.ai_observability.build_openrouter_client"),
    ):
        warm_caches()

    mock_connection.assert_called_once()


def test_warm_caches_resolves_the_openrouter_key_on_cloud_run():
    with (
        patch.dict("os.environ", {"K_SERVICE": "nature-quest-backend"}),
        patch("main.species_index.get_shared_connection"),
        patch("main.tts.resolve_api_key", return_value="sk-or-test-key") as mock_resolve_key,
        patch("main.ai_observability.build_openrouter_client"),
    ):
        warm_caches()

    mock_resolve_key.assert_called_once()


def test_warm_caches_builds_both_consent_state_clients_on_cloud_run():
    with (
        patch.dict("os.environ", {"K_SERVICE": "nature-quest-backend"}),
        patch("main.species_index.get_shared_connection"),
        patch("main.tts.resolve_api_key", return_value="sk-or-test-key"),
        patch("main.ai_observability.build_openrouter_client") as mock_build_client,
    ):
        warm_caches()

    consents_built = {call.kwargs["consent"] for call in mock_build_client.call_args_list}
    assert consents_built == {False, True}
    for call in mock_build_client.call_args_list:
        assert call.kwargs["api_key"] == "sk-or-test-key"


def test_lifespan_runs_warm_caches_on_startup(tmp_path):
    app = create_app(static_dir=tmp_path)

    with (
        patch.dict("os.environ", {"K_SERVICE": "nature-quest-backend"}),
        patch("main.species_index.get_shared_connection") as mock_connection,
        patch("main.tts.resolve_api_key", return_value="sk-or-test-key"),
        patch("main.ai_observability.build_openrouter_client"),
        TestClient(app),
    ):
        mock_connection.assert_called_once()


def test_warm_caches_loads_the_query_embedding_model_on_cloud_run():
    with (
        patch.dict("os.environ", {"K_SERVICE": "nature-quest-backend"}),
        patch("main.species_index.get_shared_connection"),
        patch("main.tts.resolve_api_key", return_value="sk-or-test-key"),
        patch("main.ai_observability.build_openrouter_client"),
        patch("main.query_embedding.get_model") as mock_get_model,
    ):
        warm_caches()

    mock_get_model.assert_called_once()


def test_warm_caches_does_not_load_the_query_embedding_model_locally():
    with (
        patch.dict("os.environ", {}, clear=True),
        patch("main.query_embedding.get_model") as mock_get_model,
    ):
        warm_caches()

    mock_get_model.assert_not_called()


def test_warm_caches_warms_the_fact_and_dimension_files_on_cloud_run():
    with (
        patch.dict("os.environ", {"K_SERVICE": "nature-quest-backend"}),
        patch("main.species_index.get_shared_connection"),
        patch("main.tts.resolve_api_key", return_value="sk-or-test-key"),
        patch("main.ai_observability.build_openrouter_client"),
        patch("main.species_index.warm_index_files") as mock_warm,
    ):
        warm_caches()

    mock_warm.assert_called_once()
    assert mock_warm.call_args.args[1] == [FACT_PARQUET_PATH, DIMENSION_PARQUET_PATH]


def test_warm_caches_loads_the_embeddings_table_on_cloud_run():
    with (
        patch.dict("os.environ", {"K_SERVICE": "nature-quest-backend"}),
        patch("main.species_index.get_shared_connection"),
        patch("main.tts.resolve_api_key", return_value="sk-or-test-key"),
        patch("main.ai_observability.build_openrouter_client"),
        patch("main.species_index.ensure_embeddings_table") as mock_ensure,
    ):
        warm_caches()

    mock_ensure.assert_called_once_with(EMBEDDINGS_PARQUET_PATH)
