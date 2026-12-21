from unittest.mock import patch

import numpy as np
import pytest

from services import query_embedding


class FakeModel:
    def __init__(self):
        self.calls = []

    def embed(self, texts):
        self.calls.append(list(texts))
        return iter([np.array([0.6, 0.8], dtype=np.float32) for _ in texts])


@pytest.fixture(autouse=True)
def reset_model():
    query_embedding.reset()
    yield
    query_embedding.reset()


def test_embed_query_returns_the_models_vector_as_plain_floats():
    with patch("services.query_embedding._load_model", return_value=FakeModel()):
        vector = query_embedding.embed_query("pollinators")

    assert vector == pytest.approx([0.6, 0.8])
    assert all(type(v) is float for v in vector)


def test_the_model_is_loaded_once_and_reused_across_queries():
    with patch("services.query_embedding._load_model", return_value=FakeModel()) as mock_load:
        query_embedding.embed_query("pollinators")
        query_embedding.embed_query("pond life")

    mock_load.assert_called_once()


def test_query_model_matches_the_model_the_species_embeddings_were_built_with():
    from jobs.wikipedia_embed_extracts import DIM, MODEL_NAME

    assert query_embedding.MODEL_NAME == MODEL_NAME
    assert query_embedding.DIM == DIM


@pytest.mark.eval
def test_real_model_embeds_a_query_as_a_unit_length_384_dim_vector():
    vector = query_embedding.embed_query("I want to see pollinators")

    assert len(vector) == query_embedding.DIM
    assert np.linalg.norm(vector) == pytest.approx(1.0, abs=1e-4)
