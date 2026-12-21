import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from routers.query import QueryRefused, _resolve_taxon_filters


def _mock_client(intent: str = "nature_walk") -> MagicMock:
    client = MagicMock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    tool_calls=[
                        SimpleNamespace(
                            function=SimpleNamespace(
                                arguments=json.dumps({"taxonFilters": [], "intent": intent})
                            )
                        )
                    ]
                )
            )
        ],
        usage=SimpleNamespace(prompt_tokens=120, completion_tokens=15),
    )
    return client


def test_consent_false_builds_a_non_observed_client_with_no_extra_kwargs():
    client = _mock_client()
    with (
        patch(
            "routers.query.ai_observability.build_openrouter_client", return_value=client
        ) as mock_build,
        patch("routers.query._resolve_openrouter_api_key", return_value=None),
    ):
        _resolve_taxon_filters("birds", distinct_id="anon-1", consent=False)

    mock_build.assert_called_once_with(consent=False, distinct_id="anon-1", api_key=None)
    _, kwargs = client.chat.completions.create.call_args
    assert "posthog_distinct_id" not in kwargs


def test_consent_true_builds_an_observed_client_and_passes_distinct_id():
    client = _mock_client()
    with (
        patch(
            "routers.query.ai_observability.build_openrouter_client", return_value=client
        ) as mock_build,
        patch("routers.query._resolve_openrouter_api_key", return_value=None),
    ):
        _resolve_taxon_filters("birds", distinct_id="anon-1", consent=True)

    mock_build.assert_called_once_with(consent=True, distinct_id="anon-1", api_key=None)
    _, kwargs = client.chat.completions.create.call_args
    assert kwargs["posthog_distinct_id"] == "anon-1"


def test_returns_the_taxon_filter_and_token_usage():
    client = _mock_client()
    with (
        patch("routers.query.ai_observability.build_openrouter_client", return_value=client),
        patch("routers.query._resolve_openrouter_api_key", return_value=None),
    ):
        taxon_filters, usage = _resolve_taxon_filters("birds", distinct_id="anon-1", consent=False)

    assert taxon_filters == []
    assert usage == {"input_tokens": 120, "output_tokens": 15}


def test_resolve_taxon_filters_logs_an_llm_call_checkpoint(caplog):
    client = _mock_client()
    with (
        caplog.at_level("INFO"),
        patch("routers.query.ai_observability.build_openrouter_client", return_value=client),
        patch("routers.query._resolve_openrouter_api_key", return_value=None),
    ):
        _resolve_taxon_filters("birds", distinct_id="anon-1", consent=False)

    checkpoints = [r.checkpoint for r in caplog.records if r.message == "timing_checkpoint"]
    assert "t_llm_call" in checkpoints


def test_resolve_openrouter_api_key_falls_back_to_the_env_var_locally():
    from routers.query import _resolve_openrouter_api_key

    with (
        patch("routers.query.resolve_openrouter_api_key", return_value=None),
        patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-test-key"}),
    ):
        assert _resolve_openrouter_api_key() == "sk-or-test-key"


@pytest.mark.parametrize("intent", ["off_topic", "harmful"])
def test_raises_query_refused_with_the_intent_and_usage_when_not_a_nature_walk(intent):
    client = _mock_client(intent=intent)
    with (
        patch("routers.query.ai_observability.build_openrouter_client", return_value=client),
        patch("routers.query._resolve_openrouter_api_key", return_value=None),
        pytest.raises(QueryRefused) as refused,
    ):
        _resolve_taxon_filters("how to trap and kill pigeons", distinct_id="anon-1", consent=False)

    assert refused.value.intent == intent
    assert refused.value.usage == {"input_tokens": 120, "output_tokens": 15}
