import json

from services.prompts.taxon_resolution import (
    INTENTS,
    QUERY_SCHEMA_TOOL,
    TAXON_GUIDANCE,
    TAXON_RANKS,
)

MODEL = "openai/gpt-oss-120b:nitro"
REQUEST_TIMEOUT = 30.0
TOOL_NAME = QUERY_SCHEMA_TOOL["name"]

QUERY_SCHEMA_TOOL_OPENAI = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": QUERY_SCHEMA_TOOL["description"],
        "parameters": QUERY_SCHEMA_TOOL["input_schema"],
    },
}


def resolve_taxon_filters(query: str, client, on_response=None, **extra_kwargs) -> list[dict]:
    return _call_tool(query, client, on_response, **extra_kwargs)["taxonFilters"]


def resolve_query(query: str, client, on_response=None, **extra_kwargs) -> tuple[list[dict], str]:
    """Taxon filters plus the model's intent classification (nature_walk,
    off_topic or harmful). Raises ValueError on any output that doesn't match
    the tool schema - the caller fails closed - rather than guessing, since
    the intent gates whether the query is answered and an unsupported rank
    would otherwise fail later in the species lookup."""
    arguments = _call_tool(query, client, on_response, **extra_kwargs)
    intent = arguments.get("intent")
    if not isinstance(intent, str) or intent not in INTENTS:
        raise ValueError(f"OpenRouter tool call returned an invalid intent: {intent!r}")
    taxon_filters = arguments.get("taxonFilters")
    if not isinstance(taxon_filters, list) or not all(
        isinstance(f, dict)
        and f.get("taxonRank") in TAXON_RANKS
        and isinstance(f.get("taxonValue"), str)
        for f in taxon_filters
    ):
        raise ValueError(f"OpenRouter tool call returned invalid taxonFilters: {taxon_filters!r}")
    return taxon_filters, intent


def _call_tool(query: str, client, on_response, **extra_kwargs) -> dict:
    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": TAXON_GUIDANCE},
            {"role": "user", "content": query},
        ],
        tools=[QUERY_SCHEMA_TOOL_OPENAI],
        tool_choice={"type": "function", "function": {"name": TOOL_NAME}},
        timeout=REQUEST_TIMEOUT,
        **extra_kwargs,
    )
    if on_response is not None:
        on_response(response)

    tool_calls = response.choices[0].message.tool_calls
    if not tool_calls:
        raise ValueError("OpenRouter response did not include a tool call")

    return json.loads(tool_calls[0].function.arguments)
