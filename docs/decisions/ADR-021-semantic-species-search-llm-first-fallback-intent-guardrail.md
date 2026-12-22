# ADR-021: Semantic Species Search - LLM-First Routing, Cell-Restricted Semantic Fallback, Intent Guardrail

## Status
Accepted. Decision 4 (bucket reads per query) superseded by ADR-024: embeddings are now loaded into memory at startup, with bucket reads kept as the fallback.

## Date
2026-12-22

## Context

`POST /api/query` resolves free text to taxon filters with one LLM call
(`services/openrouter_taxon_client.py`). It can only answer taxonomy-shaped
requests ("birds", "turtles"). Descriptive or thematic requests
("pollinators", "creatures that come out at night") have no taxon to map
to, so the LLM declines and the user gets "couldn't match". This is Track A
of `docs/status_docs/PLANNING_EMBEDDINGS_FEATURES_291026.md`.

Already in place before this decision:
- An offline Wikipedia-extract embedding table: 239,834 species,
  `sentence-transformers/all-MiniLM-L6-v2` (384-dim), keyed by `specieskey`.
  It is served from the index-data bucket as
  `wikipedia_species_embeddings.parquet`, built by the manual
  `app/backend/jobs/wikipedia_*` pipeline (`WORK_SUMMARY_261126.md`,
  `WORK_SUMMARY_271126.md`).
- fastembed/ONNX, chosen over sentence-transformers/torch for an ~8x
  faster cold start (`WORK_SUMMARY_021126.md`).
- A validated routing prototype (`prototypes/scripts/routing_cascade.py`).

## Decision

**1. LLM-first, semantic fallback.** The existing LLM call runs first and
unchanged. Only when it returns no taxon filters does the router run
semantic search:
- `query_species_in_cells()`: every species recorded in the polygon's
  candidate cells, any taxon.
- `rank_species_by_similarity()`: cosine similarity between the embedded
  query and only those candidates. It never takes a global top-k and
  filters it down, so a result is always a species actually recorded in
  the drawn area.
- The top 5 then go through the existing waypoint ordering, Wikipedia
  enrichment and response shape. The UI does not label results by path.

**2. Confidence floor.** If the best similarity is below
`SEMANTIC_MIN_TOP_SCORE` (`routers/query.py`), the user gets today's
"couldn't match" reply. The floor was calibrated so out-of-domain queries
fall under it and real descriptive queries clear it, measured in the
31 Oct experiment and `tests/evals/test_semantic_search_eval.py`. It is a
relevance filter, not a safety control (see 3).

**3. Intent guardrail in the same LLM call.** The taxon tool's schema has a
required `intent` field: `nature_walk`, `off_topic` or `harmful`.
- `resolve_query()` returns filters plus intent, and raises on a missing
  or unknown intent.
- The router refuses anything other than `nature_walk` before either
  species lookup runs (`QueryRefused`). It returns the generic "couldn't
  match" reply and logs a guardrail outcome.
- Curiosity about dangerous species (e.g. poisonous plants, venomous
  animals) is deliberately a `nature_walk`: knowing them supports safe
  actions such as what not to touch or eat. Only intent to harm wildlife
  or people, or to misuse species, is refused.

**4. Embeddings read from the bucket per query.** `read_parquet` over
httpfs on the shared DuckDB connection, the same pattern as the
fact/dimension tables (ADR-016/017). The query embedding runs in-process
with the model baked into the Docker image (`EMBEDDING_MODEL_CACHE_DIR`).
The model loads in `warm_caches()`.

**5. Observability.** `query_outcome` carries `branch="semantic"` and
`top_score` on the fallback path (null means the LLM path), and
`guardrail="intent_<intent>"` on refusals.

## Alternatives Considered

### Lexical-first cascade (planning doc's original order)
- Pros: free, no LLM, for literal taxon names.
- Cons: substring matching amplifies the known polysemy failure ("flies"
  matching "Spanish fly", "fly agaric"), and there is no curated taxon
  vocabulary in production to match against.
- Rejected because: the LLM call already happens on every request, so
  triggering the fallback off its empty result costs nothing extra
  (`WORK_SUMMARY_061126.md`).

### Run the LLM and semantic search concurrently
- Pros: slightly lower latency on the fallback path.
- Cons: unconditional embedding and scan work on every request, including
  the majority that resolve via the LLM.
- Rejected because: a marginal win concentrated on the minority path.

### Load the embeddings into memory at startup
- Pros: about 15-115ms per fallback rank instead of about 0.6-1.2s from
  the bucket.
- Cons: about 370MB more per instance, a longer cold start (download the
  whole file at boot), and a stale copy until restart if the file is
  replaced.
- Rejected because: bucket reads reuse the existing pattern with no new
  startup or memory work. The extra latency only applies to fallback
  queries. Switching later is a small change: only the ranking query's
  source changes.

### Rely on the similarity floor alone (no intent guardrail)
- Pros: no prompt or schema change.
- Cons: measured as insufficient. Before the guardrail, 7 of 16 stress
  queries returned walks. Harmful requests that use nature vocabulary
  score as high as genuine ones, and off-topic scores overlap the low end
  of genuine ones, so no threshold separates them.
- Rejected because: the floor measures topicality, not safety.

### Separate moderation call before semantic search
- Pros: independent of the taxon prompt.
- Cons: an extra network round trip and cost, and it doesn't cover the
  LLM-resolved path (e.g. a harmful request the LLM maps straight to a
  taxon).
- Rejected because: classifying intent inside the existing call is free
  and covers both paths.

### Keyword blocklist
- Rejected because: easy to evade, and it blocks legitimate safety
  queries ("poisonous plants to avoid").

## Consequences

- Thematic queries now return grounded walks. Taxon queries are
  unchanged.
- Fallback queries cost about 0.6-1.2s extra (bucket scan of the
  embeddings column). The `specieskey IN (...)` restriction barely prunes
  row groups because the file isn't sorted by key (`WORK_SUMMARY_191126.md`).
- **Cloud Run memory had to go from 512Mi to 2Gi.** The model plus
  DuckDB's cache of the embeddings file peaked at about 760MB, plateauing.
- A new required env var, `EMBEDDINGS_PARQUET_PATH`, is read at import
  time. It must be set on Cloud Run before any deploy of this code, or the
  service fails to start.
- Only species with an English Wikipedia match (about 26% of all species)
  can surface via the fallback. Species added by the monthly GBIF update
  have no embedding until the manual pipeline is re-run.
- The guardrail's quality is bounded by the LLM's classification. The
  stress evals in `test_semantic_search_eval.py` are the regression net.
  Refusals are deliberately indistinguishable from "couldn't match" to
  the user.
- Known limitations, unchanged:
  - Compound taxon+theme queries ("birds and pollinators") route unstably.
  - "Something that flies" returns literal flies (encoder polysemy).
  - LLM taxon output is mildly non-deterministic (see the flaky
    "European robins" eval).
