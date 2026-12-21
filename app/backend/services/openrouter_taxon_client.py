import json

from services.prompts.taxon_resolution import QUERY_SCHEMA_TOOL, TAXON_GUIDANCE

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


INTENTS = QUERY_SCHEMA_TOOL["input_schema"]["properties"]["intent"]["enum"]


def resolve_taxon_filters(query: str, client, on_response=None, **extra_kwargs) -> list[dict]:
    return _call_tool(query, client, on_response, **extra_kwargs)["taxonFilters"]


def resolve_query(query: str, client, on_response=None, **extra_kwargs) -> tuple[list[dict], str]:
    """Taxon filters plus the model's intent classification (nature_walk,
    off_topic or harmful) - raises rather than guessing on a missing or
    unknown intent, since it gates whether the query is answered at all."""
    arguments = _call_tool(query, client, on_response, **extra_kwargs)
    intent = arguments.get("intent")
    if intent not in INTENTS:
        raise ValueError(f"OpenRouter tool call returned an invalid intent: {intent!r}")
    return arguments["taxonFilters"], intent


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
